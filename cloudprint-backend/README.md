# CloudPrint Backend

無人化 3D 列印服務平台 — 後端 API 與雲端切片服務。

支援 **高彈性三模組解耦架構**（切片 Slicer / 主後端 Backend / 印表機橋接 Touch），可依環境需求透過 `.env` 與 Docker Compose Profiles 隨時切換部署拓撲。

---

## 🏗️ 彈性部署拓撲（3 種運作模式隨時切換）

系統分為四大獨立積木，完全透過環境變數與後台設定銜接，無須修改程式碼即可自由組合：
1. **Slicer（切片微服務 `orca/`）**：由 `REMOTE_SLICER_URL` 控制（留空則呼叫本機 CLI，設定則轉發給遠端容器）。
2. **Backend（主後端與訂單佇列 `app/`）**：由 Cloudflare Worker 的 `TUNNEL_BACKEND_URL` 控制路由目標。
3. **Mailer（郵件通知微服務 `mailer/`）**：由 `MAILER_URL` 與 `MAILER_API_KEY` 控制（未設定時靜默略過）。
4. **Touch（印表機群組：Moonraker + Bambu Bridge + Webcam）**：統一於 `/admin`「印表機群組管理」寫入 `data/runtime_config.json` 並熱重載，支援 `moonraker`、`bambu_bridge`（搭配居家 RPi 上的 [`bambu-bridge/`](../bambu-bridge/README.md)）與 `manual` 三種驅動，不需於 `.env` 硬填機台 IP；且**切片／結帳與機台電源完全解耦**（關機時靜默降頻至 60 秒探測，照常接單排隊）。

| 模式 | 切片 (Orca) | 主後端 (FastAPI) | 印表機連線 (Touch) | 啟動與設定方式 |
| :--- | :--- | :--- | :--- | :--- |
| **1. 本機全包開發**<br>*(Local All-in-One)* | Mac / PC 本機 | Mac / PC 本機 | 區網直連 (`192.168.x.x`) | `REMOTE_SLICER_URL=` (留空)<br>`uv run uvicorn app.main:app --reload` |
| **2. OCI 切片 + RPi 後端**<br>*(混合分工模式)* | **Oracle Cloud A1** | 樹莓派 Zero 2W | 樹莓派區網直連 | OCI 執行：`docker compose up -d` (僅啟動 `orca`)<br>RPi 執行主後端並將 `REMOTE_SLICER_URL` 指向 OCI |
| **3. OCI 全包 + RPi 純 Touch**<br>*(雲端中樞模式，現行線上架構)* | **Oracle Cloud A1** | **Oracle Cloud A1** | RPi 跑 Cloudflare Tunnel（轉發 Moonraker `:7125` / Webcam）＋ `bambu-bridge` (`:8090`) | OCI 執行：`docker compose --profile full up -d`<br>內部以 `http://orca:8000/slice` 零延遲直連切片 |

---

## 🚀 快速啟動

### 方式 A：本機開發啟動 (uv)

```bash
# 1. 安裝依賴（推薦使用 uv）
uv sync --locked

# 2. 建立 .env
cp .env.example .env
# 編輯 .env 填入 ADMIN_TOKEN、ORCA_API_KEY（本機直切則填 ORCA_SLICER_PATH）

# 3. 啟動開發伺服器
uv run uvicorn app.main:app --reload --port 8000

# 4. 上傳並啟用 3MF 切片設定檔
# 啟動後前往前端 /admin →「3MF 設定檔與材質」上傳並啟用 OrcaSlicer 匯出的 .3mf（持久化於 data/profiles/）
```

### 方式 B：Oracle Cloud A1 (ARM64) 容器化部署

內建 [`docker-compose.yml`](./docker-compose.yml) 與 [`.github/workflows/deploy-oci.yml`](../.github/workflows/deploy-oci.yml) 自動化 CI/CD（使用外部共用網路 `cloudprint-edge`）：

```bash
# 首次於 OCI 建立共用邊緣網路
docker network create cloudprint-edge

# 僅在 OCI 啟動 OrcaSlicer 切片微服務 + Cloudflare Tunnel（預設模式）
docker compose up -d --build

# 在 OCI 同時啟動「主後端 + OrcaSlicer 切片 + Cloudflare Tunnel」（Full 整合模式）
# 或在 .env 中設定 OCI_DEPLOY_MODE=full
docker compose --profile full up -d --build
```

- **雙環境共用切片引擎（`develop` 分支）**：[`deploy-oci.yml`](../.github/workflows/deploy-oci.yml) 推送 `develop` 時會於 `$HOME/3godc-dev` 僅啟動 `dev-cloudprint-backend`（`127.0.0.1:18000`），透過 `cloudprint-edge` 直接呼叫正式機的 `http://orca-slicer:8000/slice` 與共用 `cloudprint-tunnel`。

---

## 📦 訂單儲存雙軌架構 (`data/orders.json` vs Cloudflare D1 / R2)

為什麼有了 Cloudflare D1 與 R2，主後端仍保留 `data/orders.json`？

