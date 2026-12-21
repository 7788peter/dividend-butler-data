#!/usr/bin/env python3
"""每天產出「股東會紀念品」部落格文章與人工核驗表（第 98 項）。

輸入（都在本倉庫的 public/）：
  souvenirs.json                 紀念品資料（代號、年度、品名、零股資格、來源連結）
  latest_market.json             股東會日期（meetings）與休市日（closed_days）
  manual_souvenir_overrides.json （選用，放在倉庫根目錄）手動覆寫，格式見下

輸出（預設 output/）：
  blog_souvenir_post.html        貼進 Blogger「HTML 檢視」的響應式文章（發佈沿用 App 倉庫的 blogger/publish.mjs，本腳本不碰 Blogger）
  souvenir_verify_checklist.md   未來 30 天截止買進的紀念品人工核驗清單

最後買進日的算法與 App 的 voteSchedule 相同：停止過戶起始日（上市有官方召集公告的用官方，其餘由開會日推算：
常會前 59 天、臨時會前 29 天）的前一個交易日為最後過戶日，再往前 2 個交易日為最後買進日（T+2 交割）；
交易日略過週六日與證交所休市日。

手動覆寫 manual_souvenir_overrides.json：
  { "2330": { "souvenir": "…", "oddLot": "yes|evote|no|unknown", "note": "…", "lastBuy": "YYYY-MM-DD", "hide": false, "verified": true } }
  鍵可以是「代號」，或「代號-年度」（兩者都有時以「代號-年度」優先）。只寫要改的欄位；hide 為 true 就不放進文章。

用法：python scripts/export_blog_souvenir.py [--today YYYY-MM-DD] [--days 30] [--out-dir output]
"""
import argparse
import datetime
import html
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
TAIPEI = datetime.timezone(datetime.timedelta(hours=8))

# 佔位連結：App 上架、部落格網址確定後改這裡（輸出時會在檔案與標準輸出提醒還沒換）
APP_DOWNLOAD_URL = "#app-download-placeholder"
BLOG_URL = "#blog-placeholder"
BLOG_NAME = "配息管家（Dividend Butler）"
APP_NAME = "配息管家"
DISCLAIMER = "最後買進日為依交易所休市日推算之參考值，實際日期與發放條件以各公司公告為準"

ODD = {"yes": ("零股可領", "ok"), "evote": ("零股可領（須電投）", "warn"), "no": ("零股不發放", "no"), "unknown": ("依公告", "unk")}
ODD_KEYS = tuple(ODD)


def esc(x):
    return html.escape(str(x if x is not None else ""), quote=True)


def d(s):
    return datetime.date.fromisoformat(s)


def md(s):
    return f"{int(s[5:7])}/{int(s[8:10])}"


def weekday(s):
    return "一二三四五六日"[d(s).weekday()]


def is_closed(day, closed):
    return d(day).weekday() >= 5 or day in closed


def prev_trading_day(day, closed):
    cur = d(day) - datetime.timedelta(days=1)
    while is_closed(cur.isoformat(), closed):
        cur -= datetime.timedelta(days=1)
    return cur.isoformat()


def vote_schedule(m, closed):
    """回傳 (closeStart, official, lastTransfer, lastBuy)。與 App lib.ts 的 voteSchedule 對齊，另外略過休市日。"""
    special = m.get("meetingType") == "special" or "臨時" in (m.get("kind") or "")
    cs = m.get("closeStart")
    official = bool(cs) and cs <= m["date"]
    close_start = cs if official else (d(m["date"]) - datetime.timedelta(days=29 if special else 59)).isoformat()
    last_transfer = prev_trading_day(close_start, closed)
    last_buy = last_transfer
    for _ in range(2):
        last_buy = prev_trading_day(last_buy, closed)
    return close_start, official, last_transfer, last_buy


def load_json(path, default=None):
    try:
        return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def pick_override(ov, code, year):
    out = {}
    for key in (code, f"{code}-{year}"):  # 後者優先
        if isinstance(ov.get(key), dict):
            out.update(ov[key])
    return out


def build_rows(souvenirs, market, overrides, today, days):
    """未來 days 天內最後買進日的紀念品股東會。回傳 (rows, no_date)；no_date 是有紀念品資料但雲端沒有開會日的代號。"""
    closed = set(market.get("closed_days", []))
    meetings = market.get("meetings", {})
    horizon = (today + datetime.timedelta(days=days)).isoformat()
    now = today.isoformat()
    # 同一檔有多個年度時取最新年度
    latest = {}
    for it in souvenirs.get("items", []):
        if it["code"] not in latest or it["year"] > latest[it["code"]]["year"]:
            latest[it["code"]] = it
    rows, no_date = [], []
    for code, it in sorted(latest.items()):
        m = meetings.get(code)
        if not m:
            no_date.append(it)
            continue
        year = int(m["date"][:4])
        ov = pick_override(overrides, code, year)
        if ov.get("hide"):
            continue
        close_start, official, last_transfer, last_buy = vote_schedule(m, closed)
        if ov.get("lastBuy"):
            last_buy, official = ov["lastBuy"], True
        if not (now <= last_buy <= horizon):
            continue
        odd = ov.get("oddLot", it.get("oddLot", "unknown"))
        rows.append({
            "code": code, "name": it["name"], "meetingDate": m["date"], "meetingKind": m.get("kind") or "",
            "lastBuy": last_buy, "official": official, "closeStart": close_start,
            "souvenir": ov.get("souvenir", it.get("souvenir")), "oddLot": odd if odd in ODD_KEYS else "unknown",
            "note": ov.get("note", it.get("note", "")), "sources": it.get("sources", []),
            "dataYear": it["year"], "meetingYear": year, "overridden": bool(ov), "verified": bool(ov.get("verified")),
        })
    rows.sort(key=lambda r: (r["lastBuy"], r["code"]))
    return rows, no_date


