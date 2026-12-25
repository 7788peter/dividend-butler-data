"""持股事件雷達的公開資料來源（第 97 項）：減資預告與現金增資公告。

輸出給 latest_market.json 的兩個欄位：
  events      {代號: [事件, ...]}，事件 type 有三種：
                reduction            減資（證交所「減資預告表」，停牌後改由「恢復買賣參考價格」＋明細頁補）：
                                     haltStart 停止買賣日期、lastTradeDate 舊股最後交易日（停止買賣日期的前一個交易日）、
                                     resumeDate 恢復買賣日、refundPerShare 每股退還股款（有退款才寫）、source 來源表
                reduction_notice     重大訊息中含「減資」的公告（上櫃減資沒有穩定的結構化來源，用這個備援）
                cash_increase_notice 重大訊息中含「現金增資」的公告；第二階段從「說明」全文抽出 recordDate 認股基準日、payStart／payEnd 繳款期間、
                       price 認購價、ratio 每仟股認購股數（抽不到的欄位不寫，有抽到時 confidence = parsed）
  closed_days 證交所公布的休市日（YYYY-MM-DD，不含週六日）；App 與本檔都用它推算前一個交易日
  settle_only_days 其中「市場無交易，僅辦理結算交割作業」的日子：不能買賣，但算 T+2 交割時要算

單一來源失敗不影響其他來源：沿用上一版 latest_market.json 裡的同類資料。
"""
import datetime
import json
import re
import urllib.request

KEEP_DAYS = 90  # 公告類事件保留天數
LOOKBACK_DAYS = 7
LOOKAHEAD_DAYS = 180

TWSE_REDUCTION_PLAN = "https://www.twse.com.tw/rwd/zh/reducation/TWTAVU?response=json"
TWSE_REDUCTION_RESUMED = "https://www.twse.com.tw/exchangeReport/TWTAUU?response=json&startDate={s}&endDate={e}"
TWSE_REDUCTION_DETAIL = "https://www.twse.com.tw/rwd/zh/reducation/TWTAVUDetail?response=json&STK_NO={code}&FILE_DATE={d}"
PLAN, RESUMED = "TWSE_PLAN", "TWSE_RESUMED"
TWSE_NEWS = "https://openapi.twse.com.tw/v1/opendata/t187ap04_L"
TPEX_NEWS = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O"
TWSE_HOLIDAYS = "https://openapi.twse.com.tw/v1/holidaySchedule/holidaySchedule"


def _get_json(url, ctx, timeout=40):
    req = urllib.request.Request(url, headers={"User-Agent": "dividend-butler/0.1", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return json.loads(resp.read().decode("utf-8-sig"))


def roc_to_iso(s):
    """'115/10/05' 或 '1151005' 轉成 '2026-10-05'；格式不對回 None。"""
    s = (s or "").strip().replace("年", "/").replace("月", "/").replace("日", "")
    m = re.fullmatch(r"(\d{2,3})/(\d{1,2})/(\d{1,2})", s) or re.fullmatch(r"(\d{2,3})(\d{2})(\d{2})", s)
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)) + 1911, int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return None


def fetch_closed_days(ctx):
    """回傳 (休市日, 其中僅辦理結算交割的日子)。「開始交易日」「最後交易日」是有交易的日子，不算休市。"""
    closed, settle_only = set(), set()
    for r in _get_json(TWSE_HOLIDAYS, ctx):
        name = r.get("Name", "")
        d = roc_to_iso(r.get("Date"))
        if d and "開始交易日" not in name and "最後交易日" not in name:
            closed.add(d)
            if "僅辦理結算交割" in name:
                settle_only.add(d)
    return closed, settle_only


def prev_trading_day(day, closed):
    d = datetime.date.fromisoformat(day) - datetime.timedelta(days=1)
    while d.weekday() >= 5 or d.isoformat() in closed:
        d -= datetime.timedelta(days=1)
    return d.isoformat()


