# Macro Pulse — 手機單屏投資 Dashboard

## 快速部署步驟（約 5 分鐘）

1. 在 GitHub 建立新 Repository（例如 `macro-dashboard`），建議設為 **Public**（免費版 GitHub Pages 用）。
2. 將本資料夾入面所有檔案上傳到 `main` branch（記得保留 `.github/workflows/update.yml` 同 `docs/` 資料夾結構）。
3. 開啟 GitHub Actions 寫入權限：
   - **Settings → Actions → General → Workflow permissions** → 揀 **Read and write permissions** → **Save**。
4. 手動跑第一次：
   - **Actions** 分頁 → 揀 **Update Macro Dashboard** → **Run workflow**。
   - 等約 1 分鐘完成，確認 `docs/index.html` 已自動更新。
5. 開啟 GitHub Pages：
   - **Settings → Pages → Build and deployment**
   - Source：**Deploy from a branch**
   - Branch：`main` / `/docs` → **Save**。
6. 等約 1 分鐘，打開網址：`https://<你嘅GitHub名>.github.io/<repo名>/`

## 手機變成「一個掣」開 App（PWA）

- **iPhone (Safari)**：打開網址 → 撳底部 **分享** → **加入主畫面**。
- **Android (Chrome)**：打開網址 → 撳右上角 **⋮** → **加到主畫面 / 安裝應用程式**。
- 之後每日香港時間 **07:30（週二至六）** 會自動更新；想隨時手動更新，去 GitHub App → Actions → **Run workflow** 就得。
