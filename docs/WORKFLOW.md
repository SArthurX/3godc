# CloudPrint — 系統工作流程與技術規格

> **文件定位**：本文件為專案的「How」技術流程手冊，涵蓋所有核心工作流程的詳細運作機制。
> 產品願景與架構設計請參閱 [VISION.md](./VISION.md)；開發紀錄請參閱 [CHANGELOG.md](./CHANGELOG.md)。

---

## 一、模型上傳與切片試算流程

### 1.1 完整流程

1. **前端單檔／多檔同盤上傳、材質優先選取與 3D 預覽舞台**：
   * 支援一次選取或拖放多個 `.stl` 與 `.3mf` 檔案（`.3mf` 由後端純粹萃取幾何 Binary STL），並可在「同盤模型清單」中繼續追加模型或調整單件列印份數（`×1` ~ `×20`，同盤總數上限 20 件），`StlPreview.vue` 會在本地 Three.js 虛擬熱床上自動以網格排列預覽所有模型。
   * **材質／顏色優先選取與即時機台閒置摘要 (`MaterialSelector.vue`)**：前台隱藏列印機品牌與型號（避免單一機台因品牌偏見爆單），由後端 `GET /api/v1/site-config` 聚合回傳去重後的 `materials`（含最大可印尺寸與色票）及 `fleet_status`（啟用台數、閒置台數、排隊單數）。首頁 Hero 與工作台 3D 預覽下方皆以精簡單列色票搭配「材質」彈出小方格供客戶選色，右側「報價明細 (`PriceCard`)」永遠固定於第一順位。
   * **3D 預覽舞台浮動控制**：
     * **右上角「模型擺放」下拉選單**（取代原看底面按鈕）：可隨時切換「原始設計」、「面積最大擺放」、「演算法最佳 (`--orient`)」，旁附「重置視角」按鈕；當使用者完成**第一次切片**時，右上角選單下方會自動彈出一次性引導提示：**「擺放不佳嗎？嘗試其他擺放方式」**（透過 `useOnceHint` 持久化記錄於 `localStorage`，關閉後不再重複跳出）。
     * **右下角「模型縮放 (`SCALE`)」浮動卡片**：整合 10%~200% 縮放拉桿與 `原始` / `最大可印` 快速按鈕（不再佔用預覽框下方的獨立方格）。
2. **防抖排程、自動派工選機與本機快取請求**：
   * 使用者切換材質／顏色、調整縮放、切換擺放、調整**結構強度（`standard` 日常擺飾／`durable` 加強耐用 3 層牆 25%／`strong` 高強度 4 層牆 40%）**或增減同盤模型份數時，若命中前端記憶體快取 (`estimateCache`) 則 **0ms 立即套用**；未命中則重置預覽並防抖 600ms 後向 `/api/v1/slice-estimate` 發送 `FormData`（附帶 `material_key`、`scale`、`orientation` 與 `strength`）。
   * **依尺寸與負載自動選機 (`app/services/printer/selector.py`)**：後端先解析縮放後模型真實外框尺寸，從提供該 `material_key` 的啟用機台中過濾出熱床裝得下的候選機台，依 **「閒置優先 → 排隊最少 → 體積貼合優先（保留大熱床給大件）」** 自動決定目標 `printer_id`、`profile_id` 與 `filament_slot` 並切片回傳（單一候選機台之材質仍由 Cloudflare Worker 邊緣直連快取 0ms 回應；多機台共用同材質則自動回落主後端即時調度）。
3. **Cloudflare Worker 邊緣處理與轉發 (`worker/slice.js`)**：
   * `worker.js` 先驗證 `Content-Length`（邊緣切片上限 25MB，其餘請求依後台 `max_upload_size_mb` 設定）並以 D1 記錄單 IP 速率配額；同時於邊緣透過 `worker/seo.js` 提供 `/robots.txt`、`/sitemap.xml`、`/llms.txt`、`/llms-full.txt` 與 HTMLRewriter JSON-LD / AI 爬蟲語意化補強。
   * 逐一計算各模型檔案 SHA-256 前 16 碼 `partHash`（多件時排序後組合雜湊，確保同盤模型不論上傳順序皆產出相同 `contentHash` 與 `jobId`），並向後端 `/api/v1/site-config` 同步最新 `activeProfileId`、`configHash` 與動態計價公式（含每克材料費與每分鐘工時費）；命中 D1/R2 快取時套用最新費率 0ms 直接回應，未命中則轉發至雲端 Orca 微服務 (`REMOTE_SLICER_URL`) 或主後端 (`TUNNEL_BACKEND_URL`)。
4. **3MF 設定檔嚴格解析與尺寸檢核**：
   * 後端由 `ProfileManager`（`app/services/slicing/profiles.py`）強制讀取後台上傳並啟用之 `.3mf`（位於 `data/profiles/`，由 `runtime_config.json` 指定 `active_profile_id`，無內建預設基底）。若未啟用或 `.3mf` 檔案不存在，立即回傳 HTTP 422（`PROFILE_NOT_SPECIFIED` / `PROFILE_NOT_FOUND`），絕不盲猜目錄下的設定檔。
   * 依據 `.3mf` 內建的 `build_volume` 檢查縮放後單件模型外框尺寸，超限則回傳 `MODEL_OVERSIZE`。
