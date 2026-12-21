"""年度綜所稅公開參數（財政部賦稅署公告）→ latest_market.json 的 tax_params 區塊。

App 讀這個區塊作為稅務試算的基準（級距門檻、免稅額、標準扣除額、薪資特別扣除額、股利可抵減稅額上限）；
沒網路、沒有這個欄位或內容沒通過 App 端檢核時，App 退回內建的預設值。

資料來源：財政部每年依消費者物價指數公告下一年度的免稅額、扣除額與課稅級距。
這裡的表是人工維護的「已公告數字」：每年公告後新增一列（年度 = 所得年度，西元），不從網頁抓取，
因為網頁版面會改、抓錯數字比沿用舊數字更危險。排程每次執行都會：
  1. 驗證整張表的數字合理（級距遞增、比率正確等）；
  2. 挑出「所得年度 = 今年」的那一列；今年還沒有時退回最新的一列，並用 ::warning:: 提醒要補新年度。
用法：python scripts/tax_params.py --check   （單獨檢查，失敗以代碼 1 結束）
"""
import sys

# 年度 → 參數。brackets 為（綜合所得淨額上限, 稅率），最後一級上限為 None
TAX_TABLE = {
    2025: {  # 114 年度（115 年 5 月申報）
        "brackets": [[590_000, 0.05], [1_330_000, 0.12], [2_660_000, 0.2], [4_980_000, 0.3], [None, 0.4]],
        "exemption": 97_000, "standardDeduction": 131_000, "salaryDeduction": 218_000,
    },
    2026: {  # 115 年度（116 年 5 月申報）：財政部 2026-02 公告，免稅額 10.1 萬、標準扣除額單身 13.6 萬、薪資特別扣除額 22.7 萬
        "brackets": [[610_000, 0.05], [1_380_000, 0.12], [2_770_000, 0.2], [5_190_000, 0.3], [None, 0.4]],
        "exemption": 101_000, "standardDeduction": 136_000, "salaryDeduction": 227_000,
    },
}
# 股利合併計稅可抵減稅額（所得稅法第 15 條）與分離課稅稅率，目前法定值
DIVIDEND_CREDIT_RATE = 0.085
DIVIDEND_CREDIT_CAP = 80_000
SEPARATE_RATE = 0.28
SOURCE = "財政部賦稅署公告（人工核對後維護）"
RATES = [0.05, 0.12, 0.2, 0.3, 0.4]


def validate(table=TAX_TABLE):
    problems = []
    for year, p in table.items():
        b = p["brackets"]
        if [r for _, r in b] != RATES:
            problems.append(f"{year}: 稅率級距必須是 {RATES}")
        ups = [u for u, _ in b[:-1]]
        if any(u is None or u <= 0 for u in ups) or ups != sorted(set(ups)):
            problems.append(f"{year}: 級距上限必須遞增")
        if b[-1][0] is not None:
            problems.append(f"{year}: 最後一級上限必須是 None")
        for k in ("exemption", "standardDeduction", "salaryDeduction"):
            if not (isinstance(p[k], int) and 10_000 <= p[k] <= 2_000_000):
                problems.append(f"{year}: {k} 不合理（{p[k]}）")
    ys = sorted(table)
    for a, b in zip(ys, ys[1:]):  # 數字只增不減（物價指數調整；若哪年真的調降，請改這條檢查）
        for k in ("exemption", "standardDeduction", "salaryDeduction"):
            if table[b][k] < table[a][k]:
                problems.append(f"{b}: {k} 比 {a} 低，請確認")
    return problems


def build_tax_params(today, previous=None, warn=print):
    """回傳要放進 JSON 的 tax_params；表有問題時沿用上一版（previous），上一版也沒有就回傳 None（App 用內建值）。"""
    problems = validate()
    if problems:
        for x in problems:
            warn("稅務參數表檢查失敗：" + x)
        return (previous or {}).get("tax_params")
    year = today.year if today.year in TAX_TABLE else max(y for y in TAX_TABLE if y <= today.year) if any(y <= today.year for y in TAX_TABLE) else None
    if year is None:
        return (previous or {}).get("tax_params")
    if year != today.year:
        warn(f"稅務參數表還沒有 {today.year} 年度，先沿用 {year} 年度；財政部公告後請補上新年度（scripts/tax_params.py）。")
    p = TAX_TABLE[year]
    return {
        "year": year,
        "brackets": [{"upTo": u, "rate": r} for u, r in p["brackets"]],
        "exemption": p["exemption"],
        "standardDeduction": p["standardDeduction"],
        "salaryDeduction": p["salaryDeduction"],
        "dividendCreditRate": DIVIDEND_CREDIT_RATE,
        "dividendCreditCap": DIVIDEND_CREDIT_CAP,
        "separateRate": SEPARATE_RATE,
        "source": SOURCE,
    }


if __name__ == "__main__":
    import datetime
    bad = validate()
    for x in bad:
        print("::error::" + x, file=sys.stderr)
    if not bad:
        print(build_tax_params(datetime.date.today(), None, lambda m: print("::warning::" + m)))
    sys.exit(1 if bad else 0)
