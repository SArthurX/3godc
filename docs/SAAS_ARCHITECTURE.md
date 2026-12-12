# CloudPrint SaaS 架構與現階段開發紀錄

> **狀態**：⏸ **暫停推進（Phase 1 已完成並驗證）**  
> **決策背景**：先將重心移回 `main` 分支的旗艦 3D 代印店正式上線與測試市場水溫；待真實訂單與商業模式驗證後，再從本文件記錄的斷點無痛接續 Phase 2。  
> **最後更新**：2026-12-13  
> **對應分支**：`develop` / `feat/saas-v2`（Phase 1 完整實作）；`main` 維持乾淨的單一旗艦工作室正式版。

---

## 1. 商業定位與核心設計原則

### 1.1 商業路線（Route A — BYOG，Shopify for 3D Printing）
- **店家自帶金流（Bring Your Own Gateway）**：平台不經手貨款、零抽成，由店家於後台填入自己的綠界 ECPay 金鑰（AES/Fernet 加密儲存），未來預留 Stripe 支援跨國店家。
- **三階訂閱方案（取代抽成，對應算力與維運成本）**：

| 方案代碼 | 方案名稱 | 建議月費 | 報價引擎 | 3D G-code 預覽 | 機台連線 | 材質 / 機台上限 | 每月切片額度 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `free` | 免費入門版 | NT\$ 0 | 純幾何演算法（0 Orca CPU） | 停用（僅 3D STL 模型預覽） | 手動下載原檔印製 | 3 組材質 / 1 台機台 | 0（純幾何無限） |
| `pro` | 進階切片版 | NT\$ 299 | OrcaSlicer 雲端精準切片 | 開放（互動式 3D 逐層播放） | 手動下載原檔／G-code | 15 組材質 / 5 台機台 | 500 次 / 月 |
| `studio` | 專業連線版 | NT\$ 799 | OrcaSlicer 雲端精準切片 | 開放（互動式 3D 逐層播放） | Outbound Edge Agent 直連（Phase 2） | 50 組材質 / 25 台機台 | 3,000 次 / 月 |

### 1.2 核心工程原則
1. **PostgreSQL 16 為唯一真相來源（Single Source of Truth）**：所有 SaaS 資料表皆強制綁定 `tenant_id` 與複合唯一鍵／索引，徹底避免 JSON 檔案併發覆寫與 D1 裂腦。本地測試自動降級使用 `sqlite+aiosqlite`。
2. **零密碼維護（Google Auth Only）**：全面使用 Google Identity Services（OIDC RS256 驗簽），省去密碼雜湊、驗證信、重設密碼與撞庫防護成本。
3. **不干擾旗艦主站**：根路徑 `/` 維持原本旗艦店介面（[HomeView.vue](../cloudprint-frontend/src/views/HomeView.vue)）與完整 SEO/AEO/GEO；SaaS 入口獨立在 `/saas`，租戶賣場位於 `/s/:slug`。
4. **務實資安原則**：不追求過度繁瑣的企業合規，但守住「多租戶絕對隔離、金鑰加密、CSRF/限流基本盤、容器降權」等底線。

---

## 2. 系統總覽架構

```mermaid
flowchart TB
    subgraph Client["前端 SPA (Vue 3 + Tailwind v4 + Three.js)"]
        Flagship["/ 旗艦店 (HomeView)"]
        SaasLanding["/saas 平台方案頁 (LandingView)"]
        AuthUI["/login & /register (Google Sign-In + 1步開店)"]
        Dashboard["/dashboard 商家後台 (DashboardView)"]
        Storefront["/s/:slug 租戶賣場 (ShopView + 3D模型/G-code預覽)"]
        TrackUI["/s/:slug/order/:no 顧客查單 (ShopOrderView)"]
    end

    subgraph Edge["Cloudflare Workers 邊緣層"]
        Worker["worker.js (靜態資產 + SEO + /api/* 反向代理)"]
    end

    subgraph OCI["OCI Docker Compose (full profile)"]
        Backend["cloudprint-backend (FastAPI + SQLAlchemy 2 Async)"]
        Postgres[("PostgreSQL 16 (default 內網隔離)")]
        Orca["orca-slicer (cap_drop: ALL, 跨環境共用)"]
        Mailer["cloudprint-mailer (OCI SMTP)"]
    end

    Google["Google Identity Services / OIDC JWKS"]
    ECPay["店家自有綠界 ECPay (BYOG)"]

    Client --> Worker --> Backend
    AuthUI <--> Google
    Backend -.->|RS256 公鑰快取驗簽| Google
    Backend --> Postgres
    Backend -->|Pro/Studio 精準切片| Orca
    Backend --> Mailer
    Storefront -->|結帳跳轉| ECPay
    ECPay -->|Webhook /api/v1/shops/webhooks/ecpay/:tenant_id| Backend
```