5. **OrcaSlicer 自動排盤 (`--arrange 1`) 與智慧支撐切片**：
   * `slicer.py` 透過 `REMOTE_SLICER_URL`（OCI `--profile full` 內網為 `http://orca:8000/slice`）或本機 OrcaSlicer CLI，在獨立臨時工作目錄中套用強度白名單覆寫（`wall_loops`、`sparse_infill_density`）與 `support_critical_regions_only: "1"`（僅對關鍵懸垂生成支撐，減少廢料與表面傷痕），再透過 `--load-settings` 載入並啟用 `--arrange 1` 自動排盤防止多模型重疊。
   * 若同盤多件模型排列後超出單一熱床面積導致 OrcaSlicer 切出第 2 盤 (`plate_2.gcode`)，服務立即攔截並回傳 HTTP 422 `MODEL_OVERSIZE` 提示縮小比例或減少件數。
6. **G-code 同步持久化與回傳**：
   * 主後端切片完成後將 G-code 存至 `settings.gcode_path`；若走 Worker 邊緣切片路徑，`worker/slice.js` 會**同步 `await` 將 G-code 寫入 R2 (`gcodes/{job_id}.gcode`) 完成後**才回傳 `SliceEstimateResponse`（含總克重、總時間、動態計價金額与 `job_id`），確保前端收到 `job_id` 時 G-code 必定已存在於 R2。
7. **前端 G-code 3D 工具路徑預覽與自動跳轉**：
   * 前端「切片預覽」分頁按鈕在 `gcodeReady === false` 期間維持禁用 (`disabled`) 並顯示 `切片中…`。
   * 當收到 `job_id` 後，`GcodePreview.vue` 於背景啟動 `gcodeParser.worker.js` 下載 `/api/v1/gcode/{job_id}` 並解析擠出線段與層高；待解析完成觸發 `@loaded` (`onGcodeLoaded`) 後，才將 `gcodeReady` 設為 `true` 解鎖按鈕、自動跳轉至「切片預覽」分頁，並於首次切片完成時彈出右上角擺放引導提示。

### 1.2 切片預覽狀態機

| 狀態 | 主預覽 | 分頁與浮動提示 |
|---|---|---|
| `slicing` | STL 網格預覽 + 右下角「切片掃描中」進度條 | 切片預覽分頁顯示 `切片中…`、維持 disabled |
| `sliced` (`gcodeReady`) | **自動跳轉至 G-code 切片預覽** | 兩個分頁皆可切換；首次切片完成時右上角彈出「擺放不佳嗎？嘗試其他擺放方式」提示 |
| `failed` | STL 網格預覽 + 錯誤訊息 | 切片預覽分頁維持 disabled |

- 使用者若在切片期間已手動點選切換分頁，切片完成時不強制跳轉，以免打斷操作。
- 當拉動縮放拉桿切回已快取的比例（`jobId` 未變且 `gcodeReady === true`）時，自動切回 G-code 切片預覽。

### 1.3 3MF 切片設定檔管理、材質解析與線上切換

1. **全後台上傳管理 (`data/profiles/`)**：
   * 專案不內建任何預設 `.3mf` 基底；所有 OrcaSlicer 匯出的 `.3mf` 專案設定檔均於啟動後透過 `/admin`「3MF 設定檔與材質」分頁上傳至持久化目錄 `data/profiles/`（環境變數 `CUSTOM_PROFILES_DIR`），啟用狀態記錄於 `data/runtime_config.json`（並透過 `/profiles` API 自動同步至共享 `orca-slicer` 容器；若共享容器掛載為唯讀則自動寫入 `ORCA_SYNCED_PROFILES_DIR`）。
2. **`Metadata/project_settings.config` 單一真相來源與完整材質規格萃取**：
   * `ThreeMFProfile`（`app/services/slicing/profiles.py`）自動從 `.3mf` 解析機台名稱、工藝名稱、線材名稱、材質種類 (`filament_type`，如 PLA/PETG)、色票 (`filament_color`)、廠商 (`filament_vendor`)、層高 (`layer_height`)、填充率 (`infill_density`)、噴嘴口徑 (`nozzle_diameter`)、噴嘴/熱床目標溫度與成型體積 (`build_volume`)，並阻擋含 `post_process` 外部腳本指令的惡意 `.3mf`。
   * 載入時自動將 `"from": "project"` 轉換為 `"from": "User"`、設定 `"type": "process"`、移除 `"inherits"`，並套用 `support_critical_regions_only: "1"` 與強度預設檔覆寫，使無頭 `OrcaSlicer --load-settings` 能單檔一次載入完整設定。
3. **嚴格拒絕盲猜 (Strict No-Guessing)**：
   * 解析順序：`請求指定 profile_id` → `後台動態設定 runtime_config.active_profile_id`。
   * 若上述皆未指定，或指定的 `{profile_id}.3mf` 不存在，立即拋出 `SlicerProfileError`（HTTP 422），**絕不隨便抓取目錄下第一個 `.3mf` 頂替**。
4. **管理後台線上上傳、切換與公開設定同步**：
   * `GET /api/v1/admin/slicer/profiles`：列出 `data/profiles/` 中所有 `.3mf` 設定檔完整材質規格與當前 `active_profile_id`。
   * `POST /api/v1/admin/slicer/profiles`（上傳）、`POST /api/v1/admin/slicer/profiles/{profile_id}/activate`（切換啟用）、`DELETE /api/v1/admin/slicer/profiles/{profile_id}`（刪除未啟用檔）：管理員於 `/admin` 直接操作，前台首頁、報價卡與 Cloudflare Worker 透過 `GET /api/v1/site-config` 即時同步最新 `profile_id`、`config_hash`、線材材質、色票與成型尺寸。