1. **Cloudflare R2（大檔案對象儲存，需設 `R2_PUBLIC_DOMAIN`）**：存放 `.stl` / `.3mf` 原始模型與 `.gcode` 切片產物。前端預覽由 Worker 直出；OCI 後端不在 Worker 內、拿不到 `env.R2_STORAGE` binding，因此在派工開印或查雲端快取時需透過 `${R2_PUBLIC_DOMAIN}/gcodes/{job_id}.gcode` HTTP 串流下載。
2. **主後端 `data/orders.json`（權威狀態源 Master）**：
   * 負責 **金流 Webhook 狀態升格**、**FIFO 排隊派工 (`dispatch-next`)**、**每 5 秒 Moonraker 完工自動偵測 (`_order_status_sync`)**、**攝影機觀看權限校驗 (`verify_camera_access`)** 與 **優惠碼防重複核銷**。
   * 讓 FastAPI 後端具備 **100% 獨立運作能力**（無論在 Mac 本機、RPi 或 OCI 皆不需依賴外部雲端 DB 連線即可跑通完整閉環）。
3. **Cloudflare D1（邊緣快取、限流與備援 Read Replica，無公開 URL）**：
   * 快取 `slice_cache`（相同模型與設定 0ms 秒回報價）與記錄 `slice_rate_limits`（IP 限流）。
   * 下單時由 Worker 同步備份訂單至 D1 `orders` 表；當主後端離線或維護時，前端查單自動由 D1 無縫降級回應。D1 僅由 Worker 內部 `env.DB` binding 存取，後端不直連、也不設公開網址。

## API 文件

啟動後開啟（需設定 `ENVIRONMENT=development` 或 `ENABLE_DOCS=true`）：
- Swagger UI: http://localhost:8000/docs
- 權限與認證總覽：[`docs/API_AUTH.md`](../docs/API_AUTH.md)

## 目前已實作端點

| 方法 | 路徑 | 說明 |
|------|------|------|
| GET | `/health` | 健康檢查 |
| POST | `/api/v1/slice-estimate` | STL/3MF 切片試算（使用預設啟用之 `.3mf` 檢查尺寸並回傳克重、時間、報價）|
| GET | `/api/v1/slicer/profiles` | 唯讀列出所有可用 `.3mf` 切片設定檔與目前啟用之 `active_profile_id`（需管理員認證） |
| GET | `/api/v1/gcode/{job_id}` | 下載切片 G-code |
| GET/POST | `/api/v1/printer/*` | 多機台（Moonraker / Bambu Bridge）遙測、SSE 串流、攝影機票券/快照 (`X-Order-Token`)、排隊調度開印、緊急停止 |
| GET/POST/PUT | `/api/v1/orders/*` | 訂單查詢（`POST /lookup` 或 `X-Order-Token` 標頭）、即時 SSE (`GET /{id}/stream`)、成品回饋 (`/{id}/feedback`) 與更正收件門市 (`/{id}/shipping`) |
| POST | `/api/v1/contact` | 聯絡我們表單（內建 Honeypot 蜜罐、單 IP 限流、寄信至客服信箱並推播 Telegram Bot） |
| GET/POST | `/api/v1/commerce/*` | 統一結帳（`none` 或 `ecpay` 刷卡／ATM／超商代碼）、合併未出貨訂單免運 (`/combine/validate`)、金流 Webhook／取號回呼 (`/payment-info/{provider}`) 與 7-11 電子地圖 |
| GET/POST/PUT/DELETE | `/api/v1/admin/*` | 管理後台 API（訂單調度／重印／出貨／原始模型下載、多印表機 CRUD 與顧客鏡頭暫停、`.3mf` 綁定、切片使用統計、Telegram Bot 推播設定與跨服務即時日誌；`ADMIN_TOKEN` / Zero Trust JWT 雙軌驗證） |

## 3MF 切片設定檔管理 (`data/profiles/`)

系統不內建預設 `.3mf` 基底，啟動後統一由 `/admin` 上傳 OrcaSlicer 專案檔並讀取內建之 `Metadata/project_settings.config`（包含完整機台、工藝、線材攤平參數）：
- **存放路徑**：持久化於 `data/profiles/{profile_id}.3mf`（環境變數 `CUSTOM_PROFILES_DIR`），啟用設定寫入 `data/runtime_config.json` 並自動同步至遠端 `orca-slicer`。
- **嚴格指定原則**：若後台尚未上傳／啟用 `active_profile_id`（或指定的 `.3mf` 不存在），API 將直接回傳 HTTP 422 報錯，絕不隨意挑選其他 `.3mf` 檔案。

## Mock Mode

開發時若無 OrcaSlicer，在 `.env` 設定：

```
MOCK_SLICER=true
```

API 會回傳模擬數據，方便前端開發。

## 計費公式

```
印製費 = max(最低起印費, ⌈克重 × 每克單價 + 列印分鐘 × 每分鐘工時費⌉)
總價   = 印製費 + 運費（達免運門檻則免運）
```

預設參數（`app/config.py`，可透過 `.env` 或 `/admin` 後台熱更新）：
- `PRICE_PER_GRAM=3` — 每克 NT$ 3
- `PRICE_PER_HOUR=30` — 每小時 NT$ 30（前台精確顯示為 `NT$ 0.5 / 分鐘`）
- `MIN_PRINT_FEE=80` — 最低起印 NT$ 80
- `SHIPPING_FEE=60` — 7-11 店到店運費 NT$ 60（另可透過 `.env.commerce` 設定綠界 ECPay 金流／電子地圖）