---

## 3. 現階段完整流程（Phase 1 已完成並驗證）

### 3.1 店家註冊與登入流程（Google Auth）

```mermaid
sequenceDiagram
    participant Owner as 機主瀏覽器
    participant GIS as Google Identity Services
    participant API as Backend (/api/v1/auth/*)
    participant DB as PostgreSQL

    Owner->>API: GET /api/v1/auth/config
    API-->>Owner: { google_enabled, google_client_id }
    Owner->>GIS: 點擊「使用 Google 繼續」
    GIS-->>Owner: 回傳 RS256 ID Token (credential)
    Owner->>API: POST /api/v1/auth/google { credential }
    API->>API: 以快取的 Google JWKS 驗簽 RS256 (aud/iss/exp/email_verified)
    API->>DB: 依 google_sub (或 email) 查詢 User 與 TenantMembership

    alt 既有店家（已有 TenantMembership）
        API->>DB: 寫入 RefreshToken (SHA-256 雜湊)
        API-->>Owner: Set-Cookie (HttpOnly cp_access + cp_refresh) + needs_onboarding=false
        Owner->>Owner: 直接跳轉 /dashboard
    else 首次登入（尚無商店）
        API->>DB: 建立 User (google_sub, email, avatar_url)
        API-->>Owner: { needs_onboarding: true, onboarding_token (15分), profile }
        Owner->>API: POST /api/v1/auth/onboarding { onboarding_token, shop_name, shop_slug, region, currency }
        API->>DB: 建立 Tenant(free) + TenantMembership(owner) + 預設 PLA 材質 + 預設 manual 機台
        API-->>Owner: Set-Cookie (HttpOnly cp_access + cp_refresh)
        Owner->>Owner: 跳轉 /dashboard
    end
```

### 3.2 顧客在 `/s/:slug` 估價、3D 預覽與下單流程

1. **載入商店規格**：`GET /api/v1/shops/{slug}/config` 取得商店品牌、公告、公開材質列表（含各材質覆寫單價、線材色碼、熱床尺寸）、配送方式與方案能力（`quote_engine`、`gcode_preview`）。
2. **互動 3D 模型預覽**：顧客拖放 `.stl`（或 `.3mf`）後，前端 [StlPreview.vue](../cloudprint-frontend/src/components/StlPreview.vue) 立即在瀏覽器渲染 Three.js 模型；切換材質卡片會即時變換線材顏色並更新熱床格線與超限警示，拖拉縮放滑桿即時反映尺寸。
3. **依方案分流報價**：`POST /api/v1/shops/{slug}/quote`
   - **Free 方案 (`quote_engine = geometric`)**：由 [geometric_estimator.py](../cloudprint-backend/app/services/slicing/geometric_estimator.py) 純 Python 解析 Binary/ASCII STL 與 3MF 網格體積／表面積／懸垂面估算克重與工時（不佔用 Orca CPU），回傳 `gcode_available: false`。
   - **Pro / Studio 方案 (`quote_engine = orca`)**：檢查當月 `SliceJob` 切片額度後，呼叫 OrcaSlicer（若該材質有上傳租戶 `.3mf` 會自動以 `t_{tenant_id[:8]}_{slug}` 同步至遠端 Orca 再切片），保存 G-code 並回傳 `gcode_url`。前端 [GcodePreview.vue](../cloudprint-frontend/src/components/GcodePreview.vue) 自動載入並解鎖「3D 切片路徑」逐層播放分頁。
