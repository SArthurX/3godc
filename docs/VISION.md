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
| **Slicer Engine** | Google Cloud Run + OrcaSlicer CLI | 雲端容器化無頭切片微服務 |
| **3D Printer** | Moonraker REST API (Klipper) | Ender 3 V3 KE 控制、溫度/進度遙測、檔案上傳與啟動 |
| **Video Stream** | go2rtc (WebRTC/MSE) / MJPEG | 即時攝影機串流，支援外網低延遲 |
| **Payment** | 綠界 ECPay AioCheckOut（規劃中）| 信用卡金流 |
| **Logistics** | 綠界 ECPay C2C 物流（規劃中）| 7-11 門市取貨 |
| **Email** | Resend API（規劃中）| 事件觸發式通知信 |
| **CI/CD** | GitHub Webhook + adnanh/webhook + systemd | Push 即自動部署至樹莓派 |

### 網路拓撲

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
        CF_Tunnel["Cloudflare Named Tunnel"]
    end

    subgraph Cloud ["雲端運算 (Google Cloud)"]
        CloudRun["Cloud Run 切片微服務<br>(OrcaSlicer + Xvfb)"]
    end

    subgraph RPi ["邊緣硬體節點 (Raspberry Pi)"]
        FastAPI["FastAPI 後端 (Port 8000)"]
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
    CF_Worker --> CloudRun
    CF_Worker --> CF_Tunnel --> FastAPI
    FastAPI --> Moonraker --> Klipper
    Webcam -.-> UI
```

### 網域與服務對應表

| 網域 | 服務用途 | 指向目標 |
| :--- | :--- | :--- |
| `https://quantumiceball.com` | Vue 3 前端 SPA | Cloudflare Workers Assets |
| `https://api.quantumiceball.com` | FastAPI 後端 API | 樹莓派 localhost:8000 (Tunnel) |
| `https://webhook.quantumiceball.com` | GitHub 自動部署 | 樹莓派 localhost:9000 (Tunnel) |
| `https://assets.quantumiceball.com` | R2 公開 CDN | Cloudflare R2 Bucket |
| `https://cloudprint-quantumiceball.cloud.run` | Cloud Run 切片微服務 | Google Cloud Run |

---

## 三、開源設計哲學

> 本專案定位為任何人皆可 Clone 並直接部署的 3D 列印雲端服務開源專案。

1. **無私有預設值 (No Private Presets)**：倉庫不預載任何特定品牌線材、私有路徑、硬編碼 IP 或特定機台型號。
2. **冷啟動引導 (Setup Wizard)**：系統無設定檔時自動導向初始化精靈，管理者可拖曳上傳 OrcaSlicer `.orca_printer` 設定檔完成初始化。
3. **前後台職責分離**：前台訪客只讀取公開選項；後台管理者擁有完整 CRUD 權限。

---

## 四、後台管理系統與動態設定架構

### 四大管理範疇

```mermaid
flowchart TD
    Admin["後台管理者 Web UI"] -->|管理配置| API["/api/v1/admin/*"]
    
    subgraph ConfigDomains ["四大管理範疇"]
        D1["1. 切片設定檔管理<br>• 機台 Machine<br>• 工藝 Process<br>• 線材 Filament<br>• 支援 .orca_printer 匯入"]
        D2["2. 硬體與列印機通訊<br>• Moonraker URL<br>• 鏡頭串流/快照 URL<br>• 鏡頭畫面翻轉/旋轉"]
        D3["3. 計價與營運規則<br>• 每克單價 / 線材獨立單價<br>• 最低起印費 / 運費<br>• 最大上傳檔案大小"]
        D4["4. 切片運算引擎<br>• 本機 CLI vs 遠端微服務<br>• R2 資產網域<br>• 切片超時設定"]
    end

    API --> D1
    API --> D2
    API --> D3
    API --> D4
```

#### 4.1 切片設定檔管理 (Slicer Profiles)
- **三元組架構**：OrcaSlicer 所需的 `machine`、`process`、`filament`。
- **匯入/匯出**：支援拖曳上傳 `*.orca_printer`（Zip 包含三類 JSON），上傳時後端校驗 `"type"` 屬性防呆。
- **啟用管理**：管理者可勾選哪些線材允許出現在前台供顧客選擇，並設定預設切片配方。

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

切片請求接收 `filament_id` 與 `process_id`，從資料庫動態讀取 Profile JSON 並組裝 CLI 參數：
```bash
OrcaSlicer --slice 0 \
  --load-settings "/tmp/run_{req_id}/machine.json;/tmp/run_{req_id}/process.json" \
  --load-filaments "/tmp/run_{req_id}/filament.json" \
  --outputdir "/tmp/run_{req_id}/" input.stl
```

上傳設定檔時嚴格校驗 `"type"` 屬性：
```python
def validate_orca_profile(data: dict) -> str:
    profile_type = data.get("type")
    if profile_type not in ("machine", "process", "filament"):
        raise ValueError("Invalid OrcaSlicer profile: missing or illegal 'type' field.")
    return profile_type
```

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
| `POST` | `/api/v1/slice-estimate` | STL 切片試算 |
| `GET` | `/api/v1/gcode/{job_id}` | 下載切片 G-code |
| `POST` | `/api/v1/printables/resolve` | Printables 模型解析 |
| `GET` | `/api/v1/printables/stl` | 下載 Printables STL |
| `GET` | `/api/v1/printer/telemetry` | 機台遙測（單次）|
| `GET` | `/api/v1/printer/telemetry/stream` | 機台遙測 SSE 串流 |
| `GET` | `/api/v1/printer/snapshot` | 攝影機快照 |
| `GET` | `/api/v1/printer/stream-info` | 攝影機串流資訊 |
| `POST` | `/api/v1/printer/dispatch-next` | 管理員調度列印（需認證）|
| `GET` | `/api/v1/printer/queue` | 列印佇列（需認證）|
| `POST` | `/api/v1/printer/emergency-stop` | 緊急停止（需認證）|
| `GET` | `/api/v1/orders/{order_id}` | 訂單查詢（需 access_token）|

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
| `SLICE_TIMEOUT_SEC` | `120` | 切片超時秒數 |
| `PRICE_PER_GRAM` | `3` | 每克單價 |
| `MIN_PRINT_FEE` | `80` | 最低起印費 |
| `SHIPPING_FEE` | `60` | 運費 |
| `MOONRAKER_HOST` | `http://192.168.0.156:7125` | Moonraker API URL |
| `WEBCAM_STREAM_URL` | `http://...` | 攝影機 MJPEG 串流 URL |
| `WEBCAM_SNAPSHOT_URL` | `http://...` | 攝影機快照 URL |
| `ORCA_API_KEY` | — | Cloud Run 切片微服務金鑰 |
| `GITHUB_WEBHOOK_SECRET` | — | GitHub Webhook HMAC 金鑰 |

---

## 九、路線圖 (Roadmap)

### Phase 1：本地全流程閉環 ✅
- 後端切片試算 + G-code 預覽 + Moonraker 實機列印 + SSE 遙測 + 攝影機串流

### Phase 2：後端資料層與配置服務
- [ ] 建立 SQLite 資料庫模型（SystemSetting, SlicerProfile, ActiveRecipe）
- [ ] 動態讀取機制取代硬編碼參數
- [ ] 動態 `compute_slicer_config_hash()` 從資料庫計算

### Phase 3：後台管理 API 與 Admin 前端
- [ ] Profile CRUD 與 `.orca_printer` Zip 解析器
- [ ] Active Recipe 切換 API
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
