# CloudPrint — 願景、架構與規格設計

> **文件定位**：本文件為專案的「What & Why」核心藍圖，涵蓋產品願景、技術架構、資料庫設計、API 規格與未來路線圖。
> 實際工作流程請參閱 [WORKFLOW.md](./WORKFLOW.md)；開發紀錄與修復歷程請參閱 [CHANGELOG.md](./CHANGELOG.md)。

---

## 一、平台願景

> **願景**：將 3D 列印包裝成高質感的「日常美學工藝品」代印服務。
> 以日系溫潤選物工藝風（Japanese Atelier & Ceramic Craft）為美學核心，
> 讓設計系女生、手作愛好者，能輕鬆將數位模型化為花瓶、戒指架、香氛座等觸手可及的日常美物。

### 核心流程概覽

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

### 技術棧

| 層次 | 技術 | 說明 |
|------|------|------|
| **Frontend** | Vue 3 + Vite + Tailwind CSS v4 + Three.js | SPA，STL 3D 預覽器、切片路徑預覽、即時遙測看板、MJPEG/WebRTC 影像串流 |
| **Backend API** | Python FastAPI + httpx | 非同步 API、OrcaSlicer 切片整合、Moonraker 控制 |
| **Edge Layer** | Cloudflare Workers + R2 + D1 | 前端託管、API 代理、切片快取、G-code 邊緣儲存 |
| **Slicer Engine** | Oracle Cloud A1 (ARM64) / Cloud Run + OrcaSlicer CLI | 雲端容器化無頭切片微服務（支援原生 `aarch64` 與 `x86_64`） |
| **3D Printer** | Moonraker REST API (Klipper) | Ender 3 V3 KE 控制、溫度/進度遙測、檔案上傳與啟動 |
| **Video Stream** | go2rtc (WebRTC/MSE) / MJPEG | 即時攝影機串流，支援外網低延遲 |
| **Payment** | 綠界 ECPay AioCheckOut（規劃中）| 信用卡金流 |
| **Logistics** | 綠界 ECPay C2C 物流（規劃中）| 7-11 門市取貨 |
| **Email** | Resend API（規劃中）| 事件觸發式通知信 |
| **CI/CD** | GitHub Actions (OCI Runner) + GitHub Webhook (RPi) | Push 即自動部署至 Oracle Cloud 與樹莓派 |

### 網路拓撲與彈性部署模式

系統將「**切片 (Slicer)**」、「**主後端 (Backend)**」與「**印表機橋接 (Touch)**」解耦為三個可自由組合的模組，透過 Docker Compose Profiles 與環境變數支援三種部署拓撲：

1. **模式 A（本機全包開發）**：Mac/PC 同時運行 FastAPI 後端、本機 OrcaSlicer CLI，並透過區網直連印表機 Moonraker。
2. **模式 B（OCI 切片 + RPi 後端與 Touch，現行預設）**：Oracle Cloud Ampere A1 (4 OCPU / 24GB RAM) 常駐運行無頭 OrcaSlicer 切片微服務（零冷啟動）；樹莓派 Zero 2W 運行主後端並直連區網印表機。
3. **模式 C（OCI 雲端中樞全包 + RPi 純 Touch 代理）**：Oracle Cloud A1 以 `docker compose --profile full` 同時運行主後端與切片微服務（容器內網 `http://orca:8000` 零延遲通訊）；樹莓派僅作為輕量網路橋接器（Cloudflare Tunnel），負責將指令轉發至區網 Moonraker (`:7125`) 與攝影機。

