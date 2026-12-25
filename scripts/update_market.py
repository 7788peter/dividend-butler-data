#!/usr/bin/env python3
"""雲端排程用：更新 dividend.db，並輸出 App 熱更新用的 public/latest_market.json。

用法（在專案任何位置）：
  python scripts/update_market.py                  # 連官方開放資料
  python scripts/update_market.py --offline DIR    # 讀 DIR 裡下載好的檔案（測試用）

防呆：
  - 單一來源失敗只記警告，其他照常；全部失敗才讓工作失敗，且不寫任何檔案。
  - 新的 JSON 一律疊在上一版上面：抓不到、空值或較舊的資料不會蓋掉原本有效的數字。
  - 資料沒有變化（休市、重跑）就不改 JSON，排程也就不會產生 commit。
  - 寫檔前做數值校驗（sanity_check）：任一項不合理就以代碼 1 結束，不覆蓋原本的 JSON。
"""
import argparse
import datetime
import hashlib
import json
import math
import os
import pathlib
import sqlite3
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import pipeline  # noqa: E402
import market_events  # noqa: E402
import tax_params  # noqa: E402

DB_FILE = ROOT / "dividend.db"
OUT_FILE = ROOT / "public" / "latest_market.json"
TAIPEI = datetime.timezone(datetime.timedelta(hours=8))
EXDIV_PER_CODE = 5
SCHEMA_VERSION = 1

# 核心指標：一定要有合法收盤價，且單日漲跌幅在台股漲跌停範圍內（都是國內成分或個股，受 10% 限制）。
# 海外成分 ETF、新上市股票沒有漲跌幅限制，所以漲跌幅只檢查這幾檔。
CORE_CODES = ("0050", "0056", "00878", "00918", "00919", "2330")
MAX_DAILY_MOVE = 0.10

# 判斷「資料有沒有變」用的欄位；抓取時間、出表日期這類每次都會變的不算
DIGEST_QUERIES = (
    "SELECT code, trade_date, close, change FROM prices",
    "SELECT code, ex_date, kind, cash_per_share, stock_ratio, dividend_source FROM exdiv_notices",
    "SELECT code, kind, meet_date, evote, agent FROM meetings",
    "SELECT code, kind, meet_date, evote, agent FROM meetings_otc",
    "SELECT code, div_year, period, term, board_date, progress, cash_per_share, income_type, stock_per_share FROM dividends",
    "SELECT code, div_year, period, term, board_date, progress, cash_per_share, income_type, stock_per_share FROM dividends_otc",
    "SELECT code, ex_date, category, pct, status FROM distribution_composition",
)


def warn(msg):
    # GitHub Actions 會把 ::warning:: 顯示在工作摘要
    print(("::warning::" if os.environ.get("GITHUB_ACTIONS") else "警告：") + msg, flush=True)


def update_db(db, offline):
    """回傳成功的資料集數量。任何一個失敗都不影響其他，pipeline 不會用壞資料覆蓋舊資料。"""
    ok = 0
    for name in pipeline.SOURCES:
        try:
            n_in, kept, bad, flagged = pipeline.load(db, name, pipeline.fetch_rows(name, offline))
            print(f"{name:14s} 讀入 {n_in:5d}  庫內 {kept:5d}  日期無法解析 {bad}  金額異常 {flagged}")
            ok += 1
        except Exception as e:
            db.rollback()
            warn(f"{name} 失敗，沿用原有資料：{e}")
    return ok


def data_digest(db):
    h = hashlib.sha256()
    for q in DIGEST_QUERIES:
        for row in sorted(db.execute(q).fetchall(), key=repr):
            h.update(repr(row).encode("utf-8"))
    return h.hexdigest()


