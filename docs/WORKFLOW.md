# CloudPrint — 系統工作流程與技術規格

> **文件定位**：本文件為專案的「How」技術流程手冊，涵蓋所有核心工作流程的詳細運作機制。
> 產品願景與架構設計請參閱 [VISION.md](./VISION.md)；開發紀錄請參閱 [CHANGELOG.md](./CHANGELOG.md)。

---

## 一、模型上傳與切片試算流程

### 1.1 完整流程

1. **前端單檔／多檔同盤上傳与 3D 預覽舞台**：
   * 支援一次選取或拖放多個 `.stl` 與 `.3mf` 檔案（`.3mf` 由後端純粹萃取幾何 Binary STL），並可在「同盤模型清單」中繼續追加模型或調整單件列印份數（`×1` ~ `×20`，同盤總數上限 20 件），`StlPreview.vue` 會在本地 Three.js 虛擬熱床上自動以網格排列預覽所有模型。
   * **3D 預覽舞台浮動控制**：
     * **右上角「模型擺放」下拉選單**（取代原看底面按鈕）：可隨時切換「原始設計」、「面積最大擺放」、「演算法最佳 (`--orient`)」，旁附「重置視角」按鈕；當使用者完成**第一次切片**時，右上角選單下方會自動彈出一次性引導提示：**「擺放不佳嗎？嘗試其他擺放方式」**（透過 `useOnceHint` 持久化記錄於 `localStorage`，關閉後不再重複跳出）。
     * **右下角「模型縮放 (`SCALE`)」浮動卡片**：整合 10%~200% 縮放拉桿與 `原始` / `最大可印` 快速按鈕（不再佔用預覽框下方的獨立方格）。
2. **防抖排程與本機快取請求**：
   * 使用者調整縮放、切換擺放或增減同盤模型份數時，若命中前端記憶體快取 (`estimateCache`) 則 **0ms 立即套用**；未命中則重置預覽並防抖 600ms 後向 `/api/v1/slice-estimate` 發送 `FormData`（單件傳 `file`、多件傳 `files`，連同 `scale` 與 `orientation`）。
3. **Cloudflare Worker 邊緣處理與轉發 (`worker/slice.js`)**：
   * `worker.js` 先驗證 `Content-Length`（邊緣切片上限 25MB，其餘請求依後台 `max_upload_size_mb` 設定）並以 D1 記錄單 IP 速率配額。
   * 逐一計算各模型檔案 SHA-256 前 16 碼 `partHash`（多件時排序後組合雜湊，確保同盤模型不論上傳順序皆產出相同 `contentHash` 與 `jobId`），並向後端 `/api/v1/site-config` 同步最新 `activeProfileId`、`configHash` 與動態計價公式；命中 D1/R2 快取時套用最新費率 0ms 直接回應，未命中則轉發至雲端 Orca 微服務 (`REMOTE_SLICER_URL`) 或主後端 (`TUNNEL_BACKEND_URL`)。
4. **3MF 設定檔嚴格解析與尺寸檢核**：
   * 後端由 `ProfileManager`（`app/services/slicing/profiles.py`）強制讀取當前啟用之 `.3mf`（優先順序：後台動態設定 `runtime_config` → `orca/profiles/active.json` → 環境變數 `ORCA_ACTIVE_PROFILE`）。若未指定或 `.3mf` 檔案不存在，立即回傳 HTTP 422（`PROFILE_NOT_SPECIFIED` / `PROFILE_NOT_FOUND`），絕不盲猜目錄下的設定檔。
   * 依據 `.3mf` 內建的 `build_volume` 檢查縮放後單件模型外框尺寸，超限則回傳 `MODEL_OVERSIZE`。
5. **OrcaSlicer 自動排盤 (`--arrange 1`) 切片**：
   * `slicer.py` 透過 `REMOTE_SLICER_URL`（OCI `--profile full` 內網為 `http://orca:8000/slice`）或本機 OrcaSlicer CLI，在獨立臨時工作目錄中透過 `--load-settings` 載入完整機台、工藝與線材參數，並啟用 `--arrange 1` 自動排盤防止多模型重疊。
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

