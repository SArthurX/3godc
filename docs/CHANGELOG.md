# CloudPrint — 開發紀錄與安全修復追蹤

> **文件定位**：本文件為專案的「What Happened」開發紀錄，涵蓋功能實作進度、資安審計結果、修復追蹤與驗收狀態。
> 產品願景與架構設計請參閱 [VISION.md](./VISION.md)；系統工作流程請參閱 [WORKFLOW.md](./WORKFLOW.md)。

---

## 一、功能實作進度

### ✅ 已完成功能

#### Backend — `cloudprint-backend/`

```
cloudprint-backend/
├── app/
│   ├── main.py              ✅ FastAPI 入口、CORS 白名單、安全標頭中間件、多機台遙測同步（在線 5s / 離線閒置 60s）與 24h 清理排程
│   ├── config.py            ✅ Pydantic Settings（含 ORCA_*、CF_ACCESS_*、MAILER_*、TELEGRAM_*、R2_*、PARTNER_*）
│   ├── api/v1/
│   │   ├── router.py        ✅ API 路由聚合器（含 /site-config、/admin、/commerce、/contact、/internal/partner）
│   │   ├── admin.py         ✅ 後台訂單管理/重印/出貨/原始模型下載、多機台群組 CRUD、顧客鏡頭暫停、切片統計、Telegram 與跨服務日誌
│   │   ├── contact.py       ✅ 聯絡我們表單（Honeypot 蜜罐、單 IP 限流、寄信與 Telegram 推播）
│   │   ├── partner.py       ✅ 外部品牌 Partner 內網整合閘道 (/api/v1/internal/partner/*)
│   │   ├── slice.py         ✅ 單/多檔切片試算（材質優先自動選機）、原始模型保存、邊緣切片統計上報與 G-code 下載
│   │   ├── printer.py       ✅ 多機台遙測、SSE、攝影機票券/快照（完工 1 分鐘窗）、調度開印、急停
│   │   ├── printables.py    ✅ Printables 匯入
│   │   └── orders.py        ✅ 訂單查詢、即時 SSE (/stream)、完工成品回饋 (/feedback) 與出貨前更正門市 (/shipping)
│   ├── commerce/
│   │   ├── base.py          ✅ 金流／物流供應商抽象介面 (PaymentGateway / LogisticsGateway)
│   │   ├── router.py        ✅ 統一結帳 (/checkout)、合併未出貨訂單免運 (/combine/validate)、Webhook、ATM/超商取號 (/payment-info) 與 7-11 電子地圖
│   │   └── providers/
│   │       └── ecpay.py     ✅ 綠界 AioCheckOut V5 (刷卡／ATM／超商代碼 + SHA256 CheckMacValue) 與 7-11 C2C 電子地圖
│   ├── services/
│   │   ├── core/            ✅ admin_auth.py（雙軌認證）、runtime_config.py（動態設定＋多機台群組）、log_stream.py、r2_storage.py（AWS SigV4 R2 上傳）
│   │   ├── orders/          ✅ store.py（LocalOrderStore + data/fulfillment/ + 外部單號查找）、coupons.py
│   │   ├── slicing/         ✅ slicer.py、profiles.py（多槽 .3mf 解析）、stats.py（切片統計）、gcode_metadata.py、gcode_utils.py
│   │   ├── printer/         ✅ base.py、drivers.py、bambu_bridge.py（Bambu LAN + AMS）、selector.py（自動選機）、registry.py、moonraker.py、camera.py、camera_auth.py、dispatcher.py
│   │   └── notifications/   ✅ mailer.py（冪等多品牌交易信＋R2 縮時）、telegram.py（獨立 Telegram Bot 即時營運推播）
│   └── schemas/
│       └── slice.py         ✅ Pydantic models
├── orca/                    ✅ 模組化無頭切片微服務（8 模組，支援多色 preserve_3mf、抗旋轉原始方向、/logs 即時串流）
└── mailer/                  ✅ 獨立純 JSON 郵件通知微服務（Resend / OCI SMTP / Mock，免 ffmpeg，支援 9 種交易信與 /logs）
bambu-bridge/                ✅ 居家 RPi Zero 2 W 獨立 Bambu Lab 橋接服務（uv 管理，MQTTS 8883 / Implicit FTPS 990 / Cam 6000 / .gcode.3mf 串流打包）
```

**已驗證功能**：
1. ✅ 真實切片計算（3DBenchy → 15.22g, 54分鐘, NT$140）
2. ✅ Moonraker 實體機台遙測連線
3. ✅ SSE 長連線串流（每 5 秒推播）
4. ✅ 攝影機快照與 go2rtc WebRTC 串流
5. ✅ 管理員調度開印（dispatch-next）
6. ✅ 訂單 access_token 驗證與個資脫敏
7. ✅ 伺服器端權威計價（移除前端定價）
8. ✅ G-code 安全掃描（溫度/指令白名單）
9. ✅ 1MB 分塊流式上傳防 OOM
10. ✅ 雙層切片快取（前端 Map + 後端記憶體/磁碟/R2）
11. ✅ `.3mf` 專案設定檔動態管理與嚴格指定校驗（廢除 44 個碎裂 JSON 與 `orca/datadir`，支援多機台/多線材 `.3mf` 切換與熱插拔上傳）

#### Frontend — `cloudprint-frontend/`

```
cloudprint-frontend/src/
├── composables/
│   ├── useStlViewer.js         ✅ Three.js STL 渲染器
│   ├── useGcodeViewer.js       ✅ G-code 路徑渲染（逐層、支撐、播放）
│   ├── useSliceEstimate.js     ✅ 切片 API + 前端快取
│   ├── usePrinterTelemetry.js  ✅ SSE 遙測（指數退避重連）
│   ├── useI18n.js              ✅ 繁體中文 (zh-TW) / 英文 (en) 雙語切換與錯誤訊息本地化
│   └── useOnceHint.js          ✅ 持久化一次性引導提示狀態（localStorage）
│
├── locales/                    ✅ 繁中／英文語系字典 (common, home, checkout, order, pages)
├── components/
│   ├── StlDropzone.vue         ✅ 拖曳上傳
│   ├── PrintablesImport.vue    ✅ Printables 匯入（標題官網連結＋空網址顯示「前往網站」）
│   ├── MaterialSelector.vue    ✅ 材質優先選色票與即時機台空閒／排隊摘要
│   ├── StlPreview.vue          ✅ 3D 預覽（依所選線材呈現成品質感色澤）
│   ├── GcodePreview.vue        ✅ 切片預覽（job_id 載入；拖入僅限 DEV）
│   ├── PriceCard.vue           ✅ 報價明細（永遠固定右側第一順位）
│   ├── CheckoutForm.vue        ✅ 收件表單（7-11 店到店、驗證式合併訂單免運與條款須知彈窗）
│   ├── StoreSelector.vue       ✅ 7-11 門市選擇（支援電腦／行動版綠界 C2C 電子地圖與 Mock 降級）
│   ├── OrderTimeline.vue       ✅ 訂單進度時間軸（精準區分機台加熱與正式開印）
│   ├── PrinterStatus.vue       ✅ 溫度儀表
│   ├── LiveStream.vue          ✅ WebSocket 攝影機串流（60s Ticket、顧客畫面暫停提示與完工 1 分鐘關閉）
│   └── admin/
│       ├── AdminPrintersTab.vue ✅ 多印表機群組 CRUD（Moonraker/BambuBridge/Manual）、開關啟用、顧客鏡頭暫停與 AMS 槽位設定
│       ├── AdminProfilesTab.vue ✅ .3mf 切片設定檔上傳、多槽規格預覽與綁定機台
│       ├── AdminStatsTab.vue    ✅ 全站切片使用統計、快取命中率與成單轉換率看板
│       ├── AdminSettingsTab.vue ✅ 動態計價、金流／物流開關、Telegram Bot 推播與站點設定
│       ├── AdminLogsTab.vue     ✅ 跨服務 (Backend + Orca + Mailer) 即時 SSE 脫敏日誌串流
│       └── AdminCameraModal.vue ✅ 多機台全時段懸浮攝影機與能力導向控制窗
│
├── utils/
│   └── paymentForm.js          ✅ 共用金流 POST 表單同頁跳轉 (_self) 與訂單權杖保存
│
└── views/
    ├── HomeView.vue            ✅ 首頁（預覽分頁 + 切片自動切換）
    ├── CheckoutView.vue        ✅ 結帳頁（統一 /commerce/checkout + 綠界同頁跳轉 + 優惠碼）
    ├── OrderView.vue           ✅ 訂單追蹤（待機確認、重新付款 /repay + 訂單 SSE/輪詢 + 攝影機）
    └── AdminView.vue           ✅ 工坊管理控制台（/admin 多機台切換、訂單改派、.3mf 下載與手動履約）
```

