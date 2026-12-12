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
| **Frontend** | Vue 3 + Vite + Tailwind CSS v4 + Three.js | SPA，多模型同盤 3D 預覽器、切片路徑預覽（強度檔位、擺放選單、縮放控制）、4 步互動教學彈窗 (`/guide`)、待機確認頁、即時遙測看板、管理控制台 (`/admin` 五大分頁含即時日誌) |
| **Backend API** | Python 3.12 + FastAPI + httpx (PEP 420) | 非同步 API、OrcaSlicer 多模型自動排盤 (`--arrange 1`)、Moonraker 多機台控制、動態計價/設定 (`runtime_config`)、可插拔金流/物流、多服務即時日誌匯流、SSE 訂單推播 |
| **Edge Layer** | Cloudflare Workers + R2 + D1 | 前端託管、SEO / AEO / GEO 邊緣增強 (`/robots.txt`、`/sitemap.xml`、`/llms.txt`、JSON-LD)、API 代理、多檔切片快取、G-code 與縮時 R2 邊緣直出、訂單 D1 備援（`main`/`develop` 雙環境隔離，停用 `.workers.dev`） |
| **Slicer Engine** | Oracle Cloud A1 (ARM64) + OrcaSlicer CLI | 模組化無頭切片微服務 (`orca/` 8 模組，原生 `aarch64` / `x86_64`)，支援多檔 `--arrange 1`、強度覆寫、`support_critical_regions_only`、多色 `.3mf` 與 `/internal/logs` 串流；`prod` 與 `dev` 共用此引擎 |
| **3D Printer** | Moonraker REST API (Klipper) | 多機台驅動抽象層 (`MoonrakerPrinterDriver` / `ManualArtifactDriver`)，支援溫度/進度遙測、暫停/續印/取消/急停/韌體重啟與 `moonraker-timelapse` |
| **Video Stream** | WebSocket 二進位 JPEG Broadcaster + 快照代理 | 按需拉流、後台懸浮小窗全時監看、顧客 60 秒單次連線 Ticket 防窺探與 OOM 緩衝保護 |
| **Payment** | 綠界 ECPay AioCheckOut V5（可插拔 Provider）| 線上刷卡 `Credit` 為主軸（支援 `/repay` 失敗重付、`QueryTradeInfo/V5` 後台對帳與 `ecpay`/`none` 動態切換）|
| **Logistics** | 綠界 7-11 C2C 電子地圖選店（單一 7-11 店到店純取貨）| 統一由 7-11 店到店純取貨配送，線上選店彈窗與門市資訊回傳（自動開立託運單規劃中）|
| **Admin Auth** | `ADMIN_TOKEN` + Cloudflare Zero Trust JWT | 雙軌管理員驗證（適用瀏覽器 `/admin` 單一登入與 CLI API 操作）|
| **Email & Timelapse** | `cloudprint-mailer` (Resend / OCI SMTP) + R2 | 獨立純 JSON 郵件微服務（訂單確認信＋完工縮時通知信），高畫質 `.mp4` 由主後端直傳 R2（30 天自動清理） |
| **CI/CD** | GitHub Actions (`ci.yml` + `deploy-frontend.yml` + `deploy-oci.yml`) | 自動化測試建置驗證、Wrangler v4 Workers 部署與 OCI A1 Self-Hosted Runner 雙環境 (`main` / `develop`) 自動部署 |

### 網路拓撲與彈性部署模式

系統將「**切片 (Slicer)**」、「**主後端 (Backend)**」、「**郵件通知與縮時壓縮 (Mailer)**」與「**印表機橋接 (Touch)**」解耦為可自由組合的模組，透過 Docker Compose Profiles 與環境變數支援三種部署拓撲，並在線上支援 **正式 (`main`) / 開發 (`develop`) 雙環境隔離**：

1. **模式 A（本機全包開發）**：Mac/PC 同時運行 FastAPI 後端、本機 OrcaSlicer CLI，並透過區網直連印表機 Moonraker。
2. **模式 B（OCI 切片 + RPi 後端與 Touch）**：Oracle Cloud Ampere A1 常駐運行無頭 OrcaSlicer 切片微服務（零冷啟動）；樹莓派 Zero 2W 運行主後端並直連區網印表機。
3. **模式 C（OCI 雲端中樞全包 + RPi 純 Touch 代理，現行線上架構）**：Oracle Cloud A1 (4 OCPU / 24GB RAM) 以 `docker compose --profile full` 同時運行 `cloudprint-backend` 主後端、`orca-slicer` 切片微服務、`cloudprint-mailer` 郵件通知微服務與 `cloudprint-tunnel`（容器內網零延遲通訊）；樹莓派僅作為輕量網路橋接器（Cloudflare Tunnel），負責將指令轉發至區網 Moonraker (`:7125`) 與攝影機。
4. **雙環境隔離架構（`main` 正式版 vs `develop` 測試版）**：
   - **Cloudflare 邊緣完全隔離**：`main` 部署為 `cloudprint` Worker（綁定正式 D1 `cloudprint-storage` + 正式 R2 `cloudprint-assets`）；`develop` 部署為 `cloudprint-develop` Worker（綁定測試 D1 `cloudprint-storage-dev` + 測試 R2 `cloudprint-assets-dev`，並由 `worker.js` 自動注入 `X-Robots-Tag: noindex, nofollow, noarchive`）。兩者皆關閉公開 `.workers.dev` 與 Preview URLs。
   - **OCI A1 共用邊緣網路 (`cloudprint-edge`)**：為了省資源不重複跑切片引擎、郵件服務與 Tunnel，`develop` 在 OCI 上的獨立目錄 (`~/3godc-dev`) 僅啟動 `dev-cloudprint-backend`（`127.0.0.1:18000`、`ENVIRONMENT=development`），透過外部 Docker 網路 `cloudprint-edge` 與正式機共用的 `orca-slicer`（`http://orca-slicer:8000/slice`）、`cloudprint-mailer`（`http://cloudprint-mailer:8000`）及 `cloudprint-tunnel` 互通，再由 Cloudflare Tunnel 依 Hostname 分流至 `cloudprint-backend:8000` 或 `dev-cloudprint-backend:8000`。

