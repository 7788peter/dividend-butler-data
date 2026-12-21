#!/usr/bin/env python3
"""部落格固定文章的內容產生器（第 99 項）：兩篇文章 + 一份人工核驗清單。

  blog_souvenir_guide.html   股東會紀念品歷年實物與零股領取攻略（歷年已確認清單 + 近 30 天最後買進日 + 領取攻略）
  blog_capital_events.html   上市櫃減資與現金增資權益懶人包（近期案件一覽 + 權益說明）
  blog_events_checklist.md   人工核驗清單（被排除的資料、自動解析的欄位、推算的日期）

輸入：
  --souvenirs   紀念品資料。要放歷年資料請指向 App 倉庫的 public/souvenirs.json（197 筆，含 2025 年已確認資料）；
                雲端倉庫自己的 public/souvenirs.json 只有 2026 年 58 筆「待確認」，只會得到空的歷年清單
  --market      latest_market.json（events、meetings、closed_days）
  --overrides   選用，同 export_blog_souvenir.py 的 manual_souvenir_overrides.json

資料處理原則（與使用者 2026-12-21 確認的規則一致）：
  * 紀念品「已確認」＝年度不晚於今年、品名不是「待確認」或空白、至少兩個 https 來源。其餘一律不放進文章，列入核驗清單。
    紀念品是公開媒體彙整，不是官方資料，文章固定標示「歷史整理參考，非官方資料，實際以各公司公告為準」。
  * 減資與現增來自證交所與上市櫃重大訊息公開資料；日期格式或先後順序不合的事件丟棄並列入核驗清單。
    減資最後交易日是推算值、現增日期是公告文字自動解析，文章與清單都會標明請核對公司公告。
  * 沒有案件時顯示「目前尚無已公告案件」，不放假資料。

用法：python scripts/export_blog_events.py --souvenirs ../dividend-butler/public/souvenirs.json [--today YYYY-MM-DD]
        [--out-dir output] [--app-url URL] [--blog-url URL] [--souvenir-post-url URL] [--events-post-url URL]
"""
import argparse
import datetime
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import export_blog_souvenir as ebs  # noqa: E402  共用日期計算、CSS、行動呼籲卡片

ROOT = HERE.parent
TAIPEI = ebs.TAIPEI
esc, md, weekday = ebs.esc, ebs.md, ebs.weekday
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# 零股資格標籤：evote／yes 沿用 App 的值；any（不限股數皆發）由 oddLotDetail 欄位提供，App 不讀這個欄位
ebs.ODD["evote"] = ("零股可領（須電投）", "warn")
ebs.ODD["any"] = ("不限股數皆發", "ok")
ebs.ODD["min1000"] = ("僅限千股以上", "no")
ODD_CAN_CLAIM = ("yes", "evote", "any")
# 集保 eGift 標籤：odd_lot＝零股也可線上領；thousand_only＝限千股以上；unknown＝已列名單但零股資格未明（依公告）
# 對應 App 的 egiftType；文字與 App 的 egiftGuide.ts 保持一致
EGIFT = {
    "odd_lot": ("eGift 零股線上領", "ok"),
    "thousand_only": ("eGift 限千股", "info"),
    "unknown": ("eGift 線上領（零股依公告）", "warn"),
}
EGIFT_URL = "https://stockservices.tdcc.com.tw/evote/index.html"
EGIFT_INFO_URL = "https://www.tdcc.com.tw/portal/zh/page/show/4028c0b49a3498b0019a9519a4b80137"
ODD_NOTICE = "零股資格為歷年慣例整理參考，實際仍以各公司當年度開會通知書公告為準。"

SOUVENIR_NOTICE = "歷史整理參考，非官方資料，實際以各公司公告為準。"
EVENTS_NOTICE = "資料來自證交所與上市櫃重大訊息公開資料；減資最後交易日為依停止買賣日與休市日推算，現金增資日期由公告文字自動解析，實際內容與日期請以公司公告為準。"
GENERAL_NOTICE = "本文為公開資訊整理，不構成任何投資建議，投資前請自行評估並查證公司公告。"