### 1.4 多色 `.3mf` 保留切片 (`preserve_3mf`) 與模組化 `orca/` 服務
雲端切片微服務已模組化拆分為 `orca/` PEP 420 套件（`config.py`、`auth.py`、`threemf.py`、`gcode.py`、`profiles.py`、`slicer.py`、`log_stream.py`、`main.py`，由 `uvicorn orca.main:app` 啟動），並支援針對多色模型之 `preserve_3mf=true` 模式：
1. **ZIP 安全結構驗證 (`_validate_safe_3mf_zip`)**：檢查 ZIP Magic Bytes、條目數上限、阻擋路徑穿越（Zip Slip）與符號連結 (`S_ISLNK`)、限制解壓總量（100 MB）、確認含 `.model` 幾何檔，並嚴格拒絕夾帶 `post_process` 後處理腳本的惡意 `.3mf`。
2. **保留原始排版與塗色**：不拆成 Binary STL，直接以原始 `.3mf` 送入 OrcaSlicer、略過 `--arrange 1`（保留多色物件相對座標）、附加 `--allow-newer-file` 參數。
3. **32 KB 尾端與多槽克重解析**：[`gcode_metadata.py`](../cloudprint-backend/app/services/slicing/gcode_metadata.py) 與 `orca/main.py` 將 G-code 尾端讀取緩衝擴增至 32 KB，優先解析 `; total filament used [g]` 並相容多槽逗號分隔數值加總，於 `SliceResponse` 回傳各槽重量陣列 `per_slot_weights_g`。

---

## 二、擺放策略（右上角下拉選單）

| 選項 | 前端傳值 | OrcaSlicer CLI 參數 | 適用場景 |
| :--- | :--- | :--- | :--- |
| **原始設計** (預設) | `original` | `--orient 0 --ensure-on-bed --arrange 1` | 保留原創模型朝向，僅確保底部貼齊熱床並自動排盤 |
| **面積最大擺放** | `ground_largest` | `--ground-largest-face --ensure-on-bed --arrange 1` | 最大平整面貼床，適合手機支架、盒子、外殼 |
| **演算法最佳** | `algorithm_best` | `--orient 1 --ensure-on-bed --arrange 1` | 最小化懸垂與支撐，適合公仔、藝術雕像 |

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
轉發至 OCI `orca-slicer` 切片微服務 (`REMOTE_SLICER_URL`, 2~5s)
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
- 命中時跳過 `orca-slicer` 運算，節省 CPU 與等待時間

---

## 四、模型檔案儲存架構

### 4.1 命定性特徵雜湊（支援單件／多件同盤與 3MF 設定檔雜湊）

```python
# 單件模型直接取 part_hash；多件模型將各件 part_hash 排序後組合，確保與檔案上傳順序無關
if len(processed_models) == 1:
    content_hash = processed_models[0][0]
else:
    processed_models.sort(key=lambda item: item[0])
    combined_hashes = "_".join(item[0] for item in processed_models)
    content_hash = hashlib.sha256(combined_hashes.encode()).hexdigest()[:16]

config_hash = profile.config_hash  # SHA-256(Metadata/project_settings.config)[:8]
strength_suffix = "" if strength == "standard" else f"_{strength}"
job_id = hashlib.sha256(
    f"{content_hash}_{round(scale, 2)}_{orientation}_{config_hash}{strength_suffix}".encode()
).hexdigest()[:12]
```

只要同盤模型集合、縮放、擺放與 `.3mf` 切片設定檔內容完全一致，`job_id` 永遠恆同；一旦切換 `.3mf` 設定檔或調整切片參數（如層高、填充率、線材），`config_hash` 隨之改變並自動區隔快取。

### 4.2 G-code 雙軌儲存

- **主後端本地**：`gcodes/{job_id}.gcode`，供 Moonraker 列印與直連預覽
- **Cloudflare R2**：`cloudprint-assets/gcodes/{job_id}.gcode`，供前端預覽邊緣直出

### 4.3 邊緣直出機制

- 邊緣切片完成時，`worker/slice.js` **同步 `await` 將 G-code 寫入 R2** 後才回傳 `job_id`，徹底消除非同步上傳造成的預覽 `404` 競爭條件（原始 STL/3MF 模型與 D1 `slice_cache` 則透過 `runBackground` 非同步寫入）。
- 前端 `/api/v1/gcode/:jobId` 由 Worker 直連 R2 回傳，**主後端頻寬消耗 = 0**。
- 實體列印時若主後端本地缺少檔案，由 `dispatcher.py` 的 `_ensure_local_gcode` 自動從 `R2_PUBLIC_DOMAIN` 按需串流下載。

---

## 五、下單、金流確認與實體列印流程（含 `orders.json` 與 D1/R2 雙軌分工）

### 5.1 儲存角色定位：為何同時存在 `orders.json`、D1 與 R2？

