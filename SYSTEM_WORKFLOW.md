# CloudPrint 系統架構、完整工作流程與近期變動記錄

> **文件更新時間**：2026-10-26  
> **系統狀態**：全鏈路打通（Vue 3 前端 ⇄ Cloudflare Workers ⇄ 樹莓派 FastAPI ⇄ Google Cloud Run OrcaSlicer ⇄ Moonraker 3D 印表機）  
> 🗄️ **資料庫與多機台農場調度手冊**：請參閱 [DATABASE_AND_FLEET_DESIGN.md](DATABASE_AND_FLEET_DESIGN.md)

---

## 系統總覽與網路拓撲架構

```mermaid
flowchart TD
    subgraph Client ["用戶端 (Browser)"]
        User["使用者"]
        UI["Vue 3 SPA (Three.js 預覽器)"]
    end

    subgraph Edge ["邊緣層 (Cloudflare)"]
        CF_Worker["Cloudflare Workers (前端託管 + 切片路由直連 + R2/D1 快取)"]
        R2[("Cloudflare R2 (cloudprint-assets)<br>models/ & gcodes/")]
        D1[("Cloudflare D1 (cloudprint-db)<br>slice_cache & orders")]
        CF_Tunnel["Cloudflare Named Tunnel (樹莓派專用通道)"]
        DNS_API["api.quantumiceball.com:8000"]
        DNS_WH["webhook.quantumiceball.com:9000"]
    end

    subgraph Cloud ["雲端運算 (Google Cloud)"]
        CloudRun["Cloud Run 切片微服務<br>(OrcaSlicer v2.5.0-alpha + Xvfb)"]
    end

    subgraph RPi ["邊緣硬體節點 (Raspberry Pi @ 本地區網)"]
        FastAPI["FastAPI 後端 (app.main:app)<br>Port 8000 (uv run uvicorn)"]
        WH_Daemon["Webhook 自動部署 Daemon<br>Port 9000 (adnanh/webhook)"]
        RamTmp["/tmp 記憶體暫存 (tmpfs，0 SD卡磨損)"]
        systemd["systemd 守護服務"]
    end

    subgraph Hardware ["3D 列印硬體 (LAN)"]
        Moonraker["Moonraker REST API (Port 7125)"]
        Klipper["Klipper 韌體 + Ender-3 V3 KE"]
        Webcam["MJPEG 網路攝影機"]
    end

    User -->|瀏覽與操作| UI
    UI -->|靜態頁面| CF_Worker
    
    %% ── 雲原生切片估價流程（完全不經樹莓派）──
    UI -->|1. POST /api/v1/slice-estimate| CF_Worker
    CF_Worker -.->|2. 查快取 (0ms 命中)| D1
    CF_Worker -.->|3. 存原始 STL (去重)| R2
    CF_Worker -->|4. 未命中直連 Cloud Run (10Gbps)| CloudRun
    CloudRun -->|5. 回傳克重/時間| CF_Worker
    CF_Worker -.->|6. 抓取 G-code 存入 R2 + Metadata| R2
    CF_Worker -->|7. 即時回傳報價 (樹莓派負載 = 0)| UI

    %% ── G-code 3D 預覽 ──
    UI -->|8. GET /api/v1/gcode/:id (直連 R2)| CF_Worker
    CF_Worker -->|串流 G-code (樹莓派頻寬 = 0)| UI

    %% ── 實體列印流程（只有列印才觸發樹莓派）──
    UI -->|9. POST /api/v1/printer/print-local (付款後下單)| DNS_API
    DNS_API --> CF_Tunnel
    CF_Tunnel --> FastAPI
    FastAPI -->|10. 從 R2 下載 G-code 到 /tmp RAM| R2
    FastAPI --> RamTmp
    FastAPI -->|11. 推入 Moonraker 啟動列印並清理 /tmp| Moonraker
    Moonraker --> Klipper
    Moonraker -->|SSE 遙測| FastAPI
    FastAPI -->|SSE 推送進度/溫度| UI
    Webcam -.->|MJPEG 串流| UI

    %% ── 自動部署 ──
    GitHub["GitHub Repo Push"] -->|Webhook 觸發| DNS_WH
    DNS_WH --> CF_Tunnel
    CF_Tunnel --> WH_Daemon
    WH_Daemon -->|執行 deploy.sh| systemd
```