```mermaid
flowchart TD
    subgraph Client ["用戶端 (Browser)"]
        User["使用者 / 開發者"]
        UI["Vue 3 SPA (Three.js 預覽器)"]
    end

    subgraph Edge ["邊緣層 (Cloudflare)"]
        CF_Prod["Worker: cloudprint (main)<br>cloudprint.quantumiceball.com"]
        CF_Dev["Worker: cloudprint-develop (develop)<br>dev.cloudprint.quantumiceball.com"]
        R2_Prod[("R2: cloudprint-assets<br>D1: cloudprint-storage")]
        R2_Dev[("R2: cloudprint-assets-dev<br>D1: cloudprint-storage-dev")]
        CF_Tunnel["Cloudflare Tunnel (cloudprint-tunnel)"]
    end

    subgraph Cloud ["Oracle Cloud A1 (Docker network: cloudprint-edge)"]
        OCI_Orca["orca-slicer (:8000 / 127.0.0.1:8001)<br>共用原生 aarch64 模組化切片微服務"]
        OCI_Mailer["cloudprint-mailer (:8000 內網)<br>共用純 JSON 郵件通知微服務"]
        OCI_Backend["cloudprint-backend (:8000 / 127.0.0.1:8000)<br>正式機主後端"]
        OCI_DevBackend["dev-cloudprint-backend (:8000 / 127.0.0.1:18000)<br>測試機主後端"]
    end

    subgraph External ["外部郵件傳輸"]
        EmailProvider["Resend HTTPS API / SMTP Server"]
    end

    subgraph RPi ["邊緣硬體節點 (Raspberry Pi)"]
        RPiBridge["Cloudflare Tunnel Bridge"]
    end

    subgraph Hardware ["3D 列印硬體 (LAN)"]
        Moonraker["Moonraker REST API (Port 7125)<br>含 moonraker-timelapse"]
        Klipper["Klipper + Ender-3 V3 KE"]
        Webcam["攝影機"]
    end

    User --> UI
    UI --> CF_Prod & CF_Dev
    CF_Prod -.-> R2_Prod
    CF_Dev -.-> R2_Dev
    CF_Prod -->|"api.quantumiceball.com"| CF_Tunnel
    CF_Dev -->|"dev-api.quantumiceball.com"| CF_Tunnel
    CF_Prod & CF_Dev -->|"orca.quantumiceball.com"| CF_Tunnel
    CF_Tunnel --> OCI_Backend
    CF_Tunnel --> OCI_DevBackend
    CF_Tunnel --> OCI_Orca
    OCI_Backend & OCI_DevBackend -.->|"http://orca-slicer:8000/slice"| OCI_Orca
    OCI_Backend & OCI_DevBackend -.->|"http://cloudprint-mailer:8000"| OCI_Mailer
    OCI_Mailer --> EmailProvider
    OCI_Backend & OCI_DevBackend --> RPiBridge --> Moonraker --> Klipper
    Webcam -.-> UI
```

### 網域與服務對應表

| 網域 | 環境 | 服務用途 | 指向目標 | 安全防護機制 |
| :--- | :---: | :--- | :--- | :--- |
| `https://cloudprint.quantumiceball.com` | Prod | Vue 3 前端 SPA + 邊緣路由 (`PUBLIC_FRONTEND_URL`) | Worker `cloudprint` (`main`) | Content-Length 限制、D1 IP 切片配額限流、`/admin` Zero Trust Access |
| `https://dev.cloudprint.quantumiceball.com` | Dev | 測試版前端 SPA (`ENVIRONMENT=development`) | Worker `cloudprint-develop` (`develop`) | `X-Robots-Tag: noindex`、獨立 dev D1/R2、停用 `.workers.dev` |
| `https://api.quantumiceball.com` | Prod | 正式版 FastAPI 主後端 (`PUBLIC_BACKEND_URL`) | OCI `http://cloudprint-backend:8000` (Tunnel) | CORS 白名單、`ADMIN_TOKEN` / Zero Trust JWT、`X-Order-Token`、ECPay `CheckMacValue` |
| `https://dev-api.quantumiceball.com` | Dev | 測試版 FastAPI 主後端 | OCI `http://dev-cloudprint-backend:8000` (Tunnel) | 同上，`cloudprint-edge` 內網轉發至 dev 容器 |
| `https://orca.quantumiceball.com` | 共用 | OrcaSlicer 雲端切片微服務 | OCI `http://orca-slicer:8000` (Tunnel) | 強制驗證 `Authorization: Bearer <ORCA_API_KEY>` |
| `https://moonraker.quantumiceball.com` | 硬體 | 家中印表機 Moonraker 橋接 | 樹莓派轉發 `http://192.168.0.156:7125` (Tunnel) | Cloudflare Zero Trust Access (`Service Auth`) + `X-Api-Key` |
| `https://webcam.quantumiceball.com` | 硬體 | 家中印表機 Webcam 橋接 | 樹莓派轉發 `http://192.168.0.156:8080` (Tunnel) | Cloudflare Zero Trust Access (`Service Auth`) |
| `https://assets.quantumiceball.com` | Prod | 正式版 R2 公開網址（供 OCI 後端抓 G-code） | R2 `cloudprint-assets` | 12 碼隨機命定性 `job_id` 雜湊 |
| `https://dev-assets.quantumiceball.com` | Dev | 測試版 R2 公開網址（供 OCI Dev 後端抓 G-code） | R2 `cloudprint-assets-dev` | 12 碼隨機命定性 `job_id` 雜湊 |

---

## 三、開源設計哲學

> 本專案定位為任何人皆可 Clone 並直接部署的 3D 列印雲端服務開源專案。

1. **無私有預設值 (No Private Presets)**：倉庫不預載任何硬編碼機台參數、內建 `.3mf` 基底或私有路徑；切片設定統一於啟動後由 `/admin` 上傳至持久化目錄 `data/profiles/`（`CUSTOM_PROFILES_DIR`）。
2. **嚴格指定、拒絕盲猜 (Strict Profile Selection)**：當未透過請求指定 `profile_id` 且未於後台 `runtime_config.json` 明確啟用 `.3mf` 時，系統立即報錯攔截（HTTP 422），絕不隨意挑選目錄下的 `.3mf` 切片。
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
- **單一 `.3mf` 專案設定檔架構**：取代過去維護數十個分散的 `machine` / `process` / `filament` JSON，直接讀取 OrcaSlicer 匯出的 `.3mf` 專案檔內建之 `Metadata/project_settings.config`（已將機台、工藝、線材完整攤平合併為單一 JSON）。
- **全後台上傳管理與遠端自動同步 (`data/profiles/`)**：
  - 專案不內建預設 `.3mf`，統一於 `/admin`「3MF 設定檔與材質」分頁上傳至持久化目錄 `data/profiles/`（`CUSTOM_PROFILES_DIR`），由 `runtime_config.json` 記錄當前啟用之 `active_profile_id`。
  - 啟用或上傳時自動同步至共享 `orca-slicer` 微服務（若遠端掛載目錄唯讀則自動寫入 `ORCA_SYNCED_PROFILES_DIR`），並自動解析機台名稱、工藝名稱、線材種類／色票／廠商、層高、填充率、噴嘴口徑、目標溫度、列印範圍 (`build_volume`) 與 8 碼設定雜湊 (`config_hash`)，再透過 `/api/v1/site-config` 同步給前台與 Cloudflare Worker。