4. **優惠碼與結帳**：
   - `POST /api/v1/shops/{slug}/validate-coupon`：僅驗證該 `tenant_id` 底下啟用中且未過期／未達上限之優惠碼。
   - `POST /api/v1/shops/{slug}/checkout`：在 SQL 層以原子 `UPDATE ... WHERE used_count < max_uses` 遞增優惠碼使用次數防止併發超用。若店家有設定綠界 BYOG 金鑰則產出綠界表單並跳轉付款，否則直接成立訂單並跳轉 `/s/{slug}/order/{order_number}#token=...`。
5. **BYOG 綠界背景回呼**：`POST /api/v1/shops/webhooks/ecpay/{tenant_id}`（已於全域 CSRF middleware 豁免，由該租戶獨立解密後的 HashKey/HashIV 驗證 `CheckMacValue` 與金額後更新訂單狀態為 `queued`）。
6. **店家後台履約 (`/dashboard`)**：
   - 訂單管理：切換狀態（`queued` → `printing` → `completed` / `shipped` / `cancelled`）、下載顧客原始 3D 模型（強制帶 `X-Content-Type-Options: nosniff` 與安全檔名）。
   - 材質與 `.3mf` 設定檔管理：手動建立或上傳 `.3mf` 自動解析線材／層高／熱床，並可針對個別材質覆寫克重／工時單價。
   - 機台管理、優惠碼管理、商店設定（品牌／定價／加密金流憑證）與開發測試用三階方案切換。

---

## 4. 資料庫結構（PostgreSQL 16 + Alembic）

定義於 [models.py](../cloudprint-backend/app/db/models.py)，遷移檔位於 [0001_saas_core_tables.py](../cloudprint-backend/alembic/versions/0001_saas_core_tables.py) 與 [0002_google_oauth.py](../cloudprint-backend/alembic/versions/0002_google_oauth.py)（另於 [base.py](../cloudprint-backend/app/db/base.py) 的 `init_db()` 內建冪等 `ALTER TABLE` 保護既有測試庫）：

| 資料表 | 用途 | 關鍵隔離 / 唯一約束 |
| :--- | :--- | :--- |
| `users` | 店家使用者帳號 | `google_sub` (UNIQUE), `email` (UNIQUE), `avatar_url`, `password_hash` (NULLABLE) |
| `tenants` | 商店租戶主檔 | `slug` (UNIQUE), `plan`, `region`/`locale`/`currency`, `commerce_secrets_enc` (Fernet) |
| `tenant_memberships` | 使用者與商店關聯及角色 (`owner`/`operator`/`viewer`) | PK `(tenant_id, user_id)` |
| `refresh_tokens` | 登入 Refresh Token 雜湊與撤銷紀錄 | `token_hash` (UNIQUE), `revoked_at`, `expires_at` |
| `slicer_profiles` | 租戶多材質／`.3mf` 切片設定檔與覆寫單價 | `UNIQUE(tenant_id, slug)` |
| `printers` | 租戶機台清單與驅動類型 (`manual` / `agent_ws`) | `UNIQUE(tenant_id, code)` |
| `agent_tokens` | Phase 2 預留：Edge Agent 認證權杖雜湊 | `token_hash` (UNIQUE), `tenant_id`, `printer_id` |
| `slice_jobs` | 租戶估價與切片紀錄（亦用於計算每月 Orca 額度） | `INDEX(tenant_id, created_at)` |
| `coupons` | 租戶專屬優惠碼與原子使用次數 | `UNIQUE(tenant_id, code)` |
| `orders` | 租戶訂單主檔、金額快照與追蹤權杖雜湊 | `UNIQUE(tenant_id, order_number)` |

---

## 5. Phase 1 實作檔案地圖

