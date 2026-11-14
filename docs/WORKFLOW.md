# CloudPrint — 系統工作流程與技術規格

> **文件定位**：本文件為專案的「How」技術流程手冊，涵蓋所有核心工作流程的詳細運作機制。
> 產品願景與架構設計請參閱 [VISION.md](./VISION.md)；開發紀錄請參閱 [CHANGELOG.md](./CHANGELOG.md)。

---

## 一、模型上傳與切片試算流程

### 1.1 完整流程

1. **前端上傳**：
   * 支援 `.stl` 與 `.3mf`（`.3mf` 由後端萃取幾何 Binary STL）。
   * 前端提供「模型縮放 (Scale)」（10~200%）與「擺放策略 (Orientation)」兩組拉桿。
2. **防抖排程請求**：
   * 使用者滑動拉桿時，前端暫停前次請求，防抖 600ms 後向 `/api/v1/slice-estimate` 發送 `FormData`（含 `file`、`scale`、`orientation`、選填 `profile_id`）。
3. **Cloudflare Worker 轉發**：
   * `worker.js` 攔截 `/api/*`，替換 Header `Host: api.quantumiceball.com`，經 Cloudflare Tunnel 穿透至樹莓派。
4. **3MF 設定檔嚴格解析與尺寸檢核**：
   * 後端由 `ProfileManager` 解析請求指定的 `profile_id`（若未帶則讀取 `orca/profiles/active.json` 或 `ORCA_ACTIVE_PROFILE`）。若未指定或 `.3mf` 檔案不存在，立即回傳 HTTP 422（`PROFILE_NOT_SPECIFIED` / `PROFILE_NOT_FOUND`），絕不盲猜目錄下的設定檔。
   * 依據 `.3mf` 內建的 `build_volume`（由 `printable_area` 與 `printable_height` 動態推算）檢查縮放後模型外框尺寸，超限則回傳 `MODEL_OVERSIZE`。
5. **樹莓派轉發雲端切片（或本地 CLI 切片）**：
   * `slicer.py` 將 STL 連同 `profile_id` 與攤平後的 `profile_settings_json` 發送至 Google Cloud Run（`https://cloudprint-quantumiceball.cloud.run/slice`）。
   * Cloud Run（或本地 OrcaSlicer CLI）在獨立臨時工作目錄（`cwd=job_temp_dir`）中透過 `--load-settings project_settings.json` 載入完整機台、工藝與線材參數執行切片。
6. **G-code 回傳與持久化**：
   * 樹莓派收到 `job_id` 後下載 G-code 至本地 `gcodes/{job_id}.gcode`。
   * 計算報價後回傳 `SliceEstimateResponse`（含克重、時間、價格、`job_id`）。
7. **前端 3D 工具路徑預覽**：
   * 前端取得 `job_id` 後呼叫 `/api/v1/gcode/{job_id}`。
   * `gcodeParser.worker.js` 在 Web Worker 中解析擠出軌跡與層高，渲染彩色分層路徑。

### 1.2 切片預覽狀態機

| 狀態 | 主預覽 | 分頁 |
|---|---|---|
| `slicing` | STL + 「切片中…」遮罩 | 切片預覽分頁顯示 loading、不可點 |
| `sliced` | **自動切到 G-code** | 兩個分頁都可切換 |
| `failed` | STL + 錯誤訊息 | 切片預覽分頁 disabled |

- 使用者手動切過分頁後，切片完成時不強制跳轉，以免打斷使用者操作。

### 1.3 3MF 切片設定檔管理與嚴格選擇機制

1. **設定檔目錄結構 (`cloudprint-backend/orca/profiles/`)**：
   * 存放多個由 OrcaSlicer 匯出的 `.3mf` 專案設定檔（如 `ke.3mf`），以及記錄預設啟用設定檔的 `active.json`（格式：`{"active_profile_id": "ke"}`）。
2. **`Metadata/project_settings.config` 單一真相來源**：
   * OrcaSlicer 儲存 `.3mf` 時會將 Machine、Process、Filament 所有 770+ 項參數攤平寫入 `Metadata/project_settings.config`。
   * `ThreeMFProfile` 載入時自動將 `"from": "project"` 轉換為 `"from": "User"`、設定 `"type": "process"` 並移除 `"inherits"`，使無頭 `OrcaSlicer --load-settings` 能單檔一次載入所有機台、工藝與線材設定，不再依賴傳統 40+ 個碎裂的 `datadir` JSON 檔案。
