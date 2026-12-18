"""歷史除權息（近 5 年）：證交所「除權除息計算結果表」＋櫃買中心「除權息計算結果表」。
存進 dividend.db 的 exdiv_history，並可只把 history 欄位補進現有 app-data.json（不動其他資料）。
用法：python scripts/build_history.py [--years 5] [--apply app-data.json]
限制：證交所表只有「權值＋息值」合計，息＝全部視為現金；權息混合與只配股（權）拆不出現金／股票，留空（App 顯示「—」）。
櫃買表有現金股利與每仟股無償配股，可換算每股股票股利（元）＝每仟股配股 ÷ 100。"""
import argparse, datetime, json, pathlib, re, sqlite3, sys, time, urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pipeline  # noqa: E402

TWSE = "https://www.twse.com.tw/rwd/zh/exRight/TWT49U?startDate={y}0101&endDate={y}1231&response=json"
TPEX = "https://www.tpex.org.tw/www/zh-tw/bulletin/exDailyQ?startDate={y}/01/01&endDate={y}/12/31&response=json"
DDL = """CREATE TABLE IF NOT EXISTS exdiv_history(
  code TEXT, ex_date TEXT, name TEXT, kind TEXT, cash_per_share REAL, stock_per_share REAL, market TEXT,
  PRIMARY KEY(code, ex_date));"""


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "dividend-butler/0.1", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60, context=pipeline.ssl_context()) as r:
        return json.loads(r.read().decode("utf-8"))


def roc_date(s):
    m = re.match(r"(\d+)[年/](\d+)[月/](\d+)", s.strip())
    return datetime.date(int(m[1]) + 1911, int(m[2]), int(m[3])).isoformat() if m else None


def fnum(s):
    try:
        return float(str(s).replace(",", ""))
    except ValueError:
        return None


def kind_of(s):
    s = s.replace("除", "")
    return s if s in ("權", "息", "權息") else None


def twse_rows(y):
    j = get(TWSE.format(y=y))
    if j.get("stat") != "OK":
        return []
    out = []
    for r in j["data"]:
        d, k, v = roc_date(r[0]), kind_of(r[6]), fnum(r[5])
        if not d or not k or v is None or pipeline.is_warrant(r[1], r[2]):
            continue
        out.append((r[1], d, r[2].strip(), k, round(v, 4) if k == "息" else (0.0 if k == "權" else None), None, "TWSE"))
    return out


def tpex_rows(y):
    j = get(TPEX.format(y=y))
    t = (j.get("tables") or [{}])[0]
    f = t.get("fields", [])
    ix = {n: i for i, n in enumerate(f)}
    out = []
    for r in t.get("data", []):
        d, k = roc_date(r[ix["除權息日期"]]), kind_of(r[ix["權/息"]])
        cash, free = fnum(r[ix["現金股利"]]), fnum(r[ix["每仟股無償配股"]])
        if not d or not k or cash is None or free is None or pipeline.is_warrant(r[1], r[2]):
            continue
        out.append((r[1].strip(), d, r[2].strip(), k, round(cash, 4), round(free / 100, 4), "TPEX"))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="dividend.db")
    ap.add_argument("--years", type=int, default=5)
    ap.add_argument("--apply", metavar="app-data.json")
    a = ap.parse_args()
    db = sqlite3.connect(a.db)
    db.execute(DDL)
    this = datetime.date.today().year
    for y in range(this - a.years + 1, this + 1):
        for fn in (twse_rows, tpex_rows):
            try:
                rows = fn(y)
            except Exception as e:
                print(f"{y} {fn.__name__} 失敗：{e}", file=sys.stderr)
                continue
            db.executemany("INSERT OR REPLACE INTO exdiv_history VALUES(?,?,?,?,?,?,?)", rows)
            db.commit()
            print(f"{y} {fn.__name__}: {len(rows)} 筆")
            time.sleep(3)
    rows = [list(r) for r in db.execute("SELECT code, ex_date, name, kind, cash_per_share, stock_per_share, market FROM exdiv_history ORDER BY code, ex_date")]
    out = pathlib.Path(__file__).resolve().parent.parent / "exdiv-history.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"已寫出 {out.name}：{len(rows)} 筆")
    if a.apply:
        apply(db, a.apply, a.years)


def history_for(db, years):
    since = datetime.date.today().replace(year=datetime.date.today().year - years).isoformat()
    h = {}
    for code, d, kind, cash, stock in db.execute(
            "SELECT code, ex_date, kind, cash_per_share, stock_per_share FROM exdiv_history WHERE ex_date>? ORDER BY code, ex_date DESC", (since,)):
        h.setdefault(code, []).append([d, kind, cash, stock if stock else None])
    return h


def apply(db, path, years):
    p = pathlib.Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    h = history_for(db, years)
    n = 0
    for s in data["securities"]:
        if s["code"] in h:
            s["history"] = h[s["code"]]
            n += 1
        else:
            s.pop("history", None)
    p.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"已把 history 補進 {n} 檔：{path}（{p.stat().st_size / 1024:.0f} KB）")


if __name__ == "__main__":
    main()