### 後端（`cloudprint-backend/`）
- **核心與資料庫**：[app/config.py](../cloudprint-backend/app/config.py)、[app/db/base.py](../cloudprint-backend/app/db/base.py)、[app/db/models.py](../cloudprint-backend/app/db/models.py)、[alembic.ini](../cloudprint-backend/alembic.ini)、[alembic/env.py](../cloudprint-backend/alembic/env.py)、[alembic/versions/0001_saas_core_tables.py](../cloudprint-backend/alembic/versions/0001_saas_core_tables.py)、[alembic/versions/0002_google_oauth.py](../cloudprint-backend/alembic/versions/0002_google_oauth.py)
- **安全與認證**：[app/services/security/google_oauth.py](../cloudprint-backend/app/services/security/google_oauth.py)、[app/services/security/auth.py](../cloudprint-backend/app/services/security/auth.py)、[app/services/security/crypto.py](../cloudprint-backend/app/services/security/crypto.py)、[app/services/security/rate_limit.py](../cloudprint-backend/app/services/security/rate_limit.py)
- **商業與估價引擎**：[app/services/billing/plans.py](../cloudprint-backend/app/services/billing/plans.py)、[app/services/slicing/geometric_estimator.py](../cloudprint-backend/app/services/slicing/geometric_estimator.py)
- **SaaS API 路由**：[app/api/v1/auth.py](../cloudprint-backend/app/api/v1/auth.py)、[app/api/v1/dashboard.py](../cloudprint-backend/app/api/v1/dashboard.py)、[app/api/v1/shops.py](../cloudprint-backend/app/api/v1/shops.py)、[app/api/v1/router.py](../cloudprint-backend/app/api/v1/router.py)、[app/main.py](../cloudprint-backend/app/main.py)
- **自動化測試**：[tests/test_geometric_and_plans.py](../cloudprint-backend/tests/test_geometric_and_plans.py)、[tests/test_saas_phase1.py](../cloudprint-backend/tests/test_saas_phase1.py)（涵蓋 RSA2048 Google OIDC 驗簽、開店流程、跨租戶隔離、CSRF、BYOG 加密、三階方案切換）

### 前端（`cloudprint-frontend/`）
- **路由與狀態**：[src/main.js](../cloudprint-frontend/src/main.js)、[src/App.vue](../cloudprint-frontend/src/App.vue)、[src/composables/useAuth.js](../cloudprint-frontend/src/composables/useAuth.js)、[index.html](../cloudprint-frontend/index.html)
- **SaaS 頁面**：[src/views/LandingView.vue](../cloudprint-frontend/src/views/LandingView.vue)（`/saas`）、[src/views/AuthView.vue](../cloudprint-frontend/src/views/AuthView.vue)（`/login`、`/register`）、[src/views/DashboardView.vue](../cloudprint-frontend/src/views/DashboardView.vue)（`/dashboard`）、[src/views/ShopView.vue](../cloudprint-frontend/src/views/ShopView.vue)（`/s/:slug`）、[src/views/ShopOrderView.vue](../cloudprint-frontend/src/views/ShopOrderView.vue)（`/s/:slug/order/:orderNumber`）
- **共用 3D 元件強化**：[src/composables/useStlViewer.js](../cloudprint-frontend/src/composables/useStlViewer.js)、[src/components/StlPreview.vue](../cloudprint-frontend/src/components/StlPreview.vue)、[src/components/GcodePreview.vue](../cloudprint-frontend/src/components/GcodePreview.vue)、[src/composables/useGcodeViewer.js](../cloudprint-frontend/src/composables/useGcodeViewer.js)

---

## 6. 資安防禦現況（已落實）

- **身分與跨站防禦**：Google OIDC RS256 驗簽（嚴格驗證 `aud`/`iss`/`exp`/`email_verified`）＋ `HttpOnly` / `SameSite=Lax` JWT Cookie ＋ `X-CloudPrint-Client: 1` 自訂標頭防 CSRF（僅豁免金流／物流外部 Webhook）。
- **多租戶資料與檔案隔離**：所有 Dashboard 查詢一律以 Auth Token 內的 `tenant_id` 過濾；模型與 G-code 存於 `data/tenants/{tenant_id}/`，下載強制檢查 `Path.resolve().is_relative_to(tenant_root)`、淨化檔名並帶 `X-Content-Type-Options: nosniff`。
- **金鑰加密**：BYOG 綠界金鑰以 Fernet（AES-128-CBC + HMAC-SHA256）加密存入資料庫，API 回應只回傳遮罩／布林狀態，絕不回傳明文。
- **基礎抗濫用與防磁碟耗盡**：登入／開店／估價／查單皆具 IP 滑動視窗限流；未綁訂單之估價 G-code 24 小時 TTL 過期，背景排程每小時清理孤兒暫存檔。
- **基礎設施隔離**：`postgres` 僅掛 `default` 內網、不對外開 port；`orca` 容器套用 `cap_drop: ALL` 與 `no-new-privileges:true`。

---