3. **嚴格拒絕盲猜 (Strict No-Guessing)**：
   * 解析順序：`請求指定 profile_id` → `環境變數 ORCA_ACTIVE_PROFILE` → `orca/profiles/active.json`。
   * 若上述皆未指定，或指定的 `{profile_id}.3mf` 不存在，立即拋出 `SlicerProfileError`（HTTP 422），**絕不隨便抓取目錄下第一個 `.3mf` 頂替**。
4. **管理員唯讀查詢 API**：
   * `GET /api/v1/slicer/profiles`（需管理員 `Authorization: Bearer <ADMIN_TOKEN>`）：唯讀列出所有已安裝 `.3mf` 設定檔摘要（機台、工藝、線材、噴嘴/熱床目標溫度、列印範圍、`config_hash`）與當前 `active_profile_id`。
   * 為確保執行環境安全，不開放外部動態寫入/刪除設定檔或由客戶端注入設定 JSON，設定檔統一由版本庫 `orca/profiles/` 與部署管線維護。

---

## 二、擺放策略（三選項拉桿）

| 選項 | 前端傳值 | OrcaSlicer CLI 參數 | 適用場景 |
| :--- | :--- | :--- | :--- |
| **原始設計** (預設) | `original` | `--orient 0 --ensure-on-bed` | 保留原創模型朝向，僅確保底部貼齊熱床 |
| **面積最大擺放** | `ground_largest` | `--ground-largest-face --ensure-on-bed` | 最大平整面貼床，適合手機支架、盒子、外殼 |
| **演算法最佳** | `algorithm_best` | `--orient 1 --ensure-on-bed` | 最小化懸垂與支撐，適合公仔、藝術雕像 |

---

## 三、雙層切片快取機制

```
[使用者切換擺放策略]
        ↓
【第一層：前端 In-Memory 快取 (Map)】 ──命中──→ 0ms 立即套用（無網路請求）
        ↓ (未命中)
發送 POST /api/v1/slice-estimate
        ↓
【第二層：後端快取 (記憶體 + 磁碟 + R2)】 ──命中──→ 1~5ms 讀取 metadata
        ↓ (全未命中)
轉發至 Google Cloud Run 切片 (2~5s)
        ↓
回寫後端快取、R2 儲存與前端快取
```

### 第一層（前端 Vue Composable 快取）
- `useSliceEstimate.js` 維護模組級 `Map` 快取
- 切換擺放策略時若 `hasCache()` 為 true，**0ms 極速切換**

### 第二層（後端多階快取）
- `slicer.py` 中的 `SlicerService` 依序檢查：
  1. **記憶體快取**：`self._cache[job_id]`
  2. **磁碟快取**：`gcodes/{job_id}.gcode`，讀取尾部 metadata
  3. **R2 雲端快取**：查詢 R2 是否存在該 `job_id.gcode`
- 命中時跳過 Cloud Run，節省運算成本

---

## 四、模型檔案儲存架構

### 4.1 命定性特徵雜湊（含 3MF 設定檔雜湊）

```python
content_hash = hashlib.sha256(content).hexdigest()[:16]
config_hash = profile.config_hash  # SHA-256(Metadata/project_settings.config)[:8]
job_id = hashlib.sha256(
    f"{content_hash}_{round(scale, 2)}_{orientation}_{config_hash}".encode()
).hexdigest()[:12]
```

只要模型幾何、縮放、擺放與 `.3mf` 切片設定檔內容完全一致，`job_id` 永遠恆同；一旦切換 `.3mf` 設定檔或調整切片參數（如層高、填充率、線材），`config_hash` 隨之改變並自動區隔快取。

### 4.2 G-code 雙軌儲存

- **樹莓派本地**：`gcodes/{job_id}.gcode`，供 Moonraker 列印
- **Cloudflare R2**：`cloudprint-assets/gcodes/{job_id}.gcode`，供前端預覽邊緣直出

### 4.3 邊緣直出機制

- 切片完成時，`worker.js` 透過 `ctx.waitUntil()` 將 G-code 非同步推送至 R2
- 前端 `/api/v1/gcode/:jobId` 由 Worker 直連 R2 回傳，**樹莓派頻寬消耗 = 0**
- 列印時若本地缺少檔案，即時從 R2 CDN 抓取