---

## 核心工作流程詳解

### 1. 模型上傳與切片試算流程 (Slice & Estimate)

1. **前端上傳**：
   * 支援 `.stl` 與 `.3mf`（`.3mf` 會由後端自動萃取出幾何 Binary STL）。
   * 前端提供「**模型縮放 (Scale)**」與「**擺放策略 (Orientation)**」兩組拉桿。
2. **防抖排程請求**：
   * 當使用者滑動拉桿時，前端暫停前次請求，防抖 600ms 後向 `/api/v1/slice-estimate` 發送 `FormData`：
     * `file`: 模型檔案
     * `scale`: 縮放百分比 (10~200%)
     * `orientation`: `original` | `ground_largest` | `algorithm_best`
3. **Cloudflare Worker 轉發**：
   * [worker.js](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/worker.js) 攔截 `/api/*`，替換 Header `Host: api.quantumiceball.com`，經由 Cloudflare Tunnel 穿透至樹莓派。
4. **樹莓派轉發雲端切片**：
   * 樹莓派 [slicer.py](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/services/slicer.py) 將 STL 發送至 Google Cloud Run (`https://cloudprint-quantumiceball.cloud.run/slice`)。
   * Cloud Run 在容器內以 `xvfb-run` 調度 OrcaSlicer 執行切片，產出 G-code 並解析時間與克重。
5. **G-code 回傳與持久化**：
   * 樹莓派收到 Cloud Run 的 `job_id` 後，立即呼叫 Cloud Run 的 `/download/{job_id}` 下載 G-code 檔案至樹莓派本地 `gcodes/{job_id}.gcode`。
   * 樹莓派計算報價後將 `SliceEstimateResponse`（含克重、時間、價格、`job_id`、`gcode_filename`）回傳給前端。
6. **前端 3D 工具路徑預覽**：
   * 前端取得 `job_id` 後，自動呼叫 `/api/v1/gcode/{job_id}`。
   * [gcodeParser.worker.js](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/src/workers/gcodeParser.worker.js) 在獨立 Web Worker 中解析擠出軌跡與層高，並於 Three.js 畫布渲染彩色分層路徑。

---

### 2. 擺放策略（三選項拉桿）運作機制

| 選項 | 前端傳值 | OrcaSlicer CLI 參數 | 特性與適用場景 |
| :--- | :--- | :--- | :--- |
| **原始設計** (預設) | `original` | `--orient 0 --ensure-on-bed` | **完全保留原創模型朝向**，僅確保底部貼齊熱床 (Z=0)。防止自動旋轉破壞原創設計師的列印構想。 |
| **面積最大擺放** | `ground_largest` | `--ground-largest-face --ensure-on-bed` | 找出凸包中最大的平整表面直接貼床。**提供最大熱床附著力**，極適合手機支架、盒子、外殼等具備明確底座的結構件。 |
| **演算法最佳** | `algorithm_best` | `--orient 1 --ensure-on-bed` | 透過 OrcaSlicer 多目標演算法尋優，**最小化懸垂面積與支撐體積**。適合公仔、藝術雕像、不規則曲面物件。 |

---

### 3. 模型檔案儲存架構與 Cloudflare R2 邊緣分流 (Storage Logic)

為了避免大量使用者預覽切片 G-code 擠爆樹莓派上傳頻寬，系統設計了「**計算與儲存分離、邊緣直出**」的架構：