## 7. 環境變數與部署備忘（`develop` OCI）

在 [docker-compose.yml](../cloudprint-backend/docker-compose.yml) 與 [.github/workflows/deploy-oci.yml](../.github/workflows/deploy-oci.yml) 中，`develop` 會自動啟動獨立的 `dev-cloudprint-postgres` 與 `dev-cloudprint-backend`（共用正式機 `orca-slicer` 與 `cloudflared`），並在 `.env` 缺少 `JWT_SECRET` / `SECRET_ENCRYPTION_KEY` 時自動產生持久化隨機金鑰。

唯一需手動填入 OCI `.env` 的設定：
```env
GOOGLE_CLIENT_ID=你的ClientID.apps.googleusercontent.com
```
（於 Google Cloud Console 建立 Web OAuth Client ID，在 **Authorized JavaScript origins** 填入 `https://dev.cloudprint.quantumiceball.com`、`https://cloudprint.quantumiceball.com` 與本機測試用的 `http://localhost:5173`，**Redirect URIs 可留空**。）

---

## 8. 未來重啟 SaaS 時的續接路線圖（Phase 2 ~ Phase 4）

> 當 `main` 旗艦店完成市場驗證、確定要對外招募其他 3D 列印機主時，從以下項目繼續開發即可：

### Phase 2 — Studio 方案：Outbound Edge Agent 機台直連（最高價值）
1. **雲端 WebSocket Broker**（`app/api/v1/agent.py` + `app/services/printer/agent_broker.py`）：
   - 支援 `agent_tokens` 核發／撤銷與 `wss://.../api/v1/agent/ws` 雙向長連線。
   - 強制由**機主本機主動外連雲端**（完全不讓使用者在雲端填內網 IP，根治 SSRF 與免開 Port／免設 Tunnel）。
2. **輕量 `cloudprint-agent/` 客戶端**（Python 單一腳本／Docker image）：
   - 機主在樹莓派或區網電腦跑一行指令即可橋接本機 Moonraker / Klipper / OctoPrint / Bambu LAN。
   - 接收雲端派工指令（下載加密限時 G-code 連結 → 上傳本機機台開印）、每 3–5 秒回報溫度與進度、完工觸發縮時上傳 R2。
3. **後台與顧客頁整合**：
   - `/dashboard` 新增機台配對 Token 產生器、線上綠燈狀態與「一鍵派工開印」按鈕。
   - `/s/:slug/order/:orderNumber` 在 Studio 方案開放即時溫度／進度條與攝影機串流。

### Phase 3 — 商業化收費與高併發擴展
1. **平台訂閱扣款**：移除 `/api/v1/dashboard/plan` 的自助免費切換，改接綠界定期定額（台灣）與 Stripe Subscriptions（國際），依 Webhook 自動升降階 `tenants.plan`。
2. **非同步切片佇列**：導入 Redis + Worker（ARQ / Celery），把耗時 15–120 秒的 OrcaSlicer 切片與限流計數從單機記憶體抽離，支援多 Worker 水平擴展。
3. **跨國金流與多語系**：在 `shops.py` 補上 `StripePaymentGateway`（`currency != TWD`）與前端 `vue-i18n`（`zh-TW` / `en`）。

### Phase 4 — 統一架構與白牌／開源準備
1. **Dogfooding**：將旗艦店 `/` 切換為讀取資料庫中的預設主租戶（徹底退役 `orders.json`、`runtime_config.json` 與 Worker D1 雙寫）。
2. **開源清理**：移除 `wrangler.json` 與頁尾中的個人資源硬編碼，補齊根目錄 `LICENSE` 與單鍵自架用 `docker-compose.standalone.yml`。

---

## 9. 切回 `main` 專注測試水溫（現在的操作）

目前 `develop`（`a3a8ce8`）與 `feat/saas-v2` 皆已完整保存所有 SaaS Phase 1 程式碼與本文件。要切回原本的旗艦店專心上線驗證，只需：

```bash
git checkout main
```

`main` 維持在 `ac1af71`（單一旗艦工作室完成版：含模組化 Orca、多服務即時 Log、Email + R2 縮時通知、`NT$ 0.5/分` 工時費、SEO/AEO/GEO 與 4 步前導教學），完全不受 SaaS 分支影響。
