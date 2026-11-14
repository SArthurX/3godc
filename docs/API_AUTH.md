# CloudPrint — API 權限總覽與 `ADMIN_TOKEN` 管理手冊

> **文件定位**：本文件依據最新資安加固後之程式碼，完整整理全系統所有 API 端點之認證方式、`ADMIN_TOKEN` 的使用範圍、攝影機一次性票券 (`ticket`) 與急停之訂單 `access_token` 生命週期，以及金鑰設定指南。

---

## 一、全系統金鑰與憑證種類一覽

| 金鑰 / 憑證名稱 | 設定 / 產生位置 | 傳遞方式（嚴禁放入 URL Query） | 用途說明 |
| :--- | :--- | :--- | :--- |
| **`ADMIN_TOKEN`** | OCI／樹莓派／本地後端 `cloudprint-backend/.env` | `Authorization: Bearer <ADMIN_TOKEN>` | **最高管理員金鑰**。用於查看 `.3mf` 切片設定檔清單、查看排隊佇列、調度訂單開印、直接啟動列印、隨時查看攝影機與查詢任意訂單。**不需**設在前端或 Cloudflare Worker。 |
| **`access_token`** | 顧客下單時由後端自動產生（192-bit `token_urlsafe(24)`） | `X-Order-Token: <access_token>` 或 `POST /orders/lookup` Body（前端網址僅放 `#token=...` Fragment） | **顧客單筆訂單專屬憑證**。用於查詢訂單進度、換取攝影機 WebSocket 一次性連線票券 (`ticket`)，以及在自身訂單實際於機台列印期間觸發緊急停止。 |
| **`camera ticket`** | 呼叫 `POST /api/v1/printer/camera/ticket` 動態簽發 | `ws://.../api/v1/printer/camera/ws?ticket=<ticket>` | **攝影機 WebSocket 一次性連線票券**。60 秒內有效且單次消費即銷毀 (`_consume_camera_ticket`)，解決瀏覽器 WebSocket 無法自訂 Header 的問題，同時避免 `access_token` 暴露於網址 Log。 |
| **`ORCA_API_KEY`** | OCI `.env` + Cloudflare Worker Secret (`npx wrangler secret put ORCA_API_KEY`) | `Authorization: Bearer <ORCA_API_KEY>` | **雲端切片微服務內部通訊金鑰**。OCI `orca-slicer` 強制要求設定此金鑰，防止外部路人直接打免費切片算力。因 `wrangler.json` 設有 `"keep_vars": true`，Worker 端只需設定一次即永久保留。 |
| **`MOONRAKER_API_KEY`** | OCI 後端 `.env` + 印表機 Moonraker (`/access/api_key`) | `X-Api-Key: <MOONRAKER_API_KEY>` | **Moonraker 跨網控制金鑰**。當 OCI 主後端透過 Cloudflare Tunnel (`moonraker.quantumiceball.com`) 跨網連回家中印表機時，因帶有外網 `X-Forwarded-For` 標頭，需附帶此金鑰通過 Moonraker 授權校驗。 |
| **`CF_ACCESS_CLIENT_ID`<br>`CF_ACCESS_CLIENT_SECRET`** | OCI 後端 `.env` + Cloudflare Zero Trust -> Service Auth | `CF-Access-Client-Id`<br>`CF-Access-Client-Secret` | **Cloudflare Zero Trust 機器通行證 (Service Token)**。用於鎖定家中暴露的硬體通道（`moonraker.quantumiceball.com` 與 `webcam.quantumiceball.com`），阻擋一切外網路人存取，僅放行持有此 Token 的 OCI 主後端。 |
| **`CF_TUNNEL_TOKEN`** | OCI 後端 `.env` + Cloudflare Zero Trust -> Tunnels | 容器啟動參數 `--token` | **Cloudflare Named Tunnel 連線權杖**。供 `cloudprint-tunnel` 容器主動建立加密通道，將 `api.quantumiceball.com` 與 `orca.quantumiceball.com` 路由至 OCI 內部容器 (`backend:8000` / `orca:8000`)，主機完全免開防火牆 Port。 |
| **`GITHUB_WEBHOOK_SECRET`** | 樹莓派 Webhook 服務 + GitHub Repo Settings | `X-Hub-Signature-256` (HMAC-SHA256) | **自動部署簽章金鑰**。驗證 `git push` 自動部署的 HMAC-SHA256 簽章（OCI 端則改用免開 Port 的 GitHub Actions Self-Hosted Runner）。 |

---