```mermaid
flowchart TD
    subgraph Client ["用戶端 (Browser)"]
        User["使用者"]
        UI["Vue 3 SPA (Three.js 預覽器)"]
    end

    subgraph Edge ["邊緣層 (Cloudflare)"]
        CF_Worker["Cloudflare Workers (前端託管 + 切片路由 + R2/D1 快取)"]
        R2[("Cloudflare R2 (cloudprint-assets)<br>models/ & gcodes/")]
        D1[("Cloudflare D1 (cloudprint-db)<br>slice_cache & orders")]
        CF_Tunnel["Cloudflare Named Tunnels"]
    end

    subgraph Cloud ["雲端運算 (Oracle Cloud A1 ARM64)"]
        OCI_Orca["orca-slicer 切片微服務<br>(原生 aarch64 OrcaSlicer + Xvfb)"]
        OCI_Backend["cloudprint-backend (選配 --profile full)<br>雲端主後端整合模式"]
    end

    subgraph RPi ["邊緣硬體節點 (Raspberry Pi)"]
        FastAPI["FastAPI 後端 或 純 Tunnel Bridge"]
    end

    subgraph Hardware ["3D 列印硬體 (LAN)"]
        Moonraker["Moonraker REST API (Port 7125)"]
        Klipper["Klipper + Ender-3 V3 KE"]
        Webcam["攝影機"]
    end

    User --> UI
    UI --> CF_Worker
    CF_Worker -.-> D1
    CF_Worker -.-> R2
    CF_Worker --> CF_Tunnel
    CF_Tunnel --> OCI_Orca
    CF_Tunnel -.-> OCI_Backend
    OCI_Backend -.-> OCI_Orca
    CF_Tunnel --> FastAPI
    FastAPI --> Moonraker --> Klipper
    Webcam -.-> UI
```

### 網域與服務對應表

| 網域 | 服務用途 | 指向目標 | 安全防護機制 |
| :--- | :--- | :--- | :--- |
| `https://quantumiceball.com` | Vue 3 前端 SPA + 邊緣路由 | Cloudflare Workers Assets | Content-Length 限制、D1 IP 切片配額限流 |
| `https://api.quantumiceball.com` | FastAPI 主後端 API | OCI A1 `http://backend:8000` (Tunnel) | CORS 白名單、`ADMIN_TOKEN`、`X-Order-Token` |
| `https://orca.quantumiceball.com` | OrcaSlicer 雲端切片微服務 | OCI A1 `http://orca:8000` (Tunnel) | 強制驗證 `Authorization: Bearer <ORCA_API_KEY>` |
| `https://moonraker.quantumiceball.com` | 家中印表機 Moonraker 橋接 | 樹莓派轉發 `http://192.168.0.156:7125` (Tunnel) | Cloudflare Zero Trust Access (`Service Auth`) + `X-Api-Key` |
| `https://webcam.quantumiceball.com` | 家中印表機 Webcam 橋接 | 樹莓派轉發 `http://192.168.0.156:8080` (Tunnel) | Cloudflare Zero Trust Access (`Service Auth`) |
| `https://assets.quantumiceball.com` | R2 公開 CDN | Cloudflare R2 Bucket | 12 碼隨機命定性 `job_id` 雜湊 |

---

## 三、開源設計哲學

> 本專案定位為任何人皆可 Clone 並直接部署的 3D 列印雲端服務開源專案。

1. **無私有預設值 (No Private Presets)**：倉庫不預載任何硬編碼機台參數或私有路徑；切片設定統一由 `orca/profiles/` 目錄下的 `.3mf` 專案設定檔管理。
2. **嚴格指定、拒絕盲猜 (Strict Profile Selection)**：當未透過請求指定 `profile_id` 且未於 `active.json`（或環境變數 `ORCA_ACTIVE_PROFILE`）明確設定啟用之 `.3mf` 時，系統立即報錯攔截（HTTP 422），絕不隨意挑選目錄下的 `.3mf` 切片。
3. **前後台職責分離**：前台訪客只讀取公開選項與啟用設定檔資訊；後台管理者擁有完整 `.3mf` 設定檔上傳、切換與刪除權限。

---

## 四、後台管理系統與動態設定架構

### 四大管理範疇