- **嚴格指定機制（Fail-Fast）**：若請求未帶 `profile_id` 且後台尚未啟用任何 `.3mf`，或指定的 `{profile_id}.3mf` 不存在，立即拋出 `SlicerProfileError`（HTTP 422 `PROFILE_NOT_SPECIFIED` / `PROFILE_NOT_FOUND`），絕不任意抓檔案替補。

#### 4.2 多印表機驅動抽象層與群組管理 (`PrinterDriver` / `PrinterRegistry` / `AdminPrintersTab.vue`)
- **統一驅動抽象取代單機特例**：比照 `commerce` 金流外掛設計，`app/services/printer/` 定義 `PrinterDriver` 介面與 `PrinterCapabilities` 能力宣告（`supports_remote_dispatch`、`supports_telemetry`、`supports_camera`、`supports_timelapse`、`supports_pause_resume`、`supports_cancel`、`supports_emergency_stop`、`supports_firmware_restart`、`supports_manual_status`、`artifact_format`、`max_colors`）：
  - **`MoonrakerPrinterDriver` (`driver="moonraker"`)**：Klipper / Moonraker 網路自動化機台，具備完整遠端推檔開印、5 秒背景遙測、分級控制（`PAUSE` / `RESUME` / `CANCEL_PRINT` / `FIRMWARE_RESTART` / `M112`）、MJPEG 即時鏡頭與 `moonraker-timelapse` 縮時抓取。每台機台擁有獨立的 `MoonrakerClient`、`asyncio.Lock` 派工鎖與廣播器，多台機台並存時互不阻塞、急停不誤傷其他機台工單。
  - **`ManualArtifactDriver` (`driver="manual"`)**：手動下載／檔案匯出履約型機台（例如 Bambu Lab A1 Mini AMS 手動期、多色或工作坊外掛機台），以一等公民身分註冊於群組並綁定專屬 `.3mf` Profile；系統不自動推檔與不輪詢 Moonraker，改由 `/admin` 下載 `.3mf` 與手動標記 `printing` / `completed`（若有加裝外接 MJPEG 鏡頭網址仍可即時觀看）。
  - **未來驅動預留**：`PrinterConfig` 已預留 `driver_options`（並自動遮罩 `access_code` 等機密鍵），日後實作 `BambuLanPrinterDriver` (FTPS + MQTT) 只需新增一個 Driver 並將機台 `driver` 切換即可，訂單與通知層零改動。
- **`.env` 瘦身與後台熱重載 (`data/runtime_config.json`)**：
  - 所有機台 IP (`host`)、Webcam URL、鏡頭翻轉、縮時開關、綁定 `.3mf` Profile 與標籤均透過 `/admin`「🖨️ 印表機群組管理」分頁 CRUD 並持久化寫入 `data/runtime_config.json`（權限 `0600`），儲存即熱重載連線池，完全不依賴 `.env` 機台位址參數，免改 `.env`、免重啟容器。
  - **單機憑證唯寫遮罩與 SSRF 防護**：各機台可選擇「共用 `.env` 全域認證（`MOONRAKER_API_KEY` / `CF_ACCESS_*`）」或「此機台獨立憑證」，獨立憑證採唯寫保存、API 僅回傳 `has_api_key` / `has_cf_access` 布林值永不回傳明文；所有後台輸入網址均經 `validate_printer_url()` 檢核，放行區網 IP / Tailscale / 本機 / Tunnel HTTPS，阻擋雲端 Metadata (`169.254.0.0/16`)、link-local、`file://` 與內嵌帳密。
- **`printer_id` 單一事實來源與手動改派**：每筆訂單透過 `PrinterRegistry.resolve_for_order()` 依 `printer_id` → 綁定 `profile_id` → 標籤 `printer_tag` → 預設機台 正向解析負責機台；若訂單指定了尚未註冊的機台代號則 Fail-Safe 回傳 `None`，絕不誤派至其他機台。後台支援依機台篩選與對未開印訂單手動改派機台 (`POST /api/v1/admin/orders/{id}/assign-printer`)，為後續自動派單排程奠定基礎。

```mermaid
flowchart LR
    Order["訂單 (printer_id / profile_id / printer_tag)"] --> Reg["PrinterRegistry<br>(runtime_config.json 熱重載)"]
    Reg --> D1["MoonrakerPrinterDriver<br>遠端派工 · 遙測 · 縮時 · 鏡頭"]
    Reg --> D2["ManualArtifactDriver<br>.3mf 下載 · 手動標記 · 選配鏡頭"]
    Reg -. "未來擴充" .-> D3["BambuLanPrinterDriver<br>FTPS + MQTT"]
```

#### 4.3 計價、金流、即時日誌與營運規則熱更新 (`RuntimeConfigStore` + `log_stream`)
- 後台 `/admin` 可直接修改並持久化至 `data/runtime_config.json`（透過 `GET /api/v1/site-config` 即時同步至前台與 Cloudflare Worker）：
  - **透明計價公式**：`印製費 = max(最低起印費, ⌈克重 × 每克單價 + 分鐘 × 每分鐘工時費⌉)` + `超商運費`（預設 `price_per_gram=3`、`price_per_hour=30` 即 `NT$ 0.5/分鐘`、`min_print_fee=80`、`cvs_shipping_fee=60`，支援滿額免運 `free_shipping_threshold`，無額外後處理／質檢費）。
  - 金流模式 (`none` / `ecpay`)、綠界測試/正式環境切換、物流模式 (`mock` / `ecpay`)。
  - 首頁頂部商店公告 (`announcement`)、客服信箱/電話/營業時間，以及單次上傳大小上限 (`max_upload_size_mb`) 與切片逾時秒數 (`slice_timeout_sec`)。
