# CloudPrint 專案技術文件庫 (Documentation)

歡迎查閱 CloudPrint 專案的核心架構與技術文件。本目錄將原本分散且多處重複的文件整合為三份職責明確、互不冗餘的結構化文件：

```
docs/
├── README.md        # 文件導讀與架構地圖（本檔案）
├── VISION.md        # 願景、產品美學、系統拓撲、動態設定與未來規劃 (What & Why)
├── WORKFLOW.md      # 核心業務流程、快取原理、派工、資安機制與 CI/CD (How)
├── API_AUTH.md      # 全系統 API 權限總覽與 ADMIN_TOKEN / access_token 管理手冊 (Auth)
└── CHANGELOG.md     # 實作現況、資安審計追蹤、Commit 歷史與驗收清單 (What Happened)
```

---

## 快速導航與文件職責

| 文件名稱 | 核心範疇 | 適合閱讀對象 | 涵蓋主題 |
| :--- | :--- | :--- | :--- |
| 📘 **[VISION.md](./VISION.md)**<br>*(願景與架構)* | **What & Why** | 產品經理、架構師、開源貢獻者 | • 日系工藝選物美學定位<br>• Oracle Cloud A1 + RPi Touch 全域系統拓撲與彈性三模式<br>• 開源零硬編碼哲學與動態後台架構<br>• D1 + R2 + `orders.json` 儲存規格與多機台農場調度<br>• 長期發展路線圖 (Roadmap) |
| ⚙️ **[WORKFLOW.md](./WORKFLOW.md)**<br>*(流程與規格)* | **How** | 後端/前端/硬體整合工程師 | • 端到端模型上傳與無頭切片試算流<br>• 擺放策略 (Orientation) 運作原理<br>• 雙層切片快取與命定性特徵雜湊 (0ms)<br>• 邊緣 R2 直出、`orders.json` 權威狀態源與 Klipper 派工排程<br>• 全方位安全縱深防護網（含 Cloudflare Zero Trust Service Token）<br>• GitHub Actions (OCI Runner) + Webhook 自動部署<br>• D1 雲端維運指令集 |
| 🔐 **[API_AUTH.md](./API_AUTH.md)**<br>*(API 權限與金鑰)* | **Auth & Keys** | 系統管理員、前後端開發者 | • 全系統金鑰種類與設定位置（含 `ORCA_API_KEY`、`MOONRAKER_API_KEY`、`CF_ACCESS_*`）<br>• 需要 `ADMIN_TOKEN` 的所有端點清單<br>• 攝影機與急停 `access_token` 生命週期<br>• 瀏覽器 Console 管理員快速呼叫指令 |
| 📜 **[CHANGELOG.md](./CHANGELOG.md)**<br>*(紀錄與修復)* | **What Happened** | 資安稽核人員、維運與測試人員 | • 前後端現況完成度矩陣<br>• SEC-01 ~ SEC-12 資安漏洞審計追蹤表<br>• 回歸 Bug 修復紀錄與 Commit 審計日誌<br>• Oracle Cloud A1 雲端遷移與全棧容器化紀錄<br>• 系統完整驗收測試清單 |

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

