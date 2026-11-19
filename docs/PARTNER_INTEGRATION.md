# CloudPrint — 外掛品牌服務整合手冊 (Partner Integration Guide)

> **文件定位**：本文件為「外部獨立品牌業務站（Partner Apps）」串接 CloudPrint 底座的完整技術規格與上線指南。
> 適用對象：欲在不修改 CloudPrint 核心程式碼的前提下，於同機內網掛載新品牌網站（例如客製地形模型站、鍵帽工坊、桌遊微縮模型站、文創選物站等），並複用 CloudPrint 的**多色切片、綠界金流、7-11 電子地圖、多機台工坊排程與多品牌 Email 通知**的開發者。
>
> 相關文件：系統架構見 [VISION.md](./VISION.md)、核心流程見 [WORKFLOW.md](./WORKFLOW.md)、金鑰與權限總表見 [API_AUTH.md](./API_AUTH.md)。

---

## 一、架構定位與分工原則

CloudPrint 採「**共享製造與商業底座 + 可插拔外部品牌前台**」設計。各外掛品牌保有獨立的程式碼倉庫（可私有閉源）、獨立網域、專屬視覺與定價邏輯；重複且繁瑣的商業與硬體基礎設施由 CloudPrint 統一承擔：

| 層級 | 外掛品牌服務（Partner App）負責 | CloudPrint (`3godc`) 共享底座負責 |
| :--- | :--- | :--- |
| **前台與網域** | 品牌形象網站、領域專屬 3D 預覽／參數化生成 UI、自訂結帳與追蹤頁面 | 通用 3D 代印前台與統一工坊後台 `/admin` |
| **業務與定價** | 私有建模演算法、產品方案分級、品牌毛利公式與前端報價體驗 | 無頭切片運算 (`orca-slicer`) 提供真實總克重、多槽克重與預估工時 |
| **金流與物流** | 呼叫內網 API 取得 7-11 地圖與收銀台表單，並接收 HMAC 狀態回呼 | 綠界 AioCheckOut V5 結帳／重付／Webhook 驗章／對帳、7-11 C2C 電子地圖跨網域回傳 |
| **製造與履約** | 隨單附帶 `.3mf`（多色）或 `.gcode`（單色）及產品元資料 | 單一權威訂單帳本、多印表機驅動路由（Klipper 自動派工 / Manual `.3mf` 下載）、多品牌通知信 |

### 支援兩種金流分工模式
1. **模式 A — 委託 CloudPrint 統一收款（推薦，預設 `skip_payment: false`）**：
   - 品牌站無需另申請綠界帳號、免實作 `CheckMacValue` 與防漏單對帳。
   - 顧客在品牌站填完收件資料與 7-11 門市後，直接同頁跳轉綠界收銀台，付款完成後由 `ClientBackURL` **直接導回該品牌的訂單追蹤頁**，全程不跳去 CloudPrint 主站。
2. **模式 B — 品牌站自收款，純推送工坊製造（`skip_payment: true`）**：
   - 若該品牌走自有金流（如 Stripe、LINE Pay、Shopify 等），可於收款完成後帶 `skip_payment: true` 推入 CloudPrint 直接建立已付款 `queued` 工單。

---

## 二、網路拓撲與端到端流程

所有外掛服務與 CloudPrint 皆掛載於同主機的共用 Docker 網路 **`cloudprint-edge`**。Cloudflare Worker（[`worker.js`](../cloudprint-frontend/worker.js)）已在公網邊緣層對 `/api/v1/internal/*` 與 `/api/v1/commerce/internal/*` 直接回傳 **`404`**，確保 Partner 介面僅能由內網存取。

