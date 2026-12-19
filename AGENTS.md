# dividend-butler-data 專案規範

## GitHub Pages（隱私權政策／條款頁面）

- 本倉庫的 GitHub Pages 靜態網頁**一律託管於 `main` 分支的 `/docs` 目錄**（Settings → Pages → Source：Deploy from a branch → `main` / `/docs`）。根目錄 `/` 不是網頁來源，根目錄的 `README.md` 不會是線上首頁。
- 網址：`https://7788peter.github.io/dividend-butler-data/`（對應 `docs/index.html`）。App 的隱私權政策連結指向這裡，不可隨意更動路徑。
- 未來新增或修改任何條款、隱私權政策頁面時：
  1. **必須同步修改 `/docs` 內的檔案**（不要改到根目錄的 `README.md` 以為會生效）。
  2. push 到 `main` 並等待 Pages 部署完成。
  3. **用 `curl` 確認線上實際渲染結果**，內容必須是 `docs/` 的頁面，而不是 `README.md` 轉出的 Jekyll 頁面：
     `curl -s https://7788peter.github.io/dividend-butler-data/`
- 檢查或調整 Pages 設定：`gh api repos/7788peter/dividend-butler-data/pages`；切換來源用
  `gh api -X PUT repos/7788peter/dividend-butler-data/pages -f "source[branch]=main" -f "source[path]=/docs"`。