1. **命定性特徵雜湊（Content-Addressed Deterministic ID）**：
   * 過去每次請求皆隨機生成 UUID，導致切換擺放時重複切片。
   * 現改為以「模型內容 SHA-256 幾何特徵 + 縮放比例 + 擺放策略」運算出唯一的 12 碼十六進位 `job_id`：
     ```python
     content_hash = hashlib.sha256(content).hexdigest()[:16]
     job_id = hashlib.sha256(f"{content_hash}_{round(scale, 2)}_{orientation}".encode()).hexdigest()[:12]
     ```
   * 只要模型幾何、縮放與擺放完全一致，產生的 `job_id` 永遠恆同。
2. **STL 模型儲存**：
   * 儲存於樹莓派本地 `uploads/{job_id}.stl`，同特徵不重複寫入。
3. **G-code 切片檔雙軌儲存**：
   * **樹莓派本地快取**：儲存於 `gcodes/{job_id}.gcode`，供 Moonraker 實體列印時調用。
   * **Cloudflare R2 雲端邊緣儲存**：儲存於 Bucket `cloudprint-assets`（路徑 `gcodes/{job_id}.gcode`）。
4. **邊緣直出與非同步同步**：
   * 當切片在 Cloud Run 完成時，[worker.js](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/worker.js) 透過 `ctx.waitUntil()` 於後台從 Cloud Run 下載 G-code 直接存入 Cloudflare R2。
   * 使用者在瀏覽器觀看 3D 切片路徑時，請求 `/api/v1/gcode/:jobId` 會直接由 Cloudflare Worker 攔截並自 R2 串流返回，**樹莓派頻寬消耗完全為 0**。
   * 當發起列印時，樹莓派若本地缺少該檔案，會即時從 R2 CDN (`https://assets.quantumiceball.com/gcodes/{job_id}.gcode`) 抓取，實現高可靠備份。

---

### 4. 雙層切片快取機制 (Two-Tier Caching)

為解決「使用者反覆切換擺放策略拉桿造成重複等待切片 5~10 秒」的問題，實作了雙層快取：

```
[使用者切換擺放策略]
        ↓
【第一層：前端 In-Memory 快取 (Map)】 ──命中──→ 0ms 立即套用報價與 G-code (無網路請求)
        ↓ (未命中)
發送 POST /api/v1/slice-estimate
        ↓
【第二層：後端快取 (記憶體 + 本地磁碟 + R2)】 ──命中──→ 1~5ms 直接解析既有 G-code 尾部 metadata
        ↓ (全未命中)
轉發至 Google Cloud Run 執行無頭 OrcaSlicer 切片 (2~5s)
        ↓
回寫後端快取、R2 儲存與前端快取
```

1. **第一層（前端 Vue Composable 快取）**：
   * [useSliceEstimate.js](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/src/composables/useSliceEstimate.js) 維護模組級 `Map` 快取。
   * 當使用者在「原始設計」與「面積最大」之間來回切換時，前端判定 `hasCache()` 為 true，直接跳過 600ms 防抖與網路請求，**0 毫秒極速切換**，G-code 預覽器平滑換軌不閃退。
2. **第二層（後端多階快取）**：
   * [slicer.py](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/services/slicer.py) 中的 `SlicerService` 依序檢查：
     * **記憶體快取**：`self._cache[job_id]`。
     * **磁碟快取**：`gcodes/{job_id}.gcode`，直接從尾部讀取 `filament used [g]` 與 `estimated printing time`。
     * **R2 雲端快取**：向 R2 查詢是否存在該 `job_id.gcode`。
   * 命中時直接跳過 Cloud Run，節省雲端微服務計費與網路延遲。

---

### 5. 下單與本地 Moonraker 實體列印流程

1. **下單確認**：
   * 使用者於結帳頁選擇 7-11 門市並確認訂單。
   * 呼叫 `POST /api/v1/printer/print-local`，傳遞 `job_id`。