EXTRA_CSS = """
.ark-post .tbl-title{font-weight:700;margin:1.2em 0 .4em}
.ark-post .empty{background:#f9fafb;border:1px dashed #d1d5db;border-radius:10px;padding:14px;color:#4b5563}
.ark-post .warn-box{background:#fffbeb;border:1px solid #fde68a;border-radius:10px;padding:10px 14px;color:#92400e;margin:12px 0;font-size:.95em}
.ark-post ul{padding-left:1.3em}.ark-post li{margin:.3em 0}
.ark-post .related{margin-top:14px;font-size:.95em}
.ark-post .filter{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:10px 0;padding:10px;background:#f3f4f6;border-radius:10px}
.ark-post .filter input[type=search]{flex:1 1 220px;min-width:0;padding:9px 12px;border:1px solid #d1d5db;border-radius:8px;font-size:16px}
.ark-post .filter label{white-space:nowrap}
.ark-post .tag.info{background:#dbeafe;color:#1e40af}
.ark-post .filter .cnt{color:#4b5563;font-size:.9em}
"""


def valid_date(s):
    if not isinstance(s, str) or not DATE_RE.match(s):
        return False
    try:
        datetime.date.fromisoformat(s)
        return True
    except ValueError:
        return False


def link(url, text):
    return f'<a href="{esc(url)}" rel="nofollow noopener" target="_blank">{esc(text)}</a>'


# ───────────── 紀念品：歷年已確認清單 ─────────────
def is_confirmed(it, this_year):
    souv = it.get("souvenir")
    srcs = [u for u in it.get("sources", []) if isinstance(u, str) and u.startswith("https://")]
    return (isinstance(it.get("year"), int) and it["year"] <= this_year and isinstance(souv, str)
            and souv.strip() not in ("", "待確認") and "待確認" not in (it.get("note") or "") and len(srcs) >= 2)


def split_souvenirs(souvenirs, this_year):
    ok, excluded = [], []
    for it in souvenirs.get("items", []):
        if it.get("souvenir") is None and it.get("year", 0) <= this_year:
            continue  # 該年度明確未發放，不是待核驗資料
        (ok if is_confirmed(it, this_year) else excluded).append(it)
    ok.sort(key=lambda i: (-i["year"], i["code"]))
    return ok, excluded


def egift_map(souvenirs):
    """代號 → eGift 資料。來源：souvenirs.json 頂層 egift 清單，以及品項上的 egiftType。格式不合的略過。"""
    out = {}
    for e in souvenirs.get("egift", []) or []:
        if isinstance(e, dict) and isinstance(e.get("code"), str) and e.get("egiftType") in EGIFT:
            out[e["code"]] = e
    for it in souvenirs.get("items", []):
        if isinstance(it, dict) and it.get("egiftType") in EGIFT and isinstance(it.get("code"), str):
            out.setdefault(it["code"], {"code": it["code"], "name": it.get("name", ""), "egiftType": it["egiftType"], "year": it.get("year"), "note": it.get("note", ""), "sources": it.get("sources", [])})
    return out


def odd_key(it):
    k = it.get("oddLotDetail") if it.get("oddLotDetail") in ebs.ODD else it.get("oddLot")
    return k if k in ebs.ODD else "unknown"


FILTER_JS = """(function(){var q=document.getElementById('ark-q'),c=document.getElementById('ark-odd'),g=document.getElementById('ark-eg'),n=document.getElementById('ark-n');
if(!q){return;}
function run(){var k=q.value.trim().toLowerCase(),o=c.checked,e=g.checked,v=0;
document.querySelectorAll('.ark-post tr[data-s]').forEach(function(r){
var a=(!k||r.getAttribute('data-s').toLowerCase().indexOf(k)>-1);
var b=(!o||r.getAttribute('data-odd')==='1');
var d=(!e||r.getAttribute('data-eg')==='1');
var m=a&&b&&d;r.style.display=m?'':'none';if(m){v++;}});
document.querySelectorAll('.ark-post .yr').forEach(function(w){
var s=0;w.querySelectorAll('tr[data-s]').forEach(function(r){if(r.style.display!=='none'){s++;}});
w.style.display=s?'':'none';});
n.textContent='符合 '+v+' 筆';}
q.addEventListener('input',run);c.addEventListener('change',run);g.addEventListener('change',run);run();})();"""