## 二、需要用到 `ADMIN_TOKEN` 的所有 API 端點

傳遞方式統一為 HTTP Header（常數時間比對 `secrets.compare_digest`）：
```http
Authorization: Bearer <ADMIN_TOKEN>
```

### 2.1 僅限管理員端點（無 `ADMIN_TOKEN` 一律拒絕或降級為排隊）

| 方法 | 路徑 | 所在檔案 | 功能說明 | 未設或未帶 Token 時的行為 |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/slicer/profiles` | [`slice.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/slice.py#L409-L423) | **唯讀**列出 `orca/profiles/` 目錄下所有已安裝的 `.3mf` 設定檔清單與當前 `active_profile_id`（已移除動態上傳/切換/刪除端點，統一由版控部署管理） | 未設回 `503`；未帶回 `401`；帶錯回 `403` |
| `GET` | `/api/v1/printer/queue` | [`printer.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L816-L856) | 查詢目前排隊等待開印的所有訂單佇列 (`status == "queued"`) | 回傳 `401 Unauthorized` |
| `POST` | `/api/v1/printer/dispatch-next` | [`printer.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L672-L813) | 在互斥鎖 (`_print_lock`) 保護下，確認機台空閒並調度下一筆待印訂單上傳 Moonraker 啟動列印 | 回傳 `401 Unauthorized` |
| `POST` | `/api/v1/printer/print-local` | [`printer.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L368-L662) | **一般顧客不帶 Token 呼叫**：僅建立 `queued` 排隊訂單，不驅動硬體。<br>**帶 `ADMIN_TOKEN` 呼叫**：確認機台處於待機狀態後，直接上傳 G-code 並立即啟動列印 (`status = "printing"`)。 | 不帶 Token 時自動進入 `queued` 排隊佇列 |

---

### 2.2 雙軌認證端點（管理員 `ADMIN_TOKEN` 或 顧客訂單 `X-Order-Token` 擇一）

> **資安強固原則**：所有端點皆不再接受網址 Query 帶 `?token=` 或 `?phone=`，全面改由 Header (`X-Order-Token` / `Authorization`) 或 POST JSON Body 傳遞。

| 方法 | 路徑 | 所在檔案 | 管理員 (`ADMIN_TOKEN`) 權限 | 顧客 (`X-Order-Token`) 權限與生命週期 |
| :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/printer/camera/ticket` | [`printer.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L250-L265) | 隨時可換取 60 秒單次有效的攝影機 WebSocket `ticket` | 僅限訂單**正於機台上實際列印中**（`status == "printing"` 且機台當前 G-code 檔名與訂單相符，由 [`is_order_on_printer()`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L165-L174) 驗證）或**完工後 30 分鐘內** (`finished_at` 30m 內) 可換取票券；排隊中 (`queued`) 不可提前觀看 |
| `GET` | `/api/v1/printer/snapshot` | [`printer.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L268-L294) | 隨時可擷取機台 JPEG 快照 | 需帶 `X-Order-Token` Header，放行條件同上（實際列印中或完工後 30 分鐘內） |
| `GET` | `/api/v1/printer/stream-info` | [`printer.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L300-L323) | 隨時可查詢串流代理端點 | 需帶 `X-Order-Token` Header，放行條件同上 |
| `WS` | `/api/v1/printer/camera/ws` | [`printer.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L329-L345) & [`camera.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/services/camera.py) | 可憑 `Authorization` Header 或一次性 `?ticket=` 連線觀看 | 顧客必須先呼叫 `POST /camera/ticket` 取得 60 秒單次有效的 `?ticket=<ticket>` 才能建立 WebSocket 連線（票券用過即焚） |
| `POST` | `/api/v1/printer/emergency-stop` | [`printer.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L866-L922) | 隨時可觸發 `M112` 緊急停機 | 需帶 `X-Order-Token` Header，且由 [`is_order_on_printer()`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L165-L174) 嚴格驗證**該訂單必須正在機台上實際列印中（比對 Moonraker 狀態與 G-code 檔名）**。排隊中 (`queued`) 或已完工訂單嚴禁觸發；觸發成功後該訂單狀態立即更新為 `stopped` |
| `POST` | `/api/v1/orders/lookup` | [`orders.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/orders.py#L153-L168) | 帶 `Authorization` Header 可查詢任意訂單 | 顧客透過 JSON Body `{"order_id": "...", "phone": "...", "token": "..."}` 或 `X-Order-Token` Header 查詢訂單（未通過驗證統一回 `404` 防枚舉） |
| `GET` | `/api/v1/orders/{identifier}` | [`orders.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/orders.py#L171-L186) | 帶 `Authorization` Header 可直接以 `order_id` 查詢任意訂單 | 顧客需帶 `X-Order-Token` Header（或 `{identifier}` 本身傳入 `access_token`），不接受 URL Query 參數 |

---

### 2.3 前台公開端點（免 `ADMIN_TOKEN`，所有 `POST` 強制要求 `X-CloudPrint-Client: 1`）

| 方法 | 路徑 | 所在檔案 | 說明與防護機制 |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | [`main.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/main.py#L175-L182) | 伺服器健康檢查 |
| `POST` | `/api/v1/slice-estimate` | [`slice.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/slice.py#L122-L377) | 前台上傳 `.stl` / `.3mf` 切片試算。強制使用後台預設 `active_profile_id`（不接受客戶端傳入 `profile_id` 或設定檔 JSON），並限制每 IP 每分鐘 5 次、每小時 15 次及單一解析並行 (`Semaphore(1)`) |
| `GET` | `/api/v1/gcode/{job_id}` | [`slice.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/slice.py#L391-L403) | 依嚴格 12 碼 hex `job_id` 下載 G-code 供前端 3D 預覽 |
| `POST` | `/api/v1/printables/resolve` | [`printables.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printables.py#L97-L117) | 解析 Printables 模型網址與檔案清單 |
| `POST` | `/api/v1/printables/stl` | [`printables.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printables.py#L120-L140) | 下載 Printables STL（已由 `GET` 改為 `POST`，限制單一並行下載 `Semaphore(1)` 與每 IP 每 60 秒最多 3 次） |
| `GET` | `/api/v1/printer/telemetry` | [`printer.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L97-L110) | 機台溫度與進度單次遙測（已遮蔽內網 IP、本機路徑與敏感檔名） |
| `GET` | `/api/v1/printer/telemetry/stream` | [`printer.py`](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py#L116-L159) | 機台溫度與進度 SSE 串流（上限 10 條並行連線） |

---

## 三、設定與維運常見問答

### Q1：我在後端 `.env` 新增或修改了 `ADMIN_TOKEN`，還有哪裡需要加？
- **其他地方（前端 Vue、Cloudflare Worker、Cloud Run `orca`）都不需要加！**
- 原因：
  1. `ADMIN_TOKEN` 是管理員私密金鑰，絕不能放進前端程式碼以免外洩。
  2. Cloudflare Worker（[`worker/proxy.js`](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/worker/proxy.js)）會自動透傳請求中的 `Authorization` Header 到樹莓派後端。
  3. 你只需在樹莓派（或本機）的 `cloudprint-backend/.env` 設定 `ADMIN_TOKEN=你的高強度金鑰` 並重啟後端服務即可。

### Q2：如果後端 `.env` 忘記設 `ADMIN_TOKEN`（留空）會怎樣？
- **一般顧客前台購物完全不受影響**：上傳模型、使用預設 `ke.3mf` 切片、下單排隊、觀看自己的列印直播皆正常。
- **管理員端點預設安全關閉 (Fail-Closed)**：所有需要 `ADMIN_TOKEN` 的管理 API 會直接回傳 `503` 或 `401` 拒絕執行，絕不會因為沒設密碼就變成公開免驗證。

### Q3：如何在瀏覽器 Console 快速以管理員身分呼叫 API？

```javascript
// 1. 瀏覽器新分頁查看機台即時快照
fetch('/api/v1/printer/snapshot', {
  headers: { Authorization: 'Bearer 你的ADMIN_TOKEN' }
}).then(r => r.blob()).then(b => window.open(URL.createObjectURL(b)))

// 2. 查看目前所有已安裝的 .3mf 切片設定檔（唯讀）
fetch('/api/v1/slicer/profiles', {
  headers: { Authorization: 'Bearer 你的ADMIN_TOKEN' }
}).then(r => r.json()).then(console.table)

// 3. 查看目前排隊待印的訂單佇列
fetch('/api/v1/printer/queue', {
  headers: { Authorization: 'Bearer 你的ADMIN_TOKEN' }
}).then(r => r.json()).then(console.log)

// 4. 調度開印佇列中的下一筆訂單
fetch('/api/v1/printer/dispatch-next', {
  method: 'POST',
  headers: {
    'Content-Type': 'application/json',
    'X-CloudPrint-Client': '1',
    'Authorization': 'Bearer 你的ADMIN_TOKEN'
  },
  body: JSON.stringify({})
}).then(r => r.json()).then(console.log)
```