def build_market(db, previous):
    """由資料庫整理出輕量 JSON 的資料部分，再疊在上一版上面。"""
    with tempfile.TemporaryDirectory() as tmp:
        full = pathlib.Path(tmp) / "app-data.json"
        pipeline.export_json(db, full)  # 證券數太少會丟錯，什麼都不寫
        securities = json.loads(full.read_text(encoding="utf-8"))["securities"]

    quotes = dict(previous.get("quotes", {}))
    trade_dates = dict(previous.get("trade_dates", {}))
    exdiv = {code: {e["date"]: e for e in rows} for code, rows in previous.get("exdiv", {}).items()}
    for s in securities:
        code, close, date = s["code"], s["close"], s["closeDate"]
        if close and close > 0 and date and (code not in quotes or date >= quotes[code][1]):
            quotes[code] = [close, date, s["change"]]
            market = s["market"]
            if market and date > trade_dates.get(market, ""):
                trade_dates[market] = date
        for e in s["exdiv"]:
            rows = exdiv.setdefault(code, {})
            rows[e["date"]] = {**rows.get(e["date"], {}), **{k: v for k, v in e.items() if v not in (None, "")}}

    composition = {code: dict(v) for code, v in previous.get("composition", {}).items()}
    fresh = {}
    for code, ex_date, category, pct in db.execute(
            "SELECT code, ex_date, category, pct FROM distribution_composition ORDER BY code, ex_date, category"):
        fresh.setdefault((code, ex_date), {})[category] = pct
    for (code, ex_date), items in fresh.items():
        composition.setdefault(code, {})[ex_date] = items

    meetings = {}
    cutoff = (datetime.datetime.now(TAIPEI).date() - datetime.timedelta(days=7)).isoformat()
    for s in securities:
        m = s.get("meeting")
        if not m or not m.get("date") or m["date"] < cutoff:
            continue
        meetings[s["code"]] = {
            "date": m["date"],
            "kind": m.get("kind") or "",
            "meetingType": m.get("meetingType") or pipeline.meeting_type(m.get("kind")),
            "evote": m.get("evote") or "",
            "agent": m.get("agent") or "",
            **{k: m[k] for k in ("closeStart", "closeEnd") if m.get(k)},
        }

    return {
        "trade_dates": trade_dates,
        "quotes": dict(sorted(quotes.items())),
        "exdiv": {code: [rows[d] for d in sorted(rows, reverse=True)[:EXDIV_PER_CODE]]
                  for code, rows in sorted(exdiv.items()) if rows},
        "composition": composition,
        "meetings": dict(sorted(meetings.items())),  # 即將召開（含近 7 天內）的股東會；meetingType = regular 常會／special 臨時會
    }


def is_number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def sanity_check(db, data):
    """回傳問題清單；空清單代表通過。"""
    problems = []
    for code, q in data["quotes"].items():
        if not (is_number(q[0]) and q[0] > 0):
            problems.append(f"{code} 收盤價不合理：{q[0]!r}")

    for code in CORE_CODES:
        # 同時看資料庫最新一筆：合併時會沿用舊價格，只看輸出會漏掉這次抓到的空值
        row = db.execute("SELECT trade_date, close FROM prices WHERE code=? ORDER BY trade_date DESC LIMIT 1",
                         (code,)).fetchone()
        if row and not (is_number(row[1]) and row[1] > 0):
            problems.append(f"核心指標 {code} 在 {row[0]} 的收盤價是 {row[1]!r}")
        q = data["quotes"].get(code)
        if not q:
            problems.append(f"核心指標 {code} 沒有收盤價")
            continue
        close, date, change = q
        if not (is_number(close) and close > 0):
            continue  # 上面已列出
        previous_close = close - change if is_number(change) else 0
        if previous_close <= 0 or abs(change) / previous_close > MAX_DAILY_MOVE + 1e-9:
            problems.append(f"核心指標 {code} 在 {date} 漲跌異常：收盤 {close}、漲跌 {change!r}")

    for code, rows in data["exdiv"].items():
        for e in rows:
            cash = e.get("cash")
            if cash is not None and not (is_number(cash) and cash >= 0):
                problems.append(f"{code} {e.get('date')} 現金股利不合理：{cash!r}")
            stock = e.get("stock")
            if stock is not None and not (is_number(stock) and 0 < stock <= 100):
                problems.append(f"{code} {e.get('date')} 股票股利不合理：{stock!r}")

    for code, m in data.get("meetings", {}).items():
        mt = m.get("meetingType")
        if mt not in ("regular", "special"):
            problems.append(f"{code} 股東會缺少或不合法的 meetingType：{mt!r}")
        elif ("臨時" in m.get("kind", "")) != (mt == "special"):
            problems.append(f"{code} {m.get('date')} 股東會 kind「{m.get('kind')}」與 meetingType {mt} 不一致")

    for code, by_date in data["composition"].items():
        for ex_date, items in by_date.items():
            for category, pct in items.items():
                if not (is_number(pct) and 0 <= pct <= 100):
                    problems.append(f"{code} {ex_date} 組成 {category} 比例不合理：{pct!r}")
    return problems