def render_filter():
    return ('<div class="filter"><input type="search" id="ark-q" placeholder="輸入股票代號、公司名稱或紀念品關鍵字" aria-label="搜尋紀念品">'
            '<label><input type="checkbox" id="ark-odd"> 只看零股可領</label>'
            '<label><input type="checkbox" id="ark-eg"> 只看集保 eGift 線上領</label><span class="cnt" id="ark-n"></span></div>'
            f'<script>{FILTER_JS}</script>')


def egift_tag(eg):
    label, cls = EGIFT[eg["egiftType"]]
    return f'<span class="tag {cls}">{esc(label)}</span>'


def render_egift_section(eg_map):
    """eGift 公司清單（含沒有歷年紀念品資料的公司）；列也帶 data-s／data-eg，受同一組搜尋與篩選控制"""
    if not eg_map:
        return ""
    rows = []
    for code in sorted(eg_map):
        e = eg_map[code]
        srcs = " ".join(link(u, str(n + 1)) for n, u in enumerate(e.get("sources", [])) if isinstance(u, str) and u.startswith("https://"))
        hay = f'{code} {e.get("name", "")} eGift 集保 電子禮券'
        odd = 1 if e["egiftType"] == "odd_lot" else 0
        rows.append(f'<tr data-s="{esc(hay)}" data-odd="{odd}" data-eg="1"><td>{esc(code)} {esc(e.get("name", ""))}</td>'
                    f'<td>{egift_tag(e)}</td><td>{esc(e.get("note", ""))}</td><td>{srcs}</td></tr>')
    return ('<div class="yr"><div class="tbl-title">集保 eGift 線上領公司（%d 檔）</div><div class="wrap"><table><thead><tr><th>公司</th><th>eGift</th>'
            '<th>說明</th><th>來源</th></tr></thead><tbody>%s</tbody></table></div></div>' % (len(rows), "".join(rows)))


def render_history(ok, eg_map=None):
    eg_map = eg_map or {}
    if not ok:
        empty = '<div class="empty">目前尚無已交叉比對確認的歷年紀念品資料，確認後會陸續補上。</div>'
        return empty + (render_filter() + render_egift_section(eg_map) if eg_map else "")
    parts = []
    for year in sorted({i["year"] for i in ok}, reverse=True):
        rows = []
        for it in (i for i in ok if i["year"] == year):
            key = odd_key(it)
            label, cls = ebs.ODD[key]
            src = " ".join(link(u, str(n + 1)) for n, u in enumerate(it["sources"]) if u.startswith("https://"))
            eg = eg_map.get(it["code"])
            hay = f'{it["code"]} {it["name"]} {it["souvenir"]}' + (" eGift 集保" if eg else "")
            eg_cell = f' {egift_tag(eg)}' if eg else ""
            rows.append(f'<tr data-s="{esc(hay)}" data-odd="{1 if key in ODD_CAN_CLAIM else 0}" data-eg="{1 if eg else 0}"><td>{esc(it["code"])} {esc(it["name"])}</td><td>{esc(it.get("month", ""))} 月</td>'
                        f'<td>{esc(it["souvenir"])}</td><td><span class="tag {cls}">{label}</span>{eg_cell}</td><td>{src}</td></tr>')
        parts.append(f'<div class="yr"><div class="tbl-title">{year} 年（{len(rows)} 檔）</div><div class="wrap"><table><thead><tr><th>公司</th><th>股東會</th>'
                     f'<th>紀念品</th><th>零股資格</th><th>來源</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div></div>')
    return '<p class="note">' + esc(ODD_NOTICE) + '</p>' + render_filter() + render_egift_section(eg_map) + "".join(parts)


