# dividend-butler-data

「配息管家」App 使用的資料檔，由後台每天整理後更新：

- `app-data.json`：證券清單、股利、股東會與除息資料。
- `public/latest_market.json`：收盤價、除息預告與配息組成（輕量熱更新檔）。
- `distribution-composition.json`：ETF 收益分配組成（人工整理）。

`dividend.db` 是排程的初始資料庫，之後的版本存在 GitHub Actions 快取，不再提交進版本紀錄。

## 資料來源與授權

- 臺灣證券交易所 2026 上市公司股東會公告資料（OpenAPI t187ap41_L，v1）
- 臺灣證券交易所 2026 上市公司股利分派情形（OpenAPI t187ap45_L，v1）
- 臺灣證券交易所 2026 上市股票除權除息預告表（OpenAPI TWT48U_ALL，v1）
- 臺灣證券交易所 2026 上市個股日成交資訊（OpenAPI STOCK_DAY_ALL，v1）
- 證券櫃檯買賣中心 2026 上櫃股票每日收盤行情（OpenAPI tpex_mainboard_daily_close_quotes，v1）
- 證券櫃檯買賣中心 2026 上櫃股票除權除息預告表（OpenAPI tpex_exright_prepost，v1）
- 證券櫃檯買賣中心 2026 上櫃公司召開股東常 (臨時) 會日期、地點及採用電子投票情形等資料彙總表（OpenAPI t187ap41_O，v1）
- 證券櫃檯買賣中心 2026 上櫃公司股利分派情形（data.gov.tw 資料集 58285，t187ap45_O，每日更新版）

此開放資料依政府資料開放授權條款 (Open Government Data License) 進行公眾釋出，使用者於遵守本條款各項規定之前提下，得利用之。

政府資料開放授權條款：https://data.gov.tw/license

## ETF 收益分配組成與公開市場整理資料

`distribution-composition.json`（以及 `latest_market.json` 裡的 `composition`）記錄 ETF 配息的所得類別比例。
內容源自各投信公開的收益分配組成公告，但本儲存庫是**取自公開的媒體與整理網站**（聯合新聞網、經理人、數位時代、PTT 股票資訊站等），
沒有直接讀取投信官網；每筆的出處與網址記在該檔的 `source`、`url` 欄位。

- 全部是「預估」組成，實際比例以投信公告與年度扣繳憑單為準。
- 上述政府資料開放授權條款**不涵蓋**這部分資料；公告與報導的權利屬原發布者。本儲存庫只記錄比例等事實數值與出處連結。
- 權利人如認為內容不妥，請透過本儲存庫的 Issues 告知，我們會移除。

## 聲明

本儲存庫非政府機關、證交所或櫃買中心的產品，不代表其推薦、同意或核准。資料經整理（例如排除權證、只取部分欄位、換算格式），可能與原始資料不同，請以公司公告與官方網站為準，不構成投資建議。