```mermaid
flowchart TD
    Admin["後台管理者 Web UI"] -->|管理配置| API["/api/v1/slicer/profiles & /api/v1/admin/*"]
    
    subgraph ConfigDomains ["四大管理範疇"]
        D1["1. 切片設定檔管理 (.3mf)<br>• 單一 .3mf 整合機台/工藝/線材<br>• 多設定檔動態切換與上傳<br>• 嚴格指定校驗（拒絕盲猜）"]
        D2["2. 硬體與列印機通訊<br>• Moonraker URL<br>• 鏡頭串流/快照 URL<br>• 鏡頭畫面翻轉/旋轉"]
        D3["3. 計價與營運規則<br>• 每克單價 / 線材獨立單價<br>• 最低起印費 / 運費<br>• 最大上傳檔案大小"]
        D4["4. 切片運算引擎<br>• 本機 CLI vs 遠端微服務<br>• R2 資產網域<br>• 切片超時設定"]
    end

    API --> D1
    API --> D2
    API --> D3
    API --> D4
```

#### 4.1 切片設定檔管理 (3MF Slicer Profiles)
- **單一 `.3mf` 專案設定檔架構**：取代過去維護數十個分散的 `machine` / `process` / `filament` JSON 與 `datadir` 目錄，直接讀取 OrcaSlicer 匯出的 `.3mf` 專案檔內建之 `Metadata/project_settings.config`（已將機台、工藝、線材完整攤平合併為單一 JSON）。
- **多設定檔集中管理 (`orca/profiles/`)**：
  - 目錄下可存放多個 `.3mf` 設定檔（例如 `ke.3mf`、`petg_020.3mf`），由 `active.json`（或環境變數 `ORCA_ACTIVE_PROFILE`）明確指定當前預設 `active_profile_id`。
  - 自動從 `.3mf` 解析機台名稱 (`printer_model`)、工藝名稱 (`print_settings_id`)、線材名稱與材質 (`filament_type`)、噴嘴與熱床目標溫度 (`nozzle_temperature` / `hot_plate_temp`)、列印範圍 (`printable_area` + `printable_height` → `build_volume`) 以及 8 碼設定特徵雜湊 (`config_hash`)。
- **嚴格指定機制（Fail-Fast）**：若請求未帶 `profile_id` 且系統未設定 `active_profile_id`，或指定的 `{profile_id}.3mf` 不存在，立即拋出 `SlicerProfileError`（HTTP 422 `PROFILE_NOT_SPECIFIED` / `PROFILE_NOT_FOUND`），絕不任意抓檔案替補。

#### 4.2 硬體與列印機通訊 (Hardware)
- Moonraker API 位址（HTTP / WebSocket）
- Webcam 視訊串流與快照 URL
- 視訊方向調整（垂直翻轉、水平鏡像、旋轉 90°/180°/270°）

#### 4.3 計價與營運規則 (Pricing)
- 基礎每克單價 / 特殊線材獨立單價
- 最低起印費、物流運費
- STL/3MF 上傳檔案大小上限

#### 4.4 切片運算引擎 (Slicer Engine)
- 切片模式切換：`local_cli` / `remote_cloud` / `mock`
- 遠端切片伺服器 URL 與金鑰
- 切片任務超時時間

### 動態切片引擎改造

切片請求可指定 `profile_id`（未傳則讀取 `active.json` 的 `active_profile_id`），由 `ProfileManager` 從 `{profile_id}.3mf` 提取 `Metadata/project_settings.config`，將 `"from"` 轉換為 `"User"`、`"type"` 設為 `"process"` 並移除 `"inherits"` 後，以獨立臨時目錄執行無頭切片：
```bash
OrcaSlicer \
  --datadir "/tmp/run_{req_id}/datadir" \
  --load-settings "/tmp/run_{req_id}/project_settings.json" \
  --orient 0 --ensure-on-bed \
  --slice 0 \
  --outputdir "/tmp/run_{req_id}/" input.stl
```

若啟用遠端 Cloud Run 切片，主後端會將解析後的 `profile_id` 與 `profile_settings_json` 隨同 STL 一併轉發至微服務，確保本機與雲端切片參數 100% 同步且無須重新部署容器映像檔。