1. **設定檔目錄結構 (`cloudprint-backend/orca/profiles/`)**：
   * 存放多個由 OrcaSlicer 匯出的 `.3mf` 專案設定檔（如 `ke.3mf`），以及記錄預設啟用設定檔的 `active.json`（格式：`{"active_profile_id": "ke"}`）。
2. **`Metadata/project_settings.config` 單一真相來源与完整材質規格萃取**：
   * `ThreeMFProfile`（`app/services/slicing/profiles.py`）自動從 `.3mf` 解析機台名稱、工藝名稱、線材名稱、材質種類 (`filament_type`，如 PLA/PETG)、色票 (`filament_color`)、廠商 (`filament_vendor`)、層高 (`layer_height`)、填充率 (`infill_density`)、噴嘴口徑 (`nozzle_diameter`)、噴嘴/熱床目標溫度與成型體積 (`build_volume`)。
   * 載入時自動將 `"from": "project"` 轉換為 `"from": "User"`、設定 `"type": "process"` 並移除 `"inherits"`，使無頭 `OrcaSlicer --load-settings` 能單檔一次載入完整設定。
3. **嚴格拒絕盲猜 (Strict No-Guessing)**：
   * 解析順序：`請求指定 profile_id` → `後台動態設定 runtime_config` → `orca/profiles/active.json` → `環境變數 ORCA_ACTIVE_PROFILE`。
   * 若上述皆未指定，或指定的 `{profile_id}.3mf` 不存在，立即拋出 `SlicerProfileError`（HTTP 422），**絕不隨便抓取目錄下第一個 `.3mf` 頂替**。