```mermaid
flowchart TD
    subgraph Brands ["外掛品牌業務站（各自獨立倉庫 / 網域 / 定價）"]
        B1_FE["品牌 A 前台\nbrand-a.example.com"] --> B1_BE["brand-a-service\n(Docker: cloudprint-edge)"]
        B2_FE["品牌 B 前台\nbrand-b.example.com"] --> B2_BE["brand-b-service\n(Docker: cloudprint-edge)"]
    end

    subgraph Core ["CloudPrint 共享底座 (Docker Network: cloudprint-edge)"]
        Orca["orca-slicer :8000\n多色 preserve_3mf 切片"]
        CP_BE["cloudprint-backend :8000\n/api/v1/internal/partner/*\n金流 · 地圖 · 多機台工坊 /admin"]
        Mailer["cloudprint-mailer :8000\n多品牌確認信 / 完工信"]
    end

    subgraph External ["外部服務與工坊硬體"]
        ECPay["綠界 ECPay\nAioCheckOut V5 & 7-11 電子地圖"]
        Klipper["Klipper / Moonraker 機台\n遠端自動派工 · 遙測 · 縮時"]
        Manual["手動履約機台 (例：Bambu AMS)\n/admin 下載 .3mf · 手動標記"]
    end

    B1_BE & B2_BE -->|"Bearer ORCA_API_KEY\nPOST /slice"| Orca
    B1_BE & B2_BE -->|"Bearer PARTNER_API_KEY\n/logistics/map · /checkout · /repay · /orders"| CP_BE
    CP_BE <-->|"正式收銀台 & Webhook"| ECPay
    CP_BE -.->|"HMAC-SHA256 狀態回呼\nX-Partner-Signature"| B1_BE & B2_BE
    CP_BE -->|"多品牌信 (brand_name)"| Mailer
    CP_BE --> Klipper & Manual
```

### 單筆訂單端到端時序（模式 A）

```mermaid
sequenceDiagram
    autonumber
    actor Customer as 顧客 Browser
    participant B_FE as 外掛品牌前端
    participant B_BE as 外掛品牌後端
    participant Orca as orca-slicer (內網)
    participant CP as cloudprint-backend (內網)
    participant ECPay as 綠界 ECPay

    Note over Customer,Orca: 1. 模型生成與多色切片報價
    Customer->>B_FE: 客製參數 / 生成模型
    B_FE->>B_BE: 請求精準報價
    B_BE->>Orca: POST /slice (profile_id, preserve_3mf=true)
    Orca-->>B_BE: model_weight_g, per_slot_weights_g, estimated_print_time_sec
    B_BE-->>B_FE: 依品牌公式回傳鎖定報價

    Note over Customer,ECPay: 2. 跨網域 7-11 電子地圖選店
    Customer->>B_FE: 點擊「選擇 7-11 門市」
    B_FE->>B_BE: 請求電子地圖表單
    B_BE->>CP: POST /api/v1/internal/partner/logistics/map (app_id)
    CP-->>B_BE: 綠界地圖表單 (含 12 碼 ExtraData Session)
    B_BE-->>B_FE: 彈窗 POST 開啟綠界 7-11 地圖
    ECPay->>CP: POST /api/v1/commerce/logistics/map/callback
    CP-->>B_FE: 精準 postMessage 至 allowed_origin 並自動關窗

    Note over Customer,ECPay: 3. 結帳建立工單與刷卡
    Customer->>B_FE: 填寫收件人並送出結帳
    B_FE->>B_BE: 送出訂單
    B_BE->>CP: POST /api/v1/internal/partner/checkout (multipart: payload + source_3mf / gcode_file)
    CP-->>B_BE: order_id, printer_id, checkout_url, form_fields
    B_BE-->>B_FE: 同頁 _self POST 跳轉綠界刷卡

    Note over ECPay,B_BE: 4. 付款入帳、回呼同步與工坊製造
    ECPay->>CP: POST /api/v1/commerce/webhook/ecpay
    CP->>CP: 驗 CheckMacValue + 驗金額 → 狀態升級為 queued
    CP-->>ECPay: 1|OK
    CP->>B_BE: 非同步 POST callback_url (HMAC-SHA256 簽章)
    CP->>CP: 寄送品牌專屬「訂單確認信」
    ECPay-->>B_FE: ClientBackURL 導回品牌追蹤頁
    Note over CP,B_BE: 工坊於 /admin 印製完工 → 寄品牌完工信 + 再次 HMAC 回呼品牌站
```

