# CloudPrint Mailer Microservice（獨立輕量郵件通知微服務）

與 [`../orca`](../orca) 採用相同微服務架構，專門負責寄送數 KB 的純 HTML／純文字交易信件：
1. **訂單確認信 (`POST /send/order-confirmed`)**：當訂單付款成功（或免付款下單／管理員放行）進入 `queued` 狀態時，自動寄送含專屬追蹤頁連結 (`#token=...`) 的訂單確認信。
2. **列印完工通知與 R2 高畫質縮時連結 (`POST /send/order-completed`)**：
   - 當支援縮時的印表機（Moonraker `moonraker-timelapse` 或 Bambu Lab LAN 縮時）完工時，主後端下載 `.mp4` 並直接上傳至 Cloudflare R2 `timelapses/{order_id}_{96bit_token}.mp4`（免 `ffmpeg` 壓縮、保留原畫質，並可搭配 R2 Lifecycle Rule 30 天自動清理）。
   - 完工信以純 JSON 寄送並附上高畫質觀看／下載按鈕，顧客訂單追蹤頁 (`/order/{id}`) 亦自動顯示原生 `<video>` 播放器。
3. **完整營運通知類型**：同步涵蓋 ATM／超商取號通知 (`/send/payment-info`)、管理員新單入帳通知 (`/send/admin-new-order`)、開印通知 (`/send/order-printing`)、出貨通知 (`/send/order-shipped`)、聯絡我們來信轉寄 (`/send/contact-inquiry`) 與顧客成品回饋通知 (`/send/order-feedback`)。
4. **三種可插拔發信驅動 (`MAILER_PROVIDER`)**（均不暴露個人信箱，且因不夾帶大附件完全相容 2 MB 限制）：
   - `resend`：Resend HTTPS API（免費 3,000 封／月，免擔憂主機封鎖 SMTP Port）。
   - `smtp`：通用標準 SMTP（STARTTLS `587` / SSL `465`），完美相容 **Oracle OCI Email Delivery**（免費 3,000 封／月，信件僅數 KB 無須申請調高 2 MB 上限）、企業信箱與自架郵件伺服器。
   - `mock`：開發測試模式，僅印出遮罩後的寄信摘要 log，不實際發信。

---

## 快速設定（OCI 整合模式：`prod` + `dev` 共用同一 `cloudprint-mailer` 容器）

### 1. 建立 `.env.mailer`

```bash
cd ~/3godc/cloudprint-backend
cp mailer/.env.mailer.example .env.mailer
openssl rand -hex 32
```

填入發信驅動（二選一）：
- **Resend**：`MAILER_PROVIDER=resend` + `RESEND_API_KEY` + `MAILER_FROM_EMAIL=noreply@your-domain.com`
- **Oracle OCI Email Delivery**：`MAILER_PROVIDER=smtp` + `SMTP_HOST=smtp.email.<region>.oci.oraclecloud.com` + `SMTP_PORT=587` + `SMTP_USER` / `SMTP_PASSWORD` + `SMTP_USE_TLS=true`
- **隱藏私人客服信箱**：於 Cloudflare 開啟免費 **Email Routing**，設 `support@your-domain.com` 轉寄至私人信箱，並將 `MAILER_REPLY_TO=support@your-domain.com`。

### 2. 在主後端 `.env` 設定 Mailer 與 R2 縮時上傳

```dotenv
MAILER_URL=http://cloudprint-mailer:8000
MAILER_API_KEY=<與 .env.mailer 相同的金鑰>
MAILER_BRAND_NAME=你的品牌名稱
TIMELAPSE_ENABLED=true
TIMELAPSE_WAIT_TIMEOUT_SEC=90
TIMELAPSE_RETENTION_DAYS=30
TIMELAPSE_DELETE_AFTER_SEND=false

# Cloudflare R2 S3 API Token（專用於上傳高畫質縮時至 timelapses/）
R2_ACCOUNT_ID=<你的 Cloudflare Account ID>
R2_ACCESS_KEY_ID=<R2 API Token Access Key ID>
R2_SECRET_ACCESS_KEY=<R2 API Token Secret Access Key>
R2_BUCKET_NAME=cloudprint-assets
```

> **建議在 Cloudflare R2 後台設定 30 天自動清理**：
> 進入 R2 Bucket → **Settings → Object lifecycle rules → Add rule**，Prefix 填 `timelapses/`，勾選 **Delete uploaded objects after 30 days**，即可在 10 GB 免費額度內長期零維護運作。

### 3. 啟動與單獨測試

```bash
# 單獨啟動 mailer 容器
cd ~/3godc/cloudprint-backend
docker compose --profile mailer up -d --build mailer

# 健康檢查
docker exec cloudprint-mailer curl -fsS http://localhost:8000/health

# 直接發送測試信
docker exec cloudprint-mailer curl -sS -X POST http://localhost:8000/send/test \
  -H "Authorization: Bearer <MAILER_API_KEY>" \
  -H "Content-Type: application/json" \
  -d '{"to_email": "you@example.com"}'
```

---

## API 端點摘要（全數需要 `Authorization: Bearer <MAILER_API_KEY>`）

| Method | Path | Body 格式 | 說明 |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | — | 健康檢查（回傳 `provider`、`provider_configured`、`api_key_configured`） |
| `POST` | `/send/payment-info` | JSON (`PaymentInfoEmailPayload`) | 寄送 ATM 虛擬帳號／超商代碼繳費資訊信 |
| `POST` | `/send/order-confirmed` | JSON (`OrderEmailPayload`) | 寄送顧客訂單確認信（附追蹤連結與門市資訊） |
| `POST` | `/send/admin-new-order` | JSON (`AdminNewOrderEmailPayload`) | 寄送工作室管理員新訂單成立提醒信 |
| `POST` | `/send/order-printing` | JSON (`OrderEmailPayload`) | 寄送開印通知信（提示可開啟即時監控畫面） |
| `POST` | `/send/order-completed` | JSON (`OrderEmailPayload`) | 寄送完工通知信（若含 `timelapse_url` 自動渲染高畫質影片按鈕） |
| `POST` | `/send/order-shipped` | JSON (`OrderEmailPayload`) | 寄送已出貨通知信（附物流單號與取件門市） |
| `POST` | `/send/contact-inquiry` | JSON (`ContactInquiryPayload`) | 轉寄「聯絡我們」訪客訊息至工作室客服信箱 |
| `POST` | `/send/order-feedback` | JSON (`OrderFeedbackEmailPayload`) | 轉寄顧客完工回饋／更正資訊至工作室信箱 |
| `POST` | `/send/test` | JSON (`TestEmailRequest`) | 寄送測試信驗證驅動設定 |
| `GET` | `/logs` · `/logs/stream` | Query | 供主後端聚合跨服務系統日誌與 SSE 即時串流 |
| `POST` | `/logs/clear` | — | 清空 `mailer` 記憶體日誌緩衝區 |