- **跨服務即時系統日誌監測 (`/admin` 第五大分頁 `AdminLogsTab.vue`)**：
  - `backend`、`orca` 與 `mailer` 三個服務皆內建記憶體環形日誌廣播器 (`log_stream.py`)，自動遮罩 Bearer Token、Password 與密鑰欄位。
  - 主後端透過 HTTP/SSE 跨容器（亦支援跨主機）聚合三服務日誌，提供 `/admin` 依服務來源與等級即時篩選、串流與清空。

#### 4.4 獨立輕量郵件通知微服務與 R2 高畫質縮時連結架構 (`cloudprint-backend/mailer/` + `r2_storage.py`)
比照 `orca/` 切片微服務的獨立容器與金鑰隔離原則，交易郵件發送獨立拆為輕量 **`cloudprint-mailer`** 容器（無 `ffmpeg` 依賴、純 JSON 介面，隨 `docker compose --profile full` 或 `--profile mailer` 啟動，不對外暴露公網 Port，僅供 `cloudprint-edge` 內網以 `Authorization: Bearer <MAILER_API_KEY>` 呼叫）：

- **三種可插拔發信驅動 (`MAILER_PROVIDER`)**：
  - `resend`：走 HTTPS API（`api.resend.com`），免費 3,000 封／月，免受雲端主機封鎖 SMTP Port 影響，內建 429/5xx 指數退避重試。
  - `smtp`：通用標準 SMTP（STARTTLS `587` / SSL `465`），完美相容 **Oracle OCI Email Delivery**（免費 3,000 封／月；因信件僅數 KB 純 HTML 完全不受預設 2 MB 附件限制）、企業信箱與自架郵件伺服器。
  - `mock`：僅記錄脫敏日誌，不實際發信，供本地與測試環境驗證。
- **Cloudflare R2 高畫質縮時連結交付（免壓縮、零 CPU 負擔）**：
  - 列印完工時由主後端非同步向支援縮時的印表機抓取 `.mp4`，以純標準庫 AWS SigV4（[`r2_storage.py`](../cloudprint-backend/app/services/core/r2_storage.py)，零 `boto3` 依賴）串流上傳至 Cloudflare R2 `timelapses/{order_id}_{96bit_token}.mp4`（建議於 R2 後台設 30 天 Lifecycle Rule 自動過期清除），本機暫存檔立即刪除。
  - 公開連結持久化寫入訂單 `timelapse_url`：完工通知信僅夾帶連結按鈕（保留原畫質），顧客於 `/order/{id}` 追蹤頁亦可透過原生 `<video>` 直接線上播放與下載（Worker 亦提供支援 HTTP Range `206` 的 `/api/v1/timelapses/:filename` 邊緣串流）。
- **白標友善與零耦合金鑰**：發信憑證（`RESEND_API_KEY`、`SMTP_PASSWORD`）集中存放於 `.env.mailer`，搭配自有網域寄信（如 `noreply@your-domain.com`）與 Cloudflare Email Routing 轉寄客服信箱，完全不暴露個人信箱；未設定 `MAILER_URL` 時主後端完全靜默略過。

```mermaid
sequenceDiagram
    participant Backend as cloudprint-backend / dev
    participant Moonraker as Moonraker (moonraker-timelapse)
    participant R2 as Cloudflare R2 (timelapses/ · 30d TTL)
    participant Mailer as cloudprint-mailer (:8000 內網)
    participant Provider as Resend / OCI Email Delivery

    Note over Backend: 1. 訂單確認進入 queued（免金流／綠界入帳／後台放行）
    Backend->>Mailer: POST /send/order-confirmed (JSON, Bearer MAILER_API_KEY)
    Mailer->>Provider: 寄送訂單確認信（含 #token 追蹤連結）
    Mailer-->>Backend: 200 OK (寫入 order.notifications 冪等標記)

    Note over Backend: 2. 偵測到列印完工 (printing -> completed)
    loop 輪詢轉檔完成與檔案大小穩定（上限 TIMELAPSE_WAIT_TIMEOUT_SEC）
        Backend->>Moonraker: GET /server/files/list?root=timelapse
    end
    Backend->>Moonraker: GET /server/files/timelapse/{file}.mp4 (串流至暫存)
    Backend->>R2: PUT timelapses/{order_id}_{token}.mp4 (AWS SigV4)
    Note over Backend: 寫入 order.timelapse_url 並立即刪除本機暫存 .mp4
    Backend->>Mailer: POST /send/order-completed (純 JSON 含 timelapse_url)
    Mailer->>Provider: 寄送數 KB 完工通知信（附高畫質影片連結按鈕）
    Mailer-->>Backend: 200 OK (記錄 has_timelapse 與 timelapse_url)
```

#### 4.5 外部品牌共用平台與 Partner 內部整合閘道 (`/api/v1/internal/partner/*`)
為了讓同機內網 (`cloudprint-edge`) 上的其他垂直品牌服務（例如地形模型或客製化文創站）在不拆動 CloudPrint 既有金流、訂單與切片架構的前提下複用完整製造與收款基礎設施，系統提供內網專用的 Partner 閘道：

- **雙層隔離與 Fail-Closed 安全**：
  - **邊緣封鎖**：Cloudflare Worker ([`worker.js`](../cloudprint-frontend/worker.js)) 在公網層直接對 `/api/v1/internal/*` 與 `/api/v1/commerce/internal/*` 回傳 `404 NOT_FOUND`，確保端點僅能由同機 Docker 內網呼叫。
  - **金鑰與白名單驗證**：未設定 `PARTNER_API_KEY` 時一律回 `503` 關閉；每次呼叫須通過 `Authorization: Bearer <PARTNER_API_KEY>` 並命中 `PARTNER_APPS_JSON` 白名單（嚴格限制 `allowed_origin`、`fallback_checkout_url` 與選填 `callback_url`），防止開放重導向。
- **共用能力**：
  - **跨網域 7-11 電子地圖選店**：透過 12 碼 hex `ExtraData` Session 表（TTL 2 小時），使綠界 `/logistics/map/callback` 精準以 `window.opener.postMessage(data, allowed_origin)` 回傳原品牌前端。
  - **冪等結帳、重付與即時查單**：以 `(source_app, external_order_id)` 保證冪等；支援同單附掛 `source_3mf`（保存於 `data/fulfillment/{order_id}.3mf` 供 `/admin` 下載，逾時取消／刪單同步清理）、自訂 `brand_name` / `item_name` / `tracking_url`（綠界 `ClientBackURL` 與多品牌確認／完工信均直接導回外部品牌追蹤頁），以及付款／狀態變更時發送帶 `X-Partner-Signature`（HMAC-SHA256，失敗重試 3 次）之非同步回呼。