---

## 三、新增外掛品牌的 4 步驟上線清單

每接入一個新品牌（以下以 `mybrand` 為例），只需依序完成以下 4 步，**完全不需修改 CloudPrint 程式碼**：

### Step 1：加入共用 Docker 網路
在該品牌後端的 `docker-compose.yml` 中掛入外部網路 `cloudprint-edge`：
```yaml
services:
  mybrand-api:
    networks:
      - cloudprint-edge
    environment:
      - ORCA_SLICER_URL=http://orca-slicer:8000
      - ORCA_API_KEY=${ORCA_API_KEY}
      - CLOUDPRINT_PARTNER_URL=http://cloudprint-backend:8000/api/v1/internal/partner
      - PARTNER_API_KEY=${PARTNER_API_KEY}
      - PARTNER_WEBHOOK_SECRET=${PARTNER_WEBHOOK_SECRET}
      - PARTNER_APP_ID=mybrand

networks:
  cloudprint-edge:
    external: true
```

### Step 2：在 CloudPrint `.env` 註冊品牌白名單
編輯 `cloudprint-backend/.env`，於 `PARTNER_APPS_JSON`（單行 JSON）新增一組鍵值即可同時並存多個品牌：
```dotenv
PARTNER_API_KEY=<與各品牌後端共用的高強度隨機 Bearer 金鑰>
PARTNER_WEBHOOK_SECRET=<用於 HMAC-SHA256 回呼驗章的高強度隨機金鑰>

# 可同時註冊多個品牌（key 即 app_id / source_app，一律小寫）
PARTNER_APPS_JSON={"totrail":{"allowed_origin":"https://totrail.example.com","fallback_checkout_url":"https://totrail.example.com/checkout","callback_url":"http://topo-service:8001/api/v1/topo/internal/pay-callback"},"mybrand":{"allowed_origin":"https://shop.mybrand.com","fallback_checkout_url":"https://shop.mybrand.com/checkout","callback_url":"http://mybrand-api:8002/internal/cloudprint-webhook"}}
```
> 欄位說明：
> - `allowed_origin`（必填）：該品牌前端的精準 Origin（`scheme://host`）。同時用於 **7-11 電子地圖 `postMessage` 目標網域** 與 **結帳 `tracking_url` 防開放重導向白名單**。
> - `fallback_checkout_url`（建議）：當行動裝置遺失 `window.opener` 時，選店完成頁自動導回的結帳頁網址。
> - `callback_url`（選填）：接收付款與工坊狀態變更通知的內網 Webhook URL。

### Step 3：於 `/admin` 設定切片 Profile 與目標列印機
1. 前往 CloudPrint `/admin` → **「3MF 設定檔與材質」**，上傳該品牌專用的 `.3mf` 切片設定檔（例：`bambu_a1_mini_ams.3mf`），後端會自動同步至 `orca-slicer`。
2. 前往 `/admin` → **「🖨️ 印表機群組管理」**，新增或編輯負責承接的列印機：
   - 自動化 Klipper 機台：選 `driver = "moonraker"`，綁定對應 `profile_ids`。
   - 手動下載履約機台（如多色 Bambu AMS、光固化等）：選 `driver = "manual"`、`artifact_format = "3mf"`、設定 `max_colors`，並綁定對應 `profile_ids` 與 `tags`（如 `bambu_ams`）。