### 前端管理後台 UI 規劃

- **`/admin/login`**：管理者登入
- **`/admin`**：系統狀態概況（連線、健康度、當前配方卡片）
- **`/admin/profiles`**：切片配置中心（拖曳匯入、三頁籤瀏覽、卡片操作）
- **`/admin/hardware`**：硬體配置（Moonraker 連線測試、Webcam 即時翻轉預覽）
- **`/admin/pricing`**：計價規則設定

---

## 五、資料庫架構設計

### 5.1 儲存架構總覽（D1 + R2 雙軌架構）

```mermaid
flowchart TD
    subgraph DataPlane ["資料儲存平面 (Cloudflare Edge)"]
        D1[("Cloudflare D1<br>• slice_cache<br>• orders<br>• printers (規劃中)<br>• print_jobs (規劃中)")]
        R2[("Cloudflare R2<br>• models/{content_hash}.stl<br>• gcodes/{job_id}.gcode")]
    end

    subgraph Operations ["業務場景"]
        Estimate["切片試算"] -->|查詢快取| D1
        Estimate -->|存原檔| R2
        Preview["3D 預覽"] -->|串流下載| R2
        Order["下單結帳"] -->|寫入訂單| D1
        Print["實體列印"] -->|下載 G-code| R2
    end
```

### 5.2 現行資料表