EGIFT_GUIDE_HTML = f"""
<h2>集保 eGift 領取教學：免排隊線上領紀念品</h2>
<p>集保結算所自 2026 年股東常會起提供「股東會紀念品電子化服務（eGift）」：完成電子投票後，符合公司設定的持股條件，就能在線上領電子禮券（多為超商商品卡），首年合作通路有 7-11、全家、LINE Pay、大魯閣與台灣高鐵。</p>
<ol>
<li>登入集保<a href="{EGIFT_URL}" rel="nofollow noopener" target="_blank">《股東e服務》電子投票平台</a>（或手機《集保e手掌握》App、證券商下單 App），系統會顯示「是否符合 eGift 發放資格（Y）」與「eGift 領取日」。</li>
<li>完成電子投票，而且<b>沒有交付委託書</b>：同時電投又交委託書，電投會失效，不能領 eGift，只能依公司公告到現場領實體紀念品。</li>
<li>從 eGift 領取日起，在電子投票列表點「紀念品」，或到「電子投票」→「公司 eGift 專區」領取序號，再依通路說明兌換。</li>
</ol>
<div class="warn-box">集保系統內的 eGift 資料只保存到股東會隔年的 6 月 30 日，逾期自動刪除，請及早領取並兌換。零股能不能線上領由各公司決定：標「eGift 零股線上領」代表零股也可領；標「eGift 限千股」代表須持有千股以上，零股要領實體紀念品；標「零股依公告」代表尚無明確公開依據，請看開會通知書。登入與領取都在集保官方網站完成，請勿把帳號密碼交給任何第三方。官方說明：<a href="{EGIFT_INFO_URL}" rel="nofollow noopener" target="_blank">集保 eGift 專區</a>。</div>
"""

GUIDE_HTML = """
<h2>領取紀念品攻略：四個關鍵日期</h2>
<ul>
<li><b>最後買進日</b>：股票採 T+2 交割，買進後第 2 個交易日才會過戶。要在「最後過戶日」名列股東名簿，最晚得在最後過戶日往前推 2 個交易日買進。</li>
<li><b>停止過戶期間</b>：公司公告的停止過戶起訖日，期間內不辦理股東名簿變更。最後過戶日是起始日的前一個交易日。</li>
<li><b>零股資格</b>：多數公司只發給持有一個單位（1,000 股）以上的股東，也有公司零股須電子投票或限定持股數；有無零股資格要看當年度公告，本文多標「依公告」。</li>
<li><b>領取方式</b>：有些公司需親自出席或委託代領，並攜帶身分證與開會通知書或印章；也有公司以電子投票證明即可領取。實際要求以公司公告為準。</li>
</ul>
"""


def render_souvenir_post(ok, rows, no_date, today, days, related_html, eg_map=None):
    upcoming = ebs.render_post(rows, today, days, len(no_date))
    # 沿用既有的「未來 N 天」區塊；這裡只取表格與說明，避免重複行動呼籲卡片與外層容器
    m = re.search(r"<h2>.*?</h2>.*?(?=<p class=\"note\">\s*最後買進日為依)", upcoming, re.S)
    upcoming_block = m.group(0) if m else ""
    return f"""<div class="ark-post" data-generated="{today.isoformat()}">
<style>{ebs.CSS}{EXTRA_CSS}</style>
{ebs.cta("top")}
<div class="warn-box">{esc(SOUVENIR_NOTICE)}{esc(ebs.DISCLAIMER)}。</div>
<h2>歷年發放紀念品實物清單</h2>
<p>以下只收錄至少兩個公開來源品名一致的紀念品；來源不一致或只有單一來源的資料不列入。更新日期：{today.isoformat()}。</p>
{render_history(ok, eg_map)}
{EGIFT_GUIDE_HTML}
{GUIDE_HTML}
{upcoming_block}
{related_html}
<p class="note">{esc(GENERAL_NOTICE)}</p>
{ebs.cta("bottom")}
<p class="note">本文由「<a href="{esc(ebs.BLOG_URL)}">{esc(ebs.BLOG_NAME)}</a>」整理。</p>
</div>
"""