### Step 4：端對端驗收檢查
- [ ] 從外網直接 `curl https://<你的網域>/api/v1/internal/partner/orders/test?app_id=mybrand` 確認回傳 `404`。
- [ ] 從品牌後端內網呼叫 `/logistics/map`，確認選店後能透過 `postMessage` 正確回寫門市至品牌結帳頁。
- [ ] 以綠界測試卡完成一筆結帳，確認 `ClientBackURL` 導回品牌追蹤頁、品牌後端收到合法 `X-Partner-Signature` 回呼、`/admin` 顯示品牌徽章與 `.3mf` 下載按鈕。
- [ ] 重送同一 `(source_app, external_order_id)` 確認冪等回傳同一筆 `order_id` 不重複建單。

---

## 四、共享切片微服務 API（`orca-slicer`）

- **內網位址**：`http://orca-slicer:8000`
- **認證 Header**：`Authorization: Bearer <ORCA_API_KEY>`

### 1. 切片試算：`POST /slice`
`Content-Type: multipart/form-data`

| 欄位 | 類型 | 預設值 | 說明 |
| :--- | :--- | :--- | :--- |
| `file` / `files` | File | 必填 | 模型檔（`.stl` 或 `.3mf`，單檔 ≤ 50 MB，最多 20 件） |
| `profile_id` | string | 選填 | 指定已上傳的 `.3mf` 切片設定檔 ID（強烈建議外掛品牌**一律顯式傳入**，避免受主站切換預設 Profile 影響） |
| `preserve_3mf` | bool | `false` | **受信任內網專用**：設為 `true` 且輸入為 `.3mf` 時，跳過 STL 展平以保留多色分件與 Extruder 槽位，自動關閉 `--arrange 1` 並附加 `--allow-newer-file`（仍執行 ZIP 結構安全與 `post_process` 腳本攔截） |
| `scale` | float | `100.0` | 縮放百分比（`1.0` ~ `1000.0`） |
| `orientation` | string | `original` | `original` \| `ground_largest` \| `algorithm_best` |

**成功回應 (`200 OK`)**：
```json
{
  "job_id": "a1b2c3d4e5f6",
  "model_weight_g": 82.2,
  "per_slot_weights_g": [18.2, 42.5, 15.1, 6.4],
  "estimated_print_time_sec": 8130,
  "estimated_print_time_human": "2 小時 15 分鐘",
  "gcode_filename": "plate_1.gcode",
  "profile_id": "bambu_a1_mini_ams",
  "config_hash": "8f3a1c2d",
  "nozzle_target": 220.0,
  "bed_target": 65.0
}
```
> 單色機台若需把切好的 G-code 取回隨單上送，可呼叫 `GET http://orca-slicer:8000/download/{job_id}`（帶同一組 `ORCA_API_KEY`）。

---

## 五、Partner 內部整合閘道 API（`cloudprint-backend`）

- **內網基底位址**：`http://cloudprint-backend:8000/api/v1/internal/partner`
- **認證 Header**：`Authorization: Bearer <PARTNER_API_KEY>`（無須帶 `X-CloudPrint-Client`）
- **標準認證錯誤碼**：
  - `503`：後端未設定 `PARTNER_API_KEY`（Fail-Closed 關閉）
  - `401`：缺少或格式錯誤的 `Authorization` Header
  - `403`：`PARTNER_API_KEY` 不符
  - `400`：`app_id` / `source_app` 未註冊於 `PARTNER_APPS_JSON`，或 `tracking_url` 網域違反白名單

---

### 5.1 取得 7-11 電子地圖表單：`POST /logistics/map`

**Request (`application/json`)**：
```json
{
  "app_id": "mybrand",
  "sub_type": "UNIMARTC2C",
  "is_collection": "N",
  "device": "0"
}
```
> `device`：`"0"` 為電腦版地圖、`"1"` 為行動版地圖（手機端建議依裝置自動傳 `"1"`）。

**Response (`200 OK`)**：
- 啟用綠界物流時回傳 `{"provider": "ecpay", "action": "form_post", "map_url": "...", "callback_origin": "https://api.example.com", "fields": {..., "ExtraData": "<12碼hex>", "Device": "0|1"}, "app_id": "mybrand"}`。
- 未啟用真實物流時回傳 `{"provider": "mock", "action": "mock", "app_id": "mybrand"}`。

