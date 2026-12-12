# OrcaSlicer Cloud Slicing Microservice (雲端切片微服務)

這是一個輕量、獨立的無頭 OrcaSlicer 切片 Docker 微服務，專為雲端容器平台（**Render**、**Hugging Face Spaces** 或 **Cloud Run**）設計。

主後端（例如運行在 **Raspberry Pi Zero 2W** 低功耗小型主機上）不需耗費 CPU 與記憶體跑切片，只需將 STL 上傳給此服務即可獲得即時克重與切片時間。

---

## 🚀 部署選項

### 🥇 首選推薦：Oracle Cloud Always Free `VM.Standard.A1.Flex`（ARM64 4核 24GB RAM，永久免費、零冷啟動）
- **性能優勢**：分配 **4 OCPU (ARM64) + 24 GB RAM**，搭配 OrcaSlicer 官方原生 `aarch64` AppImage，24 小時常駐 **0 冷啟動**，支援多模型同時切片（`MAX_CONCURRENT_SLICES=2`）。
- **配置熱更新**：透過 `docker-compose.yml` 掛載主後端的 `./data/profiles`（唯讀）與 `./orca/custom_profiles`（同步可寫備援），由 `/admin` 上傳或更新 `.3mf` 參數檔完全不需重編 Docker 映像檔。

#### 部署至 Oracle Cloud A1 (Ubuntu 24.04 ARM64) 步驟：
1. **在 OCI 建立 A1 實例**：
   - 映像檔 (Image)：選 **Canonical Ubuntu 24.04 Minimal aarch64**。
   - 資源配額 (Shape)：選 **Ampere `VM.Standard.A1.Flex`**（拉到最高免費額度 **4 OCPU / 24 GB RAM**）。
2. **SSH 登入 A1 主機並安裝 Docker**：
   ```bash
   curl -fsSL https://get.docker.com | sudo sh
   sudo usermod -aG docker $USER
   newgrp docker
   ```
3. **下載專案並啟動切片服務**：
   ```bash
   git clone https://github.com/SArthurX/3godc.git
   cd 3godc/cloudprint-backend/orca
   cp .env.example .env
   nano .env   # 填入你的 ORCA_API_KEY（以及選填 CF_TUNNEL_TOKEN）

   # 建置並背景常駐啟動（自動偵測 aarch64 並下載 ARM64 原生版 OrcaSlicer）
   docker compose up -d --build
   ```