# ───────────── 減資與現金增資 ─────────────
def clean_events(market, today):
    """回傳 (reductions, notices, cash, dropped)。格式不合的事件丟棄並記錄原因。"""
    now = today.isoformat()
    reductions, notices, cash, dropped = [], [], [], []
    for code, lst in sorted((market.get("events") or {}).items()):
        for e in lst if isinstance(lst, list) else []:
            t = e.get("type")
            name = e.get("name") or ""
            tag = f"{code} {name}（{t}）"
            if t == "reduction":
                dates = [e.get(k) for k in ("haltStart", "resumeDate")]
                if not all(valid_date(x) for x in dates) or e["resumeDate"] < e["haltStart"]:
                    dropped.append(f"{tag}：日期格式不合或先後順序錯誤")
                    continue
                if e["resumeDate"] >= (today - datetime.timedelta(days=30)).isoformat():
                    reductions.append((code, e))
            elif t in ("reduction_notice", "cash_increase_notice"):
                if not valid_date(e.get("announcedDate")):
                    dropped.append(f"{tag}：公告日格式不合")
                    continue
                if t == "cash_increase_notice":
                    ds = [e.get(k) for k in ("recordDate", "payStart", "payEnd") if e.get(k)]
                    if any(not valid_date(x) for x in ds) or (e.get("payStart") and e.get("payEnd") and e["payStart"] > e["payEnd"]):
                        dropped.append(f"{tag}：解析出的日期不合，已丟棄")
                        continue
                    last = e.get("payEnd") or e["announcedDate"]
                    horizon = datetime.date.fromisoformat(last) + datetime.timedelta(days=7 if e.get("payEnd") else 60)
                    if horizon.isoformat() >= now:
                        cash.append((code, e))
                else:
                    if e["announcedDate"] >= (today - datetime.timedelta(days=60)).isoformat():
                        notices.append((code, e))
    reductions.sort(key=lambda x: (x[1]["haltStart"], x[0]))
    cash.sort(key=lambda x: (x[1]["announcedDate"], x[0]), reverse=True)
    notices.sort(key=lambda x: (x[1]["announcedDate"], x[0]), reverse=True)
    return reductions, notices, cash, dropped


def mkt(m):
    return {"TWSE": "上市", "TPEX": "上櫃"}.get(m, "")


def table(headers, body):
    th = "".join(f"<th>{esc(h)}</th>" for h in headers)
    return f'<div class="wrap"><table><thead><tr>{th}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'


def render_reductions(items):
    if not items:
        return '<div class="empty">目前尚無已公告的減資案件（交易所公布恢復買賣參考價後才會出現，通常是停止買賣前數週）。</div>'
    body = []
    for code, e in items:
        body.append(f'<tr><td>{esc(code)} {esc(e.get("name", ""))}<div class="est">{mkt(e.get("market"))}</div></td>'
                    f'<td>{esc(e.get("reason") or "未註明")}</td>'
                    f'<td>{md(e["lastTradeDate"]) if valid_date(e.get("lastTradeDate")) else "—"}<div class="est">推算</div></td>'
                    f'<td>{md(e["haltStart"])}（{weekday(e["haltStart"])}）</td>'
                    f'<td>{md(e["resumeDate"])}（{weekday(e["resumeDate"])}）</td></tr>')
    return table(["公司", "減資原因", "舊股最後交易日", "停止買賣起日", "恢復買賣日"], body)


def render_cash(items):
    if not items:
        return '<div class="empty">目前尚無已公告的現金增資案件。有新公告時這篇會自動更新。</div>'
    body = []
    for code, e in items:
        pay = ""
        if e.get("payEnd"):
            pay = f'{md(e["payStart"])} ~ {md(e["payEnd"])}' if e.get("payStart") and e["payStart"] != e["payEnd"] else f'截止 {md(e["payEnd"])}'
        parsed = any(e.get(k) for k in ("recordDate", "payEnd", "price", "ratio"))
        body.append(f'<tr><td>{esc(code)} {esc(e.get("name", ""))}<div class="est">{mkt(e.get("market"))}</div></td>'
                    f'<td>{md(e["announcedDate"])}<div class="est">{esc(e.get("subject") or "")}</div></td>'
                    f'<td>{md(e["recordDate"]) if e.get("recordDate") else "待公告"}</td>'
                    f'<td>{esc(pay) or "待公告"}</td>'
                    f'<td>{esc(e.get("price")) + " 元" if e.get("price") else "待公告"}'
                    f'{"<div class=est>每仟股認購 " + esc(e["ratio"]) + " 股</div>" if e.get("ratio") else ""}'
                    f'{"<div class=est>自動解析，請核對公告</div>" if parsed else ""}</td></tr>')
    return table(["公司", "公告日／主旨", "認股基準日", "繳款期間", "認購價"], body)