**品牌前端接收選店結果**：
電腦版可彈出新視窗以 POST 送出 `fields` 至 `map_url`；手機端建議直接同頁跳轉（`_self`）並先將表單草稿存進 `sessionStorage`。顧客選好門市後：
- 若存在 `window.opener`：CloudPrint 回呼頁會對 `allowed_origin` 執行 `window.opener.postMessage`（建議比對 `event.origin === callback_origin`）。
- 若無 `window.opener`（例如手機同頁跳轉或內建瀏覽器）：回呼頁會導回 `{fallback_checkout_url}#cvs_store=<encodeURIComponent(JSON)>`，前端載入時解析 URL Hash 並呼叫 `history.replaceState` 清除即可。
```js
window.addEventListener('message', (event) => {
  if (expectedCallbackOrigin && event.origin !== expectedCallbackOrigin) return
  if (event.data?.type === 'CLOUDPRINT_CVS_STORE_SELECTED') {
    const { storeId, storeName, storeAddress } = event.data.store
    // 更新品牌結帳表單的門市狀態
  }
})
```

---

### 5.2 建立結帳／製造工單：`POST /checkout`

`Content-Type: multipart/form-data`

| Form 欄位 | 類型 | 必填 | 說明 |
| :--- | :--- | :--- | :--- |
| `payload` | string (JSON) | 必填 | 見下方 `PartnerCheckoutPayload` 規格 |
| `source_3mf` | File | 選填 | 原始多色 `.3mf`（上限 100 MB、驗證 ZIP 魔術位元組），存於 `data/fulfillment/{order_id}.3mf` 供 `/admin` 下載 |
| `gcode_file` | File | 選填 | 已切片 `.gcode`（上限 100 MB），經寬容安全黑名單與物理溫限（噴嘴 ≤ 300°C／熱床 ≤ 115°C）檢查後存入 `gcodes/` |

**`payload` JSON 欄位完整定義**：
```json
{
  "source_app": "mybrand",
  "external_order_id": "MB20261120-001",
  "brand_name": "品牌顯示名稱",
  "item_name": "綠界收銀台顯示的商品名稱（≤200字）",
  "tracking_url": "https://shop.mybrand.com/order/MB20261120-001#token=...",
  "profile_id": "bambu_a1_mini_ams",
  "printer_id": "",
  "printer_tag": "bambu_ams",
  "customer": {
    "name": "收件人真實姓名",
    "phone": "0912345678",
    "email": "buyer@example.com"
  },
  "shipping": {
    "method": "7-ELEVEN 店到店門市取貨",
    "storeName": "門市名稱",
    "storeId": "131386",
    "storeAddress": "門市地址",
    "combineNotes": "選填備註"
  },
  "pricing": {
    "weight_g": 82.2,
    "material_cost": 980,
    "shipping_cost": 0,
    "discount": 0,
    "total_price": 980
  },
  "payment": {
    "provider": "external",
    "merchant_trade_no": "",
    "trade_no": ""
  },
  "product_metadata": {
    "sku": "custom-edition-01",
    "print_mode": "ams_4color"
  },
  "skip_payment": false,
  "send_confirmation_email": true
}
```

**關鍵路由與防護行為**：
- **機台自動歸屬優先順序**：`printer_id`（明確指定） → 機台綁定之 `profile_ids` 包含 `profile_id` → 機台 `tags` 或 `driver` 匹配 `printer_tag` → 系統預設機台。
- **冪等性保護**：以 `(source_app, external_order_id)` 為複合鍵。若相同訂單重送，不會建立重複訂單；若該筆仍在 `pending_payment` / `payment_failed` 且啟用金流，會重新簽發最新一組 `form_fields` 並回傳 `"idempotent": true`。
- **開放重導向防護**：`tracking_url` 之 `scheme://host` 必須等於 `PARTNER_APPS_JSON[source_app].allowed_origin`（僅 `ENVIRONMENT=development` 允許 `localhost` / `127.0.0.1`），否則回 `400`。