def _table(url, ctx, need):
    """證交所表格 → [{欄名: 文字}]。狀態或欄位不對就丟例外。"""
    j = _get_json(url, ctx)
    if "沒有符合條件" in str(j.get("stat")):
        return []  # 查詢期間內沒有任何一筆，不是來源壞掉
    if j.get("stat") != "OK":
        raise RuntimeError(f"stat={j.get('stat')!r}")
    fields = [str(f).strip().rstrip("：") for f in j["fields"]]
    missing = [n for n in need if n not in fields]
    if missing:
        raise RuntimeError(f"欄位變了，缺 {missing}：{fields}")
    return [{f: str(v).strip() for f, v in zip(fields, row)} for row in j["data"]]


def _amount(text):
    """'3.000000 元/股' → 3.0；沒有數字或不大於 0 回 None。"""
    m = re.search(r"\d+(?:\.\d+)?", (text or "").replace(",", ""))
    v = float(m.group(0)) if m else 0
    return v if 0 < v <= 10000 else None


def _reduction(row, halt, refund, source, closed):
    resume = roc_to_iso(row["恢復買賣日期"])
    if not halt or not resume or halt > resume:
        return None
    ev = {
        "type": "reduction", "market": "TWSE", "name": row["名稱"],
        "haltStart": halt, "lastTradeDate": prev_trading_day(halt, closed), "resumeDate": resume,
        "reason": row["減資原因"], "confidence": "derived", "source": source,
    }
    if refund is not None:
        ev["refundPerShare"] = refund
    return ev


def fetch_reduction_plan(ctx, closed, warn):
    """減資預告表：停牌前就有資料，停止買賣日期與退款金額直接在表上。"""
    out = {}
    rows = _table(TWSE_REDUCTION_PLAN, ctx, ["停止買賣日期", "股票代號", "名稱", "恢復買賣日期", "減資原因", "每股退還股款(元)"])
    for row in rows:
        code = row["股票代號"]
        ev = _reduction(row, roc_to_iso(row["停止買賣日期"]), _amount(row["每股退還股款(元)"]), PLAN, closed)
        if code and ev:
            out.setdefault(code, []).append(ev)
        else:
            warn(f"減資預告表有一列讀不懂：{row}")
    return out


def fetch_reductions_resumed(ctx, today, closed, warn):
    """恢復買賣參考價表（停牌後才出現）。停止買賣日期與退款金額要查明細頁；
    表上「詳細資料」的日期是明細頁的查詢鍵，不是停止買賣日。"""
    start = (today - datetime.timedelta(days=LOOKBACK_DAYS)).strftime("%Y%m%d")
    end = (today + datetime.timedelta(days=LOOKAHEAD_DAYS)).strftime("%Y%m%d")
    rows = _table(TWSE_REDUCTION_RESUMED.format(s=start, e=end), ctx, ["恢復買賣日期", "股票代號", "名稱", "減資原因", "詳細資料"])
    out = {}
    for row in rows:
        code = row["股票代號"]
        m = re.search(r"(\d{8})\s*$", row["詳細資料"])
        if not code or not m:
            continue
        try:
            detail = _table(TWSE_REDUCTION_DETAIL.format(code=code, d=m.group(1)), ctx, ["停止買賣日期", "每股退還股款"])[0]
        except Exception as e:
            warn(f"{code} 減資明細查詢失敗：{e}")
            continue
        ev = _reduction(row, roc_to_iso(detail["停止買賣日期"]), _amount(detail["每股退還股款"]), RESUMED, closed)
        if ev:
            out.setdefault(code, []).append(ev)
    return out


def build_reductions(prev_events, today, ctx, closed, warn):
    """兩個來源加上一版合併。停牌後預告表可能就不再列出，所以上一版有 source 的事件要留著；
    沒有 source 的舊事件停止買賣日期是錯的，不沿用。"""
    fresh, plan_ok = {}, False
    try:
        for code, rows in fetch_reduction_plan(ctx, closed, warn).items():
            fresh.setdefault(code, []).extend(rows)
        plan_ok = True
    except Exception as e:
        warn(f"減資預告表來源失敗，沿用上一版：{e}")
    try:
        for code, rows in fetch_reductions_resumed(ctx, today, closed, warn).items():
            have = {r["resumeDate"] for r in fresh.get(code, [])}
            fresh.setdefault(code, []).extend(r for r in rows if r["resumeDate"] not in have)
    except Exception as e:
        warn(f"減資恢復買賣來源失敗，沿用上一版：{e}")

    now = today.isoformat()
    for code, rows in prev_events.items():
        for r in rows:
            if r["type"] != "reduction" or not r.get("source"):
                continue
            new = fresh.get(code, [])
            if any(n["resumeDate"] == r["resumeDate"] or n["haltStart"] == r["haltStart"] for n in new):
                continue
            # 還沒停牌、預告表卻沒有了（取消或改期）：不留
            if plan_ok and r["source"] == PLAN and r["haltStart"] > now:
                continue
            fresh.setdefault(code, []).append(r)
    return {code: rows for code, rows in fresh.items() if rows}


