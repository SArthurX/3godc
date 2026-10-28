# CloudPrint 系統資安漏洞審計與追蹤修復報告 (Security Audit & Remediation Tracker)

> **建立時間**：2026-10-29  
> **當前系統狀態**：全面打通全鏈路（Vue 3 前端 ⇄ Cloudflare Workers ⇄ 樹莓派 FastAPI ⇄ Moonraker ⇄ Google Cloud Run）  
> **評估基準**：全系統尚未建立認證體系，API 全開，具有公網 Cloudflare Tunnel 穿透與實體硬體控制。  
> **使用指南**：本文件設計為**「逐一追蹤修改清單」**，各漏洞已依實體安全與危害程度分級，修復完成後請將核取方塊標記為 `[x]` 並記錄修改進度。

---

## 漏洞追蹤看板 (Progress Dashboard)

| 編號 | 狀態 | 嚴重度 | 漏洞名稱 | 涉及主要檔案 | 修復目標階段 |
| :--- | :---: | :---: | :--- | :--- | :--- |
| **SEC-01** | [x] ✅ 已修復 | 🔴 CRITICAL | 列印機控制與緊急停止端點無認證 + CORS 全開 | `main.py`, `printer.py` | Phase 0 |
| **SEC-02** | [x] ✅ 已修復 | 🔴 CRITICAL | 價格完全由前端決定 + 開發者免單後門開放 | `printer.py`, `CheckoutView.vue` | Phase 1 |
| **SEC-03** | [x] ✅ 已修復 | 🔴 CRITICAL | 訂單列表無認證，全站顧客個資全外洩 | `orders.py` | Phase 0 |
| **SEC-04** | [x] ✅ 已修復 | 🔴 CRITICAL | 自動部署 Webhook 無簽章直接執行 Sudo 指令 | `ci/hooks.json`, `ci/deploy.sh` | Phase 0 |
| **SEC-05** | [x] ✅ 已修復 | 🟠 HIGH | 訂單 ID 可推算列舉 + 任意覆寫他人訂單 (IDOR) | `orders.py`, `CheckoutView.vue` | Phase 1 |
| **SEC-06** | [x] ✅ 已修復 | 🟠 HIGH | 實體攝影機快照與串流無權限控管 (居家/模型隱私) | `printer.py`, `camera.py` | Phase 1 |
| **SEC-07** | [x] ✅ 已修復 | 🟠 HIGH | 切片無並行上限 + 檔案上傳全載入記憶體 (DoS/OOM) | `slice.py`, `slicer.py` | Phase 1 |
| **SEC-08** | [x] ✅ 已修復 | 🟠 HIGH | G-code 模糊搜尋退路（找不到會自動印出他人最新模型） | `printer.py`, `slicer.py` | Phase 0 |
| **SEC-09** | [x] ✅ 已修復 | 🟡 MEDIUM | 顧客測試個資已被永久提交至 Git 版本歷史 | `cloudprint-backend/data/orders.json` | Phase 0 |
| **SEC-10** | [ ] 待修復 | 🟡 MEDIUM | 系統錯誤訊息外洩內部 IP、主機路徑與軟體架構 | `printer.py`, `moonraker.py`, `slicer.py` | Phase 1 |
| **SEC-11** | [ ] 待修復 | 🟡 MEDIUM | 未來後台 `.orca_printer` 匯入潛在 Zip Slip 任意路徑覆寫 | `ADMIN_CONFIGURATION_SYSTEM.md` | Phase 3 |
| **SEC-12** | [ ] 待修復 | 🟡 MEDIUM | 綠界金流未簽章驗證與金額二次核對防線缺失 | 金流接入規格 | Phase 2 |

---

## 漏洞詳情與修復行動方針 (Vulnerability Details & Action Plans)

---

### [x] SEC-01：列印機控制與緊急停止端點無認證 + CORS 全開