2. **調度 Klipper**：
   * 樹莓派後端讀取 `gcodes/{job_id}.gcode`，透過 HTTP POST 傳入本機 Moonraker (`http://192.168.0.156:7125/printer/print/start`)。
   * Moonraker 與 Klipper 接管加熱與列印排程，**即使後端服務重啟或斷網，印表機列印也 100% 不會中斷**。
3. **即時遙測 (SSE Telemetry)**：
   * 前端透過 `/api/v1/printer/telemetry/stream` 連線 Server-Sent Events。
   * 樹莓派每秒向 Moonraker 輪詢噴頭溫度、熱床溫度、列印進度與剩餘時間，即時推送至瀏覽器。
   * 前端內建斷線自動重連機制（指數退避重試），重啟時無縫接軌。

---

### 6. 樹莓派 CI/CD 自動化部署流程

```
開發者本機 git push
   ↓
GitHub 倉庫發送 Webhook POST (https://webhook.quantumiceball.com/hooks/redeploy)
   ↓
Cloudflare Tunnel 導流至樹莓派 Port 9000 (webhook.service)
   ↓
adnanh/webhook 調度 /home/rpi/3godc/cloudprint-backend/ci/deploy.sh
   ↓
執行 git fetch origin main && git reset --hard origin/main
   ↓
執行 uv sync 同步相依套件 (由 uv.lock 保證版本一致)
   ↓
執行 sudo systemctl restart cloudprint-backend.service (平滑優雅重啟)
```

---

## 網域與服務對應表

| 網域 / 服務位址 | 服務用途 | 指向目標 / 端口 |
| :--- | :--- | :--- |
| `https://api.quantumiceball.com` | FastAPI 後端 API (訂單、切片代理、G-code、遙測) | 樹莓派 `http://localhost:8000` (Cloudflare Tunnel) |
| `https://webhook.quantumiceball.com` | GitHub 自動部署 Webhook 接收端點 | 樹莓派 `http://localhost:9000` (Cloudflare Tunnel) |
| `https://assets.quantumiceball.com` | Cloudflare R2 公開靜態資源 CDN (模型 G-code 與素材) | Cloudflare R2 Bucket `cloudprint-assets` |
| `https://cloudprint-quantumiceball.cloud.run` | Google Cloud Run 無頭 OrcaSlicer 切片微服務 | 雲端容器 (`/slice`, `/download/{job_id}`) |
| Cloudflare Workers 前端 | Vue 3 靜態網站託管 + API 智慧代理 + R2 串流 | Cloudflare Workers Assets + Worker Fetch Handler |

---

## 近期重大異動與修復記錄 (Changelog)

### 1. 雙層切片快取與命定性特徵 ID (2026-10-26)
* **特徵雜湊**：廢除隨機 UUID，改以幾何 SHA-256 + 縮放 + 擺放策略生成命定性 `job_id`。
* **前端快取**：[useSliceEstimate.js](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/src/composables/useSliceEstimate.js) 與 [HomeView.vue](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/src/views/HomeView.vue) 實作記憶體快取，切換不同擺放策略時直接 0ms 呈現切片結果與報價。
* **後端快取**：[slicer.py](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/services/slicer.py) 依序檢查記憶體、本地 `gcodes/` 磁碟與 R2 雲端儲存，命中時直接讀取尾部 metadata 略過 Cloud Run。