| 儲存層 | 存放內容 | 核心職責與存在意義 |
| :--- | :--- | :--- |
| **主後端 `data/orders.json`**<br>*(權威狀態源 Master)* | 完整訂單結構、`access_token`、`printer_id`、狀態 (`pending_payment`/`queued`/`printing`/`completed`/`payment_failed`/`cancelled`)、訂單 SSE 訂閱者 | 1. **金流 Webhook 核對與排隊狀態升級**（付款確認後才進入 `queued`）<br>2. **多機台能力導向派工 (`dispatch-next` / `/admin/printer/dispatch`)** 依 `printer_id` 讀取來源<br>3. **多機台每 5 秒自動遙測同步 (`_order_status_sync`)** 與狀態即時 SSE 推播來源<br>4. **攝影機權限 (`resolve_camera_access`)** 與 **優惠碼防重複核銷** 即時檢核<br>5. 讓後端在 **本機開發 / RPi / OCI** 皆能不依賴外部資料庫 100% 獨立運作 |
| **主後端 `data/runtime_config.json`**<br>*(營運與多機台設定，`0600`)* | 計價公式、金流/物流開關、優惠碼、公告、**已註冊列印機群組 (`printers`)** 與單機唯寫認證憑證 | 1. 取代膨脹的 `.env` 機台參數，由 `/admin` 動態 CRUD 與熱重載<br>2. Atomic Rename 寫入並套用 `0600` 檔案權限，跨 OCI 部署不遺失<br>3. API 輸出自動遮罩所有單機機密鍵（`has_api_key` / `has_cf_access` / `has_driver_secret`） |
| **主後端 `data/fulfillment/`**<br>*(多色專案履約資產)* | 隨單附掛之原始多色工程檔 `{order_id}.3mf` | 1. 供手動履約型機台（如多色 AMS）於 `/admin` 經 Bearer 認證安全下載<br>2. 訂單逾時 24 小時自動取消或管理員刪單時同步自動清理，防磁碟堆積 |
| **Cloudflare D1 (`env.DB`)**<br>*(邊緣快取、限流與備援 Replica)* | `slice_cache`（切片快取）、`slice_rate_limits`（IP 配額）與 `orders`（訂單副本，含 `printer_id` 與索引） | 1. 切片試算命中時於 Cloudflare 邊緣 **0ms 直接回傳報價**，並持久化記錄邊緣限流配額<br>2. `worker/proxy.js` 於結帳、調度開印、管理員放行／改派機台／標記狀態／取消／刪除時同步寫入或更新 D1 `status` 與 `printer_id`；`worker/orders.js` 查詢訂單成功後亦背景同步最新 `status` 與 `printer_id`，當主後端離線時提供 **高可用查單降級備援**<br>3. **不設公開 URL**：僅由 Cloudflare Worker 透過內部 Binding (`env.DB`) 存取，OCI 後端不直接連 D1，亦避免顧客資料外洩風險 |
| **Cloudflare R2 (`env.R2_STORAGE`)**<br>*(大檔案物件倉庫)* | `models/{hash}.stl`（或 `.3mf`）、`gcodes/{job_id}.gcode` 與 `timelapses/{order_id}_{token}.mp4`（建議設 30 天 Lifecycle 自動刪除） | 1. 前端 3D 預覽與完工縮時播放直接由 R2 / Worker 邊緣串流直出（後端頻寬消耗 = 0，免費出口流量）<br>2. **需設 `R2_PUBLIC_DOMAIN`（與上傳縮時用之 `R2_ACCOUNT_ID` / `R2_ACCESS_KEY_ID` / `R2_SECRET_ACCESS_KEY` / `R2_BUCKET_NAME`）**：供 OCI 後端下載 G-code 與透過標準 AWS SigV4 上傳高畫質縮時影片 |

### 5.2 結帳、金流確認與開印完整步驟

1. **單一 7-11 店到店取貨與電子地圖選店 (`CheckoutForm.vue` + `StoreSelector.vue` + `/api/v1/commerce/logistics/map*`)**：
   * 系統統一採用 **7-11 店到店取貨**（已移除賣貨便雙軌與包裝處理費），表單驗證收件人真實姓名、09 開頭 10 碼手機與 Email，並保留選填「訂單備註 (`combineNotes`)」。
   * 使用者在結帳頁點選門市時，優先呼叫 `POST /api/v1/commerce/logistics/map` 開啟綠界 7-11 C2C 電子地圖彈出視窗；選好門市後綠界 POST 至 `POST /api/v1/commerce/logistics/map/callback`，回傳頁面透過 `window.opener.postMessage` 安全傳回門市店號與地址（若 `LOGISTICS_PROVIDER=mock` 則自動降級內建門市選擇器）。
   * 送出按鈕文字依 `commerce.payment_provider` 動態切換（啟用綠界時顯示「前往綠界信用卡付款」），並於按鈕下方提供可點擊開啟的 **《服務條款與退換貨須知》彈窗**（揭露客製化商品七天鑑賞期排除規定、開印前退款規範、瑕疵補印、取貨證件須知與客服信箱）。