---

## 五、下單與實體列印流程（含 `orders.json` 與 D1/R2 雙軌分工）

### 5.1 儲存角色定位：為何同時存在 `orders.json`、D1 與 R2？

| 儲存層 | 存放內容 | 核心職責與存在意義 |
| :--- | :--- | :--- |
| **主後端 `data/orders.json`**<br>*(權威狀態源 Master)* | 完整訂單結構、`access_token`、排隊狀態 (`queued`/`printing`/`completed`) | 1. **FIFO 佇列派工 (`dispatch-next`)** 讀取來源<br>2. **Moonraker 完工每 10 秒自動同步 (`_order_status_sync`)** 狀態寫入目標<br>3. **攝影機權限 (`verify_camera_access`)** 與 **優惠碼防重複核銷** 即時檢核<br>4. 讓後端在 **本機開發 / RPi / OCI** 皆能不依賴外部資料庫 100% 獨立運作 |
| **Cloudflare D1**<br>*(邊緣唯讀備援 Replica)* | `slice_cache`（切片快取）与 `orders`（訂單副本） | 1. 切片試算命中時於 Cloudflare 邊緣 **0ms 直接回傳報價**<br>2. 下單成功時由 Worker 同步寫入副本；當主後端離線時提供 **高可用查單降級備援** |
| **Cloudflare R2**<br>*(大檔案物件倉庫)* | `models/{hash}.stl` 與 `gcodes/{job_id}.gcode` | 1. 前端 3D 預覽直接由 Worker 從 R2 邊緣串流直出（後端頻寬消耗 = 0）<br>2. 實體機台開印時若本地無 G-code，自動從 `R2_PUBLIC_DOMAIN` 按需下載 |

### 5.2 下單至開印步驟

1. **下單確認**：使用者選擇 7-11 門市並確認，建立排隊待審訂單（`status="queued"`）寫入主後端 `orders.json`，並由 Worker 非同步抄寫副本至 D1。
2. **管理員調度**：管理員透過 `POST /api/v1/printer/dispatch-next` 依序開印。
3. **調度 Klipper**：
   * 後端讀取本地 `gcodes/{job_id}.gcode`（若無則從 R2 下載），經安全掃描後透過 Moonraker 上傳並啟動列印。
   * Moonraker + Klipper 接管加熱與列印，**即使後端重啟，列印不中斷**。
4. **即時遙測 (SSE)**：
   * `/api/v1/printer/telemetry/stream` 每 5 秒推送噴頭/熱床溫度、進度、剩餘時間。
   * 前端內建指數退避自動重連。

---

## 六、安全架構

### 6.1 存取控制

| 端點類型 | 防護機制 |
|---|---|
| 狀態變更端點 (POST/PUT/DELETE) | 強制 `X-CloudPrint-Client: 1` 自訂標頭，跨站請求觸發 CORS preflight 被白名單攔截 |
| 管理員端點（開印、急停、佇列）| `Authorization: Bearer <ADMIN_TOKEN>` |
| 攝影機端點 | 訂單 `access_token` 或管理員 Token 驗證 |
| 訂單查詢 | 128-bit `access_token` + 電話號碼驗證，個資脫敏回傳 |

### 6.2 CORS 策略
- `allow_origins` 限制為環境變數白名單（`quantumiceball.com`、`localhost:5173`）
- 不使用 `allow_credentials`

### 6.3 切片安全
- 本地並行上限 `asyncio.Semaphore(2)`，遠端 `Semaphore(5)`
- 上傳 1MB 分塊流式讀取，超限即中止回傳 413
- 3MF 解壓炸彈防護：總容量 100MB + 單檔 100MB 上限

### 6.4 G-code 安全掃描
- 掃描危險指令（M112 等）
- 噴嘴溫度 ≤ 300°C、熱床 ≤ 115°C 限制
- 支援行號前綴、緊湊語法正則捕獲

### 6.5 伺服器端計價
- 前端不傳遞金額，後端從 G-code 物理重量權威計算
- 優惠碼由 `coupons.py` 伺服器端核銷，折抵後保障不低於物流底線

### 6.6 部署安全
- Webhook HMAC-SHA256 簽章驗證
- 後端綁定 `127.0.0.1`，只接受 Tunnel 流量
- 正式環境關閉 `/docs`
- sudoers 嚴格限定為特定 systemctl 服務操作

