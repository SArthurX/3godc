# OrcaSlicer Cloud Slicing Microservice (雲端切片微服務)

這是一個輕量、獨立的無頭 OrcaSlicer 切片 Docker 微服務，專為雲端容器平台（**Render**、**Hugging Face Spaces** 或 **Cloud Run**）設計。

主後端（例如運行在 **Raspberry Pi Zero 2W** 低功耗小型主機上）不需耗費 CPU 與記憶體跑切片，只需將 STL 上傳給此服務即可獲得即時克重與切片時間。

---

## 🚀 部署選項

### 選項 A：部署到 Render（免費 Web Service）
1. 將此專案推送至 GitHub。
2. 在 [Render Dashboard](https://dashboard.render.com/) 點擊 **New +** → **Web Service**。
3. 連結你的 GitHub 專案。
4. 設定建置參數：
   - **Root Directory**：`cloudprint-backend/orca`
   - **Environment**：`Docker`
   - **Dockerfile Path**：`Dockerfile` (預設即可)
   - **Instance Type**：`Free`
5. 點擊 **Create Web Service** 開始建置。
6. 完成後會取得公開網址（例：`https://orca-cloud.onrender.com`）。

> ⚠️ **Render 免費方案注意**：
> - 記憶體為 512 MB，適合中小尺寸模型；若遇數百萬三角面的極致高精細模型可能 OOM。
> - 15 分鐘無請求會休眠，首次請求冷啟動需約 45~50 秒。

---

### 選項 B：部署到 Hugging Face Spaces（推薦！完全免費 16GB RAM）
如果想要切片超大型模型、完全不擔心 512MB OOM：
1. 前往 [Hugging Face Spaces](https://huggingface.co/spaces) 點擊 **Create new Space**。
2. Space SDK 選擇 **Docker** (Blank)。
3. 免費硬體選擇 **CPU basic · 2 vCPU · 16 GB RAM · Free**。
4. 將 `cloudprint-backend/orca/` 內的檔案 (`Dockerfile`, `main.py`, `requirements.txt`, `profiles/`) 推送到該 Space 的 git 倉庫。
5. Hugging Face Spaces 會自動建置並提供公開 HTTPS 網址。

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