- **嚴重等級**：🔴 **CRITICAL**
- **涉及檔案**：
  - [main.py:76-81](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/main.py#L76-L81) (`allow_origins=["*"]`)
  - [printer.py:214](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L214) (`POST /api/v1/printer/print-local`)
  - [printer.py:363](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L363) (`POST /api/v1/printer/emergency-stop`)
- **危險性說明**：
  1. **跨站惡意急停 (Drive-by Stop)**：`POST /emergency-stop` 無請求體且無自訂標頭，屬於瀏覽器「簡單請求 (Simple Request)」。若機台操作者在本機開啟任何第三方網頁，該網頁背景執行 `fetch('http://localhost:8000/api/v1/printer/emergency-stop', {method:'POST', mode:'no-cors'})`，瀏覽器不會發送 Preflight 檢查即直接將請求發送至後端，對 Klipper 觸發 `M112` 強制停機，正在列印的作品直接報廢。
  2. **實體機台碰撞與失控**：公網任何訪客可透過 `https://api.quantumiceball.com/api/v1/printer/print-local` 帶上 `force=true`，讓印表機在無人值守狀態下盲目加熱至 200°C~300°C 開印。若熱床上留有未清理作品，將直接引發噴嘴撞刀、熱床凹陷、步進馬達毀損甚至火災隱患。
  1. [x] 在 `main.py` 將 `allow_origins=["*"]` 移除，改為環境變數動態白名單（包含 `quantumiceball.com`、本機 `localhost:5173` 等）。
  2. [x] 在後端加入全域安全中間件：所有修改狀態的請求 (`POST/PUT/DELETE/PATCH`) 強制要求客戶端標頭 `X-CloudPrint-Client: 1` 或 `Authorization`，未攜帶者直接回傳 403 Forbidden。跨站請求遇自訂標頭必須發起 OPTIONS Preflight，非白名單來源會被瀏覽器預檢階段直接阻斷，無法執行。
  3. [x] `POST /emergency-stop` 端點限定必須包含 JSON Body `{"confirm": true}` 並通過自訂標頭驗證，不再接受無請求體的簡單請求。
  4. [x] 前端 `CheckoutView.vue`、`useSliceEstimate.js`、`usePrintables.js` 全面補齊 `X-CloudPrint-Client: 1` 標頭。
- **驗收標準**：
  - [x] 未帶標頭發送 POST 請求被攔截回傳 403 Forbidden（已由自動化測試驗證）。
  - [x] 未授權來源發送預檢 OPTIONS 請求被拒絕（已由自動化測試驗證）。
  - [x] 正確攜帶標頭且來源合法時正常放行，前端構建通過（`npm run build` 通過）。

---

### [x] SEC-02：價格完全由前端決定 + 開發者免單後門開放

- **嚴重等級**：🔴 **CRITICAL**
- **涉及檔案**：
  - [printer.py:205, 341](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L205) (`req.total_price or 140`)
  - [CheckoutView.vue:169](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/src/views/CheckoutView.vue#L169) (`total_price: finalTotal.value`)
  - [CheckoutView.vue:233, 260](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/src/views/CheckoutView.vue#L233) (`isDevMode`, `DEVPRINT`, `GODMODE`, `?dev=1` 歸零總價)
  - [worker.js:429](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/worker.js#L429) (`orderPayload.total_price || 140`)
- **危險性說明**：
  1. **前端算價信任漏洞**：後端直接讀取前端送來的 `total_price` 並寫入訂單。使用者開啟 F12 Console 或以 Postman 傳送 `{"total_price": 0}`，後端立即照單全收。
  2. **免單特權後門暴露**：前端編譯後的 JS 程式碼是完全公開的，任何訪客只要在結帳頁網址輸入 `?dev=1` 或在優惠碼輸入 `DEVPRINT`，系統立即折抵 100% 總價並直接發送指令開印。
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
  - [orders.py:68-70](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/orders.py#L68-L70) (`GET /api/v1/orders` 直接返回 `order_store.list_all()`)
- **危險性說明**：
  1. 任何人只要以瀏覽器瀏覽 `https://api.quantumiceball.com/api/v1/orders`，不需任何密碼與驗證，後端即吐出所有客戶的姓名、電話號碼、Email 與 7-11 取貨門市。
  2. 構成嚴重的個資外洩事件，違反《個人資料保護法》。
- **修復步驟**：
  1. [x] 立即下線公開的 `GET /api/v1/orders` 端點（已自 `orders.py` 移除）。
  2. [ ] 若管理人員需要查看訂單列表，將該端點遷移至後台管理路由 `/api/v1/admin/orders`，並強制要求管理員身份驗證（Bearer Token）。→ 待後台認證機制（Phase 3）完成後再提供。
- **驗收標準**：
  - [x] 訪客請求 `GET /api/v1/orders` 回傳 404 Not Found（已用 TestClient 驗證）。

---

### [x] SEC-04：自動部署 Webhook 無簽章直接執行 Sudo 指令

- **嚴重等級**：🔴 **CRITICAL**
- **涉及檔案**：
  - [ci/hooks.json:1-7](file:///Users/huanglizhen/sx/godc/cloudprint-backend/ci/hooks.json#L1-L7) (`id: redeploy`, 無 secret 與 trigger-rule)
  - [ci/deploy.sh:8-27](file:///Users/huanglizhen/sx/godc/cloudprint-backend/ci/deploy.sh#L8-L27) (`git reset --hard`, `sudo systemctl restart`)
- **危險性說明**：
  1. 服務常駐在公網 `https://webhook.quantumiceball.com/hooks/redeploy`。
  2. 任何網路爬蟲或惡意使用者只要對此端點發送 HTTP POST，樹莓派便會不斷執行 `deploy.sh`，包括 `git reset` 與 `sudo systemctl restart`。
  3. 這會造成持續性的服務中斷（DoS），列印中斷，並消耗樹莓派大量的 I/O 與 CPU。
  1. [x] 在 `ci/hooks.json` 中配置 GitHub Webhook 專用的 `trigger-rule`，要求檢查 `X-Hub-Signature-256` 標頭與 `refs/heads/main` 分支。
  2. [x] 在 `ci/webhook.service` 加入 `EnvironmentFile=-/home/rpi/3godc/cloudprint-backend/.env` 與 `-template` 旗標，從環境變數注入 `GITHUB_WEBHOOK_SECRET`，避免密鑰寫死在版控中。
  3. [x] 在 `ci/README.md` 與 `.env.example` 補充 Secret 設定指南。
- **驗收標準**：
  - [x] 未帶正確 HMAC-SHA256 簽章的 POST 請求會被 `webhook` 守護行程直接拒絕，杜絕未經授權任意觸發 `deploy.sh`。

---

### [x] SEC-05：訂單 ID 可推算列舉 + 任意覆寫他人訂單 (IDOR)

- **嚴重等級**：🟠 **HIGH**
- **涉及檔案**：
  - [CheckoutView.vue:133](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/src/views/CheckoutView.vue#L133) (`CP + YYYYMMDD + 100~999`)
  - [orders.py:22](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/orders.py#L22) (`GET /orders/{order_id}`)
  - [worker.js:414](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/worker.js#L414) (`INSERT OR REPLACE INTO orders`)
  - [services/orders.py:59](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/services/orders.py#L59) (`self._orders[order_id] = record`)
- **危險性說明**：
  1. **可枚舉性**：每天只有 900 種訂單編號，寫一個 20 行的腳本可在 5 秒內遍歷當天所有訂單並偷走個資。
  2. **訂單劫持與覆寫**：建立訂單時若傳入已存在的 `order_id`，後端會直接覆寫原有紀錄。攻擊者可將別人的訂單收件人姓名、電話、取件門市換成自己的，造成成品被冒領。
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
  - [printer.py:141, 178](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L141) (`GET /snapshot`, `WebSocket /camera/ws`)
- **危險性說明**：
  1. 攝影機畫面即時拍下機台周邊環境（工作室、住家環境、人員動線），無認證開放等於將私人空間向全世界公開直播。
  2. 若客戶委託代印具備專利保密性質的原型件，外觀與設計會在列印過程中被第三方監看截圖外洩。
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
  - [slice.py:101](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/slice.py#L101) (`content = await file.read()`)
  - [slicer.py:481](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/services/slicer.py#L481) (`asyncio.create_subprocess_exec`)
- **危險性說明**：
  1. **記憶體耗盡 (OOM)**：FastAPI 預設先快取上傳檔案，接著 `slice.py` 又執行 `await file.read()` 將整份 50MB~120MB 模型載入記憶體。若同時有 5 個人上傳，樹莓派 RAM 將瞬間被吃滿引發系統重啟崩潰。
  2. **CPU 100% 導致列印中斷**：OrcaSlicer 切片會吃滿多核心 CPU。若同時多個切片並行，樹莓派將無法及時響應 Moonraker / Klipper 的步進計時器指令（導致 Klipper 拋出 `Timer too close`），實體列印件當場報廢。
  3. **Cloud Run 帳單攻擊**：攻擊者可撰寫腳本發送不同縮放比的請求，避開快取，造成 Google Cloud Run 切片微服務無限擴容並產生高額費用。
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
  - [printer.py:243-247](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L243-L247) (`glob(f"*{stem}*.gcode")`)
  - [printer.py:270-272](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L270-L272) (`target_path = max(all_gcodes, ...)`)
  - [slicer.py:627-633](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/services/slicer.py#L627-L633) (`latest = max(all_gcodes, ...)`)
- **危險性說明**：
  - 若請求未帶檔名、帶有萬用字元（`*`）、或檔名不存在，系統退路會「自動抓取目錄中最新的一筆 G-code 檔案」。
  - 這意味著如果 A 剛切好模型但未印，B 發送一個空檔名請求，系統會自動開印 A 的模型，造成嚴重隱私洩露與列印混亂。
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
- **危險性說明**：
  - `orders.json` 目前已被 Git 追蹤，內含測試/真實的手機電話、電子信箱與門市。若倉庫推送到 GitHub 公開倉庫，所有 Commit 歷史均能查閱這些資料。
- **修復步驟**：
  1. [x] 在 `cloudprint-backend/.gitignore` 中加入 `data/`。
  2. [x] 執行指令將其自版控索引移除：`git rm --cached cloudprint-backend/data/orders.json`。
  3. [x] 提交 Commit：`fix(security): remove tracked orders.json from git`。
- **驗收標準**：
  - [x] 執行 `git ls-files | grep orders.json` 無任何輸出（僅剩 `orders.py` 程式碼檔）。
- **殘留風險**：舊 commit 歷史仍含 2 筆測試訂單（姓名/電話/Email 為測試資料）。若 repo 曾推送公開且含真實個資，需以 `git filter-repo` 清除歷史；目前評估為測試資料，暫不處理。

---

### [ ] SEC-10：系統錯誤訊息外洩內部 IP、主機路徑與軟體架構

- **嚴重等級**：🟡 **MEDIUM**
- **涉及檔案**：
  - [printer.py:287](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L287) (`detail=f"無法連線到列印機 ({settings.moonraker_host})..."`)
  - [moonraker.py:169](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/services/moonraker.py#L169) (`str(e)` 直接吐回)
  - [slicer.py:505](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/services/slicer.py#L505) (洩漏本機檔案路徑)
- **危險性說明**：
  - 錯誤訊息直接包含內網 IP (`http://192.168.0.156:7125`)、MacOS / Linux 系統路徑與例外堆疊。這為攻擊者進行內網橫向移動或漏洞探測提供了精確情資。
- **修復步驟**：
  1. [ ] 詳細的錯誤堆疊與主機路徑僅記錄於後端日誌（Logger）。
  2. [ ] 回傳給前端客戶端的錯誤訊息改為統一的代碼與友善中文說明（例如 `PRINTER_UNREACHABLE`：「目前無法與列印機取得連線，請稍後再試」）。
- **驗收標準**：
  - [ ] 模擬機台斷線或切片失敗，API 回傳的 JSON 不包含任何內網 IP 或本機資料夾路徑。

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