def read_previous():
    if not OUT_FILE.exists():
        return {}
    # 舊檔壞掉就讓工作失敗：默默從空白開始會弄丟已累積的資料
    return json.loads(OUT_FILE.read_text(encoding="utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", help="下載好的資料檔資料夾（測試用）")
    a = ap.parse_args()

    previous = read_previous()
    db = sqlite3.connect(DB_FILE)
    db.executescript(pipeline.SCHEMA)
    pipeline.migrate(db)
    pipeline.load_composition(db)
    pipeline.load_history(db)
    ok = update_db(db, a.offline)
    if ok == 0:
        print("所有來源都失敗，保留原有檔案。", file=sys.stderr)
        return 1

    data = build_market(db, previous)
    # 持股事件雷達（第 97 項）：減資與現金增資公告；來源失敗沿用上一版，不影響行情更新
    if a.offline:
        data["events"], data["closed_days"] = previous.get("events", {}), previous.get("closed_days", [])
        data["settle_only_days"] = previous.get("settle_only_days", [])
    else:
        data["events"], data["closed_days"], data["settle_only_days"] = market_events.build_events(previous, datetime.datetime.now(TAIPEI).date(), pipeline.ssl_context(), warn)
    # 年度綜所稅公開參數（財政部公告值，scripts/tax_params.py）：App 讀作稅務試算基準，沒有這個欄位時 App 用內建值
    tp = tax_params.build_tax_params(datetime.datetime.now(TAIPEI).date(), previous, warn)
    if tp:
        data["tax_params"] = tp
    problems = sanity_check(db, data) + market_events.check_events(data["events"], data["closed_days"])
    digest = data_digest(db)
    db.close()
    if problems:
        for p in problems[:20]:
            print(("::error::" if os.environ.get("GITHUB_ACTIONS") else "錯誤：") + p, file=sys.stderr)
        print(f"數值校驗失敗（共 {len(problems)} 項），保留原有的 latest_market.json。", file=sys.stderr)
        return 1
    if previous.get("schema_version") == SCHEMA_VERSION and previous.get("db", {}).get("digest") == digest and all(previous.get(k) == v for k, v in data.items()):
        print("資料沒有變化（可能休市），不更新 JSON。")
        return 0

    out = {
        "schema": SCHEMA_VERSION,  # 舊版 App 讀這個欄位
        "schema_version": SCHEMA_VERSION,
        "updated_at": datetime.datetime.now(TAIPEI).isoformat(timespec="seconds"),
        **data,
        "db": {"digest": digest},
    }
    OUT_FILE.parent.mkdir(exist_ok=True)
    tmp = OUT_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    tmp.replace(OUT_FILE)  # 寫完整了才換掉舊檔
    print(f"已寫入 {OUT_FILE.relative_to(ROOT)}：{len(data['quotes'])} 檔報價，"
          f"交易日 {data['trade_dates']}，{OUT_FILE.stat().st_size / 1024:.0f} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