def souvenir_text(r):
    if r["souvenir"] is None:
        return "本年度未發放／未公布"
    return r["souvenir"]


def year_flag(r):
    return "" if r["dataYear"] >= r["meetingYear"] else f"（{r['dataYear']} 年資料，今年待公告）"


CSS = """
.ark-post{font-family:-apple-system,BlinkMacSystemFont,"Noto Sans TC","PingFang TC",sans-serif;color:#1f2937;line-height:1.7;max-width:880px;margin:0 auto}
.ark-post h2{font-size:1.35em;margin:1.2em 0 .5em}
.ark-post .cta{background:#eef6ff;border:1px solid #b6d4fe;border-radius:12px;padding:14px 16px;margin:16px 0}
.ark-post .cta b{display:block;font-size:1.05em;margin-bottom:4px}
.ark-post .cta a.btn{display:inline-block;margin-top:8px;padding:8px 16px;background:#1d4ed8;color:#fff!important;border-radius:8px;text-decoration:none;font-weight:600}
.ark-post .wrap{overflow-x:auto}
.ark-post table{border-collapse:collapse;width:100%;min-width:640px;font-size:15px}
.ark-post th,.ark-post td{border:1px solid #e5e7eb;padding:8px 10px;text-align:left;vertical-align:top}
.ark-post th{background:#f3f4f6;white-space:nowrap}
.ark-post tr:nth-child(even) td{background:#fafafa}
.ark-post .tag{display:inline-block;padding:1px 8px;border-radius:999px;font-size:.85em;white-space:nowrap}
.ark-post .ok{background:#dcfce7;color:#166534}.ark-post .warn{background:#fef3c7;color:#92400e}
.ark-post .no{background:#fee2e2;color:#991b1b}.ark-post .unk{background:#e5e7eb;color:#374151}
.ark-post .est{color:#6b7280;font-size:.85em}
.ark-post .note{color:#6b7280;font-size:.9em}
@media(max-width:600px){.ark-post table{font-size:14px}.ark-post th,.ark-post td{padding:6px 7px}}
"""


def cta(position):
    lead = "想自動追蹤你的持股、提前收到提醒？" if position == "top" else "不想漏掉任何一檔最後買進日？"
    return (f'<div class="cta"><b>{esc(lead)}</b>'
            f"{APP_NAME}會比對你的持股，在除息、股東會電投截止、最後買進日前，用手機本機推播提醒你，資料不經過任何伺服器。"
            f'<br><a class="btn" href="{esc(APP_DOWNLOAD_URL)}">下載{APP_NAME}</a></div>')


def render_post(rows, today, days, no_date_count):
    if rows:
        body = []
        for r in rows:
            label, cls = ODD[r["oddLot"]]
            est = "官方停止過戶日" if r["official"] else "推算"
            src = " ".join(f'<a href="{esc(u)}" rel="nofollow noopener" target="_blank">{i + 1}</a>' for i, u in enumerate(r["sources"]))
            note = f'<div class="note">{esc(r["note"])}</div>' if r["note"] else ""
            body.append(
                f'<tr><td><b>{md(r["lastBuy"])}（{weekday(r["lastBuy"])}）</b><div class="est">{est}</div></td>'
                f'<td>{md(r["meetingDate"])}（{weekday(r["meetingDate"])}）<div class="est">{esc(r["meetingKind"])}</div></td>'
                f'<td>{esc(r["code"])} {esc(r["name"])}</td>'
                f'<td>{esc(souvenir_text(r))}<div class="est">{esc(year_flag(r))}</div>{note}</td>'
                f'<td><span class="tag {cls}">{label}</span></td><td>{src}</td></tr>')
        table = ('<div class="wrap"><table><thead><tr><th>最後買進日</th><th>股東會</th><th>公司</th><th>紀念品</th>'
                 f'<th>零股資格</th><th>來源</th></tr></thead><tbody>{"".join(body)}</tbody></table></div>')
    else:
        table = (f"<p>未來 {days} 天內，沒有已知紀念品資料、且最後買進日落在這段期間的股東會。"
                 "股東會日期要等公司公告後才會出現，有新資料時這篇會自動更新。</p>")
    extra = f"<p class=\"note\">另有 {no_date_count} 檔有紀念品參考資料，但目前還沒有今年的股東會日期，公告後才會列入。</p>" if no_date_count else ""
    return f"""<!-- 由 scripts/export_blog_souvenir.py 產生（{today.isoformat()}）。貼進 Blogger 的「HTML 檢視」。
     尚未更換的佔位連結：{'下載連結 ' if APP_DOWNLOAD_URL.startswith('#') else ''}{'部落格連結' if BLOG_URL.startswith('#') else ''} -->
<div class="ark-post" data-generated="{today.isoformat()}">
<style>{CSS}</style>
{cta("top")}
<h2>股東會紀念品｜未來 {days} 天最後買進日一覽</h2>
<p>更新日期：{today.isoformat()}。買進日之前持有股票，才有機會取得股東會資格；以下依最後買進日排序。</p>
{table}
{extra}
<p class="note">{esc(DISCLAIMER)}。紀念品品項與零股資格整理自公開媒體報導，可能與公司公告不同，不構成投資建議。</p>
{cta("bottom")}
<p class="note">本文由「<a href="{esc(BLOG_URL)}">{esc(BLOG_NAME)}</a>」整理。</p>
</div>
"""