**Response (`200 OK`)**：
- **需跳轉金流 (`action: "form_post"`)**：回傳 `order_id`、`external_order_id`、`printer_id`、`access_token`、`status: "pending_payment"`、`merchant_trade_no`、`checkout_url`、`form_fields`、`pricing`。品牌前端將 `form_fields` 以隱藏 `<form method="POST" target="_self">` 送往 `checkout_url`。
- **免跳轉直入排程 (`action: "direct"`)**：回傳 `order_id`、`external_order_id`、`access_token`、`status: "queued"`、`payment_status: "paid"`、`queue_position`、`pricing`。

---

### 5.3 重新付款：`POST /orders/{identifier}/repay?app_id=<app_id>`
- `{identifier}` 可傳 `external_order_id` 或 CloudPrint `order_id`。
- 僅限 `pending_payment` 與 `payment_failed`；已付款回 **`409 Conflict`**。
- 回傳全新不重複之 `merchant_trade_no`、`checkout_url` 與 `form_fields`。

---

### 5.4 查詢權威訂單狀態：`GET /orders/{identifier}?app_id=<app_id>`
**Response (`200 OK`)**：
```json
{
  "success": true,
  "source_app": "mybrand",
  "order_id": "CP20261120-a1b2c3",
  "external_order_id": "MB20261120-001",
  "brand_name": "品牌顯示名稱",
  "printer_id": "bambu_a1_mini",
  "printer_driver": "manual",
  "status": "queued",
  "payment_status": "paid",
  "payment_provider": "ecpay",
  "merchant_trade_no": "CP20261120a1b2c3F1A2B3",
  "trade_no": "26112000001234",
  "payment_error": "",
  "progress": 0,
  "queue_position": 2,
  "has_source_3mf": true,
  "created_at": "2026-11-20T04:00:00+00:00",
  "paid_at": "2026-11-20T04:01:12+00:00",
  "started_at": null,
  "finished_at": null,
  "shipping": { "...": "..." },
  "pricing": { "...": "..." },
  "product_metadata": { "...": "..." }
}
```

---

## 六、HMAC-SHA256 狀態回呼規範（CloudPrint → 外掛品牌）

當品牌訂單發生金流結果或生產狀態切換，且 `PARTNER_APPS_JSON[app_id].callback_url` 已設定時，CloudPrint 會於背景非同步發送 `POST` JSON 通知（逾時 `15s`，非 `2xx` 或連線異常時自動重試，退避間隔 `1s`、`3s`，共最多 3 次）。

### HTTP Headers
- `Content-Type: application/json`
- `X-Partner-Timestamp: <unix_timestamp_seconds>`
- `X-Partner-Signature: sha256=<hex_hmac_sha256(raw_body_bytes, PARTNER_WEBHOOK_SECRET)>`

### JSON Payload
```json
{
  "event": "payment_paid",
  "source_app": "mybrand",
  "order_id": "CP20261120-a1b2c3",
  "external_order_id": "MB20261120-001",
  "status": "queued",
  "payment_status": "paid",
  "merchant_trade_no": "CP20261120a1b2c3F1A2B3",
  "trade_no": "26112000001234",
  "paid_amount": 980,
  "error_message": "",
  "timestamp": 1795100000
}
```

### 事件類型對照表

| `event` | 觸發時機 | `status` | `payment_status` |
| :--- | :--- | :--- | :--- |
| `payment_paid` | 綠界 Webhook 或管理員對帳確認入帳 | `queued` | `paid` |
| `payment_failed` | 綠界回報當次交易授權失敗 | `payment_failed` | `failed` |
| `order_printing` | 管理員對手動機台標記開始列印 | `printing` | `paid` |
| `order_completed` | 管理員對手動機台標記已完工 | `completed` | `paid` |
| `completed` | 自動化機台（Moonraker）背景遙測偵測完工 | `completed` | `paid` |
| `failed` | 自動化機台（Moonraker）背景遙測偵測列印錯誤／取消 | `failed` | `paid` |