2. **統一結帳與同頁跳轉 (`CheckoutView.vue` + `utils/paymentForm.js` → `POST /api/v1/commerce/checkout`)**：
   * 後端依 `gcode_filename` 下載/驗證 G-code 並執行 `scan_gcode_safety`，由伺服器端權威計算材料費、7-11 店到店運費（滿額自動免運）與優惠碼折抵，並寫入當前 `.3mf` 的 `profile_id` 與 `config_hash`。
   * **免金流模式 (`PAYMENT_PROVIDER=none`)**：直接建立 `status="queued"` 訂單並導向 `/order/{id}#token={access_token}`。
   * **線上金流模式（`PAYMENT_PROVIDER=ecpay`，首階段專注 `Credit` 信用卡一次付清）**：透過 `_start_gateway_session()` 先建立 `status="pending_payment"` 待付款訂單（**不進入排隊佇列**；逾 24 小時未付款由 `_storage_cleanup_loop` 自動標記過期取消），生成並寫入商店交易單號 `merchant_trade_no` 與重試歷程 `trade_attempts`，再回傳綠界 AioCheckOut V5 POST 表單（`ReturnURL` 指向 `PUBLIC_BACKEND_URL/api/v1/commerce/webhook/ecpay`，`ClientBackURL` 指向 `PUBLIC_FRONTEND_URL/order/{id}#token={access_token}`）。
   * 前端先呼叫 `rememberOrderToken(finalOrderId, accessToken)` 將權杖持久化於 `sessionStorage['order_token_{id}']`，再呼叫 `submitGatewayPostForm(..., '_self')` 以**同頁跳轉 (`_self`)** 開啟綠界收銀台，避免瀏覽器彈跳視窗攔截，付款完成後使用者可經 `ClientBackURL` 順暢導回追蹤頁。
   * 當已啟用線上金流時，公開訪客直接呼叫 `/api/v1/printer/print-local` 會回傳 `403`，強制走結帳流程。
3. **待付款待機畫面與重新付款 (`OrderView.vue` + `POST /api/v1/commerce/orders/{order_id}/repay`)**：
   * 當訂單處於 `pending_payment`、`payment_failed` 或 `cancelled`（`isPreConfirmed`）時，**不顯示**攝影機畫面 (`LiveStream`)、噴頭/熱床溫度 (`PrinterStatus`)、進度時間軸與時間預估 (`OrderTimeline`) 以及訂單詳細規格，亦**不發起**遙測 SSE 與 `/api/v1/printer/camera/ticket` 請求。
   * `pending_payment` 與 `payment_failed` 狀態下，若前端具備 `orderToken`（來自 `#token=` fragment 或 `sessionStorage['order_token_{id}']`），可點擊「**前往／重新前往綠界信用卡付款**」呼叫 `POST /api/v1/commerce/orders/{order_id}/repay`：後端驗證 `X-Order-Token`（或 `ADMIN_TOKEN`）與尚未付款（已付款回 `409 Conflict`）後，重新透過 `_start_gateway_session()` 產生新的 `MerchantTradeNo` 並追加進 `trade_attempts` 再次跳轉收銀台；同時透過 `/api/v1/orders/{id}/stream` SSE、每 4 秒輪詢與切回分頁（`visibilitychange`）自動更新。
4. **金流背景入帳 Webhook 與共用狀態轉換 (`POST /api/v1/commerce/webhook/{provider}`)**：
   * 後端直接以 UTF-8 `urllib.parse.parse_qsl` 解析 `application/x-www-form-urlencoded` 表單（避免 Starlette 預設 `latin-1` 誤解碼綠界未帶 charset 之中文 `RtnMsg` 導致 `CheckMacValue` 驗章失敗）。
   * 嚴格驗證 SHA256 `CheckMacValue`（`secrets.compare_digest`），並於正式環境 (`ecpay_test_mode=False`) 忽略 `SimulatePaid=1`。若回呼缺少 `CustomField1`，會以 `MerchantTradeNo`／`trade_attempts` 反查對應訂單。
   * 共用函式 `apply_verified_payment_result()` 會核對實付金額 `TradeAmt >= expected_total`（不足時回 `400 "0|Amount Mismatch"` 拒絕入隊）、保障已付款重覆回調之冪等性，並隔離**舊嘗試單號**（當顧客已呼叫 `/repay` 產生新 `merchant_trade_no` 時，舊單號遲到的失敗通知不會將訂單覆蓋為失敗）；最終付款成功（`RtnCode=1`）升級為 `queued` 並推播給前端 SSE，失敗則標記 `payment_failed`。
