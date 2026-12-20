# CloudPrint — API 權限總覽與憑證管理手冊

> **文件定位**：本文件依據最新程式碼，完整整理全系統所有 API 端點之認證方式、`ADMIN_TOKEN` 與 Cloudflare Zero Trust Access JWT 雙軌管理授權、金流 Webhook 簽章驗證、攝影機一次性票券 (`ticket`) 與訂單 `access_token` 生命週期，以及金鑰設定指南。

---

## 一、全系統金鑰與憑證種類一覽

| 金鑰 / 憑證名稱 | 設定 / 產生位置 | 傳遞方式（嚴禁放入 URL Query） | 用途說明 |
| :--- | :--- | :--- | :--- |
| **`ADMIN_TOKEN`** | OCI／樹莓派／本地後端 `cloudprint-backend/.env`（選填） | `Authorization: Bearer <ADMIN_TOKEN>` | **最高管理員靜態金鑰（CLI / API / 本機開發／應急備援）**。用於呼叫 `/api/v1/admin/*` 與傳統 Bearer 端點。若線上環境已完整透過 **Cloudflare Zero Trust Access** 登入 `/admin`，可將 `ADMIN_TOKEN` 留空以停用靜態密碼登入、縮小攻擊面。**不需**設在前端或 Cloudflare Worker。 |
| **`CF_ACCESS_TEAM_DOMAIN`<br>`CF_ACCESS_AUD`<br>`CF_ACCESS_ALLOWED_EMAILS`** | OCI／後端 `.env` + Cloudflare Zero Trust Access App | `Cf-Access-Jwt-Assertion` Header（由 Cloudflare Access 自動注入） | **管理後台 (`/admin`) 單一登入雙軌 JWT 驗證（選填）**。後端至 `https://<team>.cloudflareaccess.com/cdn-cgi/access/certs` 取得 JWKS 驗證 RS256/ES256 簽章、`aud`、`iss` 與選填 Email 白名單；設定後管理員透過瀏覽器進入 `/admin` 可免手動輸入 `ADMIN_TOKEN`。不設定也不影響 `ADMIN_TOKEN` 獨立運作。 |
| **`access_token`** | 顧客下單時由後端自動產生（192-bit `token_urlsafe(24)`） | `X-Order-Token: <access_token>` 或 `POST /orders/lookup` Body（前端網址僅放 `#token=...` Fragment） | **顧客單筆訂單專屬憑證**。用於查詢訂單進度、訂閱訂單狀態 SSE (`/orders/{id}/stream`)、換取攝影機 WebSocket 一次性連線票券 (`ticket`)，以及在自身訂單實際於機台列印期間觸發緊急停止。 |
| **`camera ticket`** | 呼叫 `POST /api/v1/printer/camera/ticket` 或 `/api/v1/admin/printer/camera/ticket?printer_id=...` 動態簽發 | `ws://.../api/v1/printer/camera/ws?ticket=<ticket>` | **攝影機 WebSocket 一次性連線票券（綁定 `printer_id`）**。60 秒內有效且單次消費即銷毀 (`consume_camera_ticket_with_printer`)，解決瀏覽器 WebSocket 無法自訂 Header 的問題，同時避免 `access_token` 暴露於網址 Log。 |
| **`ECPAY_MERCHANT_ID`<br>`ECPAY_HASH_KEY` / `ECPAY_HASH_IV`** | `cloudprint-backend/.env.commerce`（或 `.env`） | 伺服器端計算 SHA256 `CheckMacValue` | **綠界金流 (AioCheckOut V5) 與 7-11 C2C 物流 (`ECPAY_LOGISTICS_*`) 金鑰**。當 `ECPAY_TEST_MODE=true` 時自動採用綠界 Stage 測試特店金鑰；正式環境 (`false`) 驗證背景 Webhook `CheckMacValue` 與 `TradeAmt`。 |
| **`ORCA_API_KEY`** | OCI `.env` + Cloudflare Worker Secret (`npx wrangler secret put ORCA_API_KEY`) | `Authorization: Bearer <ORCA_API_KEY>` | **雲端切片微服務內部通訊金鑰**。OCI `orca-slicer` 強制要求設定此金鑰，防止外部路人直接打免費切片算力。因 `wrangler.json` 設有 `"keep_vars": true`，Worker 端只需設定一次即永久保留。 |
| **`MAILER_API_KEY`** | OCI 主後端 `.env` + `.env.mailer` | `Authorization: Bearer <MAILER_API_KEY>` | **獨立郵件通知微服務 (`cloudprint-mailer`) 內部驗證金鑰**。常數時間比對保護 `/send/*` 端點，防止未授權濫發郵件；該微服務僅掛載於 `cloudprint-edge` 內網，不對外公開 Port。 |
| **`RESEND_API_KEY` / `SMTP_PASSWORD`** | 僅存於 `cloudprint-backend/.env.mailer`（已列入 `.gitignore`） | 由 `cloudprint-mailer` 內部對外呼叫 Resend HTTPS API 或 SMTP | **實際寄信供應商機密金鑰**。採最小暴露隔離原則，主後端與前端完全不接觸發信金鑰，僅透過 `MAILER_URL` + `MAILER_API_KEY` 請求微服務代發。 |
| **`PARTNER_API_KEY`<br>`PARTNER_WEBHOOK_SECRET`<br>`PARTNER_APPS_JSON`** | OCI 主後端 `.env`（選填；未設 `PARTNER_API_KEY` 時 Fail-Closed `503`） | 進站：`Authorization: Bearer <PARTNER_API_KEY>`<br>出站回呼：`X-Partner-Signature: sha256=<HMAC-SHA256>` + `X-Partner-Timestamp` | **外部品牌 Partner 內網整合驗證金鑰與白名單**。僅供同機 Docker `cloudprint-edge` 內網呼叫 `/api/v1/internal/partner/*`（公網已被 Worker 直接 `404` 封鎖）；`PARTNER_APPS_JSON` 限制各品牌 `allowed_origin`、`fallback_checkout_url` 與選填 `callback_url`。 |
| **`TELEGRAM_BOT_TOKEN`**<br>**`TELEGRAM_CHAT_ID`** | 主後端 `.env` 或於 `/admin` 唯寫遮罩寫入 `data/runtime_config.json` (`0600`) | 由後端背景主動呼叫 Telegram Bot API (`https://api.telegram.org`) | **工作室 Telegram Bot 即時營運推播憑證（選填）**。用於新訂單入帳、列印完工／異常、顧客聯絡留言與回饋推播；API 永不回傳明文 Token。 |
| **`MOONRAKER_API_KEY`**<br>**`CF_ACCESS_CLIENT_ID` / `SECRET`** | 選填共用憑證存於 `.env`；亦可改在 `/admin`「印表機群組管理」針對單一機台以**唯寫遮罩**存入 `data/runtime_config.json`（權限 `0600`） | `X-Api-Key` / `CF-Access-Client-Id` / `CF-Access-Client-Secret` / `X-Bambu-*` | **列印機跨網控制與零信任機器通行證**。後台管理多台列印機（Moonraker / Bambu Bridge）時，每台機台皆可選擇「共用 `.env`」或設定獨立唯寫憑證（含 Bambu 8 碼 `access_code`；API 永不回傳明文，僅顯示 `has_api_key` / `has_cf_access` / `has_driver_secret`）。 |
| **`CF_TUNNEL_TOKEN`** | OCI 後端 `.env` + Cloudflare Zero Trust -> Tunnels | 容器啟動參數 `--token` | **Cloudflare Named Tunnel 連線權杖**。供 `cloudprint-tunnel` 容器主動建立加密通道，將 `api.quantumiceball.com` 與 `orca.quantumiceball.com` 路由至 OCI 內部容器 (`backend:8000` / `orca:8000`)，主機完全免開防火牆 Port。 |
| **`GITHUB_WEBHOOK_SECRET`** | 樹莓派 Webhook 服務 + GitHub Repo Settings | `X-Hub-Signature-256` (HMAC-SHA256) | **樹莓派端自動部署簽章金鑰**。驗證 `git push` 自動部署的 HMAC-SHA256 簽章（OCI 端則改用免開 Port 的 GitHub Actions Self-Hosted Runner）。 |