### 動態切片安全原則与多模型自動排盤

切片請求讀取當前啟用的 `{profile_id}.3mf` 後，由 `ProfileManager` 提取 `Metadata/project_settings.config`，並自動附帶 `--arrange 1` 由 OrcaSlicer 執行多模型熱床自動排盤（若同盤模型總面積超出單一熱床導致溢出至 `plate_2.gcode`，後端立即攔截並回傳 HTTP 422 `MODEL_OVERSIZE`）：
```bash
OrcaSlicer \
  --datadir "/tmp/run_{req_id}/datadir" \
  --slice 0 --curr-bed-type "High Temp Plate" --enable-support \
  --orient 0 --ensure-on-bed --arrange 1 \
  --load-settings "/tmp/run_{req_id}/profile_settings.json" \
  --outputdir "/tmp/run_{req_id}/" model_0.stl model_1.stl
```

若啟用遠端切片微服務（`REMOTE_SLICER_URL`），主後端僅轉發 `profile_id` 與 `orientation`（不允許呼叫端直接注入設定 JSON），確保所有切片皆使用容器與版本庫內建的受信任 `.3mf` 設定檔。

### 後端服務領域分層架構 (`app/services/` & `orca/` PEP 420 Namespace Packages)

為保持程式碼隨功能擴展依然整潔高內聚，後端全專案採無 `__init__.py` 的 PEP 420 Namespace Package 設計：
- `app/services/core/`：`admin_auth.py`（雙軌管理員驗證）、`runtime_config.py`（後台動態設定持久化）、`log_stream.py`（跨服務即時日誌聚合與遮罩）、`r2_storage.py`（純標準庫 AWS SigV4 R2 上傳）
- `app/services/orders/`：`store.py`（訂單狀態機與 SSE 推播）、`coupons.py`（優惠碼核銷與動態清單）
- `app/services/slicing/`：`slicer.py`（三層快取、受控強度檔位 `standard`/`durable`/`strong` 與 CLI/遠端調度）、`profiles.py`（`.3mf` 規格解析與切換）、`gcode_metadata.py`（G-code 解析與含工時費之動態計價）、`gcode_utils.py`（G-code 安全掃描）、`stl_utils.py`、`threemf_utils.py`、`printables.py`
- `app/services/printer/`：`base.py`（`PrinterDriver` / `PrinterCapabilities` / `PrinterConfig` 與 SSRF URL 驗證）、`drivers.py`（`MoonrakerPrinterDriver` 與 `ManualArtifactDriver`）、`registry.py`（`PrinterRegistry` 群組註冊、熱重載與 `resolve_for_order`）、`moonraker.py`（多實例 `MoonrakerClient` 與 `moonraker-timelapse`）、`camera.py`（多機台 WebSocket 影像廣播）、`camera_auth.py`（綁定 `printer_id` 之攝影機權限與一次性 ticket）、`dispatcher.py`（多機台派工鎖、能力導向調度與精準急停）
- `app/services/notifications/`：`mailer.py`（冪等訂單確認信、完工縮時 R2 直傳與呼叫獨立 `cloudprint-mailer` 微服務）
- `orca/`（獨立切片微服務模組化拆解）：`config.py`、`auth.py`、`threemf.py`、`gcode.py`、`profiles.py`、`slicer.py`、`log_stream.py`、`main.py`（統一由 `uvicorn orca.main:app` 啟動）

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

- **`status` 狀態機**：`pending_payment`（等待金流確認）→ `queued`（已付款或免金流確認入列）→ `printing` → `completed` / `failed` / `stopped` / `cancelled` / `payment_failed`（與後續 `shipped`）
- **`access_token`**：192-bit 隨機值（`token_urlsafe(24)`），用於訂單查詢、狀態 SSE 與列印期間攝影機/急停驗證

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

### 5.4 多機台農場管理（機台註冊與能力調度已落地，自動派單演算法規劃中）

#### `printers` — 機台群組註冊表（✅ 已落地於 `data/runtime_config.json`）
- 由 `RuntimeConfigStore` 持久化、`PrinterRegistry` 熱重載，透過 `/admin` 介面動態新增／編輯／停用／測試連線／刪除。
- 現行已支援 `moonraker`（Klipper 網路自動化）與 `manual`（手動下載 `.3mf`／`gcode` 履約）兩大驅動，並預留 `driver_options` 供未來無痛掛接 `bambu_lan` (FTPS+MQTT) 或 `octoprint`。
- 訂單透過 `printer_id` 單一事實來源與綁定 `profile_ids` 對應至目標機台，並支援後台手動改派 (`assign-printer`)。

#### `print_jobs` — 智慧自動派單與佇列排程（規劃中）
- 在既有 `PrinterRegistry` 與 `assign-printer` 基礎上，進一步解耦「訂單」與「排程任務」，支援拆單、重印與負載最佳化自動派單演算法（硬體邊界過濾 → 綁定線材／色槽匹配 → 閒置機台優先）。

#### `materials` — 材質與規格表
- 定義前台選單之耗材選項（材質、色彩、密度、溫度、單價）

#### `filament_spools` — 實體線材料捲追蹤表
- 避免印到一半斷料/空打造成成品報銷

### 5.5 金流與物流擴展（已整合 ECPay 金流與電子地圖，自動託運單規劃中）
- 已實作可插拔 Commerce 架構，支援綠界 ECPay AioCheckOut V5 刷卡、Webhook 驗章後自動轉 `queued` 及 7-11 C2C 電子地圖選店（亦可切換 `PAYMENT_PROVIDER=none` 免金流運行）
- 後續擴充：完工後自動呼叫物流 API 取得 7-11 寄件代碼、LINE Pay 支援

### 5.6 會員體系（規劃中）
- 使用者帳號與個人作品展示櫃

---

## 六、API 端點設計

### 後台管理端點 (`/api/v1/admin/*`，已實作)

受 `require_admin` 保護，支援 `Authorization: Bearer <ADMIN_TOKEN>` 或 Cloudflare Zero Trust Access JWT (`Cf-Access-Jwt-Assertion`) 雙軌認證：

