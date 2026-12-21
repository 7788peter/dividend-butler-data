"""持股事件雷達的公開資料來源（第 97 項）：減資預告與現金增資公告。

輸出給 latest_market.json 的兩個欄位：
  events      {代號: [事件, ...]}，事件 type 有三種：
                reduction            減資（證交所「減資恢復買賣參考價格」）：haltStart 停止買賣開始日、
                                     lastTradeDate 舊股最後交易日（停止買賣開始日的前一個交易日）、resumeDate 恢復買賣日
                reduction_notice     重大訊息中含「減資」的公告（上櫃減資沒有穩定的結構化來源，用這個備援）
                cash_increase_notice 重大訊息中含「現金增資」的公告（第一階段只提供公告，不含認購基準日與繳款日）
  closed_days 證交所公布的休市日（YYYY-MM-DD，不含週六日）；App 與本檔都用它推算前一個交易日

單一來源失敗不影響其他來源：沿用上一版 latest_market.json 裡的同類資料。
"""
import datetime
import json
import re
import urllib.request

KEEP_DAYS = 90  # 公告類事件保留天數
LOOKBACK_DAYS = 7
LOOKAHEAD_DAYS = 180

TWSE_REDUCTION = "https://www.twse.com.tw/exchangeReport/TWTAUU?response=json&startDate={s}&endDate={e}"
TWSE_NEWS = "https://openapi.twse.com.tw/v1/opendata/t187ap04_L"
TPEX_NEWS = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O"
TWSE_HOLIDAYS = "https://openapi.twse.com.tw/v1/holidaySchedule/holidaySchedule"


def _get_json(url, ctx, timeout=40):
    req = urllib.request.Request(url, headers={"User-Agent": "dividend-butler/0.1", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return json.loads(resp.read().decode("utf-8"))


def roc_to_iso(s):
    """'115/10/05' 或 '1151005' 轉成 '2026-10-05'；格式不對回 None。"""
    s = (s or "").strip()
    m = re.fullmatch(r"(\d{2,3})/(\d{1,2})/(\d{1,2})", s) or re.fullmatch(r"(\d{2,3})(\d{2})(\d{2})", s)
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)) + 1911, int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return None


def fetch_closed_days(ctx):
    """證交所休市日。「開始交易日」「最後交易日」是有交易的日子，不算休市。"""
    out = set()
    for r in _get_json(TWSE_HOLIDAYS, ctx):
        name = r.get("Name", "")
        d = roc_to_iso(r.get("Date"))
        if d and "開始交易日" not in name and "最後交易日" not in name:
            out.add(d)
    return out


def prev_trading_day(day, closed):
    d = datetime.date.fromisoformat(day) - datetime.timedelta(days=1)
    while d.weekday() >= 5 or d.isoformat() in closed:
        d -= datetime.timedelta(days=1)
    return d.isoformat()


def fetch_reductions(ctx, today, closed):
    start = (today - datetime.timedelta(days=LOOKBACK_DAYS)).strftime("%Y%m%d")
    end = (today + datetime.timedelta(days=LOOKAHEAD_DAYS)).strftime("%Y%m%d")
    j = _get_json(TWSE_REDUCTION.format(s=start, e=end), ctx)
    if j.get("stat") != "OK":
        raise RuntimeError(f"TWTAUU stat={j.get('stat')!r}")
    fields = j["fields"]
    need = ["恢復買賣日期", "股票代號", "名稱", "減資原因", "詳細資料"]
    if any(n not in fields for n in need):
        raise RuntimeError(f"TWTAUU 欄位變了：{fields}")
    ix = {n: fields.index(n) for n in need}
    out = {}
    for row in j["data"]:
        code = row[ix["股票代號"]].strip()
        resume = roc_to_iso(row[ix["恢復買賣日期"]])
        m = re.search(r"(\d{8})\s*$", row[ix["詳細資料"]])  # 詳細資料最後的日期 = 停止買賣開始日
        if not code or not resume or not m:
            continue
        halt = f"{m.group(1)[:4]}-{m.group(1)[4:6]}-{m.group(1)[6:]}"
        out.setdefault(code, []).append({
            "type": "reduction", "market": "TWSE", "name": row[ix["名稱"]].strip(),
            "haltStart": halt, "lastTradeDate": prev_trading_day(halt, closed), "resumeDate": resume,
            "reason": row[ix["減資原因"]].strip(), "confidence": "derived",
        })
    return out