### 6.7 待實作安全項目

| 編號 | 項目 | 排程 |
|---|---|---|
| SEC-11 | `.orca_printer` 匯入 Zip Slip 防護 | Phase 3 |
| SEC-12 | 綠界金流 CheckMacValue 簽章驗證 | Phase 4 |

---

## 七、CI/CD 自動部署流程（Oracle Cloud A1 + 樹莓派雙軌）

### 7.1 Oracle Cloud A1 自動部署（GitHub Actions Self-Hosted Runner）

透過 [`.github/workflows/deploy-oci.yml`](../.github/workflows/deploy-oci.yml)，當 `cloudprint-backend/**` 發生變更並推送到 `main` 分支（或於 GitHub 網頁手動觸發 `workflow_dispatch`）時自動執行：

```
開發者本機 git push (修改 cloudprint-backend/**)
   ↓
GitHub Actions 觸發 Deploy to Oracle Cloud (OCI) 工作流
   ↓
OCI A1 上的 Self-Hosted Runner 接收任務（主動向外連線，免開 OCI 防火牆 Port）
   ↓
git fetch origin main && git reset --hard origin/main（同步最新程式碼與 3MF 設定檔）
   ↓
依部署模式執行 Docker Compose：
  • 預設 (orca-only)：docker compose up -d --build --remove-orphans（僅跑切片 + Tunnel）
  • 整合模式 (full) ：docker compose --profile full up -d --build（同時跑主後端 + 切片 + Tunnel）
   ↓
自動執行容器內 curl http://localhost:8000/health 驗證健康狀態
```

- **一鍵停用 / 手動切換模式**：可直接在 GitHub 倉庫 **Actions** 頁面點擊 `Disable workflow` 暫停自動更新，或點擊 `Run workflow` 下拉選擇 `orca-only` / `full` 模式即時切換架構。

### 7.2 樹莓派自動部署（GitHub Webhook）

```
開發者本機 git push
   ↓
GitHub 倉庫發送 Webhook POST (https://webhook.quantumiceball.com/hooks/redeploy)
   ↓
Cloudflare Tunnel 導流至樹莓派 Port 9000
   ↓
adnanh/webhook 驗證 X-Hub-Signature-256 (HMAC-SHA256) + 限定 main 分支
   ↓
flock 防止並行部署 → 執行 deploy.sh
   ↓
git fetch origin main && git reset --hard origin/main
   ↓
uv sync --locked 同步相依套件
   ↓
sudo systemctl restart cloudprint-backend.service
```

---

## 八、資料庫維護指南

### 執行雲端 Migration
```bash
# 本地測試
npx wrangler d1 execute cloudprint-storage --local --file=./schema.sql

# 正式雲端
npx wrangler d1 execute cloudprint-storage --remote --file=./schema.sql
```

### 備份與匯出
```bash
npx wrangler d1 export cloudprint-storage --remote --output=backup_$(date +%Y%m%d).sql
```

### 常用查詢

#### 訂單管理
```bash
# 最新 10 筆訂單
npx wrangler d1 execute cloudprint-storage --remote \
  --command="SELECT order_id, customer_name, shipping_store_name, total_price, status, created_at FROM orders ORDER BY created_at DESC LIMIT 10;"

# 今日營收統計
npx wrangler d1 execute cloudprint-storage --remote \
  --command="SELECT COUNT(*) AS order_count, SUM(total_price) AS total_revenue FROM orders WHERE status IN ('paid', 'printing', 'completed');"

# 手動更新出貨狀態
npx wrangler d1 execute cloudprint-storage --remote \
  --command="UPDATE orders SET status = 'shipped', updated_at = CURRENT_TIMESTAMP WHERE order_id = 'CP20261026001';"
```

#### 切片快取分析
```bash
# 最近 10 個切片快取
npx wrangler d1 execute cloudprint-storage --remote \
  --command="SELECT job_id, stl_filename, scale, model_weight_g, total_price, created_at FROM slice_cache ORDER BY created_at DESC LIMIT 10;"

# 快取總數
npx wrangler d1 execute cloudprint-storage --remote \
  --command="SELECT COUNT(*) AS total_cached_slices FROM slice_cache;"
```

---

*CloudPrint Project — System Workflow & Technical Specifications*