### ⏳ 待完成與進階功能

- [x] 後端 STL 尺寸超限檢查（依 `.3mf` 設定檔動態解析 `build_volume`）
- [x] `.3mf` 多設定檔唯讀查詢與嚴格指定校驗
- [x] 綠界 ECPay 金流整合（AioCheckOut V5、SHA256 CheckMacValue 與實付金額驗證）
- [x] 綠界 C2C 7-11 電子地圖門市選取整合（尚待擴充完工自動開立託運單）
- [x] 後台管理 Admin Panel（`/admin` + `/api/v1/admin/*` + 雙軌認證）
- [x] Resend / SMTP / Mock 獨立郵件與縮時壓縮通知微服務 (`cloudprint-mailer`)
- [x] 多印表機驅動抽象層 (`PrinterDriver` / `PrinterRegistry`)、居家 Bambu Bridge (`bambu-bridge/` + `BambuBridgePrinterDriver`) 與材質優先自動選機派工 (`selector.py`)
- [x] 獨立 Telegram Bot 營運推播、管理員新單信、全站切片使用統計、驗證式合併訂單免運、ATM／超商代碼取號與繁中／英文雙語介面
- [ ] 正式資料庫（PostgreSQL + Alembic）
- [ ] 綠界 C2C 自動開立物流託運單／寄件代碼
- [ ] 線材料捲餘量追蹤與跨機台大型拆單排程

---

## 二、資安審計報告

> **評估基準**：全系統具有公網 Cloudflare Tunnel 穿透與實體硬體控制。更詳細的進階漏洞稽核紀錄（V-01 ~ V-25）請一併參閱 [`SECURITY_OPEN_ISSUES.md`](../SECURITY_OPEN_ISSUES.md)。

### 漏洞追蹤看板

