# CloudPrint — 3D 列印自動化租借與代印平台

> **願景**：將 3D 列印包裝成高質感的「日常美學工藝品」代印服務。
> 以日系溫潤選物工藝風（Japanese Atelier & Ceramic Craft）為美學核心，
> 讓設計系女生、手作愛好者，能輕鬆將數位模型化為花瓶、戒指架、香氛座等觸手可及的日常美物。

> 📘 **最新系統架構與完整工作流程文件**：請參閱 [SYSTEM_WORKFLOW.md](SYSTEM_WORKFLOW.md)  
> 🗄️ **資料庫架構、多機台農場調度與未來擴展手冊**：請參閱 [DATABASE_AND_FLEET_DESIGN.md](DATABASE_AND_FLEET_DESIGN.md)  
> 🛡️ **系統資安漏洞審計與追蹤修復報告**：請參閱 [SECURITY_REPORT.md](SECURITY_REPORT.md)


---

## 目錄

- [平台願景](#一平台願景)
- [技術架構](#二技術架構)
- [資料庫設計](#三資料庫設計)
- [完整功能模組規格](#四完整功能模組規格)
- [目前進度](#五目前進度-已完成)
- [尚未實現](#六尚未實現-待辦)
- [下一步建議順序](#七下一步建議順序)
- [開發啟動指南](#八開發啟動指南)
- [環境變數說明](#九環境變數說明)
- [計費公式](#十計費公式)

---

## 一、平台願景

```
用戶上傳 .stl 模型
   ↓
系統自動切片（OrcaSlicer CLI）計算克重
   ↓
線上即時報價 → 填寫收件資料 → 7-11 門市取貨
   ↓
綠界 ECPay 線上刷卡
   ↓
付款確認 → 自動排入佇列 → Moonraker API 驅動列印機
   ↓
即時影像串流 + 進度看板 + 溫度顯示
   ↓
列印完成 → 自動建立物流託運單 → Email 通知出貨
```

**目標客群**：設計系學生、手作愛好者、生活選物愛好者（印花瓶、飾品、居家小物）

**核心差異化**：
- 無人化/輕量代印服務，無需與人溝通
- 日系選物美學的網站設計，把 3D 列印從「工程工具」包裝成「生活美學工藝品」
- 即時影像監控，讓客戶像等陶瓷作品入窯一樣期待

---

## 二、技術架構

| 層次 | 技術 | 說明 |
|------|------|------|
| **Frontend** | Vue 3 + Vite + Tailwind CSS v4 + Three.js | SPA，STL 3D 預覽器、即時遙測看板、MJPEG 影像串流 |
| **Backend API** | Python FastAPI + httpx | 非同步 API、OrcaSlicer 切片整合、Moonraker 控制 |
| **Database** | PostgreSQL（商務端規劃中）/ 本地暫存 | 訂單、列印佇列資料 |
| **Task Queue** | 記憶體佇列 / Redis + ARQ（規劃中） | 切片與列印排程 |
| **Slicer Engine** | OrcaSlicer CLI | 自動切片、克重與時間計算、gcode 生成 |
| **3D Printer** | Moonraker REST API (Klipper) | Ender 3 V3 KE 控制、溫度/進度遙測、檔案上傳與啟動 |
| **Video Stream** | Moonraker MJPEG 直連 / 後端快照代理（進階規劃 go2rtc WebRTC） | 即時攝影機串流 |
| **Payment** | 綠界 ECPay AioCheckOut（商務端規劃中） | 信用卡金流 |
| **Logistics** | 綠界 ECPay C2C 物流（商務端規劃中） | 7-11 門市取貨 |
| **Email** | Resend API（商務端規劃中） | 事件觸發式通知信 |

---

## 三、資料庫設計

### `orders` 訂單資料表

| 欄位 | 型別 | 說明 |
|------|------|------|
| `id` | UUID PK | 主鍵 |
| `order_number` | String UNIQUE | 如 `CP20261017001` |
| `customer_name` | String | 收件人姓名 |
| `customer_phone` | String | 聯絡電話 |
| `customer_email` | String | Email |
| `shipping_store_id` | String | 7-11 門市代碼 |
| `shipping_store_name` | String | 7-11 門市名稱 |
| `shipping_tracking_code` | String? | 交貨便寄件代碼 |
| `shipping_status` | Enum | PENDING / GENERATED / SHIPPED / DELIVERED |
| `stl_file_url` | String | STL 儲存路徑 |
| `gcode_file_url` | String? | GCode 儲存路徑 |
| `model_weight_g` | Float | 切片克重 |
| `estimated_print_time_sec` | Integer | 切片預估秒數 |
| `total_price` | Integer | 新台幣總金額 |
| `payment_status` | Enum | UNPAID / PAID / REFUNDED / FAILED |
| `ecpay_trade_no` | String? | 綠界交易編號 |
| `created_at` | Timestamp | |
| `updated_at` | Timestamp | |

### `print_jobs` 列印佇列資料表

| 欄位 | 型別 | 說明 |
|------|------|------|
| `id` | UUID PK | 主鍵 |
| `order_id` | UUID FK | → orders.id |
| `queue_position` | Integer | 排隊號碼 |
| `job_status` | Enum | QUEUED / PRINTING / COMPLETED / FAILED / CANCELLED |
| `progress_percent` | Float | 0.0 ~ 100.0 |
| `actual_start_time` | Timestamp? | |
| `actual_end_time` | Timestamp? | |
| `error_message` | Text? | 錯誤訊息 |

---

## 四、完整功能模組規格

### 模組 A：前端網頁

| 功能 | 說明 |
|------|------|
| STL 上傳 | 拖曳上傳，限 50MB |
| Printables 匯入 | 貼上模型網址 → 後端以 GraphQL 取得資訊與 STL（多檔可選）→ 預覽、縮放、切片報價；顯示授權條款並提醒商業使用需確認授權（目前僅支援 STL，不含 3MF） |
| 3D 預覽 | Three.js 即時渲染，OrbitControls，尺寸即時計算 |
| 切片預覽 | 與模型預覽合併為同一預覽區的分頁；G-code 由後端切片產物（`job_id`）取得，使用者不上傳 G-code；切片期間顯示模型預覽，完成後自動切換 |
| 尺寸檢查 | 計算 BoundingBox，超出 220×220×240mm 警告禁止下單 |
| 切片報價 | 呼叫後端 API，顯示克重、時間、費用明細 |
| 7-11 電子地圖 | 綠界門市選擇器（目前為日系風格 Mock Modal）|
| 收件表單 | 姓名、電話、Email 驗證 |
| 訂單追蹤頁 | 列印進度、真實 SSE 遙測（噴嘴/熱床溫度）、MJPEG 即時影像 |

### 模組 B：OrcaSlicer CLI 自動切片

- 切片設定：Ender 3 V3 KE、0.4mm 噴嘴、0.2mm 層高、15% 填充率
- 解析 gcode 尾部：`filament used [g]` + `estimated printing time`
- Mock Mode 供無 CLI 環境開發測試

### 模組 C：Moonraker 硬體控制（已實作核心通訊）

- 遙測查詢：`GET /printer/objects/query`（extruder, heater_bed, print_stats, display_status）
- 上傳 gcode：`POST /server/files/upload`（已封裝於 `MoonrakerClient`）
- 啟動列印：`POST /printer/print/start`（已封裝於 `MoonrakerClient`）
- 緊急停止：`POST /printer/emergency_stop`
- 攝影機快照代理：`GET /webcam/?action=snapshot`

### 模組 D：綠界金流與物流（商務端）

- 金流：AioCheckOut 跳轉付款頁、ReturnURL Webhook 驗證 CheckMacValue
- 物流：C2C 7-11 門市取貨，建立託運單，儲存交貨便寄件代碼

### 模組 E：Resend 郵件通知（商務端）

| 事件 | 內容 |
|------|------|
| 付款成功 | 訂單明細 + 即時監控網址 |
| 開始列印 | 提示已排到，機台開始加熱 |
| 列印完成 | 附完工快照截圖 |
| 出貨通知 | 7-11 物流追蹤編號 |

---

## 五、目前進度（已完成）

### ✅ Backend — `cloudprint-backend/`

```
cloudprint-backend/
├── app/
│   ├── main.py              ✅ FastAPI 入口、CORS、lifespan（Moonraker client 關閉）、健康檢查
│   ├── config.py            ✅ Pydantic Settings（計價參數、OrcaSlicer、Moonraker 及攝影機設定）
│   ├── api/v1/
│   │   ├── router.py        ✅ API 路由聚合器（掛載 /slice、/printer 與 /orders）
│   │   ├── slice.py         ✅ POST /api/v1/slice-estimate（STL 切片試算）＋ GET /api/v1/gcode/{job_id}（切片產物下載，供預覽）
│   │   ├── printer.py       ✅ 遙測、SSE 串流、快照代理、本地直印（POST /print-local）與緊急停止
│   │   ├── printables.py    ✅ Printables 匯入（解析網址、列出 STL、下載）
│   │   └── orders.py        ✅ GET /api/v1/orders/{order_id} 整合實時遙測與本地訂單
│   ├── services/
│   │   ├── slicer.py        ✅ OrcaSlicer CLI wrapper + gcode 解析 + 命名規範與 Mock Mode
│   │   ├── printables.py    ✅ Printables GraphQL 客戶端（網址解析、下載連結、SSRF 防護）
│   │   ├── stl_utils.py     ✅ STL 外框尺寸解析與等比例縮放
│   │   ├── moonraker.py     ✅ MoonrakerClient（遙測查詢、gcode 上傳、啟動列印、緊急停止、快照）
│   │   └── orders.py        ✅ LocalOrderStore（本地 JSON 檔案持久化訂單存儲）
│   └── schemas/
│       └── slice.py         ✅ Pydantic request/response models（含 gcode_filename、job_id）
├── .env / .env.example      ✅ 含完整 OrcaSlicer 與 Ender 3 V3 KE 機台設定
└── requirements.txt         ✅ FastAPI, uvicorn, pydantic-settings, httpx
```

**已驗證功能**：
1. **真實切片計算**：用 3DBenchy.stl 切片測試通過 → 15.22g, 54分鐘, NT$140，成功輸出 `.gcode` 至 `./gcodes/` 目錄並自動賦予專屬識別名稱。
2. **實體機台遙測連線**：後端成功透過 HTTP 與 Moonraker 通訊，取得噴嘴/熱床即時溫度、列印進度與狀態。
3. **SSE 長連線串流**：`/api/v1/printer/telemetry/stream` 每 5 秒主動推播最新機台數據給前端。
4. **攝影機快照與串流資訊**：實作快照代理與前端直連 URL 回傳。
5. **本地直印調度**：實作 `POST /api/v1/printer/print-local`，自動將 gcode 檔案送入 Moonraker 並觸發實機列印。
6. **本地訂單輕量存儲**：實作 `order_store` 將訂單資料保存至 `./data/orders.json`，並提供 `GET /api/v1/orders/{order_id}` 查詢。

#### 後端 API 端點現況

| 方法 | 路徑 | 狀態 | 說明 |
|------|------|------|------|
| GET | `/health` | ✅ 完成 | 伺服器健康檢查 |
| POST | `/api/v1/slice-estimate` | ✅ 完成 | STL 切片試算（輸出克重、秒數、報價、保存 gcode） |
| GET | `/api/v1/gcode/{job_id}` | ✅ 完成 | 下載後端切片產生的 G-code（僅接受 12 碼 hex job_id，找不到回 404，GZip 壓縮） |
| POST | `/api/v1/printables/resolve` | ✅ 完成 | 貼上 Printables 網址 → 回傳模型名稱、作者、授權與 STL 檔案清單（GraphQL） |
| GET | `/api/v1/printables/stl` | ✅ 完成 | 下載指定 STL（僅限 files.printables.com、檔案須屬於該模型、受大小上限），前端取得後走既有預覽與報價流程 |
| GET | `/api/v1/printer/telemetry` | ✅ 完成 | 查詢列印機即時遙測（單次 JSON） |
| GET | `/api/v1/printer/telemetry/stream` | ✅ 完成 | 列印機遙測 SSE 長連線（每 5 秒推播一次） |
| GET | `/api/v1/printer/snapshot` | ✅ 完成 | 攝影機即時快照代理（回傳 JPEG 圖片） |
| GET | `/api/v1/printer/stream-info` | ✅ 完成 | 取得攝影機 MJPEG 串流位址 |
| POST | `/api/v1/printer/print-local` | ✅ 完成 | **本地直印（階段一核心）**：將切好的 gcode 上傳至 Moonraker 並啟動實體機台列印 |
| POST | `/api/v1/printer/emergency-stop` | ✅ 完成 | **緊急停止**：觸發 Klipper M112 緊急中斷停止 |
| GET | `/api/v1/orders/{order_id}` | ✅ 完成 | 本地訂單查詢（整合即時機台遙測） |
| GET | `/api/v1/orders` | ✅ 完成 | 取得最近本地訂單列表 |
| POST | `/api/v1/orders/checkout` | ❌ 商務端待辦 | 建立商業訂單 + 生成綠界付款表單 |
| POST | `/api/v1/webhooks/ecpay-payment` | ❌ 商務端待辦 | 綠界付款成功 Webhook 回調 |
| POST | `/api/v1/webhooks/ecpay-logistics` | ❌ 商務端待辦 | 綠界物流狀態 Webhook 回調 |

---

### ✅ Frontend — `cloudprint-frontend/`

```
cloudprint-frontend/src/
├── main.js                     ✅ Vue 3 入口 + Vue Router
├── style.css                   ✅ Tailwind v4 日系陶藝工坊主題（@theme tokens、自然色系）
├── App.vue                     ✅ 根佈局（Header + Footer + 日式過場動畫）
│
├── composables/
│   ├── useStlViewer.js         ✅ Three.js STL 渲染器（OrbitControls、暖光、自動尺寸計算）
│   ├── useGcodeViewer.js       ✅ Three.js G-code 路徑渲染（逐層、支撐、播放）
│   ├── useSliceEstimate.js     ✅ 切片 API 呼叫 wrapper（中文錯誤防護）
│   └── usePrinterTelemetry.js    ✅ SSE 遙測管理（連線管理、指數退避重連、響應式數據）
│
├── components/
│   ├── StlDropzone.vue         ✅ 拖曳上傳（副檔名檢查、動畫反饋）
│   ├── PrintablesImport.vue    ✅ 貼上 Printables 網址、多檔案選擇、匯入後走既有報價流程
│   ├── StlPreview.vue          ✅ 3D 預覽畫布（尺寸 badge、超限提示）
│   ├── GcodePreview.vue        ✅ 切片預覽（以 job_id 載入後端切片產物；拖入 G-code 僅限開發模式）
│   ├── PriceCard.vue           ✅ 報價明細卡（費用明細、sessionStorage 傳遞）
│   ├── CheckoutForm.vue        ✅ 收件表單（手機/Email 驗證、門市選擇 slot）
│   ├── StoreSelector.vue       ✅ 7-11 門市選擇（日系風格 Mock Modal、3 間示範門市）
│   ├── OrderTimeline.vue       ✅ 訂單進度時間軸（排隊中 → 加熱中 → 列印中 → 完成）
│   ├── PrinterStatus.vue       ✅ 列印機溫度儀表（噴嘴 / 熱床即時讀數）
│   └── LiveStream.vue          ✅ MJPEG 直連影像元件（含連線中、斷線重試、角標裝飾）
│
└── views/
    ├── HomeView.vue            ✅ 首頁（Hero → 上傳 → 報價工作區；預覽區合併「切片預覽｜模型預覽」分頁，切片完成自動切到切片預覽）
    ├── CheckoutView.vue        ✅ 結帳頁（**更新**：已串接本地直印 API、加載中反饋、錯誤應變與略過機制）
    └── OrderView.vue           ✅ 訂單追蹤（**更新**：整合後端訂單查詢、修復變數異常，接入實時 SSE 與攝影機串流）
```

---

## 六、尚未實現（待辦）

為了貫徹**「先在本地完整跑通，再上到商務端層面」**的策略，待辦事項分為兩大階段：

### 🎯 階段 A：本地全流程閉環跑通（Local Loop — ✅ 核心程式碼已全數實作就緒）
> **目標**：不依賴外部綠界金流與超商物流，在本地端走通無人化代印的完整閉環：  
> **「上傳 STL → 本地自動切片 → 點擊本地測試印製 → 自動上傳 gcode 到 Moonraker → Ender-3 實體機台開印 → 網頁即時觀看升溫與攝影機串流 → 列印完成」**

- [x] **1. 實作本地直印 API**
  - 後端 `POST /api/v1/printer/print-local`：尋找指定或最新 gcode，呼叫 `moonraker.upload_gcode()` 並觸發 `moonraker.start_print()`。
- [x] **2. 前端 `CheckoutView.vue` 串接「本地開印」**
  - 結帳表單送出時非同步呼叫 `print-local`，提供「發送 G-code 檔案中」載入提示、連線衝突防護與強制開印/略過選項。
- [x] **3. 本地簡易訂單存儲**
  - 實作 `LocalOrderStore`，以 `./data/orders.json` 持久化，並提供 `GET /api/v1/orders/{order_id}` 端點供前端即時查詢。
- [x] **4. 前端訂單追蹤頁整合修復**
  - 修復 `OrderView.vue` 變數定義，串接真實 SSE 遙測（噴嘴/熱床升溫曲線、列印進度、狀態機）與攝影機 MJPEG 直連。
- [ ] **5. 實機端到端實測（End-to-End Test）**
  - 開啟前後端服務，在首頁丟入測試 STL 模型（如小方塊或 3DBenchy），按下直印，見證機台自發加熱並印出成品！

---

### 🏢 階段 B：商務端與營運層面（Commercial & Production Layer — 下一階段）
> **目標**：接入真實顧客付款、7-11 門市取貨託運單、電子郵件自動通知、正式資料庫持久化與線上維運。

- [ ] **6. 正式資料庫接入（PostgreSQL + Alembic）**
  - 安裝 SQLAlchemy + asyncpg + Alembic
  - 建立 `orders` 與 `print_jobs` 資料表 Migration
  - 支援大量訂單歷史查詢與並發任務狀態維護
- [ ] **7. 綠界 ECPay 線上刷卡金流**
  - 實作 `POST /api/v1/orders/checkout` 生成 AioCheckOut 付款表單（含 CheckMacValue 雜湊計算）
  - 實作 `POST /api/v1/webhooks/ecpay-payment` 驗證回調，付款成功後將狀態更新為 PAID，並自動派工至列印佇列
  - 前端結帳頁接入綠界真實跳轉
- [ ] **8. 綠界 C2C 7-11 物流整合**
  - 前端門市選擇改為嵌入綠界真實電子地圖（Map API），取代現在的 Mock 視窗
  - 付款完成後呼叫綠界物流 API 建立「交貨便」寄件託運單，取得寄件代碼
  - 實作 `POST /api/v1/webhooks/ecpay-logistics` 物流狀態回調（門市收件、配送中、抵達門市）
- [ ] **9. Resend 郵件通知自動化**
  - 實作 `app/services/email.py`（Resend API）
  - 觸發時機：付款成功通知（附追蹤連結）、開印通知、完工通知（附攝影機快照截圖）、出貨通知（附 7-11 追蹤號碼）
- [ ] **10. 外網連線與雲端部署**
  - 內網穿透 / 靜態 IP / Cloudflare Tunnel / Ngrok（提供綠界金流與物流 Webhook 回調）
  - 攝影機外網存取解決方案：go2rtc 轉發 RTSP 為 WebRTC/WHEP（若外網無法直連內網 MJPEG）
  - VPS 部署（Docker Compose + Nginx 反向代理 + SSL 憑證）
- [ ] **11. 管理者簡易後台（Admin Panel）**
  - 訂單列表、排隊順位調整、手動補印 / 重新切片、異常警報通知

---

## 七、下一步建議順序

```
Phase 1：本地完整閉環跑通（Local Loop 🏃 ✅ 程式碼全數到位）
├── ✅ 後端 POST /api/v1/printer/print-local（切片 gcode → Moonraker 上傳 → 啟動實機列印）
├── ✅ 本地簡易訂單存儲（./data/orders.json + GET /api/v1/orders/{id}）
├── ✅ 前端 CheckoutView 接入本地開印與錯誤應變處理
├── ✅ 前端 OrderView 接入真實 SSE 遙測與攝影機影像
└── ⏳ 實機體驗：丟入 STL 檔，按下直印，見證 Ender-3 V3 KE 自動升溫開印！

Phase 2：資料庫與商務訂單管理（Commercial Foundation）
├── 接入 PostgreSQL + Alembic 建表（orders, print_jobs）
├── 訂單排隊佇列管理（單機依序自動印製）
└── 取代本地 orders.json 存儲

Phase 3：綠界金流與物流串接（Commercial Payment & Logistics）
├── 串接綠界 AioCheckOut 刷卡與 Webhook 回調驗證
├── 串接綠界 7-11 C2C 物流電子地圖與託運單 API
└── 前端結帳全流程切換為商業刷卡模式

Phase 4：通知、外網穿透與上線營運（Production & Launch）
├── Resend 自動化 Email 通知（含完工快照截圖）
├── 外網攝影機串流（go2rtc WebRTC 轉發）
└── VPS 雲端部署 + 網域名稱 + SSL 憑證
```

---


## 八、開發啟動指南

### 後端（Backend）

```bash
cd cloudprint-backend

# 啟動虛擬環境
source .venv/bin/activate

# 啟動開發伺服器（port 8000）
uvicorn app.main:app --reload --port 8000

# API 文件
open http://localhost:8000/docs
```

### 前端（Frontend）

```bash
cd cloudprint-frontend

# 啟動開發伺服器（port 5173，自動 proxy /api → localhost:8000）
npm run dev

# 開啟瀏覽器
open http://localhost:5173
```

> **注意**：前端的 Vite proxy 設定已將所有 `/api/*` 請求轉發至後端 `localhost:8000`，開發時不需要手動處理 CORS。

---

## 九、環境變數說明

完整設定請見 [cloudprint-backend/.env.example](./cloudprint-backend/.env.example)

| 變數 | 預設值 | 說明 |
|------|--------|------|
| `MOCK_SLICER` | `false` | `true` 時不呼叫 OrcaSlicer，回傳模擬數據 |
| `ORCA_SLICER_PATH` | `/Applications/OrcaSlicer.app/...` | OrcaSlicer 執行檔路徑 |
| `ORCA_SLICER_DATADIR` | `~/Library/Application Support/OrcaSlicer` | OrcaSlicer data 目錄 |
| `ORCA_SETTINGS_PATHS` | 機器+列印設定 `;` 串接 | `--load-settings` 參數 |
| `ORCA_FILAMENT_PATH` | 線材設定路徑 | `--load-filaments` 參數 |
| `SLICE_TIMEOUT_SEC` | `120` | 切片超時秒數 |
| `PRICE_PER_GRAM` | `3` | 每克單價（元）|
| `MIN_PRINT_FEE` | `80` | 最低起印費（元）|
| `SHIPPING_FEE` | `60` | 運費（元）|
| `MOONRAKER_HOST` | `http://192.168.0.156:7125` | Moonraker REST API URL（本機/內網機台位址）|
| `MOONRAKER_TIMEOUT_SEC` | `10.0` | Moonraker API 呼叫逾時秒數 |
| `WEBCAM_STREAM_URL` | `http://192.168.0.156/webcam/?action=stream` | 攝影機 MJPEG 即時串流 URL（前端直連）|
| `WEBCAM_SNAPSHOT_URL` | `http://192.168.0.156/webcam/?action=snapshot` | 攝影機單張即時快照 URL |
| `DATABASE_URL` | — | PostgreSQL 連線字串（商務端 Phase 2）|
| `GO2RTC_STREAM_URL` | — | go2rtc WebRTC 串流 URL（商務端外網 Phase 4）|
| `ECPAY_MERCHANT_ID` | — | 綠界商店代號（商務端 Phase 3）|
| `ECPAY_HASH_KEY` | — | 綠界 HashKey（商務端 Phase 3）|
| `ECPAY_HASH_IV` | — | 綠界 HashIV（商務端 Phase 3）|
| `RESEND_API_KEY` | — | Resend Email API Key（商務端 Phase 4）|

---

## 十、計費公式

```
材料費 = max(最低起印費, ceil(克重 × 每克單價))
總價   = 材料費 + 運費
```

**範例**（3DBenchy, 15.22g）：
- 15.22g × 3元/g = 45.66元 < 最低起印費 80元
- 材料費 = **80元**
- 總價 = 80 + 60 = **NT$140**

> 調整商業模型只需修改 `.env` 中的 `PRICE_PER_GRAM`、`MIN_PRINT_FEE`、`SHIPPING_FEE`，不需改程式碼。

---

*最後更新：2026-10-23*  
*專案目錄：`~/sx/godc/`*