---

## 二、API 端點權限分級總覽

### 2.1 管理後台與高權限端點（`/api/v1/admin/*` 支援雙軌認證）

#### A. 工坊管理控制台 (`/api/v1/admin/*`) — 雙軌管理員驗證 (`require_admin`)
以下端點由 [`admin_auth.py`](../cloudprint-backend/app/services/core/admin_auth.py) 的 `require_admin` 保護，支援 **擇一通過**：
1. `Authorization: Bearer <ADMIN_TOKEN>`（常數時間比對）
2. `Cf-Access-Jwt-Assertion`（Cloudflare Zero Trust Access 簽章 JWT + AUD/Issuer + 選填 `CF_ACCESS_ALLOWED_EMAILS` 白名單）

| 方法 | 路徑 | 所在檔案 | 功能說明 | 未授權時的行為 |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/admin/orders` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 取得所有狀態訂單（支援 `?printer_id=` 篩選與附掛 `printer_capabilities`）、統計數與多機台群組即時狀態 (`printers`) | 回傳 `401 Unauthorized` |
| `POST` | `/api/v1/admin/orders/{order_id}/approve` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 管理員手動將待付款／失敗／已取消訂單放行進入 `queued` 排隊佇列（併同步 D1） | 回傳 `401`（若已開印/完工回 `409`） |
| `POST` | `/api/v1/admin/orders/{order_id}/assign-printer` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 將未開印訂單手動改派至群組內其他啟用中的列印機 (`printer_id`) | 回傳 `401`（列印中／完工回 `409`） |
| `GET` | `/api/v1/admin/orders/{order_id}/artifact-3mf` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 下載訂單附帶之 `.3mf` 工程檔（存於 `data/fulfillment/`） | 回傳 `401`（無檔回 `404`） |
| `GET` | `/api/v1/admin/orders/{order_id}/source-model` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 下載顧客原始上傳模型（單檔直下或批次 ZIP，印壞重切用） | 回傳 `401`（無檔回 `404`） |
| `POST` | `/api/v1/admin/orders/{order_id}/mark-status` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 更新手動履約型機台 (`supports_manual_status=true`) 訂單狀態 (`printing` / `completed`)，完工自動寄信與發送 Partner 回呼 | 回傳 `401`（自動化機台回 `400`） |
| `POST` | `/api/v1/admin/orders/{order_id}/ship` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 標記訂單為已出貨 (`shipped`)、寫入物流單號並寄送出貨通知信 | 回傳 `401` / `404` |
| `POST` | `/api/v1/admin/orders/{order_id}/reprint` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 重新列印已完成／失敗／急停／取消之訂單（自動還原 G-code 重排佇列，可選立即開印） | 回傳 `401` / `404` / `409` |
| `POST` | `/api/v1/admin/orders/{order_id}/sync-payment` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 管理員主動呼叫綠界 `QueryTradeInfo/V5` API 查詢最近嘗試單號並驗章補單，避免背景輪詢遭綠界限流 (HTTP 403) | 回傳 `401`（金額異常回 `409`） |
| `POST` | `/api/v1/admin/orders/{order_id}/resend-email` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 管理員強制補寄訂單確認信 (`order_confirmed`) 或列印完工縮時信 (`order_completed`) | 回傳 `401`（未設 `MAILER_URL` 回 `503`） |
| `POST` | `/api/v1/admin/notifications/test` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 管理員發送測試信驗證 `cloudprint-mailer` 連線與發信驅動設定 | 回傳 `401`（未設 `MAILER_URL` 回 `503`） |
| `POST` | `/api/v1/admin/notifications/telegram/test`<br>`/detect-chat` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 發送 Telegram Bot 測試推播或透過 `getUpdates` 自動偵測最近私訊之 `chat_id`（Bot Token 唯寫遮罩儲存） | 回傳 `401` / `400` |
| `GET` | `/api/v1/admin/stats/slices` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 查詢全站切片使用統計（今日／7 日／30 日／累計、不重複訪客估算、快取命中率與成單轉換率） | 回傳 `401` |
| `POST` | `/api/v1/admin/orders/{order_id}/cancel` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 管理員取消尚未開印之訂單並清理無其他佇列引用的 G-code（併同步 D1） | 回傳 `401`（若正在列印回 `409`） |
| `DELETE` | `/api/v1/admin/orders/{order_id}` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 永久刪除測試或已終止訂單紀錄（併清理 `data/fulfillment/{id}.3mf` 與同步 D1） | 回傳 `401`（若正在列印回 `409`） |
| `GET/POST` | `/api/v1/admin/printers` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 查詢全群組已註冊列印機（遮罩憑證＋能力＋即時狀態）或新增列印機至 `runtime_config.json`（含 SSRF 檢查） | 回傳 `401`（無效 URL 回 `400`） |
| `PUT/DELETE` | `/api/v1/admin/printers/{printer_id}` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 更新既有列印機設定（保留既有唯寫機密、熱重載連線池）或移除閒置機台 | 回傳 `401`（列印中機台刪除回 `409`） |
| `POST` | `/api/v1/admin/printers/test-connection`<br>`/api/v1/admin/printers/{printer_id}/test` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 儲存前測試草稿連線（含 SSRF 防護）或測試已儲存機台即時連線 | 回傳 `401` / `400` |
| `POST` | `/api/v1/admin/printer/dispatch` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 在該機台獨立互斥鎖保護下開印指定訂單或指定 `printer_id` 之 FIFO 下一筆 | 回傳 `401`（非遠端派工／未註冊機台回 `409`） |
| `POST` | `/api/v1/admin/printer/pause`<br>`/resume` · `/cancel` · `/firmware-restart` · `/emergency-stop` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 針對指定 `printer_id`（預設系統預設機台）執行暫停、續印、溫和終止、韌體重啟或 `M112` 急停，影響範圍嚴格隔離於該機台 | 回傳 `401` / `400` / `409` |
| `POST` | `/api/v1/admin/printer/camera/ticket` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 不限狀態隨時換取綁定 `?printer_id=` 之 60 秒一次性攝影機 WebSocket 連線票券 | 回傳 `401` |
| `POST` | `/api/v1/admin/printers/{printer_id}/auto-dispatch-next` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 開啟／關閉單機一次性「下一單自動開印放行」（開印後立即自動解除防撞床） | 回傳 `401`（列印中回 `409`） |
| `POST` | `/api/v1/admin/printers/{printer_id}/camera-pause` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 暫停／恢復單一機台的「顧客端」即時鏡頭串流與快照（管理員仍可即時監看；顧客端立即收到巡檢中提示並清除凍結畫面） | 回傳 `401`（機台不存在回 `404`） |
| `GET/PUT` | `/api/v1/admin/config` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 檢視或熱更新計價公式（含每克材料費、每小時工時費、起印費、運費）、金流模式、優惠碼、網站設定與機台群組摘要 | 回傳 `401` |
| `GET/POST/DELETE` | `/api/v1/admin/slicer/profiles*` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 列出、上傳、切換啟用或刪除 `data/profiles/` 中之 `.3mf` 切片設定檔（並自動同步至遠端 `orca-slicer`） | 回傳 `401` |
| `GET/POST` | `/api/v1/admin/logs` · `/logs/stream` · `/logs/clear` | [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) | 查詢、即時 SSE 串流或清空跨服務（`backend` + `orca` + `mailer`）脫敏系統日誌（支援 `?service=` 與 `?level=` 篩選） | 回傳 `401` |

#### B. 傳統 `ADMIN_TOKEN` Bearer 端點
以下端點維持驗證 `Authorization: Bearer <ADMIN_TOKEN>`：

| 方法 | 路徑 | 所在檔案 | 功能說明 | 未設或未帶 Token 時的行為 |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/slicer/profiles` | [`slice.py`](../cloudprint-backend/app/api/v1/slice.py) | **唯讀**列出 `data/profiles/` 目錄下所有已上傳的 `.3mf` 設定檔清單與當前 `active_profile_id`（寫入／切換請使用 `/api/v1/admin/slicer/profiles*`） | 未設回 `503`；未帶回 `401`；帶錯回 `403` |
| `GET` | `/api/v1/printer/queue` | [`printer.py`](../cloudprint-backend/app/api/v1/printer.py) | 查詢目前排隊等待開印的所有訂單佇列 (`status == "queued"`) | 回傳 `401 Unauthorized` |
| `POST` | `/api/v1/printer/dispatch-next` | [`printer.py`](../cloudprint-backend/app/api/v1/printer.py) | 確認機台空閒與 `.3mf` 設定檔一致性後調度下一筆待印訂單開印 | 回傳 `401 Unauthorized` |
| `POST` | `/api/v1/printer/print-local` | [`printer.py`](../cloudprint-backend/app/api/v1/printer.py) | **當 `PAYMENT_PROVIDER` 已啟用（非 `none/mock/direct`）時，非管理員一律回 `403`**。<br>管理員帶 `ADMIN_TOKEN` 呼叫可於機台待機時直接上傳開印；僅在免金流模式下允許訪客進入 `queued`。 | 已開金流且非管理員回 `403` |