> **設計建議**：外掛品牌接收端請以 **`payload.status` 與 `payload.payment_status`** 作為冪等狀態更新依據，不要硬依賴單一 `event` 名稱，確保日後新增機台驅動時完全無痛相容。

### Python (FastAPI) 驗章範例
```python
import hashlib
import hmac
import time
from fastapi import Header, HTTPException, Request

PARTNER_WEBHOOK_SECRET = "..."  # 從環境變數讀取

async def receive_cloudprint_webhook(
    request: Request,
    x_partner_signature: str = Header(""),
    x_partner_timestamp: str = Header(""),
):
    raw_body = await request.body()

    # 1. 時間戳防重放（允許 ±300 秒）
    try:
        if abs(time.time() - int(x_partner_timestamp)) > 300:
            raise HTTPException(status_code=401, detail="Expired webhook timestamp")
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid webhook timestamp")

    # 2. 常數時間驗證 HMAC-SHA256
    expected = "sha256=" + hmac.new(
        PARTNER_WEBHOOK_SECRET.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(x_partner_signature.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Invalid signature")

    payload = await request.json()
    # 3. 依 external_order_id 冪等更新本地訂單狀態與付款資訊
    return {"ok": True}
```

---

## 七、多品牌郵件通知與後台履約管理

1. **多品牌信件自動識別 (`cloudprint-mailer`)**：
   - 寄出「訂單確認信」與「列印完工信」時，自動優先讀取訂單中的 `brand_name`（作為信件標題／頁尾品牌）、`external_order_id`（顯示品牌單號）與 `tracking_url`（追蹤按鈕直連該品牌網站）。
   - 縮時影片僅於目標機台驅動宣告 `capabilities.supports_timelapse === true` 時才會抓取；手動履約機台會直接跳過縮時輪詢並立即寄出品牌完工信。
2. **工坊統一管理後台 (`/admin`)**：
   - 外掛品牌訂單會顯示專屬品牌徽章（`{brand_name} · {external_order_id}`）、目標機台徽章與 `product_metadata` 摘要。
   - 手動機台工單提供 Bearer 認證之 `.3mf` 下載按鈕（`GET /api/v1/admin/orders/{id}/artifact-3mf`）與手動標記 `printing` / `completed`（`POST /api/v1/admin/orders/{id}/mark-status`）。
3. **磁碟空間自動清理**：
   - `data/fulfillment/{order_id}.3mf` 會在「待付款逾時 24 小時自動取消」或「管理員永久刪除訂單」時同步清除。

---

## 八、多品牌並存最佳實踐與安全提醒

1. **訂單編號隔離**：即使兩個不同品牌都使用 `ORD-001` 作為外部單號，系統內部以 `(source_app, external_order_id)` 複合查詢，彼此互不衝突；仍建議各品牌使用具辨識度的前綴（如 `TT-`、`MB-`）。
2. **機台與 Profile 明確綁定**：每個外掛品牌在呼叫 `orca-slicer /slice` 與 `/partner/checkout` 時，務必顯式帶入 `profile_id`（或 `printer_id`），不要依賴 CloudPrint 主站當前的全域預設 Profile，避免主站切換線材時影響外掛品牌報價或派錯機台。
3. **內網隔離不可破壞**：切勿把 `PARTNER_API_KEY`、`PARTNER_WEBHOOK_SECRET` 或 `ORCA_API_KEY` 暴露到任何前端靜態程式或 Cloudflare Worker 環境變數中；外部前端一律透過該品牌自己的後端中轉。

---

*CloudPrint Project — External Partner Integration Specification*