4. **管理後台線上切換與公開設定同步**：
   * `GET /api/v1/admin/slicer/profiles`（或 `GET /api/v1/slicer/profiles`）：列出所有已安裝 `.3mf` 設定檔完整材質規格與當前 `active_profile_id`。
   * `POST /api/v1/admin/slicer/profiles/{profile_id}/activate`：管理員於 `/admin` 後台一鍵切換啟用的 `.3mf` 設定檔，自動寫入 `runtime_config.json` 與 `active.json`；前台首頁、報價卡與 Cloudflare Worker 透過 `GET /api/v1/site-config` 即時同步最新 `profile_id`、`config_hash`、線材材質、色票與成型尺寸。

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
job_id = hashlib.sha256(
    f"{content_hash}_{round(scale, 2)}_{orientation}_{config_hash}".encode()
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
| **主後端 `data/orders.json`**<br>*(權威狀態源 Master)* | 完整訂單結構、`access_token`、狀態 (`pending_payment`/`queued`/`printing`/`completed`/`payment_failed`/`cancelled`)、訂單 SSE 訂閱者 | 1. **金流 Webhook 核對與排隊狀態升級**（付款確認後才進入 `queued`）<br>2. **FIFO 佇列派工 (`dispatch-next` / `/admin/printer/dispatch`)** 讀取來源<br>3. **Moonraker 完工每 5 秒自動同步 (`_order_status_sync`)** 與狀態即時 SSE 推播來源<br>4. **攝影機權限 (`verify_camera_access`)** 與 **優惠碼防重複核銷** 即時檢核<br>5. 讓後端在 **本機開發 / RPi / OCI** 皆能不依賴外部資料庫 100% 獨立運作 |
| **Cloudflare D1 (`env.DB`)**<br>*(邊緣快取、限流與備援 Replica)* | `slice_cache`（切片快取）、`slice_rate_limits`（IP 配額）與 `orders`（訂單副本） | 1. 切片試算命中時於 Cloudflare 邊緣 **0ms 直接回傳報價**，並持久化記錄邊緣限流配額<br>2. `worker/proxy.js` 於結帳、調度開印、管理員放行/取消/刪除時同步寫入/更新 D1 副本；`worker/orders.js` 於向後端查詢訂單成功取得最新狀態時，亦透過 `ctx.waitUntil`（`runBackground`）背景更新 D1 `orders.status`，彌補綠界 Webhook 直達 OCI 後端未經 Worker 造成的狀態落差；當主後端離線時提供 **高可用查單降級備援**<br>3. **不設公開 URL**：僅由 Cloudflare Worker 透過內部 Binding (`env.DB`) 存取，OCI 後端不直接連 D1，亦避免顧客資料外洩風險 |
| **Cloudflare R2 (`env.R2_STORAGE`)**<br>*(大檔案物件倉庫)* | `models/{hash}.stl`（或 `.3mf`）與 `gcodes/{job_id}.gcode` | 1. 前端 3D 預覽直接由 Worker 從 R2 邊緣串流直出（後端頻寬消耗 = 0）<br>2. **需設 `R2_PUBLIC_DOMAIN`**：因為 OCI 後端運行在 Worker 外部、拿不到 `env.R2_STORAGE` binding，開印派工與後端查快取時必須透過 `${R2_PUBLIC_DOMAIN}/gcodes/{job_id}.gcode` HTTP 下載檔案（上限 100MB） |

### 5.2 結帳、金流確認與開印完整步驟

1. **單一 7-11 店到店純取貨與電子地圖選店 (`CheckoutForm.vue` + `StoreSelector.vue` + `/api/v1/commerce/logistics/map*`)**：
   * 系統統一採用 **7-11 店到店純取貨**（已移除賣貨便雙軌與包裝處理費），表單驗證收件人真實姓名、09 開頭 10 碼手機與 Email，並保留選填「訂單備註 (`combineNotes`)」。
   * 使用者在結帳頁點選門市時，優先呼叫 `POST /api/v1/commerce/logistics/map` 開啟綠界 7-11 C2C 電子地圖彈出視窗；選好門市後綠界 POST 至 `POST /api/v1/commerce/logistics/map/callback`，回傳頁面透過 `window.opener.postMessage` 安全傳回門市店號與地址（若 `LOGISTICS_PROVIDER=mock` 則自動降級內建門市選擇器）。
   * 送出按鈕文字依 `commerce.payment_provider` 動態切換（啟用綠界時顯示「前往綠界信用卡付款」），並於按鈕下方提供可點擊開啟的 **《服務條款與退換貨須知》彈窗**（揭露客製化商品七天鑑賞期排除規定、開印前退款規範、瑕疵補印、純取貨證件須知與客服信箱）。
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
5. **工坊管理後台 (`/admin`)、主動對帳、溫和列印控制與全時攝影機**：
   * 管理員透過 `ADMIN_TOKEN` 或 Cloudflare Zero Trust Access 進入 `/admin` (`AdminView.vue`)，可依狀態篩選訂單、執行手動放行 (`approve`)、取消 (`cancel`)、刪除 (`delete`)、切換啟用 `.3mf` 設定檔、調整計價公式／免運門檻／優惠碼／商店公告，以及隨時開啟即時攝影機彈窗 (`AdminCameraModal.vue`) 全時監看。
   * **綠界主動對帳補單 (`POST /api/v1/admin/orders/{order_id}/sync-payment`)**：針對 `pending_payment`／`payment_failed` 之綠界訂單，後台卡片提供「**↻ 查詢綠界狀態**」按鈕，明確由管理員觸發呼叫綠界 `QueryTradeInfo/V5`（含 `TimeStamp` 與 `CheckMacValue` 雙向驗章），查詢最近嘗試之 `trade_attempts` 並經 `apply_verified_payment_result()` 同步補單（刻意不放進背景自動輪詢，避免觸發綠界端頻率限制導致 HTTP 403 封鎖）。
   * **調度開印 (`POST /api/v1/admin/printer/dispatch`)**：開印前在 `_print_lock` 互斥鎖內比對訂單的 `profile_id`/`config_hash` 與機台當前設定檔是否一致、再次掃描 G-code 安全性，再經 `MoonrakerClient` 上傳啟動列印。
   * **分級機台控制 (`/api/v1/admin/printer/*`)**：支援 `/pause`（Klipper `PAUSE` 暫停，不重啟韌體）、`/resume`（`RESUME` 續印）、`/cancel`（`CANCEL_PRINT` 溫和終止並退料降溫，正在列印的訂單標記為 `stopped`）、`/emergency-stop`（`M112` 硬體急停）與 `/firmware-restart`（`FIRMWARE_RESTART` 解除 `M112` 鎖死狀態）。
6. **即時遙測與狀態同步 (SSE)**：
   * `_order_status_sync()` 每 5 秒向 Moonraker 查詢遙測，廣播至 `/api/v1/printer/telemetry/stream`（上限 50 條並行 SSE），並在偵測到作品完工/失敗後自動更新訂單狀態並清理不再被佇列引用的 G-code。
7. **非同步 Email 通知與縮時攝影交付 (`notifications/mailer.py` → `cloudprint-mailer`)**：
   * **訂單確認信（進入 `queued` 時觸發）**：免金流下單 (`POST /api/v1/commerce/checkout`)、綠界付款驗章入隊 (`apply_verified_payment_result`)、管理員放行 (`POST /api/v1/admin/orders/{id}/approve`) 與直印排隊 (`execute_print_local`) 皆透過 `schedule_order_confirmed_email()` 非同步呼叫 `POST {MAILER_URL}/send/order-confirmed`，隨信附上含 `#token=` 的專屬追蹤連結、金額與 7-11 取件門市資訊；並透過訂單 `notifications` 欄位＋記憶體 `_inflight` 集合確保每筆訂單同一事件僅寄送一次（冪等）。
   * **列印完工與縮時攝影通知（進入 `completed` 時觸發）**：當 `_order_status_sync()` 或 `orders.py` 查詢同步將訂單由 `printing` 轉為 `completed` 時，由 `schedule_order_completed_email()` 於背景執行：
     1. 輪詢 Moonraker `GET /server/files/list?root=timelapse`（上限 `TIMELAPSE_WAIT_TIMEOUT_SEC`，預設 90 秒）；優先以該訂單專屬 12 碼 `gcode_stem` 精準匹配 `.mp4`（不受樹莓派時鐘偏差影響），其次才退回比對完工時間前後之最新 `.mp4`；並待連續兩次輪詢檔案大小穩定後才開始下載，避免抓到轉檔未完成的半成品。若印表機未啟用 `timelapse` root（Moonraker 回傳 `400/404`），立即停止輪詢並直接寄送純文字／HTML 完工信。
     2. 以串流方式下載 `.mp4` 至主後端暫存目錄並透過 `multipart/form-data` 送至 `POST {MAILER_URL}/send/order-completed`，離開 `TemporaryDirectory` 後立即刪除主後端暫存檔。
     3. `cloudprint-mailer` 收到後檢查大小：若超過 `MAILER_MAX_ATTACHMENT_MB`（預設 8 MB），以內建 `ffmpeg` 自動執行兩階段壓縮（1280p → 854p H.264 `+faststart`）並附檔寄出；無論成功或略過，均於 `finally` 立即清除 `/tmp/mailer_jobs/<job_id>` 暫存目錄，不額外佔用 R2 或本機磁碟。若主後端啟用 `TIMELAPSE_DELETE_AFTER_SEND=true`，確認附檔寄出成功後亦會順手呼叫 Moonraker 刪除機台端原縮時檔。
   * **未設定安全降級與手動補寄**：未設定 `MAILER_URL` 時靜默略過不影響下單與列印；管理員可透過 `POST /api/v1/admin/notifications/test` 測試連線，或以 `POST /api/v1/admin/orders/{order_id}/resend-email` 手動強制補寄。

---

## 六、安全架構

### 6.1 存取控制

| 端點類型 | 防護機制 |
|---|---|
| 狀態變更端點 (POST/PUT/DELETE) | 強制 `X-CloudPrint-Client: 1` 自訂標頭（金流/地圖外部 Webhook 除外），跨站請求觸發 CORS preflight 被白名單攔截 |
| 管理後台端點 (`/api/v1/admin/*`) | `require_admin` 雙軌驗證：`Authorization: Bearer <ADMIN_TOKEN>` 或 Cloudflare Zero Trust Access JWT (`Cf-Access-Jwt-Assertion` + AUD + 選填 Email 白名單) |
| 列印機管理端點（開印、佇列、`slicer/profiles`）| `Authorization: Bearer <ADMIN_TOKEN>`；當金流已啟用時 `print-local` 拒絕公開訪客 (`403`) |
| 攝影機與訂單急停端點 | 管理員 `ADMIN_TOKEN`，或正於機台列印中之訂單 `X-Order-Token`（`is_order_on_printer()` 嚴格核對檔名與列印狀態，攝影機另開放完工 30 分鐘內） |
| 訂單查詢與即時流 (`/orders/*`) | 192-bit `access_token` (`X-Order-Token`) 或 ≥8 碼電話驗證 (`POST /lookup`)，統一 `404` 防枚舉且個資脫敏回傳 |
| 金流與電子地圖回呼 (`/commerce/webhook/*` 等) | SHA256 `CheckMacValue` 常數時間驗證、`TradeAmt` 實付金額比對、正式模式阻擋 `SimulatePaid=1`、UTF-8 嚴格表單解析與 HTML/JS 逃脫輸出 |

### 6.2 CORS 策略
- `allow_origins` 限制為環境變數白名單（`cloudprint.quantumiceball.com`、`quantumiceball.com`、`api.quantumiceball.com`、`localhost:5173` 等）
- 不使用 `allow_credentials`

### 6.3 切片安全
- 本地切片並行上限與單一解析 `Semaphore(1)`，遠端 `Semaphore(5)`
- 上傳 1MB 分塊流式讀取，超限即中止回傳 413（Worker 邊緣強制檢查 `Content-Length` ≤ 25MB）
- 3MF 解壓炸彈防護（總容量與單檔上限）

### 6.4 G-code 安全掃描
- 掃描危險指令（M112 等）與指令白名單
- 噴嘴溫度 ≤ 300°C、熱床 ≤ 115°C 限制
- 支援行號前綴、緊湊語法正則捕獲

### 6.5 伺服器端計價
- 前端不傳遞金額，後端從 G-code 物理重量權威計算
- 優惠碼由 `coupons.py` 伺服器端核銷，折抵後保障不低於物流底線，並防重複電話核銷

### 6.6 部署與邊緣端點安全
- Webhook HMAC-SHA256 簽章驗證
- 容器 Port 僅綁定 `127.0.0.1`（Prod 後端 `:8000`、Orca `:8001`、Dev 後端 `:18000`），對外流量一律經 Cloudflare Tunnel
- 正式環境關閉 `/docs` 與 `/openapi.json`
- Cloudflare Workers（`main` 與 `develop`）皆設 `workers_dev: false` 與 `preview_urls: false`，強制僅能透過自訂網域存取；`develop` 環境額外透過 `worker.js` 注入 `X-Robots-Tag: noindex, nofollow, noarchive` 防止搜尋引擎收錄測試站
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
1. **Backend Smoke & Unit Tests (`Python 3.12`)**：執行 `pip install -r requirements.txt`、`python -m compileall -q app tests` 與 `python -m unittest discover -s tests -v`（以 `MOCK_SLICER=true`、`ENVIRONMENT=development` 驗證切片、`.3mf` 解析、G-code 掃描、排盤與金流邏輯）。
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