#### `slice_cache` — 切片試算快取表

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
```

- **`job_id`**：SHA256(content_hash + scale + orientation)[:12]
- **`content_hash`**：原始模型 SHA-256 前 16 碼
- **用途**：相同模型/縮放/擺放組合可 0ms 從快取報價

#### `orders` — 訂單主表

```sql
CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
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
```

- **`status` 狀態機**：`pending` → `paid` → `printing` → `completed` → `shipped` → `cancelled`
- **`access_token`**：128-bit 隨機值，用於訂單查詢驗證

### 5.3 後台管理資料表（規劃中）

```mermaid
erDiagram
    SYSTEM_SETTINGS {
        string key PK
        string value
        string category
        string description
        datetime updated_at
    }

    SLICER_PROFILES {
        string id PK
        string name
        string type "machine | process | filament"
        json content
        string content_hash
        boolean is_default
        boolean is_public
        float unit_price
        datetime created_at
        datetime updated_at
    }

    ACTIVE_RECIPE {
        string id PK
        string machine_id FK
        string process_id FK
        string filament_id FK
        datetime updated_at
    }

    SLICER_PROFILES ||--o{ ACTIVE_RECIPE : "組合構成"
```

### 5.4 多機台農場擴展表（規劃中）

#### `printers` — 機台註冊表
- 記錄農場內所有 3D 印表機的規格、連線參數與健康狀態
- 支援 `moonraker` / `bambu_mqtt` / `octoprint` 驅動類型
- 狀態機：`idle` | `printing` | `paused` | `error` | `offline` | `maintenance`

#### `print_jobs` — 列印佇列與派工表
- 解耦「使用者訂單」與「實體列印任務」，支援拆單、重印、排隊與優先級插單
- 智慧分派：硬體邊界過濾 → 線材匹配優先 → 負載最佳化

#### `materials` — 材質與規格表
- 定義前台選單之耗材選項（材質、色彩、密度、溫度、單價）

#### `filament_spools` — 實體線材料捲追蹤表
- 避免印到一半斷料/空打造成成品報銷

### 5.5 金流與物流擴展（規劃中）
- 支援綠界 ECPay / LINE Pay 金流
- 訂單狀態連鎖：付款成功 → 自動建立列印佇列 → 完成後自動取得 7-11 寄件代碼

### 5.6 會員體系（規劃中）
- 使用者帳號與個人作品展示櫃

---

## 六、API 端點設計

### 後台管理端點 (Admin，規劃中)

所有端點需攜帶 `Authorization: Bearer <ADMIN_TOKEN>`。

| 方法 | 路徑 | 說明 |
| :--- | :--- | :--- |
| `POST` | `/api/v1/admin/auth/login` | 管理員登入 |
| `GET/PUT` | `/api/v1/admin/settings` | 系統設定讀寫 |
| `POST` | `/api/v1/admin/settings/test-connection` | 測試 Moonraker / Webcam 連線 |
| `GET` | `/api/v1/admin/profiles` | 設定檔清單 |
| `POST` | `/api/v1/admin/profiles/import` | 匯入 `.orca_printer` 或 `.json` |
| `GET/PUT/DELETE` | `/api/v1/admin/profiles/{id}` | 設定檔 CRUD |
| `GET/PUT` | `/api/v1/admin/active-recipe` | 切片配方組合 |

### 前台公開端點 (Public，規劃中)

| 方法 | 路徑 | 說明 |
| :--- | :--- | :--- |
| `GET` | `/api/v1/config/options` | 前台選單（可用線材、品質、計價規則）|
| `GET` | `/api/v1/config/printer-status` | 鏡頭 URL 與翻轉設定（不暴露內網 IP）|

### 現行已實作端點

| 方法 | 路徑 | 說明 |
|------|------|------|
| `GET` | `/health` | 伺服器健康檢查 |
| `POST` | `/api/v1/slice-estimate` | STL/3MF 切片試算（強制使用當前 `active_profile_id` 並依 `.3mf` 檢查模型尺寸） |
| `GET` | `/api/v1/slicer/profiles` | 唯讀列出所有可用 `.3mf` 切片設定檔與目前啟用之 `active_profile_id`（需管理員認證） |
| `GET` | `/api/v1/gcode/{job_id}` | 下載切片 G-code |
| `POST` | `/api/v1/printables/resolve` | Printables 模型解析 |
| `POST` | `/api/v1/printables/stl` | 下載 Printables STL |
| `GET` | `/api/v1/printer/telemetry` | 機台遙測（單次）|
| `GET` | `/api/v1/printer/telemetry/stream` | 機台遙測 SSE 串流 |
| `POST` | `/api/v1/printer/camera/ticket` | 換取攝影機 WebSocket 60 秒一次性連線票券（需 `X-Order-Token` 或管理員認證） |
| `GET` | `/api/v1/printer/snapshot` | 攝影機快照（需 `X-Order-Token` 或管理員認證） |
| `GET` | `/api/v1/printer/stream-info` | 攝影機串流資訊（需 `X-Order-Token` 或管理員認證） |
| `POST` | `/api/v1/printer/dispatch-next` | 管理員調度列印（需管理員認證）|
| `GET` | `/api/v1/printer/queue` | 列印佇列（需管理員認證）|
| `POST` | `/api/v1/printer/emergency-stop` | 緊急停止（需管理員認證或當前列印中訂單之 `X-Order-Token`）|
| `POST` | `/api/v1/orders/lookup` | 訂單查詢（透過 JSON Body 或 `X-Order-Token` 驗證）|
| `GET` | `/api/v1/orders/{identifier}` | 訂單詳情查詢（透過 `X-Order-Token` 或管理員認證）|

---

## 七、計費公式

```
材料費 = max(最低起印費, ceil(克重 × 每克單價))
總價   = 材料費 + 運費
```

**範例**（3DBenchy, 15.22g）：
- 15.22g × 3 元/g = 45.66 元 < 最低起印費 80 元
- 材料費 = **80 元**
- 總價 = 80 + 60 = **NT$140**

> 調整商業模型只需修改 `.env` 中的 `PRICE_PER_GRAM`、`MIN_PRINT_FEE`、`SHIPPING_FEE`。

---

## 八、環境變數說明

完整設定請見 `cloudprint-backend/.env.example`

| 變數 | 預設值 | 說明 |
|------|--------|------|
| `MOCK_SLICER` | `false` | Mock 模式 |
| `ORCA_SLICER_PATH` | `/Applications/OrcaSlicer.app/...` | OrcaSlicer 執行檔路徑 |
| `ORCA_PROFILES_DIR` | `orca/profiles` | `.3mf` 切片設定檔存放目錄 |
| `ORCA_ACTIVE_PROFILE` | `""` | 指定啟用之 `.3mf` 設定檔 ID（若未設則讀取 `orca/profiles/active.json`） |
| `SLICE_TIMEOUT_SEC` | `120` | 切片超時秒數 |
| `PRICE_PER_GRAM` | `3` | 每克單價 |
| `MIN_PRINT_FEE` | `80` | 最低起印費 |
| `SHIPPING_FEE` | `60` | 運費 |
| `MOONRAKER_HOST` | `http://192.168.0.156:7125` | Moonraker API URL（雲端 OCI 填 `https://moonraker.quantumiceball.com`） |
| `MOONRAKER_API_KEY` | `""` | Moonraker 跨網授權金鑰（透過 Tunnel 連線時自動帶入 `X-Api-Key`） |
| `WEBCAM_STREAM_URL` | `http://...` | 攝影機 MJPEG 串流 URL |
| `WEBCAM_SNAPSHOT_URL` | `http://...` | 攝影機快照 URL |
| `CF_ACCESS_CLIENT_ID` | `""` | Cloudflare Zero Trust Service Token ID（保護遠端硬體 Tunnel） |
| `CF_ACCESS_CLIENT_SECRET` | `""` | Cloudflare Zero Trust Service Token Secret |
| `ORCA_API_KEY` | — | OrcaSlicer 切片微服務 Bearer 驗證金鑰 |
| `OCI_DEPLOY_MODE` | `orca-only` | OCI 容器編排模式（`orca-only` 僅跑切片；`full` 同時啟動主後端 + 切片） |
| `MAX_CONCURRENT_SLICES` | `2` | 單機最大同時切片並行數 |
| `CF_TUNNEL_TOKEN` | — | Cloudflare Named Tunnel 容器連線權杖 |
| `GITHUB_WEBHOOK_SECRET` | — | GitHub Webhook HMAC 金鑰 |

---

## 九、路線圖 (Roadmap)

### Phase 1：本地全流程閉環 ✅
- 後端切片試算 + G-code 預覽 + Moonraker 實機列印 + SSE 遙測 + 攝影機串流

### Phase 2：後端資料層與配置服務
- [x] `.3mf` 專案設定檔動態解析與多設定檔管理（`ProfileManager` + `orca/profiles/` + 嚴格指定校驗）
- [x] 動態 `config_hash` 與 `build_volume` 從 `.3mf` 計算並納入快取雜湊
- [ ] 建立 SQLite 資料庫模型（SystemSetting）

### Phase 3：後台管理 API 與 Admin 前端
- [x] `.3mf` Profile CRUD（列表、切換啟用、上傳、刪除）API
- [ ] Vue Router `/admin` 子路由與認證 Guard
- [ ] 設定檔管理、硬體配置、計價規則 UI

### Phase 4：綠界金流與物流串接
- [ ] 綠界 AioCheckOut 刷卡與 Webhook 驗證
- [ ] 7-11 C2C 物流電子地圖與託運單 API

### Phase 5：通知、外網部署與上線營運
- [ ] Resend Email 通知自動化
- [ ] VPS 雲端部署 + 網域 + SSL

### Phase 6：多機台農場調度
- [ ] 機台註冊與動態派工排程
- [ ] 材質/色彩管理與線材料捲追蹤
- [ ] 會員體系與個人作品展示櫃

---

## 十、開發啟動指南

### 後端

```bash
cd cloudprint-backend
source .venv/bin/activate
uvicorn app.main:app --reload --port 8000
# API 文件：http://localhost:8000/docs
```

### 前端

```bash
cd cloudprint-frontend
npm run dev
# 開啟：http://localhost:5173
```

> **注意**：前端 Vite proxy 已將 `/api/*` 轉發至 `localhost:8000`，開發時不需手動處理 CORS。

---

*CloudPrint Project — Vision & Architecture Document*