NOTICE_KEYS = (("現金增資", "cash_increase_notice"), ("減資", "reduction_notice"))

# ---------- 現金增資說明全文解析（第 97 項第二階段）----------
# 重大訊息的「說明」是自由文字。抽不到的欄位就不寫（不猜）；日期必須是完整的年月日。
_DATE = r"((?:民國)?\d{2,4})\s*(?:年|/|-|\.)\s*(\d{1,2})\s*(?:月|/|-|\.)\s*(\d{1,2})\s*日?"
_DATE7 = r"(\d{7})"


def _norm_date(y, m, d):
    y = y.replace("民國", "")
    year = int(y) + (1911 if int(y) < 1000 else 0)
    try:
        return datetime.date(year, int(m), int(d)).isoformat()
    except ValueError:
        return None


def _first_date(text):
    m = re.search(_DATE, text)
    if m:
        return _norm_date(m.group(1), m.group(2), m.group(3)), m.end()
    m = re.search(_DATE7, text)
    if m:
        t = m.group(1)
        return _norm_date(t[:3], t[3:5], t[5:]), m.end()
    return None, 0


_CUT = re.compile(r"[。；;]|\s\d+\s*[.、．]|繳款|繳納|股款|認股基準日|認購基準日|增資基準日|發行價|認購價|認購比例|每\s*(?:仟|千|1000)\s*股")


def _seg(text):
    """只看標籤後面、下一個標籤之前的文字，避免把別的欄位的日期當成這個欄位的。"""
    m = _CUT.search(text)
    return text[:m.start()] if m else text


def parse_cash_increase(text):
    """回傳 {recordDate, payStart, payEnd, price, ratio} 中抽得到的欄位。
    recordDate 認股（認購、增資）基準日；payStart／payEnd 股款繳納期間；price 每股認購價（元）；ratio 原股東每仟股認購股數。"""
    out = {}
    t = (text or "").replace("\r", " ").replace("\n", " ")
    m = re.search(r"(?:認股|認購|增資)基準日\s*(?:[:：]|為)?\s*(.{0,30})", t)
    if m:
        d, _ = _first_date(_seg(m.group(1)))
        if d:
            out["recordDate"] = d
    m = re.search(r"(?:繳款|繳納股款|股款繳納|股款繳款|繳款期間)[^:：\d]{0,8}[:：]?\s*(.{0,60})", t)
    if m:
        seg = _seg(m.group(1))
        a, end = _first_date(seg)
        if a:
            rest = seg[end:]
            b = None
            if re.match(r"\s*(?:~|～|至|到|-|－|—)", rest):
                b, _ = _first_date(rest)
            out["payStart"] = a
            out["payEnd"] = b or a
    m = re.search(r"(?:認購價格|認購價|發行價格|發行價|每股發行價)[^\d]{0,12}(\d+(?:\.\d+)?)\s*元", t)
    if m:
        v = float(m.group(1))
        if 0 < v < 10000:
            out["price"] = v
    m = re.search(r"每\s*(?:仟|千|1000)\s*股\s*(?:可)?\s*認[購股]\s*(?:新股\s*)?(\d+(?:\.\d+)?)\s*股", t)
    if m:
        v = float(m.group(1))
        if 0 < v <= 1000:
            out["ratio"] = v
    if "payStart" in out and out["payStart"] > out["payEnd"]:
        del out["payStart"], out["payEnd"]
    if "recordDate" in out and "payEnd" in out and out["payEnd"] < out["recordDate"]:
        del out["payStart"], out["payEnd"]  # 繳款不可能早於基準日：兩者其中一個抽錯，整組不用
    return out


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
                    ev = {
                        "type": typ, "market": market, "name": (r.get("公司名稱") or "").strip(),
                        "announcedDate": date, "subject": subject[:120],
                    }
                    if typ == "cash_increase_notice":
                        ev.update(parse_cash_increase(r.get("說明") or ""))
                        if len(ev) > 5:
                            ev["confidence"] = "parsed"
                    out.setdefault(code, []).append(ev)
                    break  # 「現金增資」優先；不重複記同一則
    return out