| 方法 | 路徑 | 說明 |
| :--- | :--- | :--- |
| `GET` | `/api/v1/admin/orders` | 查詢所有狀態訂單（支援 `?printer_id=` 篩選與附掛 `printer_capabilities`）、統計數與全機台群組即時狀態 (`printers`) |
| `POST` | `/api/v1/admin/orders/{order_id}/approve` | 手動放行訂單進入 `queued` 排隊佇列 |
| `POST` | `/api/v1/admin/orders/{order_id}/assign-printer` | 將未開印訂單手動改派至群組內其他啟用中的列印機 (`printer_id`) |
| `GET` | `/api/v1/admin/orders/{order_id}/artifact-3mf` | 下載訂單附帶之 `.3mf` 工程檔（存於 `data/fulfillment/`） |
| `POST` | `/api/v1/admin/orders/{order_id}/mark-status` | 手動更新手動履約型機台 (`supports_manual_status=true`) 訂單狀態（`printing` / `completed`），完工自動寄信與發送 Partner 回呼 |
| `POST` | `/api/v1/admin/orders/{order_id}/sync-payment` | 主動呼叫綠界 `QueryTradeInfo/V5` 對帳查詢並驗章補單 |
| `POST` | `/api/v1/admin/orders/{order_id}/resend-email` | 管理員手動補寄指定訂單之確認信 (`order_confirmed`) 或完工縮時信 (`order_completed`) |
| `POST` | `/api/v1/admin/notifications/test` | 管理員發送測試信，驗證 `cloudprint-mailer` 微服務連線與發信驅動設定 |
| `POST` | `/api/v1/admin/orders/{order_id}/cancel` | 取消尚未開印訂單並清理未引用 G-code |
| `DELETE` | `/api/v1/admin/orders/{order_id}` | 刪除測試或已終止訂單紀錄（同步清理 `data/fulfillment/{id}.3mf`） |
| `GET/POST` | `/api/v1/admin/printers` | 查詢所有已註冊列印機（含能力、佇列數、即時遙測與遮罩憑證狀態）或新增列印機至 `runtime_config.json` |
| `PUT/DELETE` | `/api/v1/admin/printers/{printer_id}` | 更新既有列印機設定（熱重載連線池、唯寫憑證保護）或移除閒置列印機（列印中回 `409`） |
| `POST` | `/api/v1/admin/printers/test-connection` | 儲存前測試草稿機台連線（含 SSRF 檢查與既有機密回補） |
| `POST` | `/api/v1/admin/printers/{printer_id}/test` | 測試指定已儲存列印機即時連線 |
| `POST` | `/api/v1/admin/printer/dispatch` | 開印指定訂單或指定機台 (`printer_id`) 之 FIFO 佇列下一筆 |
| `POST` | `/api/v1/admin/printer/pause` | 暫停指定機台 (`printer_id`) 目前列印任務 (`PAUSE`，不重啟韌體) |
| `POST` | `/api/v1/admin/printer/resume` | 繼續指定機台 (`printer_id`) 已暫停的列印任務 (`RESUME`) |
| `POST` | `/api/v1/admin/printer/cancel` | 溫和終止指定機台 (`printer_id`) 列印任務 (`CANCEL_PRINT`，僅影響該機台訂單) |
| `POST` | `/api/v1/admin/printer/firmware-restart` | 對指定機台 (`printer_id`) 執行 `FIRMWARE_RESTART` |
| `POST` | `/api/v1/admin/printer/emergency-stop` | 對指定機台 (`printer_id`) 觸發緊急停止 (`M112`，隔離不影響其他機台) |
| `POST` | `/api/v1/admin/printer/camera/ticket` | 管理員不限狀態隨時換取綁定 `printer_id` 之 60 秒即時攝影機連線票券 |
| `GET` | `/api/v1/admin/slicer/profiles` | 列出所有已安裝 `.3mf` 設定檔與完整材質規格（線材、色票、溫度、層高、成型尺寸） |
| `POST` | `/api/v1/admin/slicer/profiles/{profile_id}/activate` | 線上切換目前預設啟用之 `.3mf` 切片設定檔（寫入 `runtime_config.json` 與 `active.json`） |
| `GET/PUT` | `/api/v1/admin/config` | 讀取或熱更新計價公式、免運門檻、金流/物流開關、優惠碼、網站公告、攝影機翻轉與營運限制 |

### 公開網站動態設定端點 (`/api/v1/site-config`，已實作)

| 方法 | 路徑 | 說明 |
| :--- | :--- | :--- |
| `GET` | `/api/v1/site-config` | 回傳前台即時費率、免運門檻、當前啟用 `.3mf` 材質與成型範圍、攝影機翻轉設定與商店公告 |

### 金流與物流端點 (`/api/v1/commerce/*`，已實作)

| 方法 | 路徑 | 說明 |
| :--- | :--- | :--- |
| `GET` | `/api/v1/commerce/config` | 查詢當前啟用之 `payment_provider` 與 `logistics_provider` |
| `POST` | `/api/v1/commerce/checkout` | 統一結帳入口（免金流直入 `queued`，或建立 `pending_payment` 回傳收銀台表單） |
| `POST` | `/api/v1/commerce/orders/{order_id}/repay` | 針對 `pending_payment` / `payment_failed` 訂單重開綠界收銀台並產生新 `MerchantTradeNo` |
| `POST` | `/api/v1/commerce/webhook/{provider}` | 接收金流背景付款通知（驗證 `CheckMacValue` 與金額後升級為 `queued`） |
| `POST` | `/api/v1/commerce/logistics/map` | 產生 7-11 C2C 超商電子地圖選店表單 |
| `POST` | `/api/v1/commerce/logistics/map/callback` | 接收選店結果並透過 `postMessage` 回傳結帳頁 |

### 郵件通知微服務端點 (`cloudprint-mailer`，內網專用，已實作)

僅供 `cloudprint-edge` 內網呼叫，所有 `/send/*` 端點皆強制驗證 `Authorization: Bearer <MAILER_API_KEY>`：

| 方法 | 路徑 | 說明 |
| :--- | :--- | :--- |
| `GET` | `/health` | 檢查微服務狀態、目前 `MAILER_PROVIDER`、`ffmpeg_available` 與 `max_attachment_mb` |
| `POST` | `/send/order-confirmed` | 寄送訂單確認信（JSON `OrderEmailPayload`，含追蹤連結與門市資訊） |
| `POST` | `/send/order-completed` | 寄送完工通知信（`multipart/form-data`：`payload` JSON + 選填 `timelapse` `.mp4`，自動壓縮並寄完即刪） |
| `POST` | `/send/test` | 發送連線測試信件 |

