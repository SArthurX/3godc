# CloudPrint 資料庫架構、多機台農場調度與未來擴展規劃

> **文件狀態**：正式生效架構規劃手冊  
> **基礎設施**：Cloudflare D1 (`cloudprint-storage`) + Cloudflare R2 (`cloudprint-assets`)  
> **更新時間**：2026-10-26  

---

## 目錄

- [一、儲存架構總覽（D1 + R2 雙軌架構）](#一儲存架構總覽d1--r2-雙軌架構)
- [二、現行 D1 資料庫結構詳解（Current Schema）](#二現行-d1-資料庫結構詳解current-schema)
  - [1. 切片試算快取表 (`slice_cache`)](#1-切片試算快取表-slice_cache)
  - [2. 訂單主表 (`orders`)](#2-訂單主表-orders)
- [三、多機台列印農場調度架構（Multi-Printer Fleet Scheduling）](#三多機台列印農場調度架構multi-printer-fleet-scheduling)
  - [1. 機台註冊表 (`printers`)](#1-機台註冊表-printers)
  - [2. 列印佇列與派工表 (`print_jobs`)](#2-列印佇列與派工表-print_jobs)
  - [3. 智慧分派排程演算法（Smart Dispatcher Logic）](#3-智慧分派排程演算法smart-dispatcher-logic)
- [四、多材質與色彩管理體系（Materials & Colors Matrix）](#四多材質與色彩管理體系materials--colors-matrix)
  - [1. 材質與規格表 (`materials`)](#1-材質與規格表-materials)
  - [2. 實體線材料捲追蹤表 (`filament_spools`)](#2-實體線材料捲追蹤表-filament_spools)
- [五、金流支付與超商物流狀態機（Payment & Logistics）](#五金流支付與超商物流狀態機payment--logistics)
- [六、會員體系與個人作品展示櫃（Users & Portfolios）](#六會員體系與個人作品展示櫃users--portfolios)
- [七、資料庫遷移與維護指南（Migration Guide）](#七資料庫遷移與維護指南migration-guide)

---

## 一、儲存架構總覽（D1 + R2 雙軌架構）

CloudPrint 採用現代邊緣運算「**結構化資料與大檔案物件徹底分離**」的架構，確保無論多少使用者同時試算與預覽，都不會消耗本地樹莓派硬體的頻寬與 MicroSD 卡壽命：

```mermaid
flowchart TD
    subgraph DataPlane ["資料儲存平面 (Cloudflare Edge)"]
        D1[("Cloudflare D1 (SQL 資料庫)<br>cloudprint-storage<br>• slice_cache<br>• orders<br>• printers (規劃中)<br>• print_jobs (規劃中)")]
        R2[("Cloudflare R2 (Object Storage)<br>cloudprint-assets<br>• models/{content_hash}.stl<br>• gcodes/{job_id}.gcode")]
    end

    subgraph Operations ["業務場景"]
        Estimate["切片試算與價格查詢"] -->|1. 查詢 0ms 快取| D1
        Estimate -->|2. 未命中直存原檔| R2
        Preview["3D 切片路徑預覽"] -->|直連串流下載| R2
        Order["客戶下單與結帳"] -->|寫入訂單| D1
        Dispatch["印表機智慧派工"] -->|讀取未列印佇列| D1
        PhysicalPrint["實體機台列印"] -->|下載單次 G-code 至 RAM| R2
    end
```

---

## 二、現行 D1 資料庫結構詳解（Current Schema）

目前在 Cloudflare D1 資料庫 `cloudprint-storage`（ID: `b2aebd56-e2fe-4e94-a161-d61d7c031a09`）中運作的核心表為 `slice_cache` 與 `orders`：

### 1. 切片試算快取表 (`slice_cache`)

此表是解決「使用者切換縮放與擺放拉桿時反覆等待 5~10 秒」與「節省 Google Cloud Run 運算成本」的關鍵。

```sql
CREATE TABLE IF NOT EXISTS slice_cache (
    job_id TEXT PRIMARY KEY,
    content_hash TEXT NOT NULL,
    scale INTEGER NOT NULL DEFAULT 100,
    orientation TEXT NOT NULL DEFAULT 'original',
    model_weight_g REAL NOT NULL,
    estimated_print_time_sec INTEGER NOT NULL,
    estimated_print_time_human TEXT NOT NULL,
    material_cost INTEGER NOT NULL,
    shipping_cost INTEGER NOT NULL DEFAULT 60,
    total_price INTEGER NOT NULL,
    stl_filename TEXT,
    remote_job_id TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_slice_cache_content ON slice_cache(content_hash);
```

#### 欄位設計與工程考量：
- **`job_id` (PRIMARY KEY)**：12 碼十六進位雜湊字串。演算法為：
  $$\text{job\_id} = \text{SHA256}(\text{content\_hash} + \text{scale} + \text{orientation})[0:12]$$
  只要檔案幾何、縮放與擺放策略完全相同，計算出的 `job_id` 恆久不變。
- **`content_hash`**：原始 STL/3MF 模型內容的 SHA-256 前 16 碼。此欄位對應 R2 的 `models/{content_hash}.stl`。建立索引 `idx_slice_cache_content`，可秒級統計該模型被縮放與切片的所有衍生版本。
- **`model_weight_g` / `estimated_print_time_sec`**：切片引擎產出的物理數據。
- **`material_cost` / `shipping_cost` / `total_price`**：依商業計價公式（例如材料每克 3 元、最低起印 80 元、運費 60 元）固化之報價，查詢時無需再次運算。
- **`remote_job_id`**：Google Cloud Run 無頭 OrcaSlicer 的遠端任務編號，供跨雲排查切片日誌使用。

---

### 2. 訂單主表 (`orders`)

負責記錄客戶代印委託、取件門市、金額與生命週期狀態。即便樹莓派重啟或斷網，訂單資料依然完整儲存於 Cloudflare 邊緣節點。

```sql
CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending', -- pending | paid | printing | completed | shipped | cancelled
    customer_name TEXT,
    customer_phone TEXT,
    customer_email TEXT,
    shipping_method TEXT DEFAULT '7-ELEVEN',
    shipping_store_name TEXT,
    shipping_store_id TEXT,
    material_cost INTEGER NOT NULL DEFAULT 80,
    shipping_cost INTEGER NOT NULL DEFAULT 60,
    total_price INTEGER NOT NULL,
    raw_order_json TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_orders_created_at ON orders(created_at);
```

#### 欄位設計與工程考量：
- **`order_id` (PRIMARY KEY)**：訂單唯一識別碼（如 `CP20261026001`）。
- **`job_id`**：直接外鍵概念關聯至 `slice_cache.job_id` 與 R2 物件 `gcodes/{job_id}.gcode`。
- **`status` 狀態機**：
  - `pending`：建立訂單，等待結帳。
  - `paid`：已付款，進入排程待印佇列。
  - `printing`：實體機台已接收 G-code，正在列印中。
  - `completed`：實體列印完成，待冷卻包裝。
  - `shipped`：已於超商寄件，產生物流交寄號碼。
  - `cancelled`：訂單取消或退款。
- **`shipping_store_id` (6 碼)**：7-ELEVEN 電子地圖回傳之門市代號，為綠界物流（ECPay C2C）產單之必填唯一值。
- **`raw_order_json`**：以 JSON 格式完整保存客戶下單時的前端原始 Payload（包含發票載具、客戶備註等）。日後前端表單新增欄位時，無須強制修改 SQL schema 即可向後相容。

---

## 三、多機台列印農場調度架構（Multi-Printer Fleet Scheduling）

當單台 Ender-3 V3 KE 不敷使用，擴展為 3~10 台以上機台（例如混搭高速機、大尺寸機台）時，需引入**「機台管理」**與**「動態派工排程」**機制。

### 1. 機台註冊表 (`printers`)

記錄農場內所有實體 3D 印表機的硬體規格、連線參數與即時健康狀態。

```sql
CREATE TABLE IF NOT EXISTS printers (
    id TEXT PRIMARY KEY,                       -- 如 "PRINTER-KE-01", "PRINTER-K1M-02"
    name TEXT NOT NULL,                        -- 顯示名稱，如 "Ender-3 V3 KE #1"
    model TEXT NOT NULL,                       -- 機台型號，如 "Creality Ender-3 V3 KE"
    driver_type TEXT NOT NULL DEFAULT 'moonraker', -- 'moonraker' | 'bambu_mqtt' | 'octoprint'
    api_endpoint TEXT NOT NULL,                -- 內網位址，如 "http://192.168.0.156:7125"
    bed_width_mm REAL NOT NULL DEFAULT 220.0,  -- 熱床 X 軸上限 (mm)
    bed_depth_mm REAL NOT NULL DEFAULT 220.0,  -- 熱床 Y 軸上限 (mm)
    max_height_mm REAL NOT NULL DEFAULT 240.0, -- Z 軸成型高度上限 (mm)
    nozzle_diameter_mm REAL DEFAULT 0.4,       -- 噴嘴孔徑 (0.4 / 0.6 / 0.8)
    loaded_material_code TEXT,                 -- 當前安裝的線材代碼 (如 'pla_white')
    status TEXT NOT NULL DEFAULT 'idle',       -- 'idle' | 'printing' | 'paused' | 'error' | 'offline' | 'maintenance'
    current_job_id TEXT,                       -- 當前正在執行的 job_id
    webcam_url TEXT,                           -- 該機台專屬攝影機 MJPEG 串流位址
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_printers_status ON printers(status);
```

---

### 2. 列印佇列與派工表 (`print_jobs`)

解耦「使用者訂單」與「實體列印任務」，支援拆單、重印、排隊與優先級插單。

```sql
CREATE TABLE IF NOT EXISTS print_jobs (
    id TEXT PRIMARY KEY,                       -- 佇列任務 ID (如 "JOB-20261026-001")
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    job_id TEXT NOT NULL,                      -- 對應的切片產物 job_id
    assigned_printer_id TEXT REFERENCES printers(id),
    priority INTEGER NOT NULL DEFAULT 10,      -- 優先級 (數值越小越優先，急件=1，一般=10)
    job_status TEXT NOT NULL DEFAULT 'queued', -- 'queued' | 'dispatching' | 'printing' | 'completed' | 'failed' | 'cancelled'
    progress_percent REAL NOT NULL DEFAULT 0.0,-- 即時列印進度 0~100%
    retry_count INTEGER NOT NULL DEFAULT 0,    -- 失敗重試次數
    started_at DATETIME,                       -- 實體開始列印時間
    finished_at DATETIME,                      -- 列印完成時間
    error_log TEXT,                            -- 失敗原因 (如 "Thermal Runaway", "Filament Runout")
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_print_jobs_status_prio ON print_jobs(job_status, priority);
CREATE INDEX IF NOT EXISTS idx_print_jobs_order ON print_jobs(order_id);
```

---

### 3. 智慧分派排程演算法（Smart Dispatcher Logic）

當有新訂單進入 `paid` 狀態並產生 `print_jobs` 時，排程器依照以下權重進行最優機台指派：

```
[新佇列任務進入 (print_jobs: queued)]
                ↓
    ┌─────────────────────────┐
    │  硬體成型邊界硬性過濾    │ ➔ 排除成型體積小於模型外框的機台
    └─────────────────────────┘
                ↓
    ┌─────────────────────────┐
    │  線材與顏色匹配優先級   │ ➔ 優先分派「熱床已裝好同色線材」的閒置機台 (換料成本 = 0)
    └─────────────────────────┘
                ↓
    ┌─────────────────────────┐
    │  負載與佇列時間最佳化   │ ➔ 機台 status = 'idle' 立即發送，否則插入預計最快完成的機台隊列
    └─────────────────────────┘
                ↓
[下發 G-code 下載指令給目標樹莓派 / 機台]
```

---

## 四、多材質與色彩管理體系（Materials & Colors Matrix）

3D 列印代印服務的核心客製化價值在於「線材材質（PLA / PETG / TPU）」與「色彩質感（消光陶土色、大理石紋、絲綢白）」。

### 1. 材質與規格表 (`materials`)

定義前台選單呈現之耗材選項與計價參數。

```sql
CREATE TABLE IF NOT EXISTS materials (
    code TEXT PRIMARY KEY,                     -- 'pla_matte_white', 'petg_black', 'tpu_natural'
    family TEXT NOT NULL,                      -- 'PLA' | 'PETG' | 'ABS' | 'TPU' | 'PC'
    name TEXT NOT NULL,                        -- "Pancolour PLA-600 消光白"
    color_name TEXT NOT NULL,                  -- "消光白"
    color_hex TEXT NOT NULL,                   -- "#F4F1EA" (供前端 3D 即時渲染)
    density_g_cm3 REAL NOT NULL DEFAULT 1.24,  -- 耗材密度 (供切片器精確計算重量)
    nozzle_temp INTEGER NOT NULL DEFAULT 205,  -- 建議噴頭溫度 (°C)
    bed_temp INTEGER NOT NULL DEFAULT 60,      -- 建議熱床溫度 (°C)
    price_per_gram INTEGER NOT NULL DEFAULT 3, -- 每克單價 (PLA=3, PETG=4.5, TPU=6)
    is_available BOOLEAN NOT NULL DEFAULT 1,   -- 是否可供選購
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

### 2. 實體線材料捲追蹤表 (`filament_spools`)

避免印到一半「斷料/空打」造成成品報銷。

```sql
CREATE TABLE IF NOT EXISTS filament_spools (
    spool_id TEXT PRIMARY KEY,                 -- RFID 或條碼，如 "SPOOL-202610-001"
    material_code TEXT NOT NULL REFERENCES materials(code),
    initial_weight_g REAL NOT NULL DEFAULT 1000.0, -- 全新淨重 (g)
    remaining_weight_g REAL NOT NULL,          -- 剩餘重量估算 (g)
    current_printer_id TEXT REFERENCES printers(id), -- 當前安裝於哪一台機器
    is_empty BOOLEAN NOT NULL DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

---

## 五、金流支付與超商物流狀態機（Payment & Logistics）

為了讓平台走向正式商轉自動化，訂單表將擴充金流與物流的關聯欄位：

```sql
-- 未來擴展至 orders 表的新增欄位
ALTER TABLE orders ADD COLUMN payment_provider TEXT DEFAULT 'ecpay'; -- 'ecpay' | 'linepay' | 'manual'
ALTER TABLE orders ADD COLUMN payment_status TEXT DEFAULT 'unpaid';   -- 'unpaid' | 'paid' | 'failed' | 'refunded'
ALTER TABLE orders ADD COLUMN trade_no TEXT;                          -- 綠界金流交易代號
ALTER TABLE orders ADD COLUMN paid_at DATETIME;                       -- 付款完成時間
ALTER TABLE orders ADD COLUMN logistics_code TEXT;                    -- 7-11 交貨便寄件代號 (8 碼)
ALTER TABLE orders ADD COLUMN shipping_status TEXT DEFAULT 'pending'; -- 'pending' | 'shipped' | 'delivered' | 'collected'
ALTER TABLE orders ADD COLUMN invoice_carrier TEXT;                   -- 電子發票載具號碼
```

### 狀態自動連鎖流程：
1. **客戶送出訂單** ➔ 產生 `orders`（`payment_status = 'unpaid'`）。
2. **綠界刷卡回傳 Webhook** ➔ 驗證 CheckMacValue 簽章 ➔ 更新為 `paid` ➔ **自動在 `print_jobs` 建立列印佇列**。
3. **機台列印完成（Moonraker 遙測 100%）** ➔ 更新為 `completed` ➔ 觸發綠界 Logistics API 自動取得 7-11 寄件代碼 ➔ 寄送 Email 給管理員包裝貼單。
4. **超商刷件寄出** ➔ 物流系統更新 `shipping_status = 'shipped'` ➔ 簡訊與 Email 自動通知客戶取貨。

---

## 六、會員體系與個人作品展示櫃（Users & Portfolios）

支援創作者與回購買家管理個人 3D 作品庫：

```sql
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,                       -- 'USR_' + uuid
    email TEXT UNIQUE NOT NULL,
    name TEXT,
    avatar_url TEXT,
    phone TEXT,
    default_store_id TEXT,                     -- 常用 7-11 門市代碼
    default_store_name TEXT,                   -- 常用 7-11 門市名稱
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS user_models (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    content_hash TEXT NOT NULL,                -- 對應 R2 models/{content_hash}.stl
    title TEXT NOT NULL,                       -- 作品自訂標題，如「幾何雙層花瓶」
    preview_img_url TEXT,                      -- 快照縮圖
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

---

## 七、資料庫遷移與維護指南（Migration Guide）

### 1. 執行雲端 Migration
當資料表結構更新時，透過本機 Wrangler 直接推送到遠端 D1：
```bash
# 本地測試執行 (Local SQLite)
npx wrangler d1 execute cloudprint-storage --local --file=./schema.sql

# 正式雲端執行 (Cloudflare Edge D1)
npx wrangler d1 execute cloudprint-storage --remote --file=./schema.sql
```

### 2. 備份與匯出資料
Cloudflare D1 支援自動時間點還原（Time Travel）與手動匯出：
```bash
# 匯出資料庫備份 SQL
npx wrangler d1 export cloudprint-storage --remote --output=backup_$(date +%Y%m%d).sql
```

---

## 八、資料寫入時機與日常運維 SQL 查詢大全

### 1. 資料寫入時機（Lifecycle Trigger Timing）

很多開發者常問：「**是下單才會開始寫入資料庫嗎？**」
答案是：**兩張表的寫入時機完全不同，職責徹底分工**：

| 資料表 | 寫入觸發時機 | 為什麼這樣設計？ |
| :--- | :--- | :--- |
| **`slice_cache`**<br>(切片試算表) | **切片成功的當下立即寫入**<br>（⚠️ **完全不需要下單！** 只要上傳模型、或拉動縮放/擺放拉桿並切片完成，就會寫入） | 這是為了極速快取。只要任何訪客切過某個模型，該數據就被永久記錄在 D1。下次任何人上傳相同模型，或切換回相同的擺放策略，**直接 0ms 從 D1 讀取並報價**，省下 Cloud Run 算力與等待時間。 |
| **`orders`**<br>(訂單主表) | **只有在結帳頁按下「確認下單並列印」時才會寫入**<br>（由 `POST /api/v1/printer/print-local` 成功時觸發） | 只有客戶真正填寫了收件門市（7-11）、姓名電話並確認列印時，才會產生正式訂單紀錄，避免資料庫充斥試算未買的廢單。 |

---

### 2. 實用 D1 終端機查詢指令（Wrangler CLI Cheat Sheet）

您可以直接在終端機執行下列指令（或在 [Cloudflare 控制台](https://dash.cloudflare.com/) 的 D1 Console 介面直接輸入 SQL 查詢）：

#### 📦 訂單管理相關查詢：
```bash
# 1. 查詢最新 10 筆訂單（含收件人、超商門市、金額與狀態）
npx wrangler d1 execute cloudprint-storage --remote --command="SELECT order_id, customer_name, customer_phone, shipping_store_name, total_price, status, created_at FROM orders ORDER BY created_at DESC LIMIT 10;"

# 2. 查詢特定訂單的完整詳細資料
npx wrangler d1 execute cloudprint-storage --remote --command="SELECT * FROM orders WHERE order_id = 'CP20261026001';"

# 3. 統計今日已付款/列印中訂單的總營收與訂單數
npx wrangler d1 execute cloudprint-storage --remote --command="SELECT COUNT(*) AS order_count, SUM(total_price) AS total_revenue FROM orders WHERE status IN ('paid', 'printing', 'completed');"

# 4. 手動將已在 7-11 寄件的訂單改為出貨中 (shipped)
npx wrangler d1 execute cloudprint-storage --remote --command="UPDATE orders SET status = 'shipped', updated_at = CURRENT_TIMESTAMP WHERE order_id = 'CP20261026001';"

# 5. 查看當前處於「待處理/列印中」的所有訂單
npx wrangler d1 execute cloudprint-storage --remote --command="SELECT order_id, customer_name, shipping_store_name, created_at FROM orders WHERE status = 'printing';"
```

#### ⚡ 切片快取與熱門模型分析：
```bash
# 1. 查詢最近試算快取的 10 個模型（含重量、預估時間與價格）
npx wrangler d1 execute cloudprint-storage --remote --command="SELECT job_id, stl_filename, scale, orientation, model_weight_g, estimated_print_time_human, total_price, created_at FROM slice_cache ORDER BY created_at DESC LIMIT 10;"

# 2. 統計平台總共省下了多少次重複切片（快取總數量）
npx wrangler d1 execute cloudprint-storage --remote --command="SELECT COUNT(*) AS total_cached_slices FROM slice_cache;"

# 3. 搜尋特定檔名的切片紀錄（例如查詢含有 Phone 的模型）
npx wrangler d1 execute cloudprint-storage --remote --command="SELECT job_id, stl_filename, scale, model_weight_g, total_price FROM slice_cache WHERE stl_filename LIKE '%Phone%';"

# 4. 清除過期或異常的特定切片快取（強制重新切片時使用）
npx wrangler d1 execute cloudprint-storage --remote --command="DELETE FROM slice_cache WHERE job_id = 'c8b417c4b189';"
```