5. **工坊管理後台 (`/admin`)、多印表機能力導向調度與即時多服務 Log**：
   * 管理員透過 `ADMIN_TOKEN` 或 Cloudflare Zero Trust Access 進入 `/admin` (`AdminView.vue`)，設有五大分頁：**訂單與佇列調度**、**印表機群組管理 (`AdminPrintersTab.vue`)**、**3MF 設定檔與材質**、**計價・金流・系統設定**、**即時系統日誌 (`AdminLogsTab.vue`，跨容器／跨主機 SSE 匯流 `backend` + `orca` + `mailer` 日誌並自動遮罩機密)**。
   * **多機台群組管理 (`/api/v1/admin/printers/*`)**：管理員可直接於前端新增／編輯／停用／測試連線／移除多台列印機（支援 `moonraker` 自動化與 `manual` 手動履約驅動），綁定各自負責的 `.3mf` Profile，無須編輯 `.env` 或重啟容器；頂部控制列可即時切換目標機台並依該機台 `capabilities` 動態渲染控制按鈕。
   * **訂單機台指派與手動履約**：每筆訂單透過 `PrinterRegistry.resolve_for_order()` 正向解析對應機台。管理員可依機台篩選訂單、對尚未開印訂單改派機台 (`POST /api/v1/admin/orders/{id}/assign-printer`)；對於 `supports_manual_status=true` 之手動履約機台，後台提供 Bearer 驗證 `.3mf` 下載 (`GET /artifact-3mf`) 與「標記列印中／標記已完工」(`POST /mark-status`)，完工同樣觸發多品牌完工信與 Partner 狀態回呼。
   * **綠界主動對帳補單 (`POST /api/v1/admin/orders/{order_id}/sync-payment`)**：針對 `pending_payment`／`payment_failed` 之綠界訂單，由管理員按需觸發呼叫綠界 `QueryTradeInfo/V5`（含 `TimeStamp` 與 `CheckMacValue` 雙向驗章），查詢最近嘗試之 `trade_attempts` 並經 `apply_verified_payment_result()` 同步補單。
   * **多機台調度開印 (`POST /api/v1/admin/printer/dispatch`)**：每台機台擁有獨立的 `asyncio.Lock` 派工鎖；FIFO 模式僅抓取歸屬該 `printer_id` 之 `queued` 訂單；若目標機台 `supports_remote_dispatch=false` 或訂單指派了未註冊機台，統一回傳 `409 Conflict`；確認 `.3mf` 相容性與 G-code 安全掃描後呼叫 `driver.dispatch_artifact()` 開印。
   * **單機一次性「放行下一單自動開印」(`POST /api/v1/admin/printers/{printer_id}/auto-dispatch-next`)**：管理員確認某台機台熱床已清空後可開啟該機台待命放行（列印中／暫停中會回傳 `409` 防呆攔截；若開啟當下該機台佇列已有待印單且機台空閒則立即開印並解除）。當下一筆新單進入 `queued`（免付款結帳、綠界入帳 Webhook、Partner 建單或人工放行）時自動觸發開印，並於成功啟動任何列印任務後**立即自動解除 (`auto_dispatch_next=false`)**，杜絕完工未清床即撞機的風險；多機台同為空閒時自動派工亦優先選用已放行機台。
   * **分級機台控制 (`/api/v1/admin/printer/*`，皆支援指定 `printer_id`)**：支援 `/pause`、`/resume`、`/cancel`、`/emergency-stop` 與 `/firmware-restart`，並嚴格以 `printer_id` 隔離影響範圍——對 A 機觸發取消或 `M112` 急停絕不會波及 B 機或手動機台正在印製的訂單。
6. **多機台即時遙測與狀態同步 (SSE)**：
   * `_order_status_sync()` 每 5 秒巡迴 `printer_registry.list_printers()` 中所有 `supports_telemetry=true` 的機台，推播至各自專屬的 `TelemetryBroadcaster`（`/api/v1/printer/telemetry/stream?printer_id=...`），僅同步歸屬該機台的 `printing` 訂單，完工／失敗後同步觸發通知信、Partner 回呼並清理機台端不再被引用的 G-code。
7. **非同步 Email 通知與 R2 高畫質縮時連結交付 (`notifications/mailer.py` + `r2_storage.py` → `cloudprint-mailer`)**：
   * **多品牌確認信（進入 `queued` 時觸發）**：依訂單優先套用 `brand_name`、`external_order_id` 與 `tracking_url`（主站訂單自動帶入 `/order/{id}#token=`），透過 `schedule_order_confirmed_email()` 非同步呼叫 `POST {MAILER_URL}/send/order-confirmed` 並以 `notifications` 欄位＋ `_inflight` 集合保證冪等。
   * **能力導向 R2 高畫質縮時與完工通知（進入 `completed` 時觸發）**：`send_order_completed_email()` 透過 `printer_registry.resolve_for_order(order)` 取得對應驅動，**僅在 `driver.capabilities.supports_timelapse=true` 且已設 R2 上傳憑證時**才輪詢 `list_timelapse_files()`（上限 `TIMELAPSE_WAIT_TIMEOUT_SEC`，優先比對 12 碼 `gcode_stem` 並等待大小穩定），將原始高畫質 `.mp4` 串流上傳至 Cloudflare R2 `timelapses/{order_id}_{96bit_token}.mp4` 並寫入 `order.timelapse_url`，再以純 JSON 呼叫 `cloudprint-mailer` 寄送含影片連結按鈕的輕量完工信（本機暫存即刻清除，`/order/{id}` 追蹤頁同步內嵌 `<video>` 播放器）；不支援縮時或未設 R2 上傳憑證時直接寄送完工信。

### 5.3 外部品牌 Partner 內部整合流程 (`/api/v1/internal/partner/*`)

同機 Docker 內網 (`cloudprint-edge`) 的外部品牌後端可直接串接 CloudPrint 作為統一金流／物流／履約後台（公網層已被 Worker `worker.js` 直接 `404` 封鎖）：

