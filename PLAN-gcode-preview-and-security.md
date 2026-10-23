# CloudPrint 計畫書：切片預覽主流程化 + 資安修補

> 建立日期：2026-10-19
> 適用範圍：`cloudprint-backend/`、`cloudprint-frontend/`
> 前置狀態：G-code 預覽元件已完成（目前為手動拖入 `.gcode`），STL 預覽 Z 軸方向已修正

---

## 目錄

- [一、目標](#一目標)
- [二、Part A：上傳 STL → 主預覽顯示 G-code](#二part-a上傳-stl--主預覽顯示-g-code)
- [三、Part B：資安漏洞總表](#三part-b資安漏洞總表)
- [四、Part B：漏洞逐項說明與修法](#四part-b漏洞逐項說明與修法)
- [五、附錄：非資安但相關的正確性問題](#五附錄非資安但相關的正確性問題)
- [六、實作順序](#六實作順序)
- [七、驗收清單](#七驗收清單)

---

## 一、目標

1. **切片預覽成為主畫面**：使用者上傳 STL 後，後端切片完成即自動在主預覽區顯示 G-code（含支撐、逐層、播放），讓使用者在下單前就知道實際怎麼印。
2. **修補目前所有已知資安漏洞**：特別是「任何網頁都能操控實體列印機」與「顧客個資外流」兩類，必須在對外開放（Phase B 商務端）之前全部處理完。

---

## 二、Part A：上傳 STL → 主預覽顯示 G-code

### 2.1 目標流程

```
使用者拖入 STL
   │
   ├─▶ 前端：立即顯示 STL 預覽 + 「切片中…」遮罩
   │
   ▼
POST /api/v1/slice-estimate ──▶ 後端切片（數秒～數十秒）
   │
   ├─ 成功 ─▶ 回傳 job_id、報價
   │           前端：Worker 以 job_id 下載 gcode → 解析 → 自動切換到「切片預覽」分頁
   │
   └─ 失敗 ─▶ 停留在 STL 預覽，顯示錯誤（含「尺寸超出成型範圍」等明確原因）
```

**為什麼切片期間仍要顯示 STL**：切片需要數秒到數十秒，若主預覽只放 G-code，這段時間畫面會是空白。STL 降為次要分頁保留，不刪除。

### 2.2 不需要更動的部分

| 模組 | 原因 |
|---|---|
| `useGcodeViewer.js`（Three.js 繪製） | 只吃解析結果，與資料來源無關 |
| `gcodeParser.worker.js` 的解析邏輯 | `Blob.text()` 與 `File.text()` 介面相同 |
| 效能設計（Worker、Transferable、單一 draw call） | 完全沿用 |

### 2.3 工作項目

#### A1. 後端：G-code 下載端點

```
GET /api/v1/gcode/{job_id}
```

- `job_id` 必須符合 `^[0-9a-f]{12}$`，否則回 404。**不接受任何檔名參數**（避免 [B-07](#b-07路徑與-glob-注入可能印錯檔或印到他人模型) 這類問題重演）。
- 檔案路徑固定為 `settings.gcode_path / f"{job_id}.gcode"`，並以 `is_file()` 檢查。
- 回傳 `FileResponse(media_type="text/plain")`。
- 啟用壓縮：`app.add_middleware(GZipMiddleware, minimum_size=1024)`。11.6MB 的 G-code 壓縮後約 2～3MB。
  - 已確認目前安裝的 Starlette 1.9.0 預設排除 `text/event-stream`，不會影響 SSE 遙測串流。
  - `requirements.txt` 目前使用 `>=`，舊版 Starlette 可能沒有這項排除；應鎖定版本（見 [B-15](#b-15依賴未鎖版本)）。
- **存取控制**：`job_id` 為 48-bit 隨機值，短期可視為不可猜測的存取憑證。但 G-code 可以反推回模型，屬於顧客的設計資產，因此需要：
  - 不在任何列表 API 中回傳他人的 `job_id`。
  - 設定保存期限，見 [B-10](#b-10上傳與-g-code-檔案永不清理) 的清理機制。

#### A2. 後端：尺寸超限檢查移到後端

- 目前「超出 220×220×240mm」只在前端 [useStlViewer.js](cloudprint-frontend/src/composables/useStlViewer.js) 檢查，而前端檢查可被繞過。
- 後端在切片前自行解析 STL 外框：binary STL 用 `struct`，ASCII STL 用 regex，都是標準函式庫，不需新增依賴。超限時回 `422 { error: "MODEL_OVERSIZE", detail: "Y 軸 272.5mm 超過 220mm" }`。
- 順便確認 OrcaSlicer CLI 遇到超出成型範圍的模型時，結束碼與錯誤訊息為何，作為第二道防線。

#### A3. Worker：支援 URL 來源

```js
// 輸入改為二擇一：{ file } 或 { url }
const text = url
  ? await fetchText(url)   // 檢查 resp.ok，非 2xx 丟出中文錯誤
  : await file.text()
```

下載與解析都在 Worker 內完成，主執行緒不經手原始資料。

#### A4. `GcodePreview.vue`：新增 `jobId` prop

- 有 `jobId` 時：`watch(jobId)` 自動載入，隱藏拖放區。
- 沒有 `jobId` 時：維持目前的手動拖入模式，**只在開發模式開放**（`import.meta.env.DEV`）。正式環境的顧客不需要、也不應該自行上傳 G-code，見 [B-13](#b-13未來若開放上傳-g-code--任意指令送進機台)。
- 新增 `loaded` / `error` emit，讓上層切換分頁或顯示錯誤。

#### A5. `HomeView.vue`：預覽狀態機

| 狀態 | 主預覽 | 分頁 |
|---|---|---|
| `slicing` | STL + 「切片中…」遮罩 | 切片預覽分頁顯示 loading、不可點 |
| `sliced` | **自動切到 G-code** | 兩個分頁都可切換 |
| `failed` | STL + 錯誤訊息 | 切片預覽分頁 disabled |

- 分頁順序改為「切片預覽｜模型預覽」。
- 使用者手動切過分頁後，切片完成時不強制跳轉，以免打斷使用者操作。

#### A6. 延伸（可選，不在本次範圍）

- 訂單追蹤頁重用 `GcodePreview`：Moonraker `print_stats.info.current_layer` 對應到預覽的 `setLayer()`，與攝影機畫面並排顯示「已印到哪一層」。

---

## 三、Part B：資安漏洞總表

**嚴重度定義**
- 🔴 **高**：可直接造成實體危害、財務損失或大量個資外洩，對外開放前必須修。
- 🟠 **中**：可造成服務中斷、資料竄改或局部外洩。
- 🟡 **低**：資訊揭露、強化項目。

| 編號 | 嚴重度 | 問題 | 位置 |
|---|---|---|---|
| [B-01](#b-01列印機控制端點無認證--cors-全開) | 🔴 | 列印機控制端點無認證，加上 CORS 全開，**任何網頁都能操控機台** | [main.py:76](cloudprint-backend/app/main.py#L76)、[printer.py:193](cloudprint-backend/app/api/v1/printer.py#L193)、[printer.py:308](cloudprint-backend/app/api/v1/printer.py#L308) |
| [B-02](#b-02價格由前端決定) | 🔴 | 訂單金額由前端傳入，後端照單全收 | [printer.py:291](cloudprint-backend/app/api/v1/printer.py#L291)、[CheckoutView.vue:109](cloudprint-frontend/src/views/CheckoutView.vue#L109) |
| [B-03](#b-03訂單列表無認證全部顧客個資外流) | 🔴 | `GET /orders` 無認證列出所有顧客姓名、電話、Email | [orders.py:63](cloudprint-backend/app/api/v1/orders.py#L63) |
| [B-04](#b-04訂單編號可猜測可列舉他人訂單) | 🟠 | 訂單編號每天只有約 900 種，可列舉他人訂單 | [CheckoutView.vue:64](cloudprint-frontend/src/views/CheckoutView.vue#L64)、[orders.py:21](cloudprint-backend/app/api/v1/orders.py#L21) |
| [B-05](#b-05訂單可被任意覆蓋) | 🟠 | 傳入相同的 `order_id` 即可覆蓋他人訂單 | [printer.py:272](cloudprint-backend/app/api/v1/printer.py#L272)、[services/orders.py:59](cloudprint-backend/app/services/orders.py#L59) |
| [B-06](#b-06顧客個資被提交進-git) | 🟠 | `data/orders.json` 被 git 追蹤，個資進入版本歷史 | `cloudprint-backend/data/orders.json` |
| [B-07](#b-07路徑與-glob-注入可能印錯檔或印到他人模型) | 🟠 | 檔名模糊比對與「找不到就印最新檔」，可能印到他人模型 | [printer.py:222-228](cloudprint-backend/app/api/v1/printer.py#L222-L228) |
| [B-08](#b-08上傳端點可耗盡記憶體與磁碟) | 🟠 | 上傳檔案先整份讀進記憶體才檢查大小 | [slice.py:67-78](cloudprint-backend/app/api/v1/slice.py#L67-L78) |
| [B-09](#b-09切片無並行上限可耗盡-cpu) | 🟠 | 每個請求各啟動一個 OrcaSlicer，沒有並行上限 | [slicer.py:303](cloudprint-backend/app/services/slicer.py#L303) |
| [B-10](#b-10上傳與-g-code-檔案永不清理) | 🟠 | `uploads/`、`gcodes/` 永不清理 | `app/api/v1/slice.py`、`app/services/slicer.py` |
| [B-11](#b-11攝影機畫面與內網資訊外露) | 🟠 | 攝影機快照無認證，且回傳內網 IP | [printer.py:134](cloudprint-backend/app/api/v1/printer.py#L134)、[printer.py:156](cloudprint-backend/app/api/v1/printer.py#L156) |
| [B-12](#b-12尺寸檢查只在前端) | 🟡 | 尺寸超限檢查只在前端 | [useStlViewer.js:14](cloudprint-frontend/src/composables/useStlViewer.js#L14) |
| [B-13](#b-13未來若開放上傳-g-code--任意指令送進機台) | 🟡（預防） | 未來若開放上傳 G-code，等於讓任意指令送進機台 | 設計約束 |
| [B-14](#b-14錯誤訊息洩漏內部資訊) | 🟡 | 錯誤訊息洩漏內部路徑、主機位址、例外內容 | [moonraker.py:169](cloudprint-backend/app/services/moonraker.py#L169)、[printer.py:245](cloudprint-backend/app/api/v1/printer.py#L245)、[slicer.py:328](cloudprint-backend/app/services/slicer.py#L328) |
| [B-15](#b-15依賴未鎖版本) | 🟡 | 依賴套件未鎖定版本 | `requirements.txt` |
| [B-16](#b-16api-文件與無速率限制) | 🟡 | `/docs` 公開、全站沒有速率限制 | `app/main.py` |

---

## 四、Part B：漏洞逐項說明與修法

### B-01：列印機控制端點無認證 + CORS 全開

**現況**
- `POST /printer/print-local`（開印）與 `POST /printer/emergency-stop`（M112 緊急停止）不需要任何認證。
- CORS 設定為 `allow_origins=["*"]` 加 `allow_credentials=True`。

**攻擊情境**
1. 營運者在本機開著後端，同時用瀏覽器逛了一個惡意網頁或被植入廣告的網頁。
2. 該網頁的 JavaScript 對 `http://localhost:8000/api/v1/printer/emergency-stop` 發送 `fetch(..., { method: 'POST', mode: 'no-cors' })`。
   - 這屬於「簡單請求」，**瀏覽器不會先發 preflight，請求會直接送達後端**。CORS 只能阻止網頁讀取回應，阻止不了請求本身被執行。
   - 結果：Klipper 進入 shutdown 狀態，列印中的作品報廢，機台需要 `FIRMWARE_RESTART` 才能恢復。
3. 同一個網頁也能呼叫 `print-local`：因為 CORS 是 `*`，帶 JSON 的 preflight 也會被放行。機台閒置時，它會在無人看管的情況下開始加熱並列印。
   - `force=true` 只會跳過後端自己的「列印中」檢查；Moonraker 本身通常會拒絕在列印中再開新工作。但「閒置時被遠端開印」本身就是實體風險：平台上可能還留著上一件成品，或有東西放在列印區內。
4. 後端若部署時使用 `--host 0.0.0.0`，整個區網都能直接呼叫，連惡意網頁都不需要。

**影響**：實體設備損壞、火災風險（無人看管加熱）、作品報廢、服務中斷。

**修法**

*本地階段（Phase A），不需引入帳號系統：*
1. CORS 改為白名單：`allow_origins=["http://localhost:5173"]`，並移除 `allow_credentials`（目前沒有用到 cookie）。
2. 所有改變狀態的端點（POST）強制要求自訂 header，例如 `X-CloudPrint-Client: 1`。
   - 帶自訂 header 的跨站請求必定會觸發 preflight，preflight 被 CORS 白名單擋下後，**請求根本不會送出**。這能擋住惡意網頁的攻擊。
3. `emergency-stop` 改為必須帶 JSON body 加上述 header，讓它不再屬於簡單請求。
4. 後端預設只綁 `127.0.0.1`，在 README 中明寫不得使用 `0.0.0.0`。

*商務階段（Phase B）：*
5. `print-local` 不再對外開放。開印改由「付款成功 webhook → 後端佇列」觸發，前端永遠不能直接下令開印。
6. 管理功能（緊急停止、手動補印、訂單列表）要求管理員認證：至少用 `.env` 中的 `ADMIN_TOKEN` 搭配 `Authorization: Bearer`，正式環境改用帳號登入。
   - **不可以**把 token 寫進前端程式碼，打包後的 JS 任何人都看得到。

---

### B-02：價格由前端決定

**現況**：結帳時前端從 `sessionStorage` 讀出 `total_price` 送給後端，後端直接寫入訂單（`req.total_price or 140`）。

**攻擊情境**：使用者打開 DevTools，修改 `sessionStorage['cloudprint_estimate']` 中的 `total_price` 為 `1`，或直接改 request body，訂單金額就變成 1 元。接上綠界之後，就是以 1 元付款成功並排入列印。

**修法**
1. 後端在 `slice-estimate` 時把報價存在伺服器端，以 `job_id` 為 key，存入記憶體或 orders store，包含克重、時間、金額、gcode 路徑。
2. 結帳 API 只接收 `job_id` 與收件資料，**金額由後端依 `job_id` 查出**，完全忽略前端傳來的任何金額欄位。
3. 綠界 AioCheckOut 的 `TotalAmount` 由後端組裝，webhook 回來時再比對一次金額。

---

### B-03：訂單列表無認證，全部顧客個資外流

**現況**：`GET /api/v1/orders` 不需認證，回傳最近 50 筆訂單的姓名、電話、Email、取貨門市。

**攻擊情境**：任何能連到 API 的人呼叫一次，就能取得所有顧客的個資。若是上線後發生，屬於《個人資料保護法》上的外洩事件。

**修法**：此端點只限管理員使用（認證方式同 B-01 第 6 點）。本地階段若暫時沒有後台需求，可以直接移除。

---

### B-04：訂單編號可猜測，可列舉他人訂單

**現況**
- 前端產生的編號為 `CP + YYYYMMDD + 100~999`，**每天只有 900 種**。
- 後端的備用編號取 `HHMMSS` 末三碼，也只有 1000 種，而且可由時間推算。
- `GET /orders/{id}` 只要編號正確就回傳完整訂單，包含個資。

**攻擊情境**：寫一個迴圈對當天 900 個編號逐一查詢，幾秒內就能取得當天所有訂單的個資。

**修法**
1. 訂單編號一律由**後端**產生，前端傳來的值一律忽略。
2. 分成兩種識別碼：
   - `order_number`：給人看的編號，例如 `CP20261019-0001`，可以連號。
   - `access_token`：`secrets.token_urlsafe(16)`，至少 128-bit 隨機值。追蹤頁網址使用 `/order/{access_token}`，查詢 API 也用它。
3. 追蹤頁回傳的資料去識別化：姓名只顯示首字、電話遮蔽中段。

---

### B-05：訂單可被任意覆蓋

**現況**：`order_store.create()` 遇到已存在的 `order_id` 會直接覆寫，而 `order_id` 由請求端指定。

**攻擊情境**：搭配 B-04 猜到他人的訂單編號後，送一個 `print-local` 請求帶上相同 `order_id`，就能把他人訂單的收件人、門市換成自己的。

**修法**
1. 同 B-04，編號由後端產生。
2. `create()` 遇到重複 key 時拋出例外，不可覆蓋；更新只能走 `update()`，而且只允許改特定欄位。

---

### B-06：顧客個資被提交進 git

**現況**：`cloudprint-backend/data/orders.json` 已被 git 追蹤，內含測試訂單的姓名、電話、Email。

**風險**：repo 一旦推到 GitHub 或分享給他人，所有歷史版本裡的個資都會一併外流。之後就算刪除檔案，git 歷史中仍然存在。

**修法**
1. `.gitignore` 加入 `data/`。
2. `git rm --cached cloudprint-backend/data/orders.json`。
3. 若 repo 曾推送到遠端，且內含真實個資，需用 `git filter-repo` 清除歷史。目前看起來是測試資料，評估後可以不做。

---

### B-07：路徑與 glob 注入，可能印錯檔或印到他人模型

**現況**：`print-local` 尋找 G-code 的邏輯有三層退路：
1. 精確檔名。
2. `gcode_dir.glob(f"*{stem}*.gcode")` 模糊比對：`stem` 來自使用者輸入，`*`、`?`、`[` 會被當成萬用字元。
3. 都找不到時，**自動改印目錄中最新的 G-code**。

此外 `Path("..").name` 會回傳 `".."`，`gcodes/..` 是一個存在的目錄，能通過 `exists()` 檢查，最後在開檔時失敗並回傳 502。

**攻擊情境**
- 傳入 `gcode_filename: "*"`：會比對到所有檔案，印出最新的一個，那可能是另一位顧客剛切好的模型。
- 傳入不存在的檔名：退到第 3 層，同樣印出他人的模型。
- 即使不是惡意的，前端漏傳檔名時也會靜默地印錯東西。

**修法**
1. 刪除第 2、3 層退路：**找不到就回 404，絕不猜測**。
2. 改用 `job_id`（格式 `^[0-9a-f]{12}$`），路徑固定為 `gcodes/{job_id}.gcode`，並檢查 `is_file()`。
3. `slicer.py` 的 `_find_gcode()` 也有同樣的「找最新檔」退路（[slicer.py:421-427](cloudprint-backend/app/services/slicer.py#L421-L427)）。多人同時切片時，可能拿到別人的 G-code、算出別人的價格，應該一併移除。

---

### B-08：上傳端點可耗盡記憶體與磁碟

**現況**：`content = await file.read()` 先把整個檔案讀進記憶體，才檢查是否超過 50MB。而在端點程式執行之前，Starlette 已經把整份 multipart 內容寫進了暫存檔。

**攻擊情境**：送一個 5GB 的「STL」：先佔滿暫存目錄的磁碟空間，再佔滿 5GB 記憶體，伺服器就掛了。幾個並行請求就足以讓服務停擺。

**修法**
1. 先檢查 `Content-Length` header，超過上限就直接回 413。這需要用 middleware，或在端點中讀取 `request.headers`。
2. 改為分塊讀取並累計大小，超過就中止：
   ```python
   size = 0
   with stl_path.open("wb") as out:
       while chunk := await file.read(1024 * 1024):
           size += len(chunk)
           if size > settings.max_upload_bytes:
               out.close(); stl_path.unlink(missing_ok=True)
               raise HTTPException(413, ...)
           out.write(chunk)
   ```
3. 部署時在 Nginx 設定 `client_max_body_size 50m`，這才是真正能在入口擋下的位置。
4. 驗證檔案內容確實是 STL：binary STL 要符合 `84 + 50 × 三角形數 == 檔案大小`，ASCII STL 要以 `solid` 開頭。

---

### B-09：切片無並行上限，可耗盡 CPU

**現況**：每個 `slice-estimate` 請求各啟動一個 OrcaSlicer 處理程序，最長可跑 120 秒，沒有並行上限。

**攻擊情境**：同時送 50 個請求，就有 50 個 OrcaSlicer 在搶 CPU 與記憶體，整台機器卡死，連 SSE 遙測和緊急停止都可能沒有回應。

**修法**
1. 以 `asyncio.Semaphore(settings.max_concurrent_slices)` 限制同時切片數，預設 2。這只用到標準函式庫。
2. 排隊超過一定數量時直接回 `503 + Retry-After`，不要無限排隊。
3. 搭配 B-16 的速率限制，限制每個 IP 的請求頻率。

---

### B-10：上傳與 G-code 檔案永不清理

**現況**：切片成功後，STL 與 G-code 永久留在 `uploads/`、`gcodes/`。只有切片失敗時才會刪除 STL。

**風險**
- 磁碟會持續成長，最後滿掉，而且搭配 B-08 會長得更快。
- 顧客的模型無限期保存，屬於隱私與智慧財產的風險。

**修法**
1. 未成立訂單的 job：保存 24 小時，由背景任務定期清除，例如在 lifespan 中啟動一個每小時執行的 asyncio task。
2. 已成立訂單：列印完成並出貨後保存 N 天再刪除，N 由營運政策決定。
3. 在隱私權政策中載明保存期限。

---

### B-11：攝影機畫面與內網資訊外露

**現況**
- `GET /printer/snapshot` 無認證，任何人都能取得攝影機即時畫面。畫面可能拍到工作室、住家環境或其他顧客的作品。
- `stream-info` 與遙測資料中直接回傳 `http://192.168.0.156/...` 這類內網位址。
- 前端以 `<img>` 直連內網 MJPEG。

**修法**
1. 快照與串流改成只對「有效訂單的 `access_token`，且該訂單正在列印中」開放。
2. 不再回傳內網 URL，一律經後端代理，或在 Phase B 改用 go2rtc 並加上存取權杖。
3. 攝影機的拍攝範圍只對準列印區。

---

### B-12：尺寸檢查只在前端

**現況**：超限判斷只存在於前端 `isOversize`。

**風險**：直接呼叫 API 就能繞過檢查。若 OrcaSlicer 沒有攔下，可能產生超出機台行程的 G-code，造成機構撞擊。

**修法**：見 [A2](#a2-後端尺寸超限檢查移到後端)，前端檢查保留作為使用者體驗用途。

---

### B-13：未來若開放上傳 G-code = 任意指令送進機台

**現況**：目前送進機台的 G-code 都由後端的 OrcaSlicer 產生，這是安全的。新做的 G-code 預覽只在瀏覽器內解析，不會送進機台。

**風險**：如果之後為了方便，讓使用者「上傳自己切好的 G-code 直接印」，等於讓任何人都能送任意指令進機台：
- 把噴嘴加熱到上限、關閉風扇。
- 移動到機台行程之外造成撞擊。
- 呼叫 Klipper macro 修改設定或執行 shell 指令（若有安裝 `gcode_shell_command` 擴充）。

**設計約束（寫進 ROADMAP）**
1. **送進機台的 G-code 只能來自後端切片產物**，不接受使用者上傳的 G-code。
2. 開發用的拖入 G-code 預覽模式只在 `import.meta.env.DEV` 開放，見 [A4](#a4-gcodepreviewvue新增-jobid-prop)。
3. 若真的有業務需求，必須用白名單過濾指令、限制溫度與座標範圍，並經人工審核。

---

### B-14：錯誤訊息洩漏內部資訊

**現況**
- `moonraker.py:169`：把 `str(e)` 例外內容回傳給前端。
- `printer.py:245`：錯誤訊息包含 `settings.moonraker_host`（內網 IP）。
- `slicer.py:328`：錯誤訊息包含 OrcaSlicer 的安裝路徑。
- `slice.py` 的切片錯誤直接回傳 `str(e)`。

**風險**：攻擊者可以藉此得知內網結構、作業系統、安裝路徑，協助後續攻擊。

**修法**：詳細內容只寫進 log；回傳給前端的訊息改用固定的中文說明加錯誤代碼，例如 `PRINTER_UNREACHABLE`。

---

### B-15：依賴未鎖版本

**現況**：`requirements.txt` 全部使用 `>=`。

**風險**：每次安裝可能拿到不同版本，包含有問題的新版。行為也可能改變，例如 GZip 是否排除 SSE。

**修法**：在可運作的環境執行 `pip freeze > requirements.lock`，部署時使用 lock 檔安裝。前端已有 `package-lock.json`，部署時改用 `npm ci`。

---

### B-16：API 文件與無速率限制

**現況**：`/docs`、`/redoc` 公開；全站沒有速率限制。

**修法**
1. 正式環境設定 `FastAPI(docs_url=None, redoc_url=None)`，或只允許管理員存取。
2. 部署時由 Nginx 設定 `limit_req`，例如 `slice-estimate` 每個 IP 每分鐘 5 次。本地階段可以暫時不做。

---

## 五、附錄：非資安但相關的正確性問題

這些問題會與上面的修補一起動到同一批程式碼，建議同批處理。

| 編號 | 問題 | 位置 | 修法 |
|---|---|---|---|
| C-01 | 訂單進度沒有對應到檔案：只要機台在印，任何訂單都顯示同一個進度 | [orders.py:50-58](cloudprint-backend/app/api/v1/orders.py) `get_order_by_id` | 只在 `telemetry.filename == order.filename` 時同步進度 |
| C-02 | 訂單狀態永遠停在 `printing`，完成或失敗都不會寫回 | `services/orders.py` | 遙測偵測到 `complete`/`error` 且檔名吻合時呼叫 `order_store.update()` |
| C-03 | 機台 `error`/`cancelled` 被映射成 `queued`，失敗看起來像排隊中 | [printer.py `_STATE_MAP`](cloudprint-backend/app/api/v1/printer.py) | 新增 `failed` 狀態，前端時間軸加上失敗樣式 |
| C-04 | `orders.json` 非原子寫入，並行時可能損毀 | [services/orders.py:40](cloudprint-backend/app/services/orders.py#L40) | 先寫入暫存檔再 `os.replace()`；Phase 2 改用 PostgreSQL 後自然解決 |
| C-05 | Mock 模式不管上傳什麼都回同一份 `mock_model.gcode` | [slicer.py](cloudprint-backend/app/services/slicer.py) `_mock_result` | Mock 模式禁止呼叫 `print-local`，避免把假 G-code 送進機台 |

---

## 六、實作順序

```
階段 0｜資安急修（建議先做，半天內）
├── B-01  CORS 白名單 + 自訂 header + emergency-stop 改 JSON
├── B-03  移除或保護 GET /orders
├── B-06  orders.json 移出 git
└── B-07  刪除「找不到就印最新檔」退路（含 slicer._find_gcode）

階段 1｜切片預覽主流程化（Part A）
├── A1  GET /api/v1/gcode/{job_id} + GZip
├── A2  後端尺寸檢查（同時解決 B-12）
├── A3  Worker 支援 URL
├── A4  GcodePreview jobId prop + 拖入模式限開發環境（同時落實 B-13）
└── A5  HomeView 狀態機

階段 2｜訂單與上傳強化
├── B-02  報價存在後端，結帳只收 job_id
├── B-04 / B-05  後端產生編號 + access_token + 禁止覆蓋
├── B-08  分塊上傳 + Content-Length 檢查 + STL 格式驗證
├── B-09  切片並行上限
├── B-10  過期檔案清理
└── C-01 ～ C-05

階段 3｜上線前（併入 ROADMAP Phase 2～4）
├── B-01 第 5、6 點：開印改由 webhook 觸發 + 管理員認證
├── B-11  攝影機存取控制
├── B-14  錯誤訊息收斂
├── B-15  依賴鎖版本
└── B-16  關閉 /docs + Nginx 速率限制 + client_max_body_size
```

**理由**
- 階段 0 的四項都是小改動，卻能擋下最嚴重的風險，例如「逛網頁就讓機台緊急停止」。
- 階段 1 的 A1 新增了一個檔案下載端點，必須在 B-07 的「不猜測檔名」原則確立後才做，避免重蹈覆轍。
- 階段 2 的 B-02、B-04 必須在接綠界金流（ROADMAP 第 7 項）**之前**完成。

---

## 七、驗收清單

> 實作進度（2026-10-23）：A1、A3、A4、A5 已完成；**A2 後端尺寸檢查尚未實作**，Part B 全數未實作。以下打勾為程式碼已實作、`vite build` 與後端 import 通過；實機流程待手動驗證。

### Part A
- [x] 上傳 STL 後，切片期間顯示 STL，切片預覽分頁顯示「切片中…」且不可點
- [x] 切片完成後自動切換到切片預覽（待實機確認支撐顯示）
- [x] 使用者若已手動切換分頁，切片完成時不會被強制跳轉
- [ ] 上傳 `parametric-laptop-stand-assembly-mm.stl`（Y 軸 272.5mm）時，後端回 `MODEL_OVERSIZE`，前端顯示明確原因
- [x] `GET /api/v1/gcode/../../.env`、`/gcode/*`、`/gcode/abc` 全部回 404（job_id 以 `^[0-9a-f]{12}$` 嚴格比對）
- [ ] G-code 下載的回應帶有 `Content-Encoding: gzip`；SSE 遙測串流的回應**沒有**（已加 GZipMiddleware，待實測）
- [x] 正式 build（`vite build`）中沒有手動拖入 G-code 的介面（`import.meta.env.DEV` 限定）

### Part B
- [ ] 從其他 origin（例如在 `http://127.0.0.1:8080` 開一個測試頁）發送 `fetch` 到 `emergency-stop`、`print-local`：後端 log 中**沒有收到請求**
- [ ] 不帶 `X-CloudPrint-Client` header 的 POST 回 403
- [ ] `GET /api/v1/orders` 未認證時回 401，或端點已不存在
- [ ] `git ls-files | grep orders.json` 沒有結果
- [ ] `print-local` 帶不存在的檔名或 `*` 時回 404，不會開印
- [ ] 修改前端送出的 `total_price` 後，訂單金額仍為後端計算值
- [ ] 以相同 `order_id` 重複建立訂單時，原訂單不會被覆蓋
- [ ] 上傳 100MB 檔案時，記憶體不會暴增，並回 413
- [ ] 同時送 10 個切片請求，最多只有 2 個 OrcaSlicer 處理程序在執行
- [ ] 錯誤回應中沒有內網 IP、本機路徑或 Python 例外內容