### 外部品牌 Partner 內部整合端點 (`/api/v1/internal/partner/*`，內網專用，已實作)

Cloudflare Worker 在公網邊緣直接封鎖 `/api/v1/internal/*` 回傳 `404`；僅供同機 Docker 內網 (`cloudprint-edge`) 攜帶 `Authorization: Bearer <PARTNER_API_KEY>` 並通過 `PARTNER_APPS_JSON` 白名單驗證後呼叫：

| 方法 | 路徑 | 說明 |
| :--- | :--- | :--- |
| `POST` | `/api/v1/internal/partner/logistics/map` | 發放含 12 碼 `ExtraData` Session 的綠界 7-11 電子地圖表單，選店後精準 `postMessage` 回原品牌網域 |
| `POST` | `/api/v1/internal/partner/checkout` | `multipart/form-data`（`payload` JSON + 選填 `gcode_file` / `source_3mf`）冪等建單、支援綠界結帳或 `skip_payment=true`、驗證 `tracking_url` 網域白名單並自動綁定 `printer_id` |
| `POST` | `/api/v1/internal/partner/orders/{identifier}/repay` | 針對待付款／付款失敗之 Partner 訂單重新產生新 `MerchantTradeNo` 付款表單 |
| `GET` | `/api/v1/internal/partner/orders/{identifier}` | 以 `external_order_id` 或內部 `order_id` 查詢權威訂單狀態、`printer_id` 與 `printer_driver` |

### 前台進階選單端點 (規劃中)

| 方法 | 路徑 | 說明 |
| :--- | :--- | :--- |
| `GET` | `/api/v1/config/options` | 前台選單（可用機台、線材、品質、計價規則） |

### 其餘現行已實作端點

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
| `POST` | `/api/v1/printer/dispatch-next` | 管理員調度列印（需 `ADMIN_TOKEN` 認證）|
| `GET` | `/api/v1/printer/queue` | 列印佇列（需 `ADMIN_TOKEN` 認證）|
| `POST` | `/api/v1/printer/emergency-stop` | 緊急停止（需 `ADMIN_TOKEN` 認證或當前列印中訂單之 `X-Order-Token`）|
| `POST` | `/api/v1/orders/lookup` | 訂單查詢（透過 JSON Body 或 `X-Order-Token` 驗證）|
| `GET` | `/api/v1/orders/{identifier}/stream` | 單筆訂單即時狀態變更 SSE 推播（透過 `X-Order-Token` 或 `ADMIN_TOKEN` 驗證）|
| `GET` | `/api/v1/orders/{identifier}` | 訂單詳情查詢（透過 `X-Order-Token` 或 `ADMIN_TOKEN` 驗證）|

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

完整設定請見 [`cloudprint-backend/.env.example`](../cloudprint-backend/.env.example)、[`cloudprint-backend/app/commerce/.env.commerce.example`](../cloudprint-backend/app/commerce/.env.commerce.example) 與 [`cloudprint-backend/mailer/.env.mailer.example`](../cloudprint-backend/mailer/.env.mailer.example)

| 變數 | 預設值 | 說明 |
|------|--------|------|
| `MOCK_SLICER` | `false` | Mock 模式 |
| `ORCA_SLICER_PATH` | `/Applications/OrcaSlicer.app/...` | OrcaSlicer 執行檔路徑 |
| `ORCA_PROFILES_DIR` | `./orca/profiles` | `.3mf` 切片設定檔存放目錄 |
| `ORCA_ACTIVE_PROFILE` | `""` | 指定啟用之 `.3mf` 設定檔 ID（若未設則讀取 `orca/profiles/active.json`） |
| `SLICE_TIMEOUT_SEC` | `120` | 切片超時秒數 |
| `PRICE_PER_GRAM` | `3` | 每克單價 |
| `MIN_PRINT_FEE` | `80` | 最低起印費 |
| `SHIPPING_FEE` | `60` | 運費預設值（`.env.example` 示範設為 `38`）|
| `MOONRAKER_HOST` | `""` *(選填)* | 首次啟動自動匯入預設機台之 Moonraker URL；建議改由 `/admin`「印表機群組管理」寫入 `data/runtime_config.json` |
| `MOONRAKER_API_KEY` | `""` *(選填)* | 全域共用 Moonraker 授權金鑰（機台於後台可選「共用 `.env`」或設定單機獨立唯寫金鑰） |
| `WEBCAM_STREAM_URL` | `""` *(選填)* | 首次啟動自動匯入預設機台之攝影機 MJPEG 串流 URL（建議由 `/admin` 維護） |
| `WEBCAM_SNAPSHOT_URL` | `""` *(選填)* | 首次啟動自動匯入預設機台之攝影機快照 URL（建議由 `/admin` 維護） |
| `CF_ACCESS_CLIENT_ID` | `""` *(選填)* | 全域共用 Cloudflare Zero Trust Service Token ID（亦支援於 `/admin` 設定單機獨立憑證） |
| `CF_ACCESS_CLIENT_SECRET` | `""` *(選填)* | 全域共用 Cloudflare Zero Trust Service Token Secret |
| `CF_ACCESS_TEAM_DOMAIN` | `""` | Cloudflare Zero Trust 團隊網域（供 `/admin` JWT 驗證，選填）|
| `CF_ACCESS_AUD` | `""` | Zero Trust Access Application Audience (AUD) Tag |
| `CF_ACCESS_ALLOWED_EMAILS` | `""` | 允許登入管理後台之 Email 白名單（逗號分隔，選填）|
| `PAYMENT_PROVIDER` | `none` | 金流外掛名稱（`none` 免付款直入佇列 \| `ecpay` 綠界刷卡）|
| `LOGISTICS_PROVIDER` | `mock` | 物流選店外掛（`mock` 內建門市 \| `ecpay` 綠界 7-11 電子地圖）|
| `PUBLIC_FRONTEND_URL` | `https://cloudprint.quantumiceball.com` | 金流付款後「返回商店」跳轉前端基準網址 |
| `PUBLIC_BACKEND_URL` | `https://api.quantumiceball.com` | 接收金流 Webhook 與電子地圖回呼之後端基準網址 |
| `ECPAY_TEST_MODE` | `true` | `.env.commerce`：是否使用綠界 Stage 測試環境金鑰 |
| `ECPAY_PAYMENT_METHODS` | `Credit` | `.env.commerce`：綠界允許之付款方式（`Credit` / `ALL` 等）|
| `ORCA_API_KEY` | — | OrcaSlicer 切片微服務 Bearer 驗證金鑰 |
| `MAILER_URL` | `""` | 主後端 `.env`：郵件微服務內網網址（例 `http://cloudprint-mailer:8000`；留空則靜默略過寄信） |
| `MAILER_API_KEY` | `""` | 主後端 `.env` 與 `.env.mailer`：郵件微服務 Bearer 驗證金鑰（兩端須一致） |
| `MAILER_BRAND_NAME` | `CloudPrint 3D` | 主後端 `.env`：信件標題與頁尾顯示之品牌名稱 |
| `TIMELAPSE_ENABLED` | `true` | 主後端 `.env`：列印完工時是否自動向 `moonraker-timelapse` 抓取縮時影片隨信附上 |
| `TIMELAPSE_WAIT_TIMEOUT_SEC` | `90` | 主後端 `.env`：完工後輪詢等待 Moonraker 轉檔之最長秒數 |
| `TIMELAPSE_DELETE_AFTER_SEND` | `false` | 主後端 `.env`：縮時影片寄出後是否順手刪除印表機端原縮時檔 |
| `MAILER_PROVIDER` | `mock` | `.env.mailer`：發信驅動（`resend` \| `smtp` \| `mock`） |
| `MAILER_FROM_NAME` / `MAILER_FROM_EMAIL` | — | `.env.mailer`：寄件者名稱與已驗證之寄件信箱 |
| `RESEND_API_KEY` / `SMTP_*` | — | `.env.mailer`：Resend API Key 或 SMTP 主機／帳號／應用程式密碼 |
| `MAILER_MAX_ATTACHMENT_MB` | `8` | `.env.mailer`：單封郵件 MP4 附件上限（MB），超過自動以 `ffmpeg` 壓縮 |
| `PARTNER_API_KEY` | `""` *(選填)* | 主後端 `.env`：外部品牌 Partner 內網呼叫 `/api/v1/internal/partner/*` 之 Bearer 驗證金鑰（留空則 `503` Fail-Closed） |
| `PARTNER_WEBHOOK_SECRET` | `""` *(選填)* | 主後端 `.env`：寄送訂單付款／狀態變更回呼時計算 `X-Partner-Signature` (HMAC-SHA256) 之共享金鑰 |
| `PARTNER_APPS_JSON` | `""` *(選填)* | 主後端 `.env`：外部品牌白名單單行 JSON（限定各 `app_id` 之 `allowed_origin`、`fallback_checkout_url` 與選填 `callback_url`） |
| `OCI_DEPLOY_MODE` | `orca-only` | OCI 容器編排模式（`orca-only` 僅跑切片；`full` 同時啟動主後端 + 切片 + 郵件微服務） |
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
- [ ] 建立獨立資料庫模型（PostgreSQL / SQLite SystemSetting）