def render_notices(items):
    if not items:
        return ""
    body = [f'<tr><td>{esc(c)} {esc(e.get("name", ""))}</td><td>{md(e["announcedDate"])}</td><td>{esc(e.get("subject") or "")}</td></tr>' for c, e in items]
    return '<div class="tbl-title">減資相關重大訊息（尚未公布停止買賣日）</div>' + table(["公司", "公告日", "主旨"], body)


EVENTS_GUIDE_HTML = """
<h2>減資與現金增資：持股人要知道的權益</h2>
<div class="tbl-title">減資</div>
<ul>
<li><b>彌補虧損減資</b>：公司以資本沖銷累積虧損，股數按比例減少，股東不會拿到現金；換發新股前後，持股市值理論上不因減資本身改變，但股價會依規定在恢復買賣日重新計算參考價。</li>
<li><b>退還股款減資</b>：公司把部分股款退還股東，股東會收到現金，股數同樣依比例減少。</li>
<li><b>停止買賣期間</b>：停止買賣起日起到恢復買賣日前無法交易。要在停止買賣前出脫，最晚是「舊股最後交易日」，本文的最後交易日為推算值。</li>
</ul>
<div class="tbl-title">現金增資</div>
<ul>
<li><b>認股權</b>：依公司法，扣除保留給員工與公開承銷的部分後，原則上由原股東按持股比例優先認購；實際比例以公司公告為準。</li>
<li><b>認股基準日</b>：要在基準日前一段時間（含交割）持有股票才有認購資格，常見做法是在公告的最後過戶日前買進。</li>
<li><b>繳款期間</b>：逾期未繳款視為放棄；放棄認購不會有罰款，但持股比例會被稀釋。</li>
<li><b>認購價</b>：通常低於市價，但新股上市前仍有價格波動風險，是否參與請自行評估。</li>
</ul>
"""


def render_events_post(reductions, notices, cash, today, related_html):
    return f"""<div class="ark-post" data-generated="{today.isoformat()}">
<style>{ebs.CSS}{EXTRA_CSS}</style>
{ebs.cta("top")}
<div class="warn-box">{esc(EVENTS_NOTICE)}</div>
<h2>近期減資案件一覽</h2>
<p>更新日期：{today.isoformat()}。</p>
{render_reductions(reductions)}
{render_notices(notices)}
<h2>近期現金增資案件一覽</h2>
{render_cash(cash)}
{EVENTS_GUIDE_HTML}
{related_html}
<p class="note">{esc(GENERAL_NOTICE)}</p>
{ebs.cta("bottom")}
<p class="note">本文由「<a href="{esc(ebs.BLOG_URL)}">{esc(ebs.BLOG_NAME)}</a>」整理。</p>
</div>
"""


def related(label, url):
    return f'<p class="related">相關文章：{link(url, label)}</p>' if url and not url.startswith("#") else ""