1. **7-11 電子地圖選店 (`POST /api/v1/internal/partner/logistics/map`)**：傳入已註冊之 `app_id`，後端簽發 12 碼 hex `ExtraData` Session（綁定該品牌白名單 `allowed_origin` 與 `fallback_checkout_url`，TTL 2 小時）；顧客選完門市後 `/logistics/map/callback` 精準對原品牌網域執行 `window.opener.postMessage`。
2. **冪等建單與收銀台 (`POST /api/v1/internal/partner/checkout`)**：以 `multipart/form-data` 提交 `payload` JSON 與選填 `gcode_file` / `source_3mf`；驗證 `tracking_url` 網域須符合白名單 `allowed_origin` 防範開放重導向；以 `(source_app, external_order_id)` 確保冪等；依 `printer_id` / `profile_id` / `printer_tag` 自動歸屬機台，並支援跳轉綠界收銀台（`ClientBackURL` 直指外部品牌追蹤頁）或 `skip_payment=true` 直接入隊。
3. **重付、查單與 HMAC 狀態回呼**：支援 `POST /orders/{id}/repay` 重開收銀台與 `GET /orders/{id}` 查詢單一權威狀態；付款入帳或後台變更訂單狀態時，若白名單設有 `callback_url`，自動非同步發送附帶 `X-Partner-Timestamp` 與 `X-Partner-Signature` (`sha256=<HMAC-SHA256>`) 的狀態事件（失敗自動重試 3 次）。

---

## 六、安全架構

### 6.1 存取控制

| 端點類型 | 防護機制 |
|---|---|
| 狀態變更端點 (POST/PUT/DELETE) | 強制 `X-CloudPrint-Client: 1` 自訂標頭（金流/地圖外部 Webhook 與 `/api/v1/internal/*` 除外），跨站請求觸發 CORS preflight 被白名單攔截 |
| 管理後台端點 (`/api/v1/admin/*`) | `require_admin` 雙軌驗證：`Authorization: Bearer <ADMIN_TOKEN>` 或 Cloudflare Zero Trust Access JWT；機台網址輸入強制通過 SSRF 檢查 (`validate_printer_url`) |
| Partner 內網整合端點 (`/api/v1/internal/partner/*`) | Cloudflare Worker 邊緣對公網直接回 `404`；內網須通過 `Authorization: Bearer <PARTNER_API_KEY>`（Fail-Closed `503`）與 `PARTNER_APPS_JSON` 白名單驗證，並檢查 `tracking_url` 網域防開放重導向 |
| 列印機管理端點（開印、佇列、`slicer/profiles`）| `Authorization: Bearer <ADMIN_TOKEN>`；當金流已啟用時 `print-local` 拒絕公開訪客 (`403`) |
| 攝影機與訂單急停端點 | 管理員 `ADMIN_TOKEN`，或正於對應機台列印中之訂單 `X-Order-Token`（`is_order_on_printer()` 核對檔名與列印狀態，攝影機另開放完工 30 分鐘內；一次性 ticket 精準綁定 `printer_id`） |
| 訂單查詢與即時流 (`/orders/*`) | 192-bit `access_token` (`X-Order-Token`) 或 ≥8 碼電話驗證 (`POST /lookup`)，統一 `404` 防枚舉且個資脫敏回傳 |
| 金流與電子地圖回呼 (`/commerce/webhook/*` 等) | SHA256 `CheckMacValue` 常數時間驗證、`TradeAmt` 實付金額比對、正式模式阻擋 `SimulatePaid=1`、UTF-8 嚴格表單解析、`ExtraData` Session 精準 `targetOrigin` 與 HTML/JS 逃脫輸出 |

### 6.2 CORS 策略
- `allow_origins` 限制為環境變數白名單（`cloudprint.quantumiceball.com`、`quantumiceball.com`、`api.quantumiceball.com`、`localhost:5173` 等）
- 不使用 `allow_credentials`

### 6.3 切片安全
- 本地切片並行上限與單一解析 `Semaphore(1)`，遠端 `Semaphore(5)`
- 上傳 1MB 分塊流式讀取，超限即中止回傳 413（Worker 邊緣強制檢查 `Content-Length` ≤ 25MB）
- 3MF 解壓炸彈防護（總容量與單檔上限）

### 6.4 G-code 安全掃描
- 採用「**危險指令黑名單 + 物理溫限保護**」（相容 Bambu AMS `T0`–`T3` 換料與各機型擴充巨集，同時嚴格阻擋 `M112`、`M500`–`M503`、`M997`、`M999`、`G30` 等危險／韌體改寫指令）
- 噴嘴溫度 ≤ 300°C、熱床 ≤ 115°C 限制
- 支援行號前綴、緊湊語法正則捕獲

### 6.5 伺服器端計價
- 前端不傳遞金額，後端從 G-code 物理重量權威計算
- 優惠碼由 `coupons.py` 伺服器端核銷，折抵後保障不低於物流底線，並防重複電話核銷

### 6.6 部署與邊緣端點安全
- Webhook HMAC-SHA256 簽章驗證
- 容器 Port 僅綁定 `127.0.0.1`（Prod 後端 `:8000`、Orca `:8001`、Dev 後端 `:18000`），對外流量一律經 Cloudflare Tunnel
- 正式環境關閉 `/docs` 與 `/openapi.json`
- Cloudflare Workers（`main` 與 `develop`）皆設 `workers_dev: false` 與 `preview_urls: false`，強制僅能透過自訂網域存取；`worker.js` 於邊緣層一律對 `/api/v1/internal/*` 與 `/api/v1/commerce/internal/*` 回傳 `404`，`develop` 環境另注入 `X-Robots-Tag: noindex, nofollow, noarchive` 防止搜尋引擎收錄測試站
- `deploy-oci.yml` 自動建立並授權 `data/fulfillment` 目錄 (`10001:10001`) 及檢查 `cloudprint-mailer` 容器健康狀態
- sudoers 與 systemd unit 採最小權限分離

