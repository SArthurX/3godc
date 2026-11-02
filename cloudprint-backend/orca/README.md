# OrcaSlicer Cloud Slicing Microservice (雲端切片微服務)

這是一個輕量、獨立的無頭 OrcaSlicer 切片 Docker 微服務，專為雲端容器平台（**Render**、**Hugging Face Spaces** 或 **Cloud Run**）設計。

主後端（例如運行在 **Raspberry Pi Zero 2W** 低功耗小型主機上）不需耗費 CPU 與記憶體跑切片，只需將 STL 上傳給此服務即可獲得即時克重與切片時間。

---

## 🚀 部署選項

### 🥇 首選推薦：Google Cloud Run（速度最快、每月永久免費）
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
   - **驗證 (Authentication)**：若勾選「允許未驗證的叫用」，必須在下方設定環境變數 `ORCA_API_KEY`，微服務應用層將強制驗證 `Authorization: Bearer <key>`，防止未授權公網濫用。
   - 展開 **容器、磁碟區、網路、安全性**：
     - **環境變數 (Environment Variables)**：新增 `ORCA_API_KEY`（請填入一組隨機高強度金鑰，並同步設定至 Cloudflare Worker 變數與樹莓派 `.env`）。
     - **CPU**：`1` 或 `2`
     - **記憶體**：`1 GiB` 或 `2 GiB`
     - **CPU 配置 (CPU allocation)**：選 **僅在處理要求期間配置 CPU (CPU is only allocated during request processing)**。
     - **執行個體數量下限 (Min instances)**：`0`（沒人使用時休眠，完全免費）。
     - **執行個體數量上限 (Max instances)**：`2`。
7. 點擊 **建立 (Create)**！建置完成後會得到專屬 HTTPS 網址（如：`https://orca-slicer-xxxx.a.run.app`）。

---

### 選項 B：部署到 Render（免信用卡備選）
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

## 🔗 與主後端（如樹莓派 RPi Zero 2W）串接

部署完成後，在主後端（樹莓派或本機）的 `.env` 中加入：

```env
REMOTE_SLICER_URL=https://your-orca-service.onrender.com/slice
```

主後端在收到使用者上傳的 STL 時，會自動代理給該雲端微服務切片，免去樹莓派負載過大的問題！

---

## 💻 本地 Docker 測試

若本機有安裝 Docker，可先在本機驗證：

```bash
cd cloudprint-backend/orca

# 建置映像檔
docker build -t orca-cloud .

# 運行容器
docker run -p 8000:8000 orca-cloud

# 測試健康檢查
curl http://localhost:8000/health
```