---

### 2.2 雙軌認證端點（管理員 `ADMIN_TOKEN` 或 顧客訂單 `X-Order-Token` 擇一）

> **資安強固原則**：所有端點皆不再接受網址 Query 帶 `?token=` 或 `?phone=`，全面改由 Header (`X-Order-Token` / `Authorization`) 或 POST JSON Body 傳遞。

| 方法 | 路徑 | 所在檔案 | 管理員 (`ADMIN_TOKEN`) 權限 | 顧客 (`X-Order-Token`) 權限與生命週期 |
| :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/printer/camera/ticket` | [`printer.py`](../cloudprint-backend/app/api/v1/printer.py) | 隨時可換取 60 秒單次有效的攝影機 WebSocket `ticket` | 僅限訂單**正於機台上實際列印中**（`status == "printing"` 且當前 G-code 檔名與訂單相符，由 `is_order_on_printer()` 驗證）或**完工後 1 分鐘（60 秒）內**（且無他單開印）可換取票券；逾時或同機台開印新單立即主動切斷；`pending_payment` / `queued` 一律回 `403` |
| `GET` | `/api/v1/printer/snapshot` | [`printer.py`](../cloudprint-backend/app/api/v1/printer.py) | 隨時可擷取機台 JPEG 快照（不受顧客畫面暫停影響） | 需帶 `X-Order-Token` Header，放行條件同上（實際列印中或完工後 1 分鐘內；若管理員暫停顧客畫面則回 `503`） |
| `GET` | `/api/v1/printer/stream-info` | [`printer.py`](../cloudprint-backend/app/api/v1/printer.py) | 隨時可查詢串流代理端點 | 需帶 `X-Order-Token` Header，放行條件同上 |
| `WS` | `/api/v1/printer/camera/ws` | [`printer.py`](../cloudprint-backend/app/api/v1/printer.py) & [`camera.py`](../cloudprint-backend/app/services/printer/camera.py) | 可憑 `Authorization` Header 或一次性 `?ticket=` 連線觀看 | 顧客必須先呼叫 `POST /camera/ticket` 取得 60 秒單次有效的 `?ticket=<ticket>` 才能建立 WebSocket 連線（票券用過即焚） |
| `POST` | `/api/v1/printer/emergency-stop` | [`printer.py`](../cloudprint-backend/app/api/v1/printer.py) | 隨時可觸發 `M112` 緊急停機 | 需帶 `X-Order-Token` Header，且由 `is_order_on_printer()` 嚴格驗證**該訂單必須正在機台上實際列印中（比對 Moonraker 狀態與 G-code 檔名）**。`pending_payment` / `queued` / 已完工訂單嚴禁觸發；觸發成功後狀態更新為 `stopped` |
| `POST` | `/api/v1/orders/lookup` | [`orders.py`](../cloudprint-backend/app/api/v1/orders.py) | 帶 `Authorization` Header 可查詢任意訂單 | 顧客透過 JSON Body `{"order_id": "...", "phone": "...", "token": "..."}` 或 `X-Order-Token` Header 查詢訂單（未通過驗證統一回 `404` 防枚舉） |
| `GET` | `/api/v1/orders/{identifier}` | [`orders.py`](../cloudprint-backend/app/api/v1/orders.py) | 帶 `Authorization` Header 可直接以 `order_id` 查詢任意訂單 | 顧客需帶 `X-Order-Token` Header（或 `{identifier}` 本身傳入 `access_token`），不接受 URL Query 參數 |
| `GET` | `/api/v1/orders/{identifier}/stream` | [`orders.py`](../cloudprint-backend/app/api/v1/orders.py) | 帶 `Authorization` Header 可訂閱任意訂單 SSE | 顧客需帶 `X-Order-Token` Header 訂閱單筆訂單狀態即時變更 SSE 串流（例如 `pending_payment` 轉 `queued` 即時更新頁面），資料皆經過脫敏處理 |
| `POST` | `/api/v1/orders/{order_id}/feedback` | [`orders.py`](../cloudprint-backend/app/api/v1/orders.py) | 帶 `Authorization` Header 可代填 | 需帶 `X-Order-Token` 或手機驗證；限 `completed` / `shipped` 訂單填寫成品回饋（文字／標籤，同步通知客服信箱與 Telegram） |
| `PUT` | `/api/v1/orders/{order_id}/shipping` | [`orders.py`](../cloudprint-backend/app/api/v1/orders.py) | 帶 `Authorization` Header 可代改 | 需帶 `X-Order-Token` 或手機驗證；限未出貨／未取消訂單更正取件門市與收件資訊（同步推播提醒管理員） |
| `POST` | `/api/v1/commerce/orders/{order_id}/repay` | [`commerce/router.py`](../cloudprint-backend/app/commerce/router.py) | 帶 `Authorization: Bearer <ADMIN_TOKEN>`（與 `X-CloudPrint-Client: 1`）可替待付款/失敗訂單重開收銀台 | 需帶 `X-CloudPrint-Client: 1` 與 `X-Order-Token`（常數時間比對）；僅限 `pending_payment` / `payment_failed` 且尚未付款訂單（已付款回 `409`，無效權杖統一回 `404`），重開時產生新 `MerchantTradeNo` 並保留 `trade_attempts` |

---

### 2.3 前台公開與金流／物流端點

#### A. 前台公開端點（免 `ADMIN_TOKEN`，所有 `POST` 強制要求 `X-CloudPrint-Client: 1`）

| 方法 | 路徑 | 所在檔案 | 說明與防護機制 |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | [`main.py`](../cloudprint-backend/app/main.py) | 伺服器健康檢查 |
| `GET` | `/api/v1/commerce/config` | [`commerce/router.py`](../cloudprint-backend/app/commerce/router.py) | 回傳當前啟用之 `payment_provider` 與 `logistics_provider` 名稱 |
| `POST` | `/api/v1/commerce/checkout` | [`commerce/router.py`](../cloudprint-backend/app/commerce/router.py) | 統一結帳入口（驗證 G-code 安全性、伺服器計價、優惠碼、合併未出貨訂單免運）。未啟用金流時直接建立 `queued`；啟用金流時建立 `pending_payment` 並回傳金流收銀台 POST 表單（含 `ReturnURL` 與 `ClientBackURL`） |
| `POST` | `/api/v1/commerce/validate-coupon` | [`commerce/router.py`](../cloudprint-backend/app/commerce/router.py) | 驗證優惠碼與折抵金額 |
| `POST` | `/api/v1/commerce/combine/validate` | [`commerce/router.py`](../cloudprint-backend/app/commerce/router.py) | 驗證既有訂單是否同手機門號、已付款且尚未出貨（`queued`/`printing`/`completed`），通過後回傳主單門市並於結帳時免運 |
| `POST` | `/api/v1/commerce/logistics/map` | [`commerce/router.py`](../cloudprint-backend/app/commerce/router.py) | 產生 7-11 C2C 超商電子地圖選店跳轉表單（未啟用物流外掛時回傳 `mock`） |
| `POST` | `/api/v1/slice-estimate` | [`slice.py`](../cloudprint-backend/app/api/v1/slice.py) | 前台上傳 `.stl` / `.3mf` 切片試算。支援 `material_key` 依尺寸與閒置負載自動選機，或指定啟用機台已綁定之 `printer_id`/`profile_id`（拒絕未啟用機台／未授權設定檔），並限制每 IP 每分鐘 5 次、每小時 15 次及單一解析並行 (`Semaphore(1)`) |
| `GET` | `/api/v1/gcode/{job_id}` | [`slice.py`](../cloudprint-backend/app/api/v1/slice.py) | 依嚴格 12 碼 hex `job_id` 下載 G-code 供前端 3D 預覽 |
| `POST` | `/api/v1/contact` | [`contact.py`](../cloudprint-backend/app/api/v1/contact.py) | 聯絡我們表單（內建 Honeypot 蜜罐欄位與單 IP 每分鐘 2 次／每小時 5 次限流，寄送至客服信箱並推播 Telegram） |
| `POST` | `/api/v1/printables/resolve` | [`printables.py`](../cloudprint-backend/app/api/v1/printables.py) | 解析 Printables 模型網址與檔案清單 |
| `POST` | `/api/v1/printables/stl` | [`printables.py`](../cloudprint-backend/app/api/v1/printables.py) | 下載 Printables STL（限制單一並行下載 `Semaphore(1)` 與每 IP 每 60 秒最多 3 次） |
| `GET` | `/api/v1/printer/telemetry` | [`printer.py`](../cloudprint-backend/app/api/v1/printer.py) | 機台溫度與進度單次遙測（已遮蔽內網 IP、本機路徑與敏感檔名） |
| `GET` | `/api/v1/printer/telemetry/stream` | [`printer.py`](../cloudprint-backend/app/api/v1/printer.py) | 機台溫度與進度 SSE 串流（上限 `_MAX_SSE_CONNECTIONS = 50` 條並行連線） |

#### B. 外部供應商回呼端點（豁免 `X-CloudPrint-Client`，改以簽章或安全逃脫防護）

| 方法 | 路徑 | 所在檔案 | 說明與防護機制 |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/commerce/webhook/{provider}` | [`commerce/router.py`](../cloudprint-backend/app/commerce/router.py) | 接收金流商 Server-to-Server 付款通知。直接以 UTF-8 解析表單主體後驗證 SHA256 `CheckMacValue`（`secrets.compare_digest`），支援 `CustomField1` 與 `MerchantTradeNo`/`trade_attempts` 反查訂單；核對 `TradeAmt >= expected_total`（不符回 `400 "0|Amount Mismatch"`）、於正式模式過濾 `SimulatePaid=1`，並忽略過期重試單號的失敗回呼，驗證通過方將訂單由 `pending_payment`/`payment_failed` 升級為 `queued` |
| `POST` | `/api/v1/commerce/payment-info/{provider}` | [`commerce/router.py`](../cloudprint-backend/app/commerce/router.py) | 接收離線付款（ATM 虛擬帳號／超商代碼）取號背景回呼，驗證 `CheckMacValue` 後寫入訂單 `payment_info`、即時推播 SSE 並寄送繳費取號通知信 |
| `POST` | `/api/v1/commerce/logistics/map/callback` | [`commerce/router.py`](../cloudprint-backend/app/commerce/router.py) | 接收綠界 7-11 電子地圖門市選取回傳，透過 `json.dumps` + `html.escape` 輸出 `window.opener.postMessage` HTML 回傳門市資料至結帳頁 |