### 6.7 安全項目追蹤狀態

| 編號 | 項目 | 狀態 / 排程 |
|---|---|---|
| SEC-11 | `.orca_printer` 匯入 Zip Slip 防護 | 目前僅讀取 `.3mf` 壓縮檔單一 JSON 不寫入磁碟；待日後新增匯入功能時實作 |
| SEC-12 | 綠界金流 `CheckMacValue` 簽章與金額驗證 | ✅ 已實作（[ecpay.py](../cloudprint-backend/app/commerce/providers/ecpay.py) & [router.py](../cloudprint-backend/app/commerce/router.py)）|

---

## 七、CI/CD 自動化測試與部署流程（GitHub Actions + Cloudflare Workers + Oracle Cloud A1）

### 7.0 GitHub Actions 自動化測試與建置驗證 (`ci.yml`)

透過 [`.github/workflows/ci.yml`](../.github/workflows/ci.yml)，每次 `push` 至 `main` / `master` / `develop` 或建立 `pull_request` 時，GitHub 雲端 Runner 會平行執行兩大檢查（不執行部署）：
1. **Backend Smoke & Unit Tests (`Python 3.12`)**：執行 `pip install -r requirements.txt`、`python -m compileall -q app orca mailer scripts tests` 與 `python -m unittest discover -s tests -v`（以 `MOCK_SLICER=true`、`ENVIRONMENT=development` 驗證切片、`.3mf` 解析、Orca 模組、即時日誌廣播、G-code 掃描、排盤與金流邏輯）。
2. **Frontend Production Build (`Node 22`)**：執行 `npm ci` 與 `npm run build`，確保 Vue 3 元件與 Worker 程式碼零建置錯誤。

### 7.1 Cloudflare Workers 前端雙環境部署 (`deploy-frontend.yml`)

透過 [`.github/workflows/deploy-frontend.yml`](../.github/workflows/deploy-frontend.yml)，當 `cloudprint-frontend/**` 或該 workflow 本身推送到 `main` / `develop`（或手動觸發 `workflow_dispatch`）時自動執行：
- 先安裝依賴並執行 `npm run build` 產生 `./dist` 靜態資源，再直接以 `npx --yes wrangler@4` 部署（避免舊版 Wrangler v3 action 相容性問題）。
- **`main` 分支（`production`）**：執行 `wrangler deploy`，部署至 Worker `cloudprint`（正式 D1 `cloudprint-storage` + 正式 R2 `cloudprint-assets`，指向 `https://api.quantumiceball.com`）。
- **`develop` 分支（`develop`）**：執行 `wrangler deploy --env develop`，部署至 Worker `cloudprint-develop`（`https://dev.cloudprint.quantumiceball.com`，獨立 dev D1 `cloudprint-storage-dev` + dev R2 `cloudprint-assets-dev`，指向 `https://dev-api.quantumiceball.com`）。

### 7.2 Oracle Cloud A1 自動部署（`deploy-oci.yml` + Self-Hosted Runner）

透過 [`.github/workflows/deploy-oci.yml`](../.github/workflows/deploy-oci.yml)，當 `cloudprint-backend/**` 或該 workflow 本身推送到 `main` / `develop`（或手動觸發 `workflow_dispatch`）時，由 OCI A1 上的 Self-Hosted Runner 依序執行（`concurrency: oci-deploy`）：

```
開發者本機 git push (修改 cloudprint-backend/** 或 deploy-oci.yml)
   ↓
OCI A1 Self-Hosted Runner 接收任務（主動向外連線，免開 OCI 防火牆 Port）
   ↓
依分支鎖定目標目錄與專案前綴：
  • main    → $HOME/3godc（正式環境，無前綴）
  • develop → $HOME/3godc-dev（測試環境，prefix=dev-，project=cloudprint-dev）
   ↓
以 sudo -n 建立並授權掛載目錄 (10001:10001) + 確保共用網路 `cloudprint-edge` 存在
   ↓
依環境執行 Docker Compose：
  • main（預設依 OCI_DEPLOY_MODE=full）：重建 `cloudprint-backend`、`orca-slicer` 與 `cloudprint-tunnel`，掛入 `cloudprint-edge`
  • develop：僅啟動 `dev-cloudprint-backend`（預設 `PORT=18000`、`ENVIRONMENT=development`、`REMOTE_SLICER_URL=http://orca-slicer:8000/slice`），
             透過 `cloudprint-edge` 共用正式機的 `orca-slicer` 與 `cloudprint-tunnel`
   ↓
`wait_healthy` 重試最多 10 次（間隔 2 秒）驗證容器內 `/health` 健康檢查
```

- **標準開發推送節奏**：平時於功能分支開發 → 合併進 `develop` 並在 `https://dev.cloudprint.quantumiceball.com` 實測驗收 → 確認無誤後合併進 `main` 發布正式版。
- **一鍵停用 / 手動切換模式**：可直接在 GitHub 倉庫 **Actions** 頁面點擊 `Disable workflow` 暫停自動更新，或點擊 `Run workflow` 下拉選擇 `target_env`（`auto`/`develop`/`production`）與 `deploy_mode`（`orca-only`/`full`）。

### 7.3 樹莓派自動部署（GitHub Webhook）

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