def _key(e):
    return (e["type"], e.get("announcedDate") or e.get("haltStart"), e.get("subject", ""))


def build_events(previous, today, ctx, warn):
    """回傳 (events, closed_days, settle_only_days)。任何來源失敗就沿用上一版同類資料。"""
    prev_events = previous.get("events", {})
    closed = set(previous.get("closed_days", []))
    settle_only = set(previous.get("settle_only_days", []))
    try:
        fetched, fetched_settle = fetch_closed_days(ctx)
        # 證交所只公布當年度或下一年度；舊的保留，新的加入
        closed |= fetched
        settle_only |= fetched_settle
    except Exception as e:
        warn(f"休市日來源失敗，沿用上一版：{e}")

    merged = build_reductions(prev_events, today, ctx, closed, warn)

    notices = {}
    try:
        notices = fetch_notices(ctx)
    except Exception as e:
        warn(f"重大訊息來源失敗，沿用上一版：{e}")
    for code, rows in prev_events.items():  # 公告類事件逐日累積
        notices.setdefault(code, []).extend(r for r in rows if r["type"] != "reduction")
    cutoff = (today - datetime.timedelta(days=KEEP_DAYS)).isoformat()
    drop = (today - datetime.timedelta(days=LOOKBACK_DAYS)).isoformat()
    for code, rows in notices.items():
        seen, kept = set(), []
        for r in rows:
            alive = r["announcedDate"] >= cutoff or (r.get("payEnd") or "") >= drop
            if alive and (code, *_key(r)) not in seen:
                seen.add((code, *_key(r)))
                kept.append(r)
        if kept:
            merged.setdefault(code, []).extend(kept)

    # 減資事件：停止買賣前一天以前的舊事件（已過 7 天）不留
    events = {}
    for code, rows in merged.items():
        rows = [r for r in rows if r["type"] != "reduction" or r["resumeDate"] >= drop]
        rows.sort(key=lambda r: (r["type"], r.get("lastTradeDate") or r["announcedDate"]))
        if rows:
            events[code] = rows
    since = (today - datetime.timedelta(days=30)).isoformat()
    return dict(sorted(events.items())), sorted(d for d in closed if d >= since), sorted(d for d in settle_only if d >= since)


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
                refund = r.get("refundPerShare")
                if refund is not None and not (isinstance(refund, (int, float)) and 0 < refund <= 10000):
                    problems.append(f"{code} 減資退款金額不合理：{refund!r}")
            elif t in ("reduction_notice", "cash_increase_notice"):
                if not (isinstance(r.get("announcedDate"), str) and iso.match(r["announcedDate"])):
                    problems.append(f"{code} 公告日期格式不對：{r.get('announcedDate')!r}")
                for k in ("recordDate", "payStart", "payEnd"):
                    if k in r and not (isinstance(r[k], str) and iso.match(r[k])):
                        problems.append(f"{code} 現金增資 {k} 格式不對：{r[k]!r}")
                if "payStart" in r and "payEnd" in r and r["payStart"] > r["payEnd"]:
                    problems.append(f"{code} 現金增資繳款期間顛倒：{r['payStart']} ~ {r['payEnd']}")
                for k, hi in (("price", 10000), ("ratio", 1000)):
                    if k in r and not (isinstance(r[k], (int, float)) and not isinstance(r[k], bool) and 0 < r[k] <= hi):
                        problems.append(f"{code} 現金增資 {k} 不合理：{r[k]!r}")
            else:
                problems.append(f"{code} 未知事件類型：{t!r}")
    return problems
