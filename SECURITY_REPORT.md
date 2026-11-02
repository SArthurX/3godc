# CloudPrint 系統資安漏洞審計與追蹤修復報告 (Security Audit & Remediation Tracker)

> **建立時間**：2026-10-29  
> **當前系統狀態**：全面打通全鏈路（Vue 3 前端 ⇄ Cloudflare Workers ⇄ 樹莓派 FastAPI ⇄ Moonraker ⇄ Google Cloud Run）  
> **評估基準**：全系統尚未建立認證體系，API 全開，具有公網 Cloudflare Tunnel 穿透與實體硬體控制。  
> **使用指南**：本文件設計為**「逐一追蹤修改清單」**，各漏洞已依實體安全與危害程度分級，修復完成後請將核取方塊標記為 `[x]` 並記錄修改進度。

---

## 漏洞追蹤看板 (Progress Dashboard)

| 編號 | 狀態 | 嚴重度 | 漏洞名稱 | 涉及主要檔案 | 對應 Commit (已上線) |
| :--- | :---: | :---: | :--- | :--- | :--- |
| **SEC-01** | [x] ✅ 已修復 | 🔴 CRITICAL | 列印機控制與緊急停止端點無認證 + CORS 全開 | `main.py`, `printer.py`, `worker.js` | [`3d97e9c`](https://github.com/SArthurX/3godc/commit/3d97e9c), [`1a43034`](https://github.com/SArthurX/3godc/commit/1a43034) |
| **SEC-02** | [x] ✅ 已修復 | 🔴 CRITICAL | 價格完全由前端決定 + 開發者免單後門開放 | `printer.py`, `CheckoutView.vue`, `coupons.py` | [`3412203`](https://github.com/SArthurX/3godc/commit/3412203) |
| **SEC-03** | [x] ✅ 已修復 | 🔴 CRITICAL | 訂單列表無認證，全站顧客個資全外洩 | `orders.py` | [`1b02aa9`](https://github.com/SArthurX/3godc/commit/1b02aa9) |
| **SEC-04** | [x] ✅ 已修復 | 🔴 CRITICAL | 自動部署 Webhook 無簽章直接執行 Sudo 指令 | `ci/hooks.json`, `ci/deploy.sh` | [`7bd08ab`](https://github.com/SArthurX/3godc/commit/7bd08ab) |
| **SEC-05** | [x] ✅ 已修復 | 🟠 HIGH | 訂單 ID 可推算列舉 + 任意覆寫他人訂單 (IDOR) | `orders.py`, `CheckoutView.vue`, `worker.js` | [`9823db2`](https://github.com/SArthurX/3godc/commit/9823db2) |
| **SEC-06** | [x] ✅ 已修復 | 🟠 HIGH | 實體攝影機快照與串流無權限控管 (居家/模型隱私) | `printer.py`, `LiveStream.vue` | [`ea92ebf`](https://github.com/SArthurX/3godc/commit/ea92ebf) |
| **SEC-07** | [x] ✅ 已修復 | 🟠 HIGH | 切片無並行上限 + 檔案上傳全載入記憶體 (DoS/OOM) | `slice.py`, `slicer.py` | [`ec1a753`](https://github.com/SArthurX/3godc/commit/ec1a753) |
| **SEC-08** | [x] ✅ 已修復 | 🟠 HIGH | G-code 模糊搜尋退路（找不到會自動印出他人最新模型） | `printer.py`, `slicer.py` | [`5994c59`](https://github.com/SArthurX/3godc/commit/5994c59) |
| **SEC-09** | [x] ✅ 已修復 | 🟡 MEDIUM | 顧客測試個資已被永久提交至 Git 版本歷史 | `cloudprint-backend/data/orders.json` | [`6fcb054`](https://github.com/SArthurX/3godc/commit/6fcb054) |
| **SEC-10** | [x] ✅ 已修復 | 🟡 MEDIUM | 系統錯誤訊息外洩內部 IP、主機路徑與軟體架構 | `printer.py`, `orders.py`, `slicer.py` | [`b08b0a2`](https://github.com/SArthurX/3godc/commit/b08b0a2), [`1d95798`](https://github.com/SArthurX/3godc/commit/1d95798), [`6a9e0c2`](https://github.com/SArthurX/3godc/commit/6a9e0c2) |
| **SEC-11** | [ ] 待修復 | 🟡 MEDIUM | 未來後台 `.orca_printer` 匯入潛在 Zip Slip 任意路徑覆寫 | `ADMIN_CONFIGURATION_SYSTEM.md` | 待排程 (Phase 3) |
| **SEC-12** | [ ] 待修復 | 🟡 MEDIUM | 綠界金流未簽章驗證與金額二次核對防線缺失 | 金流接入規格 | 待排程 (Phase 2) |

---

## 漏洞詳情與修復行動方針 (Vulnerability Details & Action Plans)

---

### [x] SEC-01：列印機控制與緊急停止端點無認證 + CORS 全開

- **嚴重等級**：🔴 **CRITICAL**
- **涉及檔案**：
  - [main.py:76-100](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/main.py#L76-L100) (`allowed_origins`, 安全標頭中間件)
  - [printer.py:363](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L363) (`POST /api/v1/printer/emergency-stop`)
  - [worker.js:425](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/worker.js#L425) (代理層標頭補齊)
- **對應 Commit**：[`3d97e9c`](https://github.com/SArthurX/3godc/commit/3d97e9c)（後端與前端）、[`1a43034`](https://github.com/SArthurX/3godc/commit/1a43034)（Worker 代理網關）
- **前後改動說明**：
  - **改動前**：FastAPI 配置 `allow_origins=["*"]`；所有狀態變更端點（含 `/emergency-stop`）接受無自訂標頭的簡單請求，第三方惡意網站可在背景跨站驅動急停（Drive-by Stop），傳送請求觸發 Klipper `M112` 停機，正在列印的作品直接報廢。
  - **改動後**：CORS 嚴格限制為環境變數白名單；後端中介層強制要求 `POST/PUT/DELETE/PATCH` 必須攜帶 `X-CloudPrint-Client: 1` 或 `Authorization`，否則直接回傳 403；`emergency-stop` 端點限定必須包含 JSON Body `{"confirm": true}`；Cloudflare Worker 轉發層自動附帶安全標頭，兼顧防禦與向前相容。
- **修復步驟**：
  1. [x] 在 `main.py` 將 `allow_origins=["*"]` 移除，改為環境變數動態白名單（包含 `quantumiceball.com`、本機 `localhost:5173` 等）。
  2. [x] 在後端加入全域安全中間件：所有修改狀態的請求 (`POST/PUT/DELETE/PATCH`) 強制要求客戶端標頭 `X-CloudPrint-Client: 1` 或 `Authorization`，未攜帶者直接回傳 403 Forbidden。跨站請求遇自訂標頭必須發起 OPTIONS Preflight，非白名單來源會被瀏覽器預檢階段直接阻斷，無法執行。
  3. [x] `POST /emergency-stop` 端點限定必須包含 JSON Body `{"confirm": true}` 並通過自訂標頭驗證，不再接受無請求體的簡單請求。
  4. [x] 前端 `CheckoutView.vue`、`useSliceEstimate.js`、`usePrintables.js` 全面補齊 `X-CloudPrint-Client: 1` 標頭；`worker.js` 網關轉發強制注入此標頭防止舊快取阻擋。
- **驗收標準**：
  - [x] 未帶標頭發送 POST 請求被攔截回傳 403 Forbidden（已由自動化測試驗證）。
  - [x] 未授權來源發送預檢 OPTIONS 請求被拒絕（已由自動化測試驗證）。
  - [x] 正確攜帶標頭且來源合法時正常放行，前端構建通過（`npm run build` 通過）。

---

### [x] SEC-02：價格完全由前端決定 + 開發者免單後門開放

- **嚴重等級**：🔴 **CRITICAL**
- **涉及檔案**：
  - [printer.py:205, 341](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L205) (`req.coupon_code`, G-code 克重權威計算)
  - [coupons.py](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/services/coupons.py) (伺服器端優惠碼系統)
  - [CheckoutView.vue](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/src/views/CheckoutView.vue) (移除免單後門)
- **對應 Commit**：[`3412203`](https://github.com/SArthurX/3godc/commit/3412203)
- **前後改動說明**：
  - **改動前**：前端直接傳遞 `total_price`，後端無條件採信寫入資料庫；前端編譯代碼包含 `?dev=1`、`DEVPRINT`、`GODMODE` 等開關，使用者可直接將結帳總額歸零並啟動列印。
  - **改動後**：下單 API 徹底移除 `total_price` 欄位，後端解析 G-code 實體重量並依照系統單價與運費權威計價；前端全面移除所有 `?dev=1` 及免單代碼；新增後端 `coupons.py` 模組支援折扣碼核銷，且折抵後總額保障不低於物流底線。
- **修復步驟**：
  1. [x] **反轉計價控制權**：下單 API 移除 `total_price`，前端僅傳送切片檔名與選填優惠碼 `coupon_code`。
  2. [x] 後端接獲請求後，解析 G-code 檔案元數據或自切片快取獲取物理重量 `weight_g`，使用 `calculate_price` 依費率與運費權威計算金額並固化至訂單。
  3. [x] 徹底移除前端與後端中的 `DEVPRINT`、`GODMODE` 與 `?dev=1` 相關免單邏輯；新增優惠碼模組 `app/services/coupons.py`（支援 `WELCOME20`, `PRINT30`, `CRAFT50`），折抵金額由伺服器端核算，且扣抵後金額保障不低於基本物流費。
  4. [x] Cloudflare Worker 同步寫入 D1 時改讀後端權威計價，不再採信前端傳送之數值。
- **驗收標準**：
  - [x] 下單請求無法透過傳入 `total_price` 竄改金額，產生的訂單金額嚴格依照物理重量與費率計算。
  - [x] 前端已徹底移除 `?dev=1` 及 `DEVPRINT` 免單按鈕與後門邏輯，輸入無效優惠碼回傳 400 錯誤。
  - [x] 合法優惠碼可精確折抵設定金額，折抵後總額保障不低於運費底線。

---

### [x] SEC-03：訂單列表無認證，全站顧客個資全外洩

- **嚴重等級**：🔴 **CRITICAL**
- **涉及檔案**：
  - [orders.py:68-70](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/orders.py) (`GET /api/v1/orders` 已刪除)
- **對應 Commit**：[`1b02aa9`](https://github.com/SArthurX/3godc/commit/1b02aa9)
- **前後改動說明**：
  - **改動前**：存在未認證之公開端點 `GET /api/v1/orders`，任何訪客直接呼叫即能列出所有顧客之姓名、手機號碼、Email、取件超商門市。
  - **改動後**：直接刪除公開的 `GET /api/v1/orders` 路由，外界探測該端點回傳 404 Not Found；管理員專用列表收斂至 Phase 3 後台路由並強制要求身份認證。
- **修復步驟**：
  1. [x] 立即下線公開的 `GET /api/v1/orders` 端點（已自 `orders.py` 移除）。
  2. [ ] 若管理人員需要查看訂單列表，將該端點遷移至後台管理路由 `/api/v1/admin/orders`，並強制要求管理員身份驗證（Bearer Token）。→ 待後台認證機制（Phase 3）完成後再提供。
- **驗收標準**：
  - [x] 訪客請求 `GET /api/v1/orders` 回傳 404 Not Found（已用 TestClient 驗證）。

---

### [x] SEC-04：自動部署 Webhook 無簽章直接執行 Sudo 指令

- **嚴重等級**：🔴 **CRITICAL**
- **涉及檔案**：
  - [ci/hooks.json](file:///Users/huanglizhen/sx/godc/cloudprint-backend/ci/hooks.json) (`trigger-rule`, `payload-hmac-sha256`)
  - [ci/webhook.service](file:///Users/huanglizhen/sx/godc/cloudprint-backend/ci/webhook.service) (`-template`, `EnvironmentFile`)
- **對應 Commit**：[`7bd08ab`](https://github.com/SArthurX/3godc/commit/7bd08ab)
- **前後改動說明**：
  - **改動前**：Webhook 端點無任何身分校驗與分支過濾，任何公網機器人向 `https://webhook.quantumiceball.com/hooks/redeploy` 發送 POST 即可無限次觸發 `git reset --hard` 與服務重啟，造成 DoS。
  - **改動後**：在 `ci/hooks.json` 配置 GitHub Webhook 專用簽章驗證（HMAC-SHA256），強制校驗 `X-Hub-Signature-256` 匹配 `GITHUB_WEBHOOK_SECRET`，且僅允許 `refs/heads/main` 分支觸發；`webhook.service` 支援環境變數模板自 `.env` 讀取金鑰。
- **修復步驟**：
  1. [x] 在 `ci/hooks.json` 中配置 GitHub Webhook 專用的 `trigger-rule`，要求檢查 `X-Hub-Signature-256` 標頭與 `refs/heads/main` 分支。
  2. [x] 在 `ci/webhook.service` 加入 `EnvironmentFile=-/home/rpi/3godc/cloudprint-backend/.env` 與 `-template` 旗標，從環境變數注入 `GITHUB_WEBHOOK_SECRET`，避免密鑰寫死在版控中。
  3. [x] 在 `ci/README.md` 與 `.env.example` 補充 Secret 設定指南。
- **驗收標準**：
  - [x] 未帶正確 HMAC-SHA256 簽章的 POST 請求會被 `webhook` 守護行程直接拒絕，杜絕未經授權任意觸發 `deploy.sh`。

---

### [x] SEC-05：訂單 ID 可推算列舉 + 任意覆寫他人訂單 (IDOR)

- **嚴重等級**：🟠 **HIGH**
- **涉及檔案**：
  - [orders.py:22](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/orders.py#L22) (權限驗證與個資脫敏)
  - [services/orders.py:59](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/services/orders.py#L59) (`access_token` 生成與防覆寫)
  - [printer.py:214](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L214) (ID 衝突返回 409 Conflict)
  - [CheckoutView.vue:133](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/src/views/CheckoutView.vue#L133) (Token 攜帶導航)
  - [worker.js:414](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/worker.js#L414) (D1 備援查詢驗證與脫敏)
- **對應 Commit**：[`9823db2`](https://github.com/SArthurX/3godc/commit/9823db2)
- **前後改動說明**：
  - **改動前**：訂單編號完全由前端自訂（`CP + 日期 + 3位亂數`），全天僅 900 種組合易遭遍歷枚舉；下單時若傳入已存在的 `order_id`，後端會無條件覆寫原資料（造成攻擊者冒領取件門市與收件人姓名）；查詢訂單詳情毫無門檻且直接回傳完整未遮蔽之電話、姓名與 Email。
  - **改動後**：後端生成 128-bit 不可猜測的高熵值隨機字串 `access_token`；訂單建立若遇重複 ID 直接拋出 409 Conflict 杜絕覆寫劫持；訂單查詢端點必須憑此 Token 或登記手機號碼驗證，未授權直接 403 Forbidden；回傳資料全面去識別化脫敏（如 `0912-***-678`、`林*華`、`s***n@atelier.tw`）；Cloudflare Worker D1 查詢同步對齊此防線。
- **修復步驟**：
  1. [x] 訂單識別碼全面改由**後端生成**，若嘗試以現有 `order_id` 覆蓋現有訂單直接拋出 409 Conflict。
  2. [x] 雙軌識別機制：
     - `order_id`：人類可讀序號（如 `CP20261029-xxxx`）。
     - `access_token`：128-bit 不可猜測隨機字串（`secrets.token_urlsafe(24)`）。查詢訂單必須憑此 Token 或登記手機號碼驗證，杜絕枚舉。
  3. [x] 查詢訂單詳情時，將個人資料去識別化（電話顯示為 `0912-***-678`、姓名顯示為 `林*華`、Email 顯示為 `s***n@atelier.tw`）。
  4. [x] Cloudflare Worker 同步於轉發與 D1 備援查詢時落實身分驗證與 PII 脫敏。
- **驗收標準**：
  - [x] 未持正確 Token 或電話號碼直接猜測訂單序號會收到 403 Forbidden。
  - [x] 試圖建立重複訂單 ID 時拋出 409 Conflict 錯誤，且原訂單資料不被修改。
  - [x] 訂單詳情公開端點對所有個人敏感資料完成脫敏去識別化。

---

### [x] SEC-06：實體攝影機快照與串流無權限控管 (居家/模型隱私)

- **嚴重等級**：🟠 **HIGH**
- **涉及檔案**：
  - [printer.py:141-190](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L141-L190) (`GET /snapshot`, `GET /stream-info`, `WebSocket /camera/ws`)
  - [LiveStream.vue](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/src/components/LiveStream.vue) (傳遞 `orderToken`)
  - [OrderView.vue](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/src/views/OrderView.vue) (綁定 `:token`)
- **對應 Commit**：[`ea92ebf`](https://github.com/SArthurX/3godc/commit/ea92ebf)
- **前後改動說明**：
  - **改動前**：攝影機快照端點與 WebSocket 視訊中繼端點對公網完全開放無認證，任何第三方均可連線窺探實體工作室/居家環境與機台周邊人員動線，亦可偷窺客戶委託之專利原型件結構。
  - **改動後**：新增 `verify_camera_access` 驗證依賴項，強制要求連線者必須具備有效訂單之 `access_token` 或系統管理員 Token；未授權請求直接回傳 403 Forbidden 或關閉 WebSocket（WS 1008 Policy Violation）；前端 `LiveStream.vue` 與 `OrderView.vue` 自動傳遞訂單 Token 保障合法客戶體驗。
- **修復步驟**：
  1. [x] 攝影機存取端點全面加入驗證中介校驗 `verify_camera_access`：只有持有效管理員 Token 或持「已登記訂單之 `access_token`」的連線者，才允許觀看視訊串流與下載快照。
  2. [x] 在 WebSocket (`/camera/ws`) 與 HTTP 快照 (`/snapshot`)、串流資訊 (`/stream-info`) 加入權限阻斷，未授權者回傳 403 Forbidden 或中斷 WebSocket (WS 1008 Policy Violation)。
  3. [x] 前端 `LiveStream.vue` 與 `OrderView.vue` 自動傳遞訂單之 `access_token`，保障合法用戶正常觀看。
- **驗收標準**：
  - [x] 未經授權直接連線 `/camera/ws`、`/snapshot` 或 `/stream-info` 會被立即拒絕斷線 (403 / WS 1008)。
  - [x] 持有合法訂單 `access_token` 或管理員 Token 可正常連線串流與抓取快照。

---

### [x] SEC-07：切片無並行上限 + 檔案上傳全載入記憶體 (DoS/OOM)

- **嚴重等級**：🟠 **HIGH**
- **涉及檔案**：
  - [slice.py:100-145](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/slice.py#L100-L145) (1MB 分塊串流讀取防 OOM)
  - [slicer.py:300-480](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/services/slicer.py#L300-L480) (Semaphore 限制本機與遠端並行上限)
- **對應 Commit**：[`ec1a753`](https://github.com/SArthurX/3godc/commit/ec1a753)
- **前後改動說明**：
  - **改動前**：`slice.py` 透過 `await file.read()` 一次性將 50MB~120MB 模型全載入 RAM，多用戶同時上傳易耗盡樹莓派記憶體觸發 OOM 重啟；OrcaSlicer CLI 無並行上限，密集切片時 CPU 100% 會使 Klipper 步進計時器因響應不及斷訊（報警 `Timer too close` 並中斷列印），亦可能被惡意刷高 Cloud Run 雲端帳單。
  - **改動後**：`slice.py` 實作 1MB Chunk 分塊流式讀取，邊讀邊統計位元組，一旦超出上限立即中止並釋放暫存 chunks 回傳 413，避免 RAM 暴增；`slicer.py` 引入 `asyncio.Semaphore(2)` 限制本地 OrcaSlicer 最多同時並行 2 個行程，保護 Klipper 步進穩定，並設置遠端並行上限 `asyncio.Semaphore(5)`。
- **修復步驟**：
  1. [x] 在 [slicer.py](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/services/slicer.py) 加入 `_real_slice_semaphore = asyncio.Semaphore(2)` 與 `_remote_slice_semaphore = asyncio.Semaphore(5)`，限制本地 OrcaSlicer 行程並行上限與雲端呼叫速率。
  2. [x] [slice.py](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/slice.py) 改為 1MB 分塊流式讀取（Stream Chunk），邊讀邊累計位元組，一旦超過大小限制（`max_upload_bytes`）立即拋出 413 並釋放暫存 chunk，防止記憶體堆積。
- **驗收標準**：
  - [x] SlicerService 初始化時正確配置並行 Semaphore 限制（已通過單元測試驗證）。
  - [x] 上傳超限檔案時，分塊讀取立即中斷連線回傳 413 Content Too Large，記憶體無堆積（已通過 TestClient 驗證）。

---

### [x] SEC-08：G-code 模糊搜尋退路（找不到會自動印出他人最新模型）

- **嚴重等級**：🟠 **HIGH**
- **涉及檔案**：
  - [printer.py:240-275](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L240-L275) (取消萬用字元與退路)
  - [slicer.py:620-635](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/services/slicer.py#L620-L635) (精確匹配)
- **對應 Commit**：[`5994c59`](https://github.com/SArthurX/3godc/commit/5994c59)
- **前後改動說明**：
  - **改動前**：若請求帶有萬用字元（`*`）、或檔名不存在，後端退路邏輯會自動調用 `max(all_gcodes, key=lambda f: f.stat().st_mtime)` 抓取磁碟中「最新的一筆 G-code」發送給 Moonraker 開印，導致使用者 B 誤印使用者 A 剛切好的模型，造成隱私洩漏、料件損耗與撞刀風險。
  - **改動後**：徹底拔除所有模糊比對與「抓最新檔」邏輯；嚴格限制檔名格式為 12 碼小寫十六進制（`^[0-9a-f]{12}\.gcode$`）；找不到對應檔案一律回傳 404 Not Found，絕不猜測。
- **修復步驟**：
  1. [x] 徹底刪除所有「找最新檔」與「萬用字元模糊比對」邏輯（`printer.py` 與 `slicer.py`）。
  2. [x] 嚴格以 `job_id`（格式 `^[0-9a-f]{12}\.gcode$`）尋找 G-code。若檔案不存在一律回傳 `404 Not Found`，絕不猜測。
- **驗收標準**：
  - [x] `POST /print-local` 帶入不存在檔名、萬用字元、未指定檔名或路徑穿越檔名時回傳 404/422，機台完全不動作（已由自動化測試驗證）。

---

### [x] SEC-09：顧客測試個資已被永久提交至 Git 版本歷史

- **嚴重等級**：🟡 **MEDIUM**
- **涉及檔案**：
  - [cloudprint-backend/data/orders.json](file:///Users/huanglizhen/sx/godc/cloudprint-backend/data/orders.json)
  - [cloudprint-backend/.gitignore](file:///Users/huanglizhen/sx/godc/cloudprint-backend/.gitignore)
- **對應 Commit**：[`6fcb054`](https://github.com/SArthurX/3godc/commit/6fcb054)
- **前後改動說明**：
  - **改動前**：`orders.json` 包含顧客手機號碼、電子信箱、姓名與取件超商門市，被永久追蹤在 Git 版本控制中，一旦 push 至公開倉庫將構成永久性的個資洩漏事件。
  - **改動後**：使用 `git rm --cached` 將其自 Git 追蹤索引中剔除，並在 `.gitignore` 加入 `data/` 與 `data/orders.json`，防止後續訂單寫入時意外被提交。
- **修復步驟**：
  1. [x] 在 `cloudprint-backend/.gitignore` 中加入 `data/`。
  2. [x] 執行指令將其自版控索引移除：`git rm --cached cloudprint-backend/data/orders.json`。
  3. [x] 提交 Commit：`fix(security): remove tracked orders.json from git`。
- **驗收標準**：
  - [x] 執行 `git ls-files | grep orders.json` 無任何輸出（僅剩 `orders.py` 程式碼檔）。
- **殘留風險**：舊 commit 歷史仍含 2 筆測試訂單（姓名/電話/Email 為測試資料）。若 repo 曾推送公開且含真實個資，需以 `git filter-repo` 清除歷史；目前評估為測試資料，暫不處理。

---

### [x] SEC-10：系統錯誤訊息外洩內部 IP、主機路徑與軟體架構

- **嚴重等級**：🟡 **MEDIUM**
- **涉及檔案**：
  - [printer.py](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py) (`_mask_internal_text` 遮蔽主機內網 IP 與目錄路徑)
  - [orders.py](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/orders.py) (移除明文路徑與內網 URL)
  - [slicer.py](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/services/slicer.py) (隔離切片子目錄與標準化異常)
- **對應 Commit**：[`b08b0a2`](https://github.com/SArthurX/3godc/commit/b08b0a2), [`1d95798`](https://github.com/SArthurX/3godc/commit/1d95798), [`6a9e0c2`](https://github.com/SArthurX/3godc/commit/6a9e0c2)
- **危險性說明**：
  - 錯誤訊息直接包含內網 IP (`http://192.168.0.156:7125`)、MacOS / Linux 系統路徑與例外堆疊。這為攻擊者進行內網橫向移動或漏洞探測提供了精確情資。
- **修復步驟**：
  1. [x] 詳細的錯誤堆疊與主機路徑僅記錄於後端日誌（Logger）。
  2. [x] 回傳給前端客戶端的錯誤訊息改為統一的代碼與友善中文說明，內網 IP (`192.168.x.x`) 及絕對路徑全面以正則脫敏遮蔽。
- **驗收標準**：
  - [x] 機台斷線或切片失敗時，API 回傳之 JSON 與 SSE 遙測完全不包含任何內部區域網路 IP 或主機根目錄路徑。

---

### [ ] SEC-11：未來管理後台匯入 `.orca_printer` 潛在 Zip Slip 任意路徑覆寫

- **嚴重等級**：🟡 **MEDIUM**
- **涉及規格**：
  - [ADMIN_CONFIGURATION_SYSTEM.md:159](file:///Users/huanglizhen/sx/godc/ADMIN_CONFIGURATION_SYSTEM.md#L159) (`POST /api/v1/admin/profiles/import`)
- **危險性說明**：
  - `.orca_printer` 為 Zip 壓縮包。若後端解壓縮時未檢驗檔案路徑，攻擊者可在壓縮檔中植入例如 `../../../../etc/shadow` 或 `../../app/main.py` 的路徑，解壓縮時直接覆寫伺服器核心代碼達成遠端執行（RCE）。
- **修復步驟**：
  1. [ ] 未來實作後台匯入時，解壓縮模組強制加入正規化路徑檢查：
     ```python
     for member in zip_file.infolist():
         target_path = (target_dir / member.filename).resolve()
         if not str(target_path).startswith(str(target_dir.resolve())):
             raise ValueError("非法壓縮包：偵測到目錄遍歷攻擊路徑！")
     ```
- **驗收標準**：
  - [ ] 匯入含有 `../` 相對路徑的惡意測試 zip 檔時，後端主動攔截並拋出錯誤，無任何檔案被寫入目標目錄之外。

---

### [ ] SEC-12：綠界金流未簽章驗證與金額二次核對防線缺失

- **嚴重等級**：🟡 **MEDIUM**（商務端上線必備）
- **涉及規格**：
  - [ROADMAP.md:278](file:///Users/huanglizhen/sx/godc/ROADMAP.md#L278) (Phase 3 綠界金流整合)
- **危險性說明**：
  - 未來若直接讀取金流 Webhook 而未嚴格計算 CheckMacValue 雜湊簽章，攻擊者可偽造已付款的 Webhook 請求，騙取系統自動排單列印。
- **修復步驟**：
  1. [ ] 嚴格以綠界 `HashKey` 與 `HashIV` 依 SHA256 規則計算並比對 `CheckMacValue`。
  2. [ ] 收到付款通知時，必須比對 Webhook 的 `TradeAmt` 是否與資料庫訂單金額一致。
  3. [ ] 實體開印必須等待 Webhook 付款成功事件，前端永遠不得直接觸發列印。
- **驗收標準**：
  - [ ] 傳入假簽章或金額不符的 Webhook 請求被拋棄，狀態不變更為已付款。

---

## 逐一實施檢查清單 (Action Checklist)

### 階段 0：緊急止血（優先處理實體與個資外洩，半天內完成）
- [x] **1. CORS 限制與自訂標頭防護 (SEC-01)**：白名單化 `allow_origins`，所有 POST 要求 `X-CloudPrint-Client: 1`。
- [x] **2. 關閉未認證訂單列表 (SEC-03)**：下線或移除 `GET /api/v1/orders`。
- [x] **3. Webhook 加上 Secret 簽章 (SEC-04)**：在 `ci/hooks.json` 配置 HMAC 驗證。
- [x] **4. 移出 Git 版控個資 (SEC-09)**：移除 `cloudprint-backend/data/orders.json`。
- [x] **5. 移除 G-code 模糊搜尋與最新檔退路 (SEC-08)**：找不到檔案回 404，不猜測。

### 階段 1：核心架構與存取控制（預計 1 週）
- [x] **6. 後端全權掌握計價 (SEC-02)**：移除前端傳入金額，全面由伺服器端計算，移除前端免單特權代碼，支援合法優惠碼折抵。
- [x] **7. 訂單雙軌隨機 Token 機制 (SEC-05)**：生成不可預測的 `access_token`，防覆寫 409，個資去識別化。
- [x] **8. 攝影機存取授權 (SEC-06)**：串流與快照要求驗證訂單 access_token 或管理員憑證。
- [x] **9. 切片並行上限與流式上傳 (SEC-07)**：設定 `asyncio.Semaphore(2)` 與檔案分塊讀取。
- [ ] **10. 錯誤訊息脫敏 (SEC-10)**：隱藏內網 IP 與本機伺服器路徑。

### 階段 2 & 3：商務端與多機台農場防護（商轉前完備）
- [ ] **11. 廢除前端直印，改由金流 Webhook 觸發列印佇列 (SEC-01, SEC-12)**。
- [ ] **12. 綠界 CheckMacValue 簽章嚴格校驗 (SEC-12)**。
- [ ] **13. 後台管理 API JWT 認證與 Zip Slip 防護 (SEC-11)**。
- [ ] **14. 多機台通訊內部加密 (mTLS / WireGuard)**。

---

## 已推送上線修復紀錄 (Production Deployment Audit Log)

> **同步時間**：2026-10-29  
> **目標分支**：`main` (`origin/main`)  
> **本次推播 Commit 範圍**：`8621286..1a43034` (共 10 筆獨立原子提交)

| Commit Hash | 提交訊息 | 關聯漏洞 | 涉及主要檔案 | 前後核心改動摘要 |
| :--- | :--- | :---: | :--- | :--- |
| [`6fcb054`](https://github.com/SArthurX/3godc/commit/6fcb054) | `fix(security): remove tracked orders.json from git` | SEC-09 | `.gitignore`, `data/orders.json` | **前**：顧客個資被 git tracking 記錄。<br>**後**：移出版控並將 `data/` 全面 ignore。 |
| [`1b02aa9`](https://github.com/SArthurX/3godc/commit/1b02aa9) | `fix(security): remove unauthenticated order list endpoint` | SEC-03 | `app/api/v1/orders.py` | **前**：公開 `GET /api/v1/orders` 無限制吐出全站訂單。<br>**後**：直接刪除該路由，外網請求回 404。 |
| [`5994c59`](https://github.com/SArthurX/3godc/commit/5994c59) | `fix(printer): enforce strict G-code filename matching and remove fallback to newest file` | SEC-08 | `printer.py`, `slicer.py`, `CheckoutView.vue` | **前**：找不到檔案或萬用字元時自動印出目錄最新 G-code。<br>**後**：嚴格正規化 12 碼十六進制檔名，找不到一律 404。 |
| [`7bd08ab`](https://github.com/SArthurX/3godc/commit/7bd08ab) | `fix(ci): enforce GitHub webhook HMAC signature verification` | SEC-04 | `ci/hooks.json`, `ci/webhook.service`, `.env.example` | **前**：無簽章任何人可 POST 觸發 git reset 與重啟。<br>**後**：驗證 `X-Hub-Signature-256` HMAC-SHA256 簽章與 main 分支。 |
| [`3d97e9c`](https://github.com/SArthurX/3godc/commit/3d97e9c) | `fix(security): restrict CORS origins and require client security header for state-changing endpoints` | SEC-01 | `main.py`, `printer.py`, 前端 views | **前**：CORS 全開 `*`，第三方網頁可跨站急停 M112。<br>**後**：白名單化來源，POST 強制要求 `X-CloudPrint-Client: 1`。 |
| [`3412203`](https://github.com/SArthurX/3godc/commit/3412203) | `fix(pricing): enforce server-side pricing, remove dev bypass, and add coupon service` | SEC-02 | `printer.py`, `coupons.py`, `CheckoutView.vue`, `worker.js` | **前**：前端自傳總價，含 `?dev=1` 及 `DEVPRINT` 免單後門。<br>**後**：後端解析克重權威計價，移除免單，建立合法優惠碼。 |
| [`9823db2`](https://github.com/SArthurX/3godc/commit/9823db2) | `fix(orders): implement dual-track access tokens, PII masking, and duplicate collision prevention` | SEC-05 | `services/orders.py`, `orders.py`, `printer.py`, `worker.js` | **前**：訂單 ID 可枚舉，重複 ID 直接覆寫他人訂單，個資明文。<br>**後**：生成隨機 128-bit `access_token`，防覆寫 409，個資脫敏遮蔽。 |
| [`ea92ebf`](https://github.com/SArthurX/3godc/commit/ea92ebf) | `fix(camera): enforce access token and admin authorization on stream and snapshot` | SEC-06 | `printer.py`, `LiveStream.vue`, `OrderView.vue` | **前**：攝影機快照與 WebSocket 串流全網公開，隱私外洩。<br>**後**：強制驗證合法訂單 access_token 或 Admin Token，否則 403 / WS 1008。 |
| [`ec1a753`](https://github.com/SArthurX/3godc/commit/ec1a753) | `fix(slicer): enforce slice concurrency semaphore and stream chunked upload to prevent OOM` | SEC-07 | `slice.py`, `slicer.py` | **前**：整檔 `read()` 記憶體溢出 OOM，切片吃滿 CPU 使 Klipper 斷訊。<br>**後**：1MB 分塊流式中斷防護，Semaphore 限制本機最多 2 個行程並行。 |
| [`1a43034`](https://github.com/SArthurX/3godc/commit/1a43034) | `fix(worker): attach client security header to all tunnel forwarded requests` | SEC-01 (網關) | `cloudprint-frontend/worker.js` | **前**：Worker 僅透傳標頭，舊快取前端送出請求會遭後端 403 阻擋。<br>**後**：Worker 轉發時自動注入 `X-CloudPrint-Client: 1` 達成平滑向下相容。 |
| [`b08b0a2`](https://github.com/SArthurX/3godc/commit/b08b0a2) | `fix(printer): enforce gcode safety scanning, pre-print validation, and telemetry masking` | S-01, S-04, S-09, S-10 | `printer.py`, `gcode_utils.py` | **前**：未校驗開印、優惠碼後置、R2 暫存檔提早刪除致使重量算錯 (50g/210元)、未掃描危險 G-code (M112/高溫)、SSE 無連線上限、遙測外洩內網 IP 與實體檔名。<br>**後**：加入 G-code 安全掃描器、前置驗證優惠碼/計價、限制 force 僅限管理員、SSE 上限 10 條、脫敏內網 IP 與檔名。 |
| [`1d95798`](https://github.com/SArthurX/3godc/commit/1d95798) | `fix(orders): enforce timing-safe token comparison, phone verification, and response sanitization` | S-02 | `orders.py`, `services/orders.py` | **前**：使用 `==` 比對 Token 易受計時攻擊、手機查詢可能洩漏 access_token。<br>**後**：採用 `secrets.compare_digest` 常數時間比對、查詢要求 order_id 搭配電話末三碼驗證、回傳全面脫敏並剔除 access_token。 |
| [`6a9e0c2`](https://github.com/SArthurX/3godc/commit/6a9e0c2) | `fix(slicer): isolate concurrent slicing directories and prevent memory spikes during upload` | S-07, S-08, S-09 | `slicer.py`, `slice.py`, `config.py`, `main.py` | **前**：`plate_1.gcode` 並行切片互相覆寫碰撞、120MB 上傳累積 list 於 RAM 觸發 OOM、正式環境暴露 `/docs`。<br>**後**：切片執行於隨機獨立子目錄徹底杜絕碰撞、上傳大小上限降至 50MB 並前置校驗 Content-Length、關閉生產環境 `/docs`。 |
| [`f8cc387`](https://github.com/SArthurX/3godc/commit/f8cc387) | `fix(orca): add authorization, scale constraints, geometry extraction, and job cleanup` | S-04, S-05 | `orca/main.py` | **前**：Cloud Run 切片無 Token 認證、無大小上限、scale 無限制、未提取純幾何導致 3MF 潛在 G-code 注入、/tmp 無清理。<br>**後**：支援 `ORCA_API_KEY`、限制 scale (1.0~1000.0%)、純粹萃取 3MF 幾何轉 Binary STL 拋棄自訂設定與 G-code、定時清理過期臨時目錄。 |
| [`867559f`](https://github.com/SArthurX/3godc/commit/867559f) | `fix(deploy): prevent concurrent deploy runs, restart webhook service, and bind to loopback` | S-06, S-07 | `ci/deploy.sh`, `ci/cloudprint-backend.service` | **前**：deploy.sh 無檔案鎖可能並行衝突、webhook.service 未自動重啟、後端綁定 `0.0.0.0` 允許內網未經 Tunnel 直連。<br>**後**：以 `flock` 保護部署腳本、重啟 webhook.service、後端綁定 `127.0.0.1` 僅限本機通道存取。 |
| [`38ac32b`](https://github.com/SArthurX/3godc/commit/38ac32b) | `fix(edge): server-authoritative orders, worker proxy hardening, and d1 duplicate protection` | S-01, S-02, S-03, S-07, S-09 | `CheckoutView.vue`, `worker.js` | **前**：前端自產 order_id、前端有「強制開印」按鈕、Worker 盲注 X-CloudPrint-Client 破壞 CSRF 防護、D1 `INSERT OR REPLACE` 允許覆寫他人訂單、Worker 未檢查 Content-Length。<br>**後**：後端權威生成訂單編號與 Token、前端移除 force 開關、Worker 停止盲注並支援 CF Access 憑證、D1 改為 `ON CONFLICT DO NOTHING`、阻擋未授權急停與內部端點。 |
| [`ce462aa`](https://github.com/SArthurX/3godc/commit/ce462aa) | `fix(printer): fix argument signature in order store update on failure and mark stopped on emergency stop` | 回歸修復 1, SEC-06 | `printer.py`, `services/orders.py` | **前**：`order_store.update(order_record)` 少傳參數導致開印失敗回 500；急停觸發後訂單未標記 stopped。<br>**後**：修復傳參為 `order_store.update(order_id, {"status": "failed"})`，`LocalOrderStore.update` 同步相容字典傳入，急停後標記 `stopped` 終止權限。 |
| [`0819836`](https://github.com/SArthurX/3godc/commit/0819836) | `fix(orca): guard uninitialized input_path cleanup, protect download endpoint, and add zip bomb check` | 回歸修復 2, S-05 | `orca/main.py` | **前**：檔案過大/3MF 失敗時 `finally` 存取未定義 `input_path` 導致 UnboundLocalError 回 500；`/download/{job_id}` 無驗證；3MF 解壓縮無上限。<br>**後**：`try:` 前初始化 `input_path = None` 並防禦性檢查；`/download` 加入 `verify_orca_auth` 鑑別；限制 3MF 解壓上限 100MB 與錯誤訊息脫敏。 |
| [`299b31e`](https://github.com/SArthurX/3godc/commit/299b31e) | `fix(slicer): integrate orca api key into settings, remote slicer caller, and deployment doc` | 回歸修復 3 | `config.py`, `slicer.py`, `orca/README.md` | **前**：樹莓派端未傳送 `Authorization: Bearer <key>`，設 key 時切片中斷；設定檔遺漏 `orca_api_key`；文檔未更新認證說明。<br>**後**：`Settings` 新增 `orca_api_key`，遠端切片與下載 G-code 自動攜帶 Bearer Token，文檔補齊環境變數指引。 |
| [`fb6a8b9`](https://github.com/SArthurX/3godc/commit/fb6a8b9) | `fix(ci): narrow sudoers permissions, lock uv dependencies, and pin orca package versions` | 回歸修復 4, S-15 | `ci/README.md`, `ci/deploy.sh`, `orca/requirements.txt` | **前**：sudoers 配置未限制參數之 `systemctl, ln, mv` 存在 root 提權風險；`uv sync` 未鎖定；orca 依賴使用 `>=`。<br>**後**：sudoers 嚴格限定為特定 systemctl 服務操作；`deploy.sh` 啟用 `--locked`；`requirements.txt` 鎖定套件版本。 |
| [`1caefbb`](https://github.com/SArthurX/3godc/commit/1caefbb) | `fix(worker): forward cloudflare access headers on order lookup, authenticate slicer, and validate params` | 回歸修復 5, S-14 | `worker.js` | **前**：查訂單時 Worker 向樹莓派發的 fetch 未帶 CF-Access 標頭；直連 Cloud Run 沒帶 Bearer Token；`scale` 與 `orientation` 未校驗。<br>**後**：注入 `CF-Access-Client-Id` / `CF-Access-Client-Secret`；自動帶 `Authorization: Bearer ${env.ORCA_API_KEY}`；校驗 `scale` (10-1000%) 與方向白名單。 |
| [`9c25b37`](https://github.com/SArthurX/3godc/commit/9c25b37) | `fix(safety): expand gcode scanner for line numbers, compact syntax, and temperature bounds` | 掃描器繞過 | `services/gcode_utils.py` | **前**：G-code 掃描器無法處理 `N10 M112` 行號前綴，且正則依賴空格無法捕獲 `M104S400`、`M190S200` 緊湊語法。<br>**後**：自動去除行號前綴與校驗和；比對整行指令；支援緊湊溫度參數捕獲並嚴格校驗噴嘴 <= 300°C、熱床 <= 115°C。 |
| [`8b2ade4`](https://github.com/SArthurX/3godc/commit/8b2ade4) | `fix(archive): enforce uncompressed size limit on 3mf geometry extraction` | S-05 (Zip Bomb) | `services/threemf_utils.py` | **前**：萃取 3MF 幾何時 `z.read()` 缺少大小上限檢查，存在 zip bomb 記憶體耗盡風險。<br>**後**：限制解壓縮總容量與單一模型檔案上限為 100MB，超限立即拋出解析錯誤。 |
| [`7475d64`](https://github.com/SArthurX/3godc/commit/7475d64) | `fix(orders): enforce unified 404 response on lookup, phone verification, and camera limits` | SEC-05, SEC-06 | `orders.py`, `services/camera.py` | **前**：查訂單時不存在回 404、未授權回 403 構成枚舉 Oracle；電話末三碼可爆破；攝影機 WebSocket 無並行上限；訂單完工未同步狀態。<br>**後**：查無訂單或驗證失敗一律統一回 404 並常數時間虛擬比對防計時側錄；電話查詢需至少 8 碼；限制攝影機最多 10 人在線；完工時自動持久化 completed 狀態。 |
| [`f46a365`](https://github.com/SArthurX/3godc/commit/f46a365) | `fix(slice): sanitize internal paths and tracebacks from error responses` | SEC-10 / S-13 | `slice.py` | **前**：切片失敗時直接回傳 OrcaSlicer 原始 `str(e)` 與 `stderr`，洩漏內部檔案目錄與系統細節。<br>**後**：錯誤訊息全數脫敏與語意化，過濾檔案路徑，僅回傳安全友善之網格提示。 |
| [`68d2220`](https://github.com/SArthurX/3godc/commit/68d2220) | `feat(printer): implement order queueing on checkout and admin dispatch-next api` | SEC-01 / S-01 (方案 A) | `printer.py`, `worker.js`, 前端 views | **前**：公開訪客可透過 `POST /print-local` 直接啟動實體機台加熱與印表機動作。<br>**後**：落實方案 A——公開結帳僅建立排隊待審訂單 (`status="queued"`)，新增管理員鑑別端點 `POST /api/v1/printer/dispatch-next` 依序調度實體開印。 |