### Phase 3：後台管理 API 與 Admin 前端 ✅
- [x] `.3mf` Profile 清單查詢與線上熱切換 API（自動解析材質、色票、層高、填充率並同步遠端 `orca`）
- [x] Vue Router `/admin` 控制台 (`AdminView.vue`) 與雙軌認證（`ADMIN_TOKEN` + Zero Trust JWT）
- [x] 訂單總覽／手動放行／取消／刪除／指定機台開印調度
- [x] 溫和列印控制（暫停 `PAUSE`／恢復 `RESUME`／終止 `CANCEL_PRINT`／急停 `M112`／韌體重啟 `FIRMWARE_RESTART`）與全時段懸浮攝影機小窗
- [x] 線上動態調價（含免運門檻、7-11 店到店運費）、金流切換與商店公告熱更新 (`RuntimeConfigStore` + `/api/v1/site-config`)

### Phase 4：綠界金流與物流串接
- [x] 綠界 AioCheckOut V5 `Credit` 刷卡結帳、同頁跳轉、`CheckMacValue` + 金額驗章與 UTF-8 Webhook 解析
- [x] 顧客端失敗重付 (`/repay` + `trade_attempts`)、管理後台 `QueryTradeInfo/V5` 主動對帳 (`/sync-payment`) 與結帳條款/退換貨須知揭露
- [x] 7-11 C2C 物流電子地圖彈窗選店回傳整合（單一純取貨物流）
- [x] 未付款訂單待機確認畫面（`OrderView.vue`）與訂單狀態即時 SSE 串流 / D1 背景狀態同步
- [ ] 綠界自動建立 7-11 C2C 物流託運單／寄件代碼 API
- [ ] 擴充非即時付款方式（ATM 虛擬帳號 / 超商代碼等 `ALL` 選項與 3~7 天未繳逾期追蹤）

### Phase 5：通知、外網部署與上線營運 ✅
- [x] OCI Ampere A1 (`--profile full`) + Cloudflare Workers/R2/D1 線上雲端架構部署（停用公開 `.workers.dev` 與 Preview URLs）
- [x] `main`（正式）/ `develop`（測試）雙環境隔離與自動化部署（`deploy-frontend.yml` + `deploy-oci.yml` 經 `cloudprint-edge` 共用 `orca-slicer` 與 Tunnel）
- [x] GitHub Actions 自動化測試與前端建置驗證流水線 (`ci.yml`)
- [x] 獨立 Email 通知與縮時攝影壓縮微服務 (`cloudprint-mailer`：Resend / SMTP / Mock + `moonraker-timelapse` 自動附檔)
- [x] 外部品牌 Partner 內網整合介面 (`/api/v1/internal/partner/*`、跨網域 7-11 選店、多色 `.3mf` 切片與多品牌通知)

### Phase 6：多機台農場與進階排盤
- [x] 多模型同時上傳、份數調整與 OrcaSlicer `--arrange 1` 自動排盤（含多色 `.3mf` `preserve_3mf` 模式）
- [x] 多印表機驅動抽象層 (`PrinterDriver` / `PrinterRegistry`)、後台動態機台群組管理 (`runtime_config.json`) 與訂單手動改派 (`assign-printer`)
- [ ] 自動派單排程演算法 (`print_jobs` 負載平衡) 與 `BambuLanPrinterDriver` (FTPS + MQTT) 實作
- [ ] 線材料捲餘量追蹤與會員作品展示櫃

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
