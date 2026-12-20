# CloudPrint 專案技術文件庫 (Documentation)

歡迎查閱 CloudPrint 專案的核心架構與技術文件。本目錄將技術文件整理為五份職責明確、互不冗餘的結構化文件：

```
docs/
├── README.md               # 文件導讀與架構地圖（本檔案）
├── VISION.md               # 願景、產品美學、系統拓撲、金流/後台規格與未來規劃 (What & Why)
├── WORKFLOW.md             # 核心業務流程、快取原理、金流結帳、派工、資安機制與 CI/CD (How)
├── API_AUTH.md             # 全系統 API 權限總覽與 ADMIN_TOKEN / Zero Trust / access_token 管理手冊 (Auth)
├── PARTNER_INTEGRATION.md  # 外掛品牌服務（Partner Apps）內網整合架構、API 與 HMAC 規格手冊 (Partner)
└── CHANGELOG.md            # 實作現況、資安審計追蹤、Commit 歷史與版本更新紀錄 (What Happened)
```

---

## 快速導航與文件職責

| 文件名稱 | 核心範疇 | 適合閱讀對象 | 涵蓋主題 |
| :--- | :--- | :--- | :--- |
| 📘 **[VISION.md](./VISION.md)**<br>*(願景與架構)* | **What & Why** | 產品經理、架構師、開源貢獻者 | • 日系工藝選物美學定位、繁中／英文雙語介面與 SEO/AEO/GEO 邊緣增強<br>• Oracle Cloud A1 (`cloudprint-edge`) + RPi Touch (`cloudflared` + `bambu-bridge`) + `main`/`develop` 雙環境隔離拓撲<br>• `app/services/` 與 `orca/` PEP 420 領域分層、多印表機驅動抽象層 (`Moonraker` / `BambuBridge` / `Manual`)、獨立 `mailer/` 微服務與 Telegram Bot 即時通知<br>• 綠界 ECPay 金流（刷卡＋ATM/超商取號）／7-11 電子地圖、合併未出貨訂單免運、工坊管理後台 (`/admin` 六大模組含切片統計與即時多服務 Log) 與 Partner 整合閘道<br>• D1 + R2 + `orders.json` + `runtime_config.json` + `slice_stats.json` + `data/profiles/` + `data/source_models/` + `data/fulfillment/` 儲存規格 |
| ⚙️ **[WORKFLOW.md](./WORKFLOW.md)**<br>*(流程與規格)* | **How** | 後端/前端/硬體整合工程師 | • 單檔／多檔同盤上傳 (`--arrange 1`)、材質優先自動派工選機、強度檔位、原始方向抗旋轉 (`--align-to-y-axis=0 --allow-rotations=0`)、多色 `.3mf` 保留切片與寬容 G-code 掃描<br>• 3D 預覽舞台浮動控制、4 步互動教學彈窗 (`/guide`)、Printables 匯入與全後台 `.3mf` 設定檔綁定機台同步<br>• 雙層切片快取、R2 同步寫入、原始模型留存與離線機台解耦（關機靜默 + 60s 背景退避，不影響切片與收單）<br>• 統一結帳（含驗證式合併訂單免運、ATM/超商取號）、多機台開印／重印／自動放行／Bambu 溫和終止與預熱偵測、顧客鏡頭暫停、R2 縮時信與 Telegram Bot 推播<br>• GitHub Actions CI (`ci.yml`)、Workers (`deploy-frontend.yml`) 與 OCI (`deploy-oci.yml`) 雙環境自動部署 |
| 🔐 **[API_AUTH.md](./API_AUTH.md)**<br>*(API 權限與金鑰)* | **Auth & Keys** | 系統管理員、前後端開發者 | • 全系統金鑰種類（含 `ADMIN_TOKEN`、`CF_ACCESS_*`、`ECPAY_*`、`ORCA_API_KEY`、`MAILER_API_KEY`、`TELEGRAM_BOT_TOKEN`、`PARTNER_*`）<br>• `/api/v1/admin/*` 雙軌認證端點（含多印表機群組 CRUD、原始模型下載、重印／出貨、顧客鏡頭暫停、切片統計、Telegram 推播與跨服務日誌）<br>• `/api/v1/internal/partner/*` 與 `/api/v1/internal/slice-stats/record` 內網驗證與 Worker 邊緣 `404` 封鎖<br>• 攝影機（完工 1 分鐘窗 + 切單即斷）與急停 `access_token` / 一次性 `ticket` 生命週期與 Zero Trust 免 `ADMIN_TOKEN` 問答 |
| 🔌 **[PARTNER_INTEGRATION.md](./PARTNER_INTEGRATION.md)**<br>*(外掛品牌整合)* | **Partner API** | 外部品牌站開發者、跨專案整合者 | • 外掛品牌業務站接入 CloudPrint 底座之分工與兩大金流模式（委託收款 vs 自收款推單）<br>• `cloudprint-edge` 內網拓撲與新品牌 4 步驟上線清單（`PARTNER_APPS_JSON` 多品牌白名單）<br>• `orca-slicer` 多色 `preserve_3mf` 切片 API 與 `/api/v1/internal/partner/*` 完整欄位定義<br>• 跨網域 7-11 電子地圖 `postMessage`、HMAC-SHA256 回呼驗章範例與多品牌通知規範 |
| 📜 **[CHANGELOG.md](./CHANGELOG.md)**<br>*(紀錄與修復)* | **What Happened** | 資安稽核人員、維運與測試人員 | • 前後端現況完成度矩陣與最新目錄結構<br>• SEC-01 ~ SEC-12 資安漏洞審計追蹤表<br>• 回歸 Bug 修復紀錄與 Commit 審計日誌<br>• 領域重構、Email 縮時微服務、多色 `.3mf` 切片、多印表機驅動抽象、Partner 整合介面與自動化測試更新紀錄 |

---

## 原有根目錄舊文件對照與遷移說明

為保持專案根目錄整潔，過去分散於根目錄的舊草稿與計畫文件已全數提煉整併至本資料夾：

| 舊根目錄檔案 | 整合去向與狀態 |
| :--- | :--- |
| `ROADMAP.md` | 願景、架構與開源原則整合至 **`VISION.md`**；現況與進度整合至 **`CHANGELOG.md`** |
| `SYSTEM_WORKFLOW.md` | 核心切片、快取、擺放策略與 CI/CD 整合至 **`WORKFLOW.md`** |
| `ADMIN_CONFIGURATION_SYSTEM.md` | 後台設定架構、Profile 規格整合至 **`VISION.md`** |
| `DATABASE_AND_FLEET_DESIGN.md` | 儲存架構與農場規劃整合至 **`VISION.md`**，維運指令整合至 **`WORKFLOW.md`** |
| `SECURITY_REPORT.md` | 防護架構整併至 **`WORKFLOW.md`**，漏洞看板與 Commit 歷程整合至 **`CHANGELOG.md`** |
| `PLAN-gcode-preview-and-security.md` | 預覽狀態機整合至 **`WORKFLOW.md`**，驗收清單整併至 **`CHANGELOG.md`** |
| `s.md` | 臨時測試紀錄與回歸 bug 驗證結果完整納入 **`CHANGELOG.md`** |