def render_checklist(today, excluded, dropped, cash, reductions, ok_count, placeholders):
    out = ["# 部落格文章人工核驗清單（第 99 項）", "", f"產生日期：{today.isoformat()}", "",
           "> 紀念品為公開媒體彙整、減資與現增為公開資料解析。發佈前請對照公司公告與公開資訊觀測站。", ""]
    if placeholders:
        out += [f"⚠️ 佔位連結尚未更換：{'、'.join(placeholders)}（用 `--app-url`、`--blog-url` 或在 `export_blog_souvenir.py` 頂部改）", ""]
    out += [f"## 現金增資（{len(cash)} 件，日期由公告文字自動解析，第一批真實公告要逐欄核對）", ""]
    out += [f"- [ ] {c} {e.get('name', '')}　公告 {e['announcedDate']}　基準日 {e.get('recordDate') or '—'}　繳款 {e.get('payStart') or '—'}~{e.get('payEnd') or '—'}　認購價 {e.get('price') or '—'}　每仟股 {e.get('ratio') or '—'}" for c, e in cash] or ["（目前沒有）"]
    out += ["", f"## 減資（{len(reductions)} 件，舊股最後交易日為推算值）", ""]
    out += [f"- [ ] {c} {e.get('name', '')}　停止買賣 {e['haltStart']}　恢復 {e['resumeDate']}　最後交易日（推算）{e.get('lastTradeDate') or '—'}" for c, e in reductions] or ["（目前沒有）"]
    out += ["", f"## 已丟棄的事件（{len(dropped)}）", ""] + ([f"- {x}" for x in dropped] or ["（無）"])
    out += ["", f"## 紀念品：已確認收錄 {ok_count} 筆；未收錄 {len(excluded)} 筆（待確認、來源不足或晚於今年）", ""]
    out += [f"- {i['code']} {i['name']} {i['year']}：{i.get('souvenir') or '（空）'}；{i.get('note', '')}" for i in excluded[:80]]
    if len(excluded) > 80:
        out.append(f"- …另 {len(excluded) - 80} 筆")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--today")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--out-dir", default=str(ROOT / "output"))
    ap.add_argument("--souvenirs", default=str(ROOT / "public" / "souvenirs.json"))
    ap.add_argument("--market", default=str(ROOT / "public" / "latest_market.json"))
    ap.add_argument("--overrides", default=str(ROOT / "manual_souvenir_overrides.json"))
    ap.add_argument("--app-url")
    ap.add_argument("--blog-url")
    ap.add_argument("--souvenir-post-url")
    ap.add_argument("--events-post-url")
    a = ap.parse_args()
    today = ebs.d(a.today) if a.today else datetime.datetime.now(TAIPEI).date()
    if a.app_url:
        ebs.APP_DOWNLOAD_URL = a.app_url
    if a.blog_url:
        ebs.BLOG_URL = a.blog_url

    souvenirs = ebs.load_json(a.souvenirs)
    market = ebs.load_json(a.market)
    if not souvenirs or not market:
        print("找不到紀念品或行情 JSON，不產出。", file=sys.stderr)
        return 1
    overrides = ebs.load_json(a.overrides, {}) or {}
    if not isinstance(overrides, dict):
        overrides = {}

    ok, excluded = split_souvenirs(souvenirs, today.year)
    eg_map = egift_map(souvenirs)
    # 近 30 天最後買進日：只用已確認的資料，且使用當年度股東會日期
    rows, no_date = ebs.build_rows({"items": [i for i in ok]}, market, overrides, today, a.days)
    reductions, notices, cash, dropped = clean_events(market, today)

    out = pathlib.Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "blog_souvenir_guide.html").write_text(
        render_souvenir_post(ok, rows, no_date, today, a.days, related("上市櫃減資與現金增資權益懶人包", a.events_post_url), eg_map), encoding="utf-8")
    (out / "blog_capital_events.html").write_text(
        render_events_post(reductions, notices, cash, today, related("股東會紀念品歷年實物與零股領取攻略", a.souvenir_post_url)), encoding="utf-8")
    placeholders = [n for n, u in (("下載連結", ebs.APP_DOWNLOAD_URL), ("部落格連結", ebs.BLOG_URL)) if u.startswith("#")]
    (out / "blog_events_checklist.md").write_text(
        render_checklist(today, excluded, dropped, cash, reductions, len(ok), placeholders), encoding="utf-8")
    print(f"已輸出 {out}：紀念品已確認 {len(ok)} 筆（未收錄 {len(excluded)}）、近 {a.days} 天最後買進 {len(rows)} 檔；"
          f"減資 {len(reductions)}、減資公告 {len(notices)}、現增 {len(cash)}、丟棄 {len(dropped)}")
    if placeholders:
        print("提醒：" + "、".join(placeholders) + "還是佔位符。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
