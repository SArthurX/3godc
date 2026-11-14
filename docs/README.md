# CloudPrint 專案技術文件庫 (Documentation)

歡迎查閱 CloudPrint 專案的核心架構與技術文件。本目錄將原本分散且多處重複的文件整合為四份職責明確、互不冗餘的結構化文件：

```
docs/
├── README.md        # 文件導讀與架構地圖（本檔案）
├── VISION.md        # 願景、產品美學、系統拓撲、金流/後台規格與未來規劃 (What & Why)
├── WORKFLOW.md      # 核心業務流程、快取原理、金流結帳、派工、資安機制與 CI/CD (How)
├── API_AUTH.md      # 全系統 API 權限總覽與 ADMIN_TOKEN / Zero Trust / access_token 管理手冊 (Auth)
└── CHANGELOG.md     # 實作現況、資安審計追蹤、Commit 歷史與版本更新紀錄 (What Happened)
```

---

## 快速導航與文件職責

| 文件名稱 | 核心範疇 | 適合閱讀對象 | 涵蓋主題 |
| :--- | :--- | :--- | :--- |
| 📘 **[VISION.md](./VISION.md)**<br>*(願景與架構)* | **What & Why** | 產品經理、架構師、開源貢獻者 | • 日系工藝選物美學定位<br>• Oracle Cloud A1 (`--profile full`) + RPi Touch 全域系統拓撲<br>• 綠界 ECPay 金流 / 7-11 電子地圖與工坊管理後台 (`/admin`) 規格<br>• D1 + R2 + `orders.json` 儲存規格與多機台農場調度<br>• 發展路線圖 (Roadmap) |
| ⚙️ **[WORKFLOW.md](./WORKFLOW.md)**<br>*(流程與規格)* | **How** | 後端/前端/硬體整合工程師 | • 端到端模型上傳與無頭切片試算流（僅用受信任 `.3mf`）<br>• 擺放策略、雙層切片快取與命定性特徵雜湊<br>• 統一結帳 (`/api/v1/commerce/*`)、Webhook 驗章、待機確認頁 (`OrderView`) 與派工排程<br>• 全方位安全縱深防護網（Zero Trust、CheckMacValue、CORS/Header 防護）<br>• GitHub Actions (OCI Runner) + Webhook 自動部署與 D1 維運指令集 |
| 🔐 **[API_AUTH.md](./API_AUTH.md)**<br>*(API 權限與金鑰)* | **Auth & Keys** | 系統管理員、前後端開發者 | • 全系統金鑰種類（含 `ADMIN_TOKEN`、`CF_ACCESS_*`、`ECPAY_*`、`ORCA_API_KEY`、`MOONRAKER_API_KEY`）<br>• `/api/v1/admin/*` 雙軌認證端點與各級 API 權限清單<br>• 攝影機與急停 `access_token` / 一次性 `ticket` 生命週期<br>• 管理員操作與零信任設計常見問答 |
| 📜 **[CHANGELOG.md](./CHANGELOG.md)**<br>*(紀錄與修復)* | **What Happened** | 資安稽核人員、維運與測試人員 | • 前後端現況完成度矩陣<br>• SEC-01 ~ SEC-12 資安漏洞審計追蹤表<br>• 回歸 Bug 修復紀錄與 Commit 審計日誌<br>• Oracle Cloud A1 容器化、ECPay 金流/電子地圖與 `/admin` 後台更新紀錄 |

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