#### C. 獨立微服務內網端點（`cloudprint-mailer` 與 `orca-slicer`，僅限內網各自 Bearer Key）

| 方法 | 路徑 | 所在檔案 | 說明與防護機制 |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | [`mailer/main.py`](../cloudprint-backend/mailer/main.py) | 供 Docker healthcheck 使用，僅回傳非機密狀態（`provider`、`provider_configured`、`api_key_configured`） |
| `POST` | `/send/payment-info` · `/send/order-confirmed` · `/send/admin-new-order` · `/send/order-printing` · `/send/order-completed` · `/send/order-shipped` · `/send/contact-inquiry` · `/send/order-feedback` | [`mailer/main.py`](../cloudprint-backend/mailer/main.py) | 需帶 `Authorization: Bearer <MAILER_API_KEY>`（未設回 `503`、未帶回 `401`、帶錯回 `403`）；全純 JSON 請求，驗證信箱防 Header Injection 並對 HTML 樣板全面 `html.escape` |
| `POST` | `/send/test` | [`mailer/main.py`](../cloudprint-backend/mailer/main.py) | 同上；供管理後台發送連線測試信 |
| `GET/POST` | `/logs` · `/logs/stream` · `/logs/clear` | [`mailer/main.py`](../cloudprint-backend/mailer/main.py) & [`orca/main.py`](../cloudprint-backend/orca/main.py) | 各自驗證 `MAILER_API_KEY` / `ORCA_API_KEY`，供主後端跨容器／跨主機即時匯流與清空脫敏日誌至 `/admin` |