def render_checklist(rows, no_date, today, days):
    out = [f"# 股東會紀念品人工核驗清單", "",
           f"產生日期：{today.isoformat()}（涵蓋最後買進日在未來 {days} 天內的股東會）", "",
           f"> {DISCLAIMER}。發佈前請逐筆對照公司公告、公開資訊觀測站，核對後在方框打勾。", ""]
    holders = [n for n, u in (("下載連結", APP_DOWNLOAD_URL), ("部落格連結", BLOG_URL)) if u.startswith("#")]
    if holders:
        out += [f"⚠️ 文章裡的「{'、'.join(holders)}」還是佔位符，發佈前請在 `scripts/export_blog_souvenir.py` 頂部換掉。", ""]
    if not rows:
        out += ["（這段期間沒有符合的股東會。）", ""]
    for r in rows:
        label = ODD[r["oddLot"]][0]
        flags = []
        if not r["official"]:
            flags.append("最後買進日為推算")
        if r["dataYear"] < r["meetingYear"]:
            flags.append(f"紀念品是 {r['dataYear']} 年資料，今年待確認")
        if r["souvenir"] is None:
            flags.append("紀念品欄位空白")
        if r["oddLot"] == "unknown":
            flags.append("零股資格不明")
        if r["overridden"]:
            flags.append("已手動覆寫" + ("、已核驗" if r["verified"] else ""))
        out += [f"- [{'x' if r['verified'] else ' '}] **{r['code']} {r['name']}**　最後買進日 {r['lastBuy']}（{weekday(r['lastBuy'])}）／股東會 {r['meetingDate']} {r['meetingKind']}",
                f"  - 紀念品：{souvenir_text(r)}　零股：{label}" + (f"　備註：{r['note']}" if r["note"] else ""),
                f"  - 待核驗：{'；'.join(flags) if flags else '無特別提醒，仍請對照公告'}",
                "  - 來源：" + (" ".join(f"[{i + 1}]({u})" for i, u in enumerate(r["sources"])) or "（無）")]
    out += ["", "## 有紀念品資料但缺今年股東會日期", ""]
    out += [f"- {it['code']} {it['name']}（{it['year']} 年：{it['souvenir'] or '未發放'}）" for it in no_date] or ["（無）"]
    out += ["", "## 手動覆寫", "",
            "要修正資料，編輯倉庫根目錄的 `manual_souvenir_overrides.json`（格式見 `scripts/export_blog_souvenir.py` 開頭說明），下一次執行就會套用。", ""]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--today", help="YYYY-MM-DD，測試用；預設台灣時間今天")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--out-dir", default=str(ROOT / "output"))
    ap.add_argument("--public", default=str(ROOT / "public"))
    ap.add_argument("--overrides", default=str(ROOT / "manual_souvenir_overrides.json"))
    a = ap.parse_args()
    today = d(a.today) if a.today else datetime.datetime.now(TAIPEI).date()

    souvenirs = load_json(pathlib.Path(a.public) / "souvenirs.json")
    market = load_json(pathlib.Path(a.public) / "latest_market.json")
    if not souvenirs or not market:
        print("找不到 public/souvenirs.json 或 public/latest_market.json，不產出。", file=sys.stderr)
        return 1
    overrides = load_json(a.overrides, {}) or {}
    if not isinstance(overrides, dict):
        print("manual_souvenir_overrides.json 格式不對（要是物件），不產出。", file=sys.stderr)
        return 1

    rows, no_date = build_rows(souvenirs, market, overrides, today, a.days)
    out = pathlib.Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "blog_souvenir_post.html").write_text(render_post(rows, today, a.days, len(no_date)), encoding="utf-8")
    (out / "souvenir_verify_checklist.md").write_text(render_checklist(rows, no_date, today, a.days), encoding="utf-8")
    print(f"已輸出 {out}：{len(rows)} 檔在未來 {a.days} 天內最後買進，{len(no_date)} 檔缺今年股東會日期")
    if APP_DOWNLOAD_URL.startswith("#") or BLOG_URL.startswith("#"):
        print("提醒：下載連結或部落格連結還是佔位符。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