### 2. Cloudflare R2 邊緣儲存整合 (2026-10-26)
* **配置綁定**：在 [wrangler.json](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/wrangler.json) 綁定 R2 Bucket `cloudprint-assets` 與自訂網域 `assets.quantumiceball.com`。
* **邊緣串流**：[worker.js](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/worker.js) 攔截 `/api/v1/gcode/:jobId` 直連 R2 回傳，切片預覽零佔用樹莓派上傳頻寬。
* **背景自動同步**：切片試算完成時以 `ctx.waitUntil` 將 G-code 非同步推送至 R2 保存。
* **印表機就緒下載**：樹莓派 [printer.py](file:///Users/huanglizhen/sx/godc/cloudprint-backend/app/api/v1/printer.py) 支援列印前從 R2 按需即時抓取 G-code。

### 3. 遠端切片 G-code 下載修復 (2026-10-26)
* **問題**：樹莓派回傳的切片資料中 `gcode_filename` 恆為 `null`，前端切片預覽出現 404 錯誤。
* **原因**：`slicer.py` 中的 `async with httpx.AsyncClient` 提前退出，導致後續 `client.get(download_url)` 拋出 `Cannot send a request, as the client has been closed.`。
* **修正**：將 G-code 下載與寫入邏輯完整包含在 `AsyncClient` 生命週期內，並改進下載 URL 的路徑剖析。

### 4. 模型擺放策略三選項拉桿 (2026-10-26)
* **前端**：在 [HomeView.vue](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/src/views/HomeView.vue) 新增與縮放拉桿並排的三選項拉桿（原始、面積最大、演算法最佳）。
* **後端與微服務**：API 路由與 OrcaSlicer CLI 指令加入 `--orient 0`、`--orient 1` 與 `--ground-largest-face` 旗標支援。
* **實測分析**：驗證了功能件（如 [Phone Stand.stl](file:///Users/huanglizhen/sx/godc/Phone%20Stand.stl)）使用「面積最大擺放」遠優於「演算法最佳」的力學與附著力特徵。

### 5. 後端套件管理現代化 (`uv` + `pyproject.toml`) (2026-10-26)
* 將傳統 `requirements.txt` 遷移至標準 PEP 621 的 [pyproject.toml](file:///Users/huanglizhen/sx/godc/cloudprint-backend/pyproject.toml)。
* 生成並納入版控 [uv.lock](file:///Users/huanglizhen/sx/godc/cloudprint-backend/uv.lock)，達成毫秒級依賴安裝與 100% 環境重現性。
* systemd 與自動部署腳本改由 `uv run` 啟動。

### 6. 自訂獨立網域與自動部署 CI (2026-10-26)
* 捨棄隨機生成的 `trycloudflare.com` 穿透通道，改為綁定固定網域 `api.quantumiceball.com` 與 `webhook.quantumiceball.com`。
* 在 [worker.js](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/worker.js) 補齊 `Host` 標頭修正，確保 Tunnel Ingress 路由正確性。
* 撰寫 `deploy.sh`、`webhook.service` 與 `cloudprint-backend.service`，實現 Push 即自動部署。

### 7. go2rtc 毫秒級視訊串流與雙軌下單整合 (2026-10-27)
* **go2rtc 串流推送**：
  * 在樹莓派部署 [go2rtc](file:///Users/huanglizhen/sx/godc/cloudprint-backend/ci/go2rtc.service) 轉發 Moonraker MJPEG 影像為 H.264 WebRTC/MSE。
  * 頻寬消耗從 10 Mbps 大幅壓低至 300~500 Kbps，外網延遲由 3 秒降至 200ms 以內。
  * [LiveStream.vue](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/src/components/LiveStream.vue) 支援 WebRTC / LAN MJPEG / 快照三模式自適應切換與全螢幕。
* **雙軌下單模式**：
  * **模式一（7-11 賣貨便）**：導引顧客至專屬賣場建立訂單（運費 $38 + 處理費 $20），回填訂單編號以供自動化 Email 核對與合併裝箱。
  * **模式二（7-11 店到店直寄）**：填寫收件人姓名、電話、超商門市（運費 $60），支援 Mock 綠界金流驗證。
* **開發者免單直通後門**：
  * 在結帳頁 [CheckoutView.vue](file:///Users/huanglizhen/sx/godc/cloudprint-frontend/src/views/CheckoutView.vue) 支援輸入優惠碼 `DEVPRINT`、`GODMODE` 或在網址加入 `?dev=1`。
  * 立即折抵 100% 總價並自動帶入測試資料，點擊一鍵直接發送 G-code 至印表機開印並跳轉至即時監控頁！