#### D. 外部品牌 Partner 內網整合端點 (`/api/v1/internal/partner/*`，僅限內網 `Authorization: Bearer <PARTNER_API_KEY>`)

> **邊緣阻擋**：Cloudflare Worker ([`worker.js`](../cloudprint-frontend/worker.js)) 於公網層對 `/api/v1/internal/*` 與 `/api/v1/commerce/internal/*` 一律回傳 `404`，避免內部閘道自公網被探測；內網呼叫須通過 `PARTNER_API_KEY`（未設回 `503`、未帶回 `401`、帶錯回 `403`）與 `PARTNER_APPS_JSON` 白名單驗證（未註冊 `app_id` 回 `400`）。

| 方法 | 路徑 | 所在檔案 | 說明與防護機制 |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/internal/partner/logistics/map` | [`partner.py`](../cloudprint-backend/app/api/v1/partner.py) | 簽發含 12 碼 `ExtraData` Session 的綠界 7-11 電子地圖表單，選店後精準 `postMessage` 至白名單 `allowed_origin` |
| `POST` | `/api/v1/internal/partner/checkout` | [`partner.py`](../cloudprint-backend/app/api/v1/partner.py) | `multipart/form-data`（`payload` + 選填 `gcode_file` / `source_3mf`）；驗證 `tracking_url` 網域須吻合 `allowed_origin` 防開放重導向、以 `(source_app, external_order_id)` 保證冪等並自動解析 `printer_id` |
| `POST` | `/api/v1/internal/partner/orders/{identifier}/repay` | [`partner.py`](../cloudprint-backend/app/api/v1/partner.py) | 針對待付款／付款失敗的 Partner 訂單重新產生新 `MerchantTradeNo` 付款表單（已付款回 `409`） |
| `GET` | `/api/v1/internal/partner/orders/{identifier}` | [`partner.py`](../cloudprint-backend/app/api/v1/partner.py) | 查詢單一權威訂單最新狀態、`printer_id`、`printer_driver` 與是否附帶 `.3mf` |
| `POST` | `/api/v1/internal/slice-stats/record` | [`slice.py`](../cloudprint-backend/app/api/v1/slice.py) | 僅供 Cloudflare Worker 背景上報邊緣切片／快取命中統計（驗證 `Authorization: Bearer <ORCA_API_KEY>`，公網已被 Worker `404` 阻擋） |

---

## 三、設定與維運常見問答

### Q1：`ADMIN_TOKEN` 和 Cloudflare Zero Trust Access 各自的用途是什麼？已經有 Zero Trust 還需要設 `ADMIN_TOKEN` 嗎？
- **雙軌設計，線上走 Zero Trust 時 `ADMIN_TOKEN` 是選填**：
  - 當你在瀏覽器打開 `/admin` 時，Cloudflare Zero Trust 會先完成身分驗證並自動在請求注入 `Cf-Access-Jwt-Assertion` 標頭，後端 `require_admin` 驗證 RS256/ES256 簽章、`AUD` 與 `CF_ACCESS_ALLOWED_EMAILS` 白名單後直接放行，因此前端會直接進入管理介面、不會跳出 `ADMIN_TOKEN` 輸入框。
  - **正式機若只透過 Zero Trust 登入 `/admin`**：完全可以把 `.env` 裡的 `ADMIN_TOKEN` **留空移除**（少一組靜態長效金鑰、進一步縮小攻擊面）。
  - **什麼情況需要保留 `ADMIN_TOKEN`**：本機開發 (`localhost`)、不經 Cloudflare 的腳本／`curl` 自動化呼叫（包含傳統端點 `/api/v1/slicer/profiles`、`/api/v1/printer/queue`、`/api/v1/printer/dispatch-next`），或 Zero Trust 故障時的應急備援入口。若日後遷移出 Cloudflare，只需改用 `ADMIN_TOKEN` 即可獨立運作，不會被廠商鎖定。

### Q2：我在後端 `.env` 新增或修改了 `ADMIN_TOKEN`，還有哪裡需要加？
- **其他地方（前端 Vue、Cloudflare Worker、OCI `orca`）都不需要加！**
- 原因：
  1. `ADMIN_TOKEN` 是管理員私密金鑰，絕不能寫入前端打包程式或 Worker 環境變數以免外洩。
  2. Cloudflare Worker（[`worker/proxy.js`](../cloudprint-frontend/worker/proxy.js)）會自動透傳請求中的 `Authorization` 與 Cloudflare Access 相關標頭至主後端。
  3. 只需在主後端（OCI 或樹莓派／本機）的 `cloudprint-backend/.env` 設定 `ADMIN_TOKEN` 並重啟服務即可。

### Q3：如果後端 `.env` 忘記設 `ADMIN_TOKEN`（留空）且未設定 Zero Trust 會怎樣？
- **一般顧客前台購物完全不受影響**：上傳模型、切片報價、7-11 選店、綠界結帳與追蹤自己的訂單皆正常。
- **管理員端點預設安全關閉 (Fail-Closed)**：所有需要管理權限的端點會直接回傳 `503` 或 `401` 拒絕執行，絕不會因為沒設密碼就變成公開免驗證。

### Q4：列印機 IP 與認證憑證現在要寫在 `.env` 還是 `/admin` 後台？
- **全面統一於 `/admin` →「🖨️ 印表機群組管理」新增與維護**：後端已移除 `.env` 的 `MOONRAKER_HOST` / `WEBCAM_*` 設定，所有機台連線位址、鏡頭網址、綁定 `.3mf` Profile 與驅動選項均寫入 `data/runtime_config.json`（權限 `0600`）並熱重載連線池，免改 `.env` 也免重啟容器。
- **憑證兩種選擇**：每台機台可選擇「共用 `.env` 全域 `MOONRAKER_API_KEY` / `CF_ACCESS_*`」，或改填「此機台獨立憑證」（唯寫遮罩儲存，API 永不回傳明文）。

### Q5：如何在瀏覽器 Console 快速以管理員身分呼叫 API？

```javascript
// 1. 瀏覽器新分頁查看機台即時快照
fetch('/api/v1/printer/snapshot', {
  headers: { Authorization: 'Bearer 你的ADMIN_TOKEN' }
}).then(r => r.blob()).then(b => window.open(URL.createObjectURL(b)))

// 2. 查看目前所有已安裝的 .3mf 切片設定檔（唯讀）
fetch('/api/v1/slicer/profiles', {
  headers: { Authorization: 'Bearer 你的ADMIN_TOKEN' }
}).then(r => r.json()).then(console.table)

// 3. 查看管理後台所有訂單與機台狀態
fetch('/api/v1/admin/orders', {
  headers: { Authorization: 'Bearer 你的ADMIN_TOKEN' }
}).then(r => r.json()).then(console.log)

// 4. 調度開印佇列中的下一筆訂單（亦可直接在 /admin 介面點選）
fetch('/api/v1/admin/printer/dispatch', {
  method: 'POST',
  headers: {
    'Content-Type': 'application/json',
    'X-CloudPrint-Client': '1',
    'Authorization': 'Bearer 你的ADMIN_TOKEN'
  },
  body: JSON.stringify({})
}).then(r => r.json()).then(console.log)
```