NOTICE_KEYS = (("現金增資", "cash_increase_notice"), ("減資", "reduction_notice"))


def fetch_notices(ctx):
    """重大訊息中含減資、現金增資的公告。重大訊息只列最近幾天，所以靠每天累積。"""
    out = {}
    for market, url in (("TWSE", TWSE_NEWS), ("TPEX", TPEX_NEWS)):
        for r in _get_json(url, ctx):
            r = {k.strip(): v for k, v in r.items()}
            code = (r.get("公司代號") or r.get("SecuritiesCompanyCode") or "").strip()
            subject = (r.get("主旨") or "").strip()
            date = roc_to_iso(r.get("發言日期"))
            if not code or not date:
                continue
            for word, typ in NOTICE_KEYS:
                if word in subject:
                    out.setdefault(code, []).append({
                        "type": typ, "market": market, "name": (r.get("公司名稱") or "").strip(),
                        "announcedDate": date, "subject": subject[:120],
                    })
                    break  # 「現金增資」優先；不重複記同一則
    return out


def _key(e):
    return (e["type"], e.get("announcedDate") or e.get("haltStart"), e.get("subject", ""))


def build_events(previous, today, ctx, warn):
    """回傳 (events, closed_days)。任何來源失敗就沿用上一版同類資料。"""
    prev_events = previous.get("events", {})
    closed = set(previous.get("closed_days", []))
    try:
        fetched = fetch_closed_days(ctx)
        # 證交所只公布當年度或下一年度；舊的保留，新的加入
        closed |= fetched
    except Exception as e:
        warn(f"休市日來源失敗，沿用上一版：{e}")

    merged = {}
    try:
        for code, rows in fetch_reductions(ctx, today, closed).items():
            merged.setdefault(code, []).extend(rows)
    except Exception as e:
        warn(f"減資來源失敗，沿用上一版：{e}")
        for code, rows in prev_events.items():
            merged.setdefault(code, []).extend(r for r in rows if r["type"] == "reduction")

    notices = {}
    try:
        notices = fetch_notices(ctx)
    except Exception as e:
        warn(f"重大訊息來源失敗，沿用上一版：{e}")
    for code, rows in prev_events.items():  # 公告類事件逐日累積
        notices.setdefault(code, []).extend(r for r in rows if r["type"] != "reduction")
    cutoff = (today - datetime.timedelta(days=KEEP_DAYS)).isoformat()
    for code, rows in notices.items():
        seen, kept = set(), []
        for r in rows:
            if r["announcedDate"] >= cutoff and (code, *_key(r)) not in seen:
                seen.add((code, *_key(r)))
                kept.append(r)
        if kept:
            merged.setdefault(code, []).extend(kept)

    # 減資事件：停止買賣前一天以前的舊事件（已過 7 天）不留
    drop = (today - datetime.timedelta(days=LOOKBACK_DAYS)).isoformat()
    events = {}
    for code, rows in merged.items():
        rows = [r for r in rows if r["type"] != "reduction" or r["resumeDate"] >= drop]
        rows.sort(key=lambda r: (r["type"], r.get("lastTradeDate") or r["announcedDate"]))
        if rows:
            events[code] = rows
    return dict(sorted(events.items())), sorted(d for d in closed if d >= (today - datetime.timedelta(days=30)).isoformat())


def check_events(events, closed_days):
    """回傳問題清單；空清單代表通過。"""
    problems = []
    iso = re.compile(r"^\d{4}-\d{2}-\d{2}$")
    for d in closed_days:
        if not iso.match(d):
            problems.append(f"closed_days 日期格式不對：{d!r}")
    for code, rows in events.items():
        if len(rows) > 20:
            problems.append(f"{code} 事件數量異常：{len(rows)}")
        for r in rows:
            t = r.get("type")
            if t == "reduction":
                ds = [r.get("haltStart"), r.get("lastTradeDate"), r.get("resumeDate")]
                if not all(isinstance(x, str) and iso.match(x) for x in ds):
                    problems.append(f"{code} 減資日期格式不對：{ds}")
                elif not (ds[1] < ds[0] <= ds[2]):
                    problems.append(f"{code} 減資日期順序不對：{ds}")
            elif t in ("reduction_notice", "cash_increase_notice"):
                if not (isinstance(r.get("announcedDate"), str) and iso.match(r["announcedDate"])):
                    problems.append(f"{code} 公告日期格式不對：{r.get('announcedDate')!r}")
            else:
                problems.append(f"{code} 未知事件類型：{t!r}")
    return problems