4. **設定 HTTPS 對外連線（二選一）**：
   - **方法 A：使用 Cloudflare Tunnel（最推薦，免開 OCI 防火牆與 iptables）**
     1. 至 [Cloudflare Zero Trust](https://one.dash.cloudflare.com/) -> **Networks** -> **Tunnels** 建立一條 Tunnel。
     2. 複製 Token 填入 `.env` 的 `CF_TUNNEL_TOKEN=`，並取消 `docker-compose.yml` 中 `cloudflared` 區塊的註解。
     3. 在 Tunnel Public Hostname 設定網域（如 `orca.quantumiceball.com`）指向 Service URL `http://orca:8000`。
   - **方法 B：直接開放公網 Port + Caddy 自動 HTTPS**
     1. 於 OCI 控制台 VCN -> Security Lists 放行 TCP `80`, `443`。
     2. 放行 Ubuntu 內建 `iptables` 預設阻擋規則：
        ```bash
        sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
        sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
        sudo netfilter-persistent save
        ```
     3. 安裝 Caddy 反向代理至 `localhost:8000`。
5. **切換前端 Worker 與樹莓派設定**：
   - 修改 `cloudprint-frontend/wrangler.json` 的 `REMOTE_SLICER_URL` 為 `https://orca.quantumiceball.com/slice` 並重新部署 Worker。
   - 修改樹莓派 `cloudprint-backend/.env` 的 `REMOTE_SLICER_URL` 與 `ORCA_API_KEY`。

#### 正式機 + 測試站 (`dev`) 整合調度與 Docker Compose 運作邏輯：

當使用上層 [`../docker-compose.yml`](../docker-compose.yml) 部署於 Oracle Cloud A1（並建立共用外部網路 `docker network create cloudprint-edge`）時，同一份 Compose 檔透過 `profiles` 與旗標支援三種啟動方式：

| 使用情境 | 實際指令 | 啟動容器 |
| :--- | :--- | :--- |
| **正式機・純切片模式** | `docker compose up -d --build` | `orca-slicer` + `cloudprint-tunnel` |
| **正式機・全包整合模式** | `docker compose --profile full up -d --build` | `orca-slicer` + `cloudprint-tunnel` + `cloudprint-backend` |
| **測試站 (`dev`)・單後端共用模式** | `docker compose -p cloudprint-dev --profile full up -d --no-deps --build backend` | **僅啟動 `dev-cloudprint-backend`**，透過 `cloudprint-edge` 共用正式機 `orca-slicer` (`http://orca-slicer:8000/slice`) 與 `cloudprint-tunnel` |

- **指令旗標說明（為何這樣不會重複啟動 `dev-orca-slicer`）**：
  - **`--profile full`**：[`../docker-compose.yml`](../docker-compose.yml) 中 `orca` 與 `cloudflared` 預設永遠啟動，只有 `backend` 設定了 `profiles: ["full"]`；必須帶入 `--profile full` 才會解鎖讓 `backend` 成為可操作目標。
  - **結尾指定 `backend`**：只重建並啟動 `backend` 這一個服務，不主動拉起 `orca` 與 `cloudflared`。
  - **`--no-deps`**：因 `backend` 設有 `depends_on: - orca`，**必須加 `--no-deps`** 才會跳過相依檢查，不讓 Compose 順手起動 `dev-orca-slicer`。
  - **`-p cloudprint-dev`（或 `COMPOSE_PROJECT_NAME=cloudprint-dev`）**：將測試環境的網路與容器生命週期與正式環境完全隔離，互不影響或誤刪 orphan 容器。
- **為何不需修改 `.env` 中的 `OCI_DEPLOY_MODE=full`**：
  - `OCI_DEPLOY_MODE` 僅在 [`.github/workflows/deploy-oci.yml`](../../.github/workflows/deploy-oci.yml) 部署 `main`（正式環境）時被讀取；推送 `develop` 分支時，CI 會直接走 `develop` 專用路徑執行上述 `--no-deps ... backend` 指令，不會讀取 `OCI_DEPLOY_MODE`。
- **常見衝突排除（`/dev-orca-slicer` 容器名稱衝突）**：
  - 切勿在 `~/3godc-dev/cloudprint-backend` 目錄下執行未指定服務的 `docker compose --profile full up -d`，否則會嘗試額外建立 `dev-orca-slicer` 與 `dev-cloudprint-tunnel` 並造成名稱或 `8001` Port 衝突。若曾誤建殘留容器，只移除 `dev-` 前綴容器再重起 `backend` 即可（切勿誤刪正式機 `orca-slicer` / `cloudprint-tunnel`）：
    ```bash
    docker rm -f dev-orca-slicer dev-cloudprint-tunnel 2>/dev/null || true
    cd ~/3godc-dev/cloudprint-backend
    docker compose -p cloudprint-dev --profile full up -d --no-deps --build backend
    ```

---

### 選項 B：Google Cloud Run（按量計費 / 免費額度備選）
- **性能優勢**：可分配 **1~2 核心滿血 CPU + 1GB~2GB RAM**，切片只需 **2~5 秒**（比 Render 快 10 倍），冷啟動只需 **2~3 秒**。
- **永久免費額度（Always Free）**：每月 200 萬次請求、180,000 vCPU-秒、360,000 GiB-秒記憶體免費。平時沒人切片自動縮到 0，**完全 0 元**。

#### 透過 Google Cloud 控制台一鍵建置步驟（免裝 CLI）：
1. 開啟 [Google Cloud Run 控制台](https://console.cloud.google.com/run)。
2. 點擊 **建立服務 (Create Service)**。
3. 部署來源選擇：**透過存放區持續部署 (Continuously deploy from a repository)** → 點擊 **設定 CLOUD BUILD**。
4. 授權並選取你的 GitHub 儲存庫 `SArthurX/3godc`，分支選 `^main$`。
5. 建置類型選 **Dockerfile**：
   - 來源位置 (Source location)：`/cloudprint-backend/orca/Dockerfile`
   - 上下文 (Context)：`/cloudprint-backend/orca`
6. 服務設定（關鍵免費與效能參數）：
   - **驗證 (Authentication)**：必須在下方設定環境變數 `ORCA_API_KEY`，微服務應用層強制驗證 `Authorization: Bearer <key>`（未設定 `ORCA_API_KEY` 時微服務將拒絕切片請求），防止未授權公網濫用。
   - 展開 **容器、磁碟區、網路、安全性**：
     - **環境變數 (Environment Variables)**：新增 `ORCA_API_KEY`（請填入一組隨機高強度金鑰，並同步設定至 Cloudflare Worker 變數與樹莓派 `.env`）。
     - **CPU**：`1` 或 `2`
     - **記憶體**：`1 GiB` 或 `2 GiB`
     - **每個執行個體的最大並行要求數 (Maximum concurrent requests per instance / Concurrency)**：**`1`**（避免多個 OrcaSlicer 程序同時爭搶同一個容器記憶體造成 OOM）。
     - **CPU 配置 (CPU allocation)**：選 **僅在處理要求期間配置 CPU (CPU is only allocated during request processing)**。
     - **執行個體數量下限 (Min instances)**：`0`（沒人使用時休眠，完全免費）。
     - **執行個體數量上限 (Max instances)**：`2`。
7. 點擊 **建立 (Create)**！建置完成後會得到專屬 HTTPS 網址（如：`https://orca-slicer-xxxx.a.run.app`）。

---

### 選項 C：部署到 Render（免信用卡備選）
1. 將此專案推送至 GitHub。
2. 在 [Render Dashboard](https://dashboard.render.com/) 點擊 **New +** → **Web Service**。
3. 連結你的 GitHub 專案。
4. 設定建置參數：
   - **Root Directory**：`cloudprint-backend/orca`
   - **Environment**：`Docker`
   - **Dockerfile Path**：`Dockerfile`
   - **Instance Type**：`Free`
5. 點擊 **Create Web Service** 開始建置。

> ⚠️ Render 免費版受限於 0.1 CPU 與 512MB RAM，切片耗時約 30~50 秒，冷啟動需 50 秒。

---

## 🔗 與主後端（如樹莓派或 OCI 主後端）串接

部署完成後，在主後端的 `.env` 中加入：

```env
REMOTE_SLICER_URL=https://your-orca-service.onrender.com/slice
```

主後端在收到使用者上傳的 STL 時，會自動代理給該雲端微服務切片（僅傳遞 `profile_id` 與 `orientation`，由微服務讀取映像檔或掛載目錄內受信任的 `.3mf` 設定檔），防止未受信任的外部參數注入！

---

## 📁 模組化架構與 3MF 設定檔管理

本微服務採用 PEP 420 Namespace Package（無 `__init__.py`），拆分為以下模組並以 `uvicorn orca.main:app` 啟動：
- `config.py`（環境設定與路徑）、`auth.py`（`ORCA_API_KEY` 驗證）、`threemf.py`（`.3mf` 幾何萃取與安全校驗）、`gcode.py`（G-code 32KB 尾端與多槽耗材解析）、`profiles.py`（`.3mf` 設定檔解析與唯讀目錄備援）、`slicer.py`（OrcaSlicer 子程序執行、強度覆寫與 `support_critical_regions_only`）、`log_stream.py`（即時脫敏日誌廣播）、`main.py`（FastAPI 路由）。

### 3MF 設定檔來源（全後台上傳管理，無內建基底）
- **`ORCA_CUSTOM_PROFILES_DIR`**（預設 `/app/data/profiles`，由主後端共享掛載）與 **`ORCA_SYNCED_PROFILES_DIR`**（預設 `/app/synced_profiles`，當共享目錄為 `:ro` 唯讀時由 `POST /profiles` 自動寫入備援）。
- **嚴格指定、拒絕盲猜**：
  - `POST /slice` 僅接受受信任的 `profile_id`（不接受呼叫端直接傳入任意設定檔 JSON），且嚴格拒絕內含 `post_process` 外部腳本的 `.3mf`。
  - 若指定的 `.3mf` 不存在，微服務直接回傳 HTTP 422 錯誤，**絕不隨意挑選目錄下其他檔案**。
- **管理與監測端點**（皆須 `Authorization: Bearer <ORCA_API_KEY>`）：
  - `GET /profiles`、`POST /profiles`、`DELETE /profiles/{profile_id}`：同步與管理 `.3mf` 設定檔。
  - `GET /internal/logs`、`GET /internal/logs/stream`：供主後端跨容器／跨主機即時匯流切片日誌至 `/admin`。

---

## 💻 本地 Docker 測試

若本機有安裝 Docker，可先在本機驗證：

```bash
cd cloudprint-backend/orca

# 建置映像檔
docker build -t orca-cloud .

# 運行容器
docker run -p 8000:8000 orca-cloud

# 測試健康檢查與 3MF 設定檔列表
curl http://localhost:8000/health
curl http://localhost:8000/profiles
```