| 編號 | 狀態 | 嚴重度 | 漏洞名稱 | 對應 Commit |
| :--- | :---: | :---: | :--- | :--- |
| **SEC-01** | ✅ 已修復 | 🔴 CRITICAL | 列印機控制端點無認證 + CORS 全開 | [`3d97e9c`](https://github.com/SArthurX/3godc/commit/3d97e9c), [`1a43034`](https://github.com/SArthurX/3godc/commit/1a43034), [`68d2220`](https://github.com/SArthurX/3godc/commit/68d2220) |
| **SEC-02** | ✅ 已修復 | 🔴 CRITICAL | 價格由前端決定 + 免單後門 | [`3412203`](https://github.com/SArthurX/3godc/commit/3412203) |
| **SEC-03** | ✅ 已修復 | 🔴 CRITICAL | 訂單列表無認證，個資全外洩 | [`1b02aa9`](https://github.com/SArthurX/3godc/commit/1b02aa9) |
| **SEC-04** | ✅ 已修復 | 🔴 CRITICAL | 部署 Webhook 無簽章直接執行 Sudo | [`7bd08ab`](https://github.com/SArthurX/3godc/commit/7bd08ab) |
| **SEC-05** | ✅ 已修復 | 🟠 HIGH | 訂單 ID 可列舉 + 任意覆寫 (IDOR) | [`9823db2`](https://github.com/SArthurX/3godc/commit/9823db2), [`7475d64`](https://github.com/SArthurX/3godc/commit/7475d64) |
| **SEC-06** | ✅ 已修復 | 🟠 HIGH | 攝影機無權限控管 | [`ea92ebf`](https://github.com/SArthurX/3godc/commit/ea92ebf), [`7475d64`](https://github.com/SArthurX/3godc/commit/7475d64), [`ce462aa`](https://github.com/SArthurX/3godc/commit/ce462aa) |
| **SEC-07** | ✅ 已修復 | 🟠 HIGH | 切片 DoS/OOM | [`ec1a753`](https://github.com/SArthurX/3godc/commit/ec1a753) |
| **SEC-08** | ✅ 已修復 | 🟠 HIGH | G-code 模糊搜尋會印到他人模型 | [`5994c59`](https://github.com/SArthurX/3godc/commit/5994c59) |
| **SEC-09** | ✅ 已修復 | 🟡 MEDIUM | 個資被提交進 Git | [`6fcb054`](https://github.com/SArthurX/3godc/commit/6fcb054) |
| **SEC-10** | ✅ 已修復 | 🟡 MEDIUM | 錯誤訊息外洩內部資訊 | [`b08b0a2`](https://github.com/SArthurX/3godc/commit/b08b0a2), [`f46a365`](https://github.com/SArthurX/3godc/commit/f46a365) |
| **SEC-11** | ⏳ 待修復 | 🟡 MEDIUM | `.orca_printer` Zip Slip 風險（目前僅讀取 `.3mf` 單一 JSON 未解壓寫盤） | 待排程 |
| **SEC-12** | ✅ 已實作 | 🟡 MEDIUM | 綠界金流 `CheckMacValue` 簽章 + `TradeAmt` 驗證 + UTF-8 解析 | [`ecpay.py`](../cloudprint-backend/app/commerce/providers/ecpay.py), [`router.py`](../cloudprint-backend/app/commerce/router.py) |

---

## 三、資安修復詳情

### SEC-01：列印機控制端點無認證 + CORS 全開

- **嚴重等級**：🔴 CRITICAL
- **原始問題**：
  - `allow_origins=["*"]`，所有 POST 接受無自訂標頭的簡單請求
  - 第三方惡意網站可跨站驅動急停 M112，報廢正在列印的作品
  - `print-local` 也可被任何網頁呼叫開印
- **修復內容**：
  - CORS 改為環境變數白名單
  - 所有 POST 強制要求 `X-CloudPrint-Client: 1` 自訂標頭
  - `emergency-stop` 限定必須含 JSON Body `{"confirm": true}`
  - 結帳僅建立排隊訂單，管理員端點 `dispatch-next` 才能實際開印
  - Worker 轉發自動注入安全標頭
- **Commits**：[`3d97e9c`](https://github.com/SArthurX/3godc/commit/3d97e9c), [`1a43034`](https://github.com/SArthurX/3godc/commit/1a43034), [`68d2220`](https://github.com/SArthurX/3godc/commit/68d2220)

### SEC-02：價格由前端決定 + 免單後門

- **嚴重等級**：🔴 CRITICAL
- **原始問題**：前端傳 `total_price`，後端照單全收；存在 `DEVPRINT`、`GODMODE`、`?dev=1` 免單後門
- **修復內容**：移除 `total_price` 欄位，後端解析 G-code 物理重量權威計價；移除所有免單代碼；新增合法優惠碼模組
- **Commit**：[`3412203`](https://github.com/SArthurX/3godc/commit/3412203)

### SEC-03：訂單列表無認證，個資全外洩

- **嚴重等級**：🔴 CRITICAL
- **原始問題**：`GET /api/v1/orders` 無認證列出所有顧客姓名、電話、Email
- **修復內容**：直接刪除該路由，外網回 404
- **Commit**：[`1b02aa9`](https://github.com/SArthurX/3godc/commit/1b02aa9)

### SEC-04：部署 Webhook 無簽章

- **嚴重等級**：🔴 CRITICAL
- **原始問題**：任何人 POST 即可觸發 `git reset --hard` 與服務重啟
- **修復內容**：HMAC-SHA256 簽章驗證 + 限定 main 分支 + 環境變數注入金鑰
- **Commit**：[`7bd08ab`](https://github.com/SArthurX/3godc/commit/7bd08ab)

### SEC-05：訂單 ID 可列舉 + 任意覆寫 (IDOR)

- **嚴重等級**：🟠 HIGH
- **原始問題**：前端產生編號每天僅 900 種；重複 ID 可覆寫他人訂單；個資明文回傳
- **修復內容**：後端生成 128-bit `access_token`；重複 ID 拋 409；個資脫敏；統一 404 防枚舉；常數時間比對防計時攻擊
- **Commits**：[`9823db2`](https://github.com/SArthurX/3godc/commit/9823db2), [`1d95798`](https://github.com/SArthurX/3godc/commit/1d95798), [`7475d64`](https://github.com/SArthurX/3godc/commit/7475d64)

### SEC-06：攝影機無權限控管

- **嚴重等級**：🟠 HIGH
- **原始問題**：快照與 WebSocket 串流完全公開，可窺探工作室環境
- **修復內容**：新增 `verify_camera_access` 驗證；限制 10 人並行；急停/完工自動失效權限
- **Commits**：[`ea92ebf`](https://github.com/SArthurX/3godc/commit/ea92ebf), [`7475d64`](https://github.com/SArthurX/3godc/commit/7475d64), [`ce462aa`](https://github.com/SArthurX/3godc/commit/ce462aa)

### SEC-07：切片 DoS/OOM

- **嚴重等級**：🟠 HIGH
- **原始問題**：整檔 `read()` 記憶體溢出；OrcaSlicer 無並行上限
- **修復內容**：1MB 分塊流式讀取 + Semaphore 限制並行 (本地 2 / 遠端 5)
- **Commit**：[`ec1a753`](https://github.com/SArthurX/3godc/commit/ec1a753)

### SEC-08：G-code 模糊搜尋

- **嚴重等級**：🟠 HIGH
- **原始問題**：找不到檔案時自動印出最新 G-code，可能印到他人模型
- **修復內容**：嚴格 12 碼十六進制格式，找不到一律 404
- **Commit**：[`5994c59`](https://github.com/SArthurX/3godc/commit/5994c59)

### SEC-09：個資進 Git

- **嚴重等級**：🟡 MEDIUM
- **修復內容**：`git rm --cached` + `.gitignore` 加入 `data/`
- **Commit**：[`6fcb054`](https://github.com/SArthurX/3godc/commit/6fcb054)

### SEC-10：錯誤訊息外洩

- **嚴重等級**：🟡 MEDIUM
- **修復內容**：詳細堆疊只寫 log；回傳改用代碼 + 友善中文；正則脫敏內網 IP 與路徑
- **Commits**：[`b08b0a2`](https://github.com/SArthurX/3godc/commit/b08b0a2), [`1d95798`](https://github.com/SArthurX/3godc/commit/1d95798), [`6a9e0c2`](https://github.com/SArthurX/3godc/commit/6a9e0c2), [`f46a365`](https://github.com/SArthurX/3godc/commit/f46a365)

---

## 四、回歸 Bug 修復紀錄

| # | 位置 | 問題 | 修復 Commit |
|---|------|------|-------------|
| 1 | `printer.py:496` | `order_store.update(order_record)` 少傳參數，Moonraker 開印失敗時 TypeError 500 | [`ce462aa`](https://github.com/SArthurX/3godc/commit/ce462aa) |
| 2 | `orca/main.py:488` | `finally` 用到未初始化 `input_path`，導致 UnboundLocalError 500 | [`0819836`](https://github.com/SArthurX/3godc/commit/0819836) |
| 3 | `worker.js`, `slicer.py`, `orca/main.py` | Cloud Run 新增 `ORCA_API_KEY` 驗證，但呼叫端未帶 Authorization | [`299b31e`](https://github.com/SArthurX/3godc/commit/299b31e)（後端）, [`1caefbb`](https://github.com/SArthurX/3godc/commit/1caefbb)（Worker）, [`0819836`](https://github.com/SArthurX/3godc/commit/0819836)（Orca）|
| 4 | `ci/deploy.sh` | sudoers NOPASSWD 過度寬鬆；`uv sync` 未加 `--locked`；orca 依賴未鎖版本 | [`fb6a8b9`](https://github.com/SArthurX/3godc/commit/fb6a8b9) |
| 5 | `worker.js:353` | 查訂單時 Worker 向樹莓派 fetch 沒帶 CF-Access 標頭 | [`1caefbb`](https://github.com/SArthurX/3godc/commit/1caefbb) |

---

## 五、完整 Commit 審計日誌

> **Commit 範圍**：`8621286..7475d64`

| Commit | 提交訊息 | 關聯漏洞 | 核心改動摘要 |
| :--- | :--- | :---: | :--- |
| [`6fcb054`](https://github.com/SArthurX/3godc/commit/6fcb054) | remove tracked orders.json from git | SEC-09 | 移出版控，`.gitignore` 加入 `data/` |
| [`1b02aa9`](https://github.com/SArthurX/3godc/commit/1b02aa9) | remove unauthenticated order list endpoint | SEC-03 | 刪除 `GET /orders`，外網 404 |
| [`5994c59`](https://github.com/SArthurX/3godc/commit/5994c59) | enforce strict G-code filename matching | SEC-08 | 嚴格 12 碼 hex，移除模糊退路 |
| [`7bd08ab`](https://github.com/SArthurX/3godc/commit/7bd08ab) | enforce GitHub webhook HMAC signature | SEC-04 | HMAC-SHA256 + main 分支限定 |
| [`3d97e9c`](https://github.com/SArthurX/3godc/commit/3d97e9c) | restrict CORS and require security header | SEC-01 | 白名單 CORS + `X-CloudPrint-Client` |
| [`3412203`](https://github.com/SArthurX/3godc/commit/3412203) | enforce server-side pricing, remove dev bypass | SEC-02 | 後端權威計價 + 移除免單 + 優惠碼 |
| [`9823db2`](https://github.com/SArthurX/3godc/commit/9823db2) | dual-track access tokens, PII masking | SEC-05 | 128-bit token + 防覆寫 409 + 脫敏 |
| [`ea92ebf`](https://github.com/SArthurX/3godc/commit/ea92ebf) | enforce access token on camera | SEC-06 | 攝影機驗證 access_token / admin |
| [`ec1a753`](https://github.com/SArthurX/3godc/commit/ec1a753) | slice concurrency + chunked upload | SEC-07 | Semaphore + 1MB 分塊 |
| [`1a43034`](https://github.com/SArthurX/3godc/commit/1a43034) | attach security header in worker | SEC-01 | Worker 注入 `X-CloudPrint-Client` |
| [`b08b0a2`](https://github.com/SArthurX/3godc/commit/b08b0a2) | gcode safety scanning, telemetry masking | S-01/S-10 | G-code 掃描 + 遙測脫敏 |
| [`1d95798`](https://github.com/SArthurX/3godc/commit/1d95798) | timing-safe token, phone verification | S-02 | `secrets.compare_digest` + 電話驗證 |
| [`6a9e0c2`](https://github.com/SArthurX/3godc/commit/6a9e0c2) | isolate concurrent slicing directories | S-07/S-08 | 獨立子目錄 + 關閉 `/docs` |
| [`f8cc387`](https://github.com/SArthurX/3godc/commit/f8cc387) | orca authorization, geometry extraction | S-04/S-05 | API Key + 純幾何萃取 + 定時清理 |
| [`867559f`](https://github.com/SArthurX/3godc/commit/867559f) | prevent concurrent deploy, bind loopback | S-06/S-07 | `flock` + 綁定 `127.0.0.1` |
| [`38ac32b`](https://github.com/SArthurX/3godc/commit/38ac32b) | server-authoritative orders, worker hardening | S-01/S-02 | 後端生成 order_id + D1 防覆寫 |
| [`ce462aa`](https://github.com/SArthurX/3godc/commit/ce462aa) | fix order update arg + mark stopped on estop | 回歸 1 | 修復傳參 + 急停標記 `stopped` |
| [`0819836`](https://github.com/SArthurX/3godc/commit/0819836) | guard input_path, protect download, zip bomb | 回歸 2 | 初始化 + 驗證 + 3MF 解壓上限 |
| [`299b31e`](https://github.com/SArthurX/3godc/commit/299b31e) | integrate orca api key into slicer | 回歸 3 | Settings 新增 key + 自動帶 Bearer |
| [`fb6a8b9`](https://github.com/SArthurX/3godc/commit/fb6a8b9) | narrow sudoers, lock uv, pin orca deps | 回歸 4 | sudoers 限定 + `--locked` + 鎖版本 |
| [`1caefbb`](https://github.com/SArthurX/3godc/commit/1caefbb) | forward CF-Access headers, auth slicer, validate params | 回歸 5 | CF-Access 標頭 + Bearer + 參數校驗 |
| [`9c25b37`](https://github.com/SArthurX/3godc/commit/9c25b37) | expand gcode scanner for compact syntax | 掃描器繞過 | 行號剝除 + 緊湊語法 + 溫度限制 |
| [`8b2ade4`](https://github.com/SArthurX/3godc/commit/8b2ade4) | enforce 3mf uncompressed size limit | S-05 | Zip bomb 防護 100MB |
| [`7475d64`](https://github.com/SArthurX/3godc/commit/7475d64) | unified 404, phone verification, camera limits | SEC-05/06 | 統一 404 + 常數時間比對 + 並行限制 |
| [`f46a365`](https://github.com/SArthurX/3godc/commit/f46a365) | sanitize internal paths from error responses | SEC-10 | 切片錯誤脫敏 |
| [`68d2220`](https://github.com/SArthurX/3godc/commit/68d2220) | order queueing + admin dispatch-next | SEC-01 | 排隊制 + 管理員調度 |

---

## 六、近期重大功能異動

### 2026-10-27：go2rtc 毫秒級視訊串流
- 部署 go2rtc 轉發 MJPEG → H.264 WebRTC/MSE
- 頻寬從 10 Mbps 降至 300~500 Kbps，外網延遲降至 200ms 以內
- `LiveStream.vue` 支援 WebRTC / LAN MJPEG / 快照三模式

### 2026-10-26：雙層切片快取與命定性 ID
- 廢除隨機 UUID，改以幾何 SHA-256 + 縮放 + 擺放策略生成命定性 `job_id`
- 前端 `Map` 快取 + 後端記憶體/磁碟/R2 三階快取

### 2026-10-26：Cloudflare R2 邊緣儲存
- `wrangler.json` 綁定 R2 Bucket + 自訂網域
- G-code 預覽直連 R2，零佔用樹莓派頻寬
- 列印時從 R2 按需下載

### 2026-10-26：遠端切片 G-code 下載修復
- 修正 `httpx.AsyncClient` 提前退出導致 `gcode_filename` 為 `null` 的問題

### 2026-10-26：模型擺放策略三選項
- 新增原始/面積最大/演算法最佳三選項拉桿

### 2026-10-26：後端套件管理現代化
- `requirements.txt` → `pyproject.toml` + `uv.lock`
- systemd 與部署腳本改用 `uv run`

### 2026-10-26：自訂獨立網域與自動部署
- 綁定固定網域 `api.quantumiceball.com` + `webhook.quantumiceball.com`
- Push 即自動部署

---

## 七、待實測驗收項目

### 需要線上設定確認的項目
> 以下需用 curl 實測，看程式碼無法確認：
- [ ] Cloudflare Access 和 WAF 速率限制
- [ ] Cloud Run 的 concurrency、最大執行個體數、預算警示
- [ ] `ORCA_API_KEY`、`GITHUB_WEBHOOK_SECRET` 是否確實已設

### Part A 驗收清單
- [x] 上傳 STL → 切片期間顯示 STL → 完成自動切換預覽
- [x] 使用者手動切分頁後不強制跳轉
- [x] 上傳超限模型時後端回 `MODEL_OVERSIZE`
- [x] G-code 端點路徑穿越全部回 404
- [ ] G-code 回應帶 `Content-Encoding: gzip`；SSE 不帶
- [x] 正式 build 中無手動拖入 G-code 介面

### Part B 驗收清單
- [x] 跨站 fetch 被 CORS 擋下
- [x] 未帶 `X-CloudPrint-Client` 的 POST 回 403
- [x] `GET /orders` 回 404
- [x] `git ls-files | grep orders.json` 無結果
- [x] 不存在檔名 / 萬用字元 / 路徑穿越回 404，機台不動
- [x] 竄改 `total_price` 無效，訂單金額為後端計算值
- [x] 重複 `order_id` 回 409，原訂單不被覆蓋
- [x] 上傳 100MB 檔案回 413，記憶體無暴增
- [x] 同時 10 個切片請求，最多 2 個 OrcaSlicer 並行
- [x] 錯誤回應中無內網 IP、路徑或 Python 例外

---

## 八、3MF 切片設定檔管理架構重構（2026-11-08）

### 根源性重構：以單一 `.3mf` 取代傳統 44 個碎裂 JSON 與 `datadir`
- **移除 `cloudprint-backend/orca/datadir/`**：刪除過往需同步維護 44 個 system/user machine、process、filament JSON 檔案的舊架構，統一收納至 [`cloudprint-backend/orca/profiles/`](../cloudprint-backend/orca/profiles)。
- **直接解析 `.3mf` 內建 `Metadata/project_settings.config`**：
  - [`app/services/slicer.py`](../cloudprint-backend/app/services/slicer.py) 新增 `ThreeMFProfile` 與 `ProfileManager`。
  - 自動從 `{profile_id}.3mf` 萃取 770+ 項完整機台、工藝、線材攤平參數，計算 8 碼 SHA-256 `config_hash`、推算 `build_volume`（`printable_area` + `printable_height`）與噴嘴/熱床目標溫度，並轉為無頭 CLI 相容之 `--load-settings` JSON（`"from": "User"`, `"type": "process"`，移除 `"inherits"`）。
  - 修正 OrcaSlicer CLI 執行時產生 `00000.log` 污染專案目錄的問題（指定 `cwd=job_temp_dir`）。
- **嚴格指定機制（拒絕盲猜）**：
  - 若請求未傳入 `profile_id` 且 [`orca/profiles/active.json`](../cloudprint-backend/orca/profiles/active.json)（或 `ORCA_ACTIVE_PROFILE`）未明確指定，或指定的 `.3mf` 不存在，立即拋出 `SlicerProfileError`（HTTP 422 `PROFILE_NOT_SPECIFIED` / `PROFILE_NOT_FOUND`），絕不任意挑選目錄下的 `.3mf`。
- **多設定檔唯讀查詢與安全邊界**：
  - [`app/api/v1/slice.py`](../cloudprint-backend/app/api/v1/slice.py) 新增 `GET /api/v1/slicer/profiles` 唯讀查詢 API（強制管理員驗證）。
  - [`orca/main.py`](../cloudprint-backend/orca/main.py) 與 [`orca/Dockerfile`](../cloudprint-backend/orca/Dockerfile) 同步改用 `profiles/`，且拒絕接受呼叫端注入設定 JSON，確保只使用映像檔與版控中受信任之 `.3mf`。

---

## 九、Oracle Cloud A1 (ARM64) 全棧容器化遷移與 Zero Trust 跨網硬體保護（2026-11-15）

### 1. 原生 ARM64 (`aarch64`) OrcaSlicer 切片引擎與多核並行
- **自動架構偵測 ([`orca/Dockerfile`](../cloudprint-backend/orca/Dockerfile))**：支援於 Oracle Cloud Always Free Ampere A1 (`VM.Standard.A1.Flex`, 4 OCPU / 24GB RAM) 自動拉取官方 `OrcaSlicer_Linux_AppImage_Ubuntu2404_aarch64_v2.5.0.AppImage` 原生執行，並修復 `squashfs-root` 非 root 使用者 (`orca`) 讀取權限問題。
- **可配置多核並行 ([`orca/main.py`](../cloudprint-backend/orca/main.py))**：新增 `MAX_CONCURRENT_SLICES` 環境變數控制 `asyncio.Semaphore`，在 24GB RAM 環境下支援多模型同時切片並消除冷啟動延遲。

### 2. 三模組解耦與 Docker Compose Profiles 雙模式編排
- **主後端容器化 ([`cloudprint-backend/Dockerfile`](../cloudprint-backend/Dockerfile) & [`docker-compose.yml`](../cloudprint-backend/docker-compose.yml))**：
  - 支援預設 `orca-only` 模式（僅跑 `orca-slicer` + `cloudflared`）與 `--profile full` 全棧整合模式（於 OCI 同時常駐運行 `cloudprint-backend` + `orca-slicer` + `cloudflared`）。
  - 樹莓派 Zero 2W 退居純硬體橋接節點（Touch Bridge），僅透過 Cloudflare Tunnel 將區網 Moonraker (`:7125`) 與 Webcam (`:8080`) 暴露予 OCI 主後端，徹底解放樹莓派記憶體與 SD 卡讀寫負載。

### 3. Cloudflare Zero Trust Service Token 與 Moonraker API Key 雙重硬體防護
- **跨網硬體認證 ([`app/config.py`](../cloudprint-backend/app/config.py), [`moonraker.py`](../cloudprint-backend/app/services/moonraker.py), [`camera.py`](../cloudprint-backend/app/services/camera.py))**：
  - 支援 `CF_ACCESS_CLIENT_ID` 與 `CF_ACCESS_CLIENT_SECRET`，使 OCI 後端可穿透受 Cloudflare Zero Trust Access (`Service Auth`) 保護的 `moonraker.quantumiceball.com` 與 `webcam.quantumiceball.com`。
  - 支援 `MOONRAKER_API_KEY`（自動注入 `X-Api-Key` Header），解決經 Cloudflare Tunnel 轉發時帶外網 `X-Forwarded-For` 導致 Moonraker 回傳 `401 Unauthorized` 的問題。

### 4. GitHub Actions 自動化 CI/CD ([`.github/workflows/deploy-oci.yml`](../.github/workflows/deploy-oci.yml))
- 導入 GitHub Actions Self-Hosted Runner（免開 OCI 防火牆 Port），當 `cloudprint-backend/**` 推送至 `main` 分支時自動拉取最新程式碼與 `.3mf` 設定檔、依 `OCI_DEPLOY_MODE` 重新建置容器並執行 `/health` 健康檢查驗證。

---

## 十、金流物流外掛、管理後台 (`/admin`) 與待機確認體驗（2026-11-15）

### 1. 可插拔金流/物流外掛與綠界 ECPay 整合 ([`app/commerce/`](../cloudprint-backend/app/commerce/))
- 新增 [`base.py`](../cloudprint-backend/app/commerce/base.py)、[`router.py`](../cloudprint-backend/app/commerce/router.py) 與 [`providers/ecpay.py`](../cloudprint-backend/app/commerce/providers/ecpay.py)，透過 `PAYMENT_PROVIDER` (`none` / `ecpay`) 與 `LOGISTICS_PROVIDER` (`mock` / `ecpay`) 自由切換。
- **先付款後入列**：啟用金流時，結帳訂單先設為 `pending_payment`（不進入 `queued`，24 小時未付款由 `_storage_cleanup_loop` 自動過期取消）；同時 [`printer.py`](../cloudprint-backend/app/api/v1/printer.py) 的 `/print-local` 拒絕未帶管理員憑證的公開請求 (`403`)。
- **Webhook 安全檢核與 UTF-8 解析修正**：針對綠界 `ReturnURL` 常未帶 `charset=utf-8` 導致 Starlette `request.form()` 以 `latin-1` 誤解碼中文 `RtnMsg` 並破壞 `CheckMacValue` 的問題，改由 UTF-8 `urllib.parse.parse_qsl` 直接解析原始請求體；驗證 SHA256 `CheckMacValue`（常數時間比對）、實付 `TradeAmt >= expected_total` 與正式環境阻擋 `SimulatePaid=1` 後，才將訂單升格為 `queued`。
- **網域預設值與電子地圖**：對齊 `PUBLIC_FRONTEND_URL=https://cloudprint.quantumiceball.com`（解決付款後「返回商店」找不到伺服器的問題），並整合 [`StoreSelector.vue`](../cloudprint-frontend/src/components/StoreSelector.vue) 7-11 C2C 電子地圖彈窗回傳。

### 2. 工坊管理控制台 (`/admin`) 與雙軌認證
- 後端新增 [`app/services/admin_auth.py`](../cloudprint-backend/app/services/admin_auth.py) 與 [`app/api/v1/admin.py`](../cloudprint-backend/app/api/v1/admin.py)，`require_admin` 同時支援 `Authorization: Bearer <ADMIN_TOKEN>`（不綁定任何外部雲端廠商）與 Cloudflare Zero Trust Access JWT (`Cf-Access-Jwt-Assertion` JWKS RS256/ES256 驗章 + 選填 Email 白名單)。
- 前端新增 [`AdminView.vue`](../cloudprint-frontend/src/views/AdminView.vue)（`/admin` 路由），支援訂單篩選/搜尋、手動放行 (`approve`)、取消 (`cancel`)、刪除 (`delete`)、開印調度 (`dispatch`)、機台緊急停止 (`emergency-stop`) 與檢視環境配置；[`worker/proxy.js`](../cloudprint-frontend/worker/proxy.js) 同步於 D1 維護訂單狀態。

### 3. 訂單狀態即時 SSE 與未確認訂單極簡待機畫面 ([`OrderView.vue`](../cloudprint-frontend/src/views/OrderView.vue), [`orders.py`](../cloudprint-backend/app/api/v1/orders.py))
- 後端新增 `GET /api/v1/orders/{identifier}/stream` SSE 端點（配合 `LocalOrderStore.subscribe` / `_notify`）於訂單狀態更新時即時推播脫敏狀態，Cloudflare Worker 亦對此路徑略過 D1 攔截直接透傳至後端。
- 前端 `OrderView.vue` 於訂單為 `pending_payment` / `payment_failed` / `cancelled` 時隱藏攝影機畫面、噴頭/熱床溫度、時間軸預估與詳細規格，亦不預先請求 `/camera/ticket` 或遙測 SSE，僅顯示訂單編號與「等待確認訂單是否成立」轉圈圈狀態卡；結合 SSE、4 秒輪詢與分頁焦點刷新，在金流確認後自動進入完整監控介面。

---

## 十一、雙環境隔離架構 (Production / Develop)、Workers CI/CD 與 OCI 共用邊緣網路（2026-11-16）

### 1. Cloudflare Workers 雙環境隔離與安全收斂 ([`wrangler.json`](../cloudprint-frontend/wrangler.json), [`worker.js`](../cloudprint-frontend/worker.js), [`deploy-frontend.yml`](../.github/workflows/deploy-frontend.yml))
- **雙環境完全隔離**：新增 `env.develop` 部署目標 `cloudprint-develop`（自訂網域 `dev.cloudprint.quantumiceball.com`），綁定獨立測試資料庫 `cloudprint-storage-dev`（D1）與物件儲存 `cloudprint-assets-dev`（R2），對接 `https://dev-api.quantumiceball.com` 與 `https://dev-assets.quantumiceball.com`，並與正式環境共用 `https://orca.quantumiceball.com/slice`。
- **端點與搜尋防護**：`production` 與 `develop` 皆設定 `workers_dev: false` 與 `preview_urls: false` 關閉預設公開網址；`worker.js` 在 `ENVIRONMENT === 'development'` 時自動注入 `X-Robots-Tag: noindex, nofollow, noarchive` 標頭防止搜尋引擎收錄測試站。
- **前端自動化部署**：新增 [`.github/workflows/deploy-frontend.yml`](../.github/workflows/deploy-frontend.yml)，改以 `npx --yes wrangler@4` 直接建置並依分支自動發布 `cloudprint`（`main`）或 `cloudprint-develop`（`develop`）。

### 2. OCI 輕量 Dev 容器與共用邊緣網路 (`cloudprint-edge`) ([`docker-compose.yml`](../cloudprint-backend/docker-compose.yml), [`deploy-oci.yml`](../.github/workflows/deploy-oci.yml))
- **外部共用網路 `cloudprint-edge`**：`docker-compose.yml` 導入外部網路 `cloudprint-edge` 與動態 `CONTAINER_PREFIX`，讓正式機既有的 `orca-slicer` 與 `cloudprint-tunnel` 能同時橋接測試後端 `dev-cloudprint-backend`。
- **Develop 分支單容器後端部署**：`deploy-oci.yml` 支援 `develop` 部署至 `$HOME/3godc-dev`（`project=cloudprint-dev`、`prefix=dev-`），僅啟動 `dev-cloudprint-backend`（預設 `PORT=18000` 綁定 `127.0.0.1:18000`、預設 `ENVIRONMENT=development`、`REMOTE_SLICER_URL=http://orca-slicer:8000/slice`），避免在 OCI 上重複建置與運行大型切片引擎。
- **權限與健康檢查強化**：修正 runner 建立 `data/profiles` 時因 `data` 已由 UID `10001` 擁有而觸發 `Permission denied` 的問題（改先以 `sudo -n` 建立並授權目錄），並為 `Verify service health` 加入重試機制 (`wait_healthy`)。

### 3. 前端一次性引導提示持久化 ([`useOnceHint.js`](../cloudprint-frontend/src/composables/useOnceHint.js), [`HomeView.vue`](../cloudprint-frontend/src/views/HomeView.vue))
- 新增 `useOnceHint` composable 以 `localStorage` 持久化首次切片擺放引導提示狀態，關閉或互動過一次後跨重新整理不再重複跳出。

---

## 十一、綠界 Credit 信用卡流程加固與單一 7-11 店到店簡化（2026-11-16）

### 1. 物流統一為單一「7-11 店到店取貨」（移除賣貨便雙軌）
- 移除前後端賣貨便 (`myship`) 切換 Tab、專屬賣場連結、訂單編號驗證、包裝處理費 (`myship_craft_fee`) 與運費欄位 (`myship_shipping_fee`)，統一走 7-11 店到店取貨 (`cvs`)，專心整合自動化金／物流流程（保留管理後台對歷史舊訂單顯示的向下相容）。
- 涉及檔案：[`CheckoutForm.vue`](../cloudprint-frontend/src/components/CheckoutForm.vue)、[`CheckoutView.vue`](../cloudprint-frontend/src/views/CheckoutView.vue)、[`useSiteConfig.js`](../cloudprint-frontend/src/composables/useSiteConfig.js)、[`AdminSettingsTab.vue`](../cloudprint-frontend/src/components/admin/AdminSettingsTab.vue)、[`runtime_config.py`](../cloudprint-backend/app/services/core/runtime_config.py)、[`router.py`](../cloudprint-backend/app/commerce/router.py) 與 [`admin.py`](../cloudprint-backend/app/api/v1/admin.py)。

### 2. 綠界 ECPay `Credit` 信用卡完整可靠性機制
- **同頁跳轉與共⽤表單模組 ([`paymentForm.js`](../cloudprint-frontend/src/utils/paymentForm.js))**：將綠界 AioCheckOut V5 收銀台送出方式從 `_blank` 新分頁改為 `_self` 同頁跳轉，避免瀏覽器彈跳視窗攔截，並透過 `rememberOrderToken()` 先行保存 `order_token_{orderId}` 至 `sessionStorage`。
- **結帳按鈕與審查必要須知彈窗 ([`CheckoutForm.vue`](../cloudprint-frontend/src/components/CheckoutForm.vue))**：依 `commerceConfig.paymentProvider` 動態顯示按鈕文字（「前往綠界信用卡付款」／「確認送出訂單」），並新增《服務條款與退換貨須知》可點擊檢視彈窗（涵蓋客製化製作七天鑑賞期排除、開印前取消全額刷退、瑕疵補印、7-11 取貨證件規範與隱私聲明）。
- **顧客端失敗／未完成重付 (`POST /api/v1/commerce/orders/{order_id}/repay`)**：
  - 後端透過 `_start_gateway_session()` 持久化 `merchant_trade_no` 與重試歷程 `trade_attempts`；`/repay` 嚴格檢查 `X-Order-Token`（或 `ADMIN_TOKEN`）與尚未入帳（已入帳回 `409 Conflict`），重新產生不重複的 `MerchantTradeNo`。
  - [`OrderView.vue`](../cloudprint-frontend/src/views/OrderView.vue) 於 `pending_payment` 與 `payment_failed` 畫面提供「前往／重新前往綠界信用卡付款」操作。
- **Webhook 驗章、舊單號隔離與補查反查 ([`router.py`](../cloudprint-backend/app/commerce/router.py))**：
  - 抽取共用 `apply_verified_payment_result()`，確保金額不足 (`400 "0|Amount Mismatch"`)、冪等重覆付款、與舊重試單號遲到失敗回調不覆蓋最新重試工作階段；若綠界回調缺少 `CustomField1`，改以 `MerchantTradeNo`／`trade_attempts` 自動反查訂單。
- **管理後台主動對帳 (`POST /api/v1/admin/orders/{order_id}/sync-payment`)**：
  - [`base.py`](../cloudprint-backend/app/commerce/base.py)、[`ecpay.py`](../cloudprint-backend/app/commerce/providers/ecpay.py) 與 [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) 實作綠界 `QueryTradeInfo/V5` 主動查單與 SHA256 `CheckMacValue` 驗證；[`AdminView.vue`](../cloudprint-frontend/src/views/AdminView.vue) 提供「↻ 查詢綠界狀態」按鈕（採管理員按需手動觸發，避免自動輪詢引發綠界端 HTTP 403 限流）。
- **Worker D1 背景狀態同步與 OCI Dev 環境網址傳遞**：
  - [`worker.js`](../cloudprint-frontend/worker.js) 與 [`orders.js`](../cloudprint-frontend/worker/orders.js) 在查詢訂單獲得主後端最新狀態後透過 `runBackground(ctx, ...)` 背景更新 D1 `orders.status`。
  - [`docker-compose.yml`](../cloudprint-backend/docker-compose.yml) 與 [`deploy-oci.yml`](../.github/workflows/deploy-oci.yml) 補齊 `PUBLIC_FRONTEND_URL`／`PUBLIC_BACKEND_URL` 傳遞至 `dev` 與正式環境容器。
- **自動化測試強化 ([`test_smoke.py`](../cloudprint-backend/tests/test_smoke.py))**：新增 `TestECPayCreditFlow` 整合測試，驗證 SHA256 `CheckMacValue` UTF-8 簽章、結帳、`/repay` 權限與重付單號遞增、Webhook 簽章錯誤／`SimulatePaid` 過濾／金額竄改／舊嘗試失敗隔離／失敗重付後入隊冪等，以及 Mock `QueryTradeInfo/V5` 主動對帳流程（全部 15 項測試通過，前端 `npm run build` 63 modules 建置成功）。

---

## 十二、獨立 Email 通知微服務與縮時攝影自動附檔交付（2026-11-19）

### 1. 獨立郵件與縮時壓縮微服務 (`cloudprint-backend/mailer/`)
- 新增獨立容器服務 [`mailer/main.py`](../cloudprint-backend/mailer/main.py)、[`mailer/Dockerfile`](../cloudprint-backend/mailer/Dockerfile)（內建 `ffmpeg` 與非 root `uid 10001`）、[`mailer/docker-compose.yml`](../cloudprint-backend/mailer/docker-compose.yml)、[`mailer/.env.mailer.example`](../cloudprint-backend/mailer/.env.mailer.example) 與 [`mailer/README.md`](../cloudprint-backend/mailer/README.md)。
- 支援 **`resend`**（HTTPS API，含暫時性錯誤指數退避重試）、**`smtp`**（STARTTLS 587 / SSL 465）與 **`mock`** 三種可插拔發信驅動，所有 `/send/*` 端點受 `Authorization: Bearer <MAILER_API_KEY>` 保護，且對 HTML 樣板全面 `html.escape` 並防範 Email Header Injection。
- 收到完工縮時 `.mp4` 時自動檢查容量上限（預設 `MAILER_MAX_ATTACHMENT_MB=8`）：超標時透過 `ffmpeg` 自動兩階段壓縮（1280p → 854p H.264 `+faststart`）後以附件寄出；寄送完成（或失敗）均於 `finally` 立即清除 `/tmp/mailer_jobs/<job_id>` 暫存，不額外佔用 R2 或本機空間。
- 更新 [`docker-compose.yml`](../cloudprint-backend/docker-compose.yml) 加入 `mailer` 服務（`profiles: ["full", "mailer"]`、掛入 `cloudprint-edge` 內網供 `prod` 與 `dev` 共用），並將 `.env.mailer` 加入 [`.gitignore`](../cloudprint-backend/.gitignore)。

### 2. 主後端通知派送與 `moonraker-timelapse` 整合
- [`moonraker.py`](../cloudprint-backend/app/services/printer/moonraker.py) 新增 `list_timelapse_files()`（`GET /server/files/list?root=timelapse`）、`download_timelapse()`（串流寫入與上限保護）與選用 `delete_timelapse()`。
- [`notifications/mailer.py`](../cloudprint-backend/app/services/notifications/mailer.py) 實作冪等非同步通知服務（以訂單 `notifications` 欄位＋記憶體 `_inflight` 集合防止重複寄信；未設 `MAILER_URL` 靜默略過）：
  - 訂單進入 `queued`（[`commerce/router.py`](../cloudprint-backend/app/commerce/router.py)、[`admin.py`](../cloudprint-backend/app/api/v1/admin.py)、[`dispatcher.py`](../cloudprint-backend/app/services/printer/dispatcher.py)）時寄出「訂單確認信」（附 `#token=` 專屬追蹤連結）。
  - 訂單進入 `completed`（[`main.py`](../cloudprint-backend/app/main.py) 與 [`orders.py`](../cloudprint-backend/app/api/v1/orders.py)）時於背景輪詢等待 `moonraker-timelapse` 轉檔完成並確認檔案大小穩定後串流下載、呼叫 `cloudprint-mailer` 壓縮夾帶寄出並立刻清除暫存；若印表機未裝外掛或逾時則降級照常寄出完工信。
- [`admin.py`](../cloudprint-backend/app/api/v1/admin.py) 新增 `POST /api/v1/admin/notifications/test` 與 `POST /api/v1/admin/orders/{order_id}/resend-email`；[`store.py`](../cloudprint-backend/app/services/orders/store.py) 公開脫敏移除 `notifications`；[`AdminSettingsTab.vue`](../cloudprint-frontend/src/components/admin/AdminSettingsTab.vue) 顯示 Email 微服務連線狀態。
- **自動化測試與建置驗證**：新增 [`tests/test_mailer.py`](../cloudprint-backend/tests/test_mailer.py)，執行 `tests/test_smoke.py` + `tests/test_mailer.py` 全部 22 項測試通過（`Ran 22 tests in 0.275s OK`），前端 `npm run build` 建置成功。

---

## 十三、多色 `.3mf` 切片、多印表機驅動抽象、`.env` 瘦身與 Partner 內部整合介面（2026-11-19）

### 1. 多色 `.3mf` 保留切片與寬容 G-code 安全掃描 (`d37d145`)
- [`orca/main.py`](../cloudprint-backend/orca/main.py)：新增 `preserve_3mf` 參數（保留原始 `.3mf` 塗色與多物件相對座標、略過 `--arrange 1`、附加 `--allow-newer-file`），新增 `_validate_safe_3mf_zip()` 防 Zip Slip / symlink / 超限 / `post_process` 腳本注入，並於 `SliceResponse` 回傳各槽耗材克重 `per_slot_weights_g`。
- [`gcode_metadata.py`](../cloudprint-backend/app/services/slicing/gcode_metadata.py)：尾端讀取緩衝自 5 KB 擴充至 32 KB，優先解析 `total filament used [g]` 並支援逗號分隔多槽耗材加總。
- [`gcode_utils.py`](../cloudprint-backend/app/services/slicing/gcode_utils.py)：改採「危險指令黑名單 + 物理溫限（噴頭 300°C / 熱床 115°C）」，相容多色 AMS `T0`–`T3` 換料與各機型擴充巨集。

### 2. 多印表機驅動抽象層 (`PrinterDriver` / `PrinterRegistry`) 與 `.env` 瘦身
- 新增 [`base.py`](../cloudprint-backend/app/services/printer/base.py)、[`drivers.py`](../cloudprint-backend/app/services/printer/drivers.py) 與 [`registry.py`](../cloudprint-backend/app/services/printer/registry.py)，以 `PrinterDriver` 介面、`PrinterCapabilities` 能力宣告與 `printer_id` 單一事實來源取代單機假設；實作 `MoonrakerPrinterDriver` 與 `ManualArtifactDriver`（並預留 `driver_options` 供日後擴充 `BambuLanPrinterDriver`）。
- [`runtime_config.py`](../cloudprint-backend/app/services/core/runtime_config.py)、[`config.py`](../cloudprint-backend/app/config.py)、[`.env.example`](../cloudprint-backend/.env.example) 與 [`docker-compose.yml`](../cloudprint-backend/docker-compose.yml)：完全移除 `.env` 單機 `MOONRAKER_HOST` / `WEBCAM_*` 欄位與全域單機單例（`moonraker` / `camera_broadcaster` / `telemetry_broadcaster`），所有機台 IP、Webcam URL、鏡頭翻轉、綁定 `.3mf` Profile 一律由 `/admin` 持久化寫入 `data/runtime_config.json`（權限 `0600`）並熱重載；單機憑證支援共用 `.env` 全域認證或唯寫遮罩儲存，並內建 `validate_printer_url()` 防範 SSRF（阻擋 `169.254.0.0/16` Metadata / link-local / 非 HTTP 協定）。
- 同步更新 Cloudflare D1 [`schema.sql`](../cloudprint-frontend/schema.sql)、[`worker/proxy.js`](../cloudprint-frontend/worker/proxy.js) 與 [`worker/orders.js`](../cloudprint-frontend/worker/orders.js)：`orders` 資料表新增 `printer_id` 欄位與 `idx_orders_printer` 索引，於結帳、派工、改派機台、手動標記狀態與查單時同步寫入；並一併清理管理後台過時單機 `data.printer` 與賣貨便舊欄位顯示。
- 全面重構 [`dispatcher.py`](../cloudprint-backend/app/services/printer/dispatcher.py)、[`main.py`](../cloudprint-backend/app/main.py)、[`orders.py`](../cloudprint-backend/app/api/v1/orders.py)、[`printer.py`](../cloudprint-backend/app/api/v1/printer.py)、[`camera.py`](../cloudprint-backend/app/services/printer/camera.py)、[`camera_auth.py`](../cloudprint-backend/app/services/printer/camera_auth.py) 與 [`notifications/mailer.py`](../cloudprint-backend/app/services/notifications/mailer.py)：多台機台具備獨立 `MoonrakerClient`、派工鎖、遙測／攝影機廣播器與綁定 `printer_id` 之一次性 Ticket；急停／取消僅影響目標機台訂單；完工縮時抓取依 `capabilities.supports_timelapse` 決定。

### 3. 外部品牌 Partner 內部整合閘道 (`/api/v1/internal/partner/*`) 與 `/admin` 多機台介面
- 新增 [`partner.py`](../cloudprint-backend/app/api/v1/partner.py) 並搭配 [`commerce/router.py`](../cloudprint-backend/app/commerce/router.py) 與 [`store.py`](../cloudprint-backend/app/services/orders/store.py)：提供 12 碼 `ExtraData` 跨網域 7-11 電子地圖選店、冪等建單（含 `data/fulfillment/{id}.3mf` 儲存與 24h／刪單清理、`tracking_url` 防開放重導向白名單）、重付 `/repay`、查單與 HMAC-SHA256 狀態回呼（3 次重試）；[`worker.js`](../cloudprint-frontend/worker.js) 於公網邊緣直接封鎖 `/api/v1/internal/*` 回 `404`。
- 前端新增 [`AdminPrintersTab.vue`](../cloudprint-frontend/src/components/admin/AdminPrintersTab.vue) 並全面升級 [`AdminView.vue`](../cloudprint-frontend/src/views/AdminView.vue)、[`AdminCameraModal.vue`](../cloudprint-frontend/src/components/admin/AdminCameraModal.vue) 與 [`LiveStream.vue`](../cloudprint-frontend/src/components/LiveStream.vue)：支援多機台頂部切換、能力驅動控制列、機台 CRUD 與儲存前連線測試、訂單依機台篩選與手動改派 (`assign-printer`)、`.3mf` Bearer 下載與手動履約狀態標記。
- **自動化測試與建置驗證**：新增 [`tests/test_partner.py`](../cloudprint-backend/tests/test_partner.py) 與 [`tests/test_printers_fleet.py`](../cloudprint-backend/tests/test_printers_fleet.py)，全後端 **29 / 29 項測試通過**（`Ran 29 tests in 0.531s OK`），前端 `npm run build` 64 modules 與 `node --check worker.js` 均通過。

---

## 十四、正式金流防呆、手機版 7-11 電子地圖與縮時 R2 連結重構（2026-11-20）

### 1. 行動版 7-11 電子地圖與正式綠界 Fail-Closed 加固 (`1ceef44`)
- [`ecpay.py`](../cloudprint-backend/app/commerce/providers/ecpay.py)、[`base.py`](../cloudprint-backend/app/commerce/base.py)、[`router.py`](../cloudprint-backend/app/commerce/router.py) 與 [`partner.py`](../cloudprint-backend/app/api/v1/partner.py)：正式模式 (`ecpay_test_mode=False`) 缺少金鑰改採 Fail-Closed 回 `503` 絕不靜默退回測試站；Webhook 補上明確 `MerchantID` 比對、`ItemName` 敏感符號淨化與 NT$0/最低刷卡額防呆；電子地圖支援 `device=0|1`（電腦版／行動版）與回呼 URL Hash `#cvs_store=` 跨網域備援。
- [`StoreSelector.vue`](../cloudprint-frontend/src/components/StoreSelector.vue)、[`CheckoutForm.vue`](../cloudprint-frontend/src/components/CheckoutForm.vue) 與 [`CheckoutView.vue`](../cloudprint-frontend/src/views/CheckoutView.vue)：手機端自動送 `device="1"` 並支援同頁跳轉與表單草稿還原、驗證 `postMessage` 來源、鎖定送出中按鈕防連點、測試模式顯示警示橫幅，並修正條款彈窗客服信箱欄位與退換貨天數口徑一致。
- 新增外掛品牌整合專書 [`docs/PARTNER_INTEGRATION.md`](./PARTNER_INTEGRATION.md) 並更新 [`docs/README.md`](./README.md)。

### 2. 縮時影片改存 Cloudflare R2 寄送高畫質連結（移除 `ffmpeg` 與大附件壓縮）
- 新增 [`r2_storage.py`](../cloudprint-backend/app/services/core/r2_storage.py)：以純標準庫 AWS SigV4 + `httpx` 串流上傳完工縮時 `.mp4` 至 Cloudflare R2 `timelapses/{order_id}_{96bit_token}.mp4`（零 `boto3` 依賴，搭配 R2 30 天 Lifecycle Rule 自動過期清理）。
- 全面簡化 [`mailer/main.py`](../cloudprint-backend/mailer/main.py)、[`mailer/Dockerfile`](../cloudprint-backend/mailer/Dockerfile) 與 [`mailer/requirements.txt`](../cloudprint-backend/mailer/requirements.txt)：移除 `ffmpeg`、multipart 上傳、暫存目錄與 Base64 附檔邏輯，全端點統一為純 JSON、寄送數 KB 輕量信件（同時開箱相容 Resend 與 Oracle OCI Email Delivery 預設 2 MB 上限）。
- [`notifications/mailer.py`](../cloudprint-backend/app/services/notifications/mailer.py) 改為抓取縮時 → 上傳 R2 → 持久化 `order.timelapse_url`（補寄信自動重用不重傳）→ 寄送含高畫質觀看／下載按鈕之完工信；[`OrderView.vue`](../cloudprint-frontend/src/views/OrderView.vue) 新增原生 `<video>` 縮時播放器與下載按鈕；[`worker/r2Assets.js`](../cloudprint-frontend/worker/r2Assets.js) 與 [`worker.js`](../cloudprint-frontend/worker.js) 新增支援 HTTP Range (`206`) 的 `/api/v1/timelapses/:filename` 邊緣串流端點。

---

## 十五、Bambu Lab 橋接、材質優先自動派工、雙語 RWD、營運通知與離線機台解耦（2026-12）

### 1. Bambu Lab A1 Mini LAN Bridge (`bambu-bridge/` + `BambuBridgePrinterDriver`)
- 新增居家 RPi Zero 2 W 獨立橋接服務 [`bambu-bridge/`](../bambu-bridge/)（以 `uv` 管理，支援 MQTTS 8883、Implicit FTPS 990 跳過 `conn.unwrap()` 避免 30s 逾時、Port 6000 鏡頭、`.gcode` 串流打包 `.gcode.3mf` 與 AMS 多槽選色），後端新增 [`bambu_bridge.py`](../cloudprint-backend/app/services/printer/bambu_bridge.py) 並於 `/admin` 支援多台 Bambu 動態參數唯寫遮罩設定。
- 強化 Bambu 實機穩定度：預設關閉熱床調平與流量校準、精準區分開印前預熱 (`is_preparing` / `stg_cur` / `layer_num`) 與第 1 層正式列印、同檔名重印防殘留 `FINISH` 誤判完工 (`seen_on_printer` + `start_print()` 清除快取)，以及將溫和終止產生的韌體 `FAILED` 映射為 `cancelled`（不卡死後續調度並保留真硬體故障的 `error` 保護）。

### 2. 材質優先自動選機、切片與機台電源解耦
- 新增 [`selector.py`](../cloudprint-backend/app/services/printer/selector.py) 與 [`MaterialSelector.vue`](../cloudprint-frontend/src/components/MaterialSelector.vue)：前台隱藏機台型號改為材質／顏色優先選取與即時空閒摘要，後端依「成型尺寸相容 → 閒置優先 → 排隊最少 → 已放行優先 → 體積貼合」自動選機；支援單機一次性「下一單自動開印放行 (`auto-dispatch-next`)」與原始方向抗旋轉 (`--align-to-y-axis=0 --allow-rotations=0`)。
- **離線機台靜默與解耦 (`45270a1`)**：Moonraker 與 Bambu Bridge 遇到關機 `502/503/504`／連線失敗時僅於狀態切換記 1 筆 `INFO`（不刷 `ERROR`），背景同步於離線閒置時自動降頻至每 60 秒探測，切片與接單完全不受機台電源影響。

### 3. 顧客體驗、金流擴展、雙語介面與工坊營運工具
- **金流與物流**：支援綠界 ATM 虛擬帳號與超商代碼取號回呼 (`/payment-info/{provider}` + 繳費通知信)、驗證式合併未出貨訂單免運 (`/combine/validate`)、出貨前更正取件門市 (`PUT /orders/{id}/shipping`) 與管理員標記出貨／重印 (`/ship`, `/reprint`)。
- **互動與客服**：保留原始上傳模型 (`data/source_models/` + `GET /admin/orders/{id}/source-model`)、新增完工成品回饋 (`/orders/{id}/feedback`，無星等)、聯絡我們表單 (`/api/v1/contact` + Honeypot + LINE 官方帳號連結)、Printables 標題官網連結與空網址「前往網站」按鈕。
- **攝影機隱私與控制**：顧客完工觀看窗收斂至 **1 分鐘**（同機開印新單即斷舊連線），並新增單機「暫停／恢復顧客端即時鏡頭串流 (`camera-pause`)」開關（管理員仍可即時監看）。
- **通知、統計與國際化**：新增獨立 Telegram Bot 即時營運推播 ([`telegram.py`](../cloudprint-backend/app/services/notifications/telegram.py))、管理員新單通知信、全站切片使用統計 ([`stats.py`](../cloudprint-backend/app/services/slicing/stats.py) + `AdminStatsTab.vue` + Worker 邊緣上報)，以及完整 `zh-TW`/`en` 雙語介面、RWD 行動版修正與 Worker 無快取 HTML 防呆（全套後端單元測試 **77/77 通過**）。

---

*最後更新：2026-12-20*
*CloudPrint Project — Development Changelog & Security Audit Tracker*
