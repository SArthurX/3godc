# CloudPrint Mailer Microservice（獨立郵件通知與縮時攝影壓縮微服務）

與 [`../orca`](../orca) 採用相同微服務架構，專門負責：
1. **訂單確認信 (`POST /send/order-confirmed`)**：當訂單付款成功（或免付款下單／管理員放行）進入 `queued` 狀態時，自動寄送含專屬追蹤頁連結 (`#token=...`) 的訂單確認信。
2. **列印完工與縮時攝影通知 (`POST /send/order-completed`)**：當印表機偵測到 `completed` 時，主後端會自動等待 `moonraker-timelapse` 轉檔完成、下載 `.mp4` 並傳送至此服務；若原檔超過郵件附件上限（預設 `8 MB`），本服務自動使用 `ffmpeg` 壓縮成高相容性 H.264 MP4 作為附件寄出，**寄完立即清除暫存檔，不佔用 R2 或本機磁碟**。
3. **三種可插拔發信驅動 (`MAILER_PROVIDER`)**：
   - `resend`（**推薦**）：走 HTTPS API，完全不受 Oracle Cloud (OCI) 封鎖對外 SMTP Port 25 影響，設定 SPF/DKIM 送達率高。
   - `smtp`：通用標準 SMTP（STARTTLS `587` / SSL `465`），支援 Gmail 應用程式密碼、企業信箱與自架郵件伺服器。
   - `mock`：開發測試模式，僅印出遮罩後的寄信摘要 log，不實際發信。

---

## 快速設定（OCI 整合模式：`prod` + `dev` 共用同一 `cloudprint-mailer` 容器）

### 1. 在正式機目錄建立 `.env.mailer`

```bash
cd ~/3godc/cloudprint-backend
cp mailer/.env.mailer.example .env.mailer
```

產生一把隨機 `MAILER_API_KEY`（例如 `openssl rand -hex 32`）並填入 `.env.mailer`：

```dotenv
MAILER_API_KEY=<同一把隨機金鑰>
MAILER_PROVIDER=resend          # 或 smtp / mock
MAILER_FROM_NAME=你的品牌名稱
MAILER_FROM_EMAIL=noreply@your-domain.com
MAILER_REPLY_TO=support@your-domain.com

# 若使用 Resend：
RESEND_API_KEY=re_xxxxxxxxxxxxx

# 若使用 Gmail SMTP（需先在 Google 帳號開啟 2FA 並建立 16 碼應用程式密碼）：
# SMTP_HOST=smtp.gmail.com
# SMTP_PORT=587
# SMTP_USER=your@gmail.com
# SMTP_PASSWORD=xxxx xxxx xxxx xxxx
# SMTP_USE_TLS=true

MAILER_MAX_ATTACHMENT_MB=8
```

### 2. 在主後端 `.env` 開啟連線（正式機與測試站可共用）

在 `~/3godc/cloudprint-backend/.env`（正式機）與 `~/3godc-dev/cloudprint-backend/.env`（測試站）補上：

```dotenv
MAILER_URL=http://cloudprint-mailer:8000
MAILER_API_KEY=<與 .env.mailer 相同的金鑰>
MAILER_BRAND_NAME=你的品牌名稱
TIMELAPSE_ENABLED=true
TIMELAPSE_WAIT_TIMEOUT_SEC=90
TIMELAPSE_DELETE_AFTER_SEND=false
```

### 3. 啟動與驗證

- **正式機全包模式（會同時啟動 `orca-slicer`、`cloudprint-backend`、`cloudprint-mailer`、`cloudprint-tunnel`）**：
  ```bash
  cd ~/3godc/cloudprint-backend
  docker compose --profile full up -d --build
  ```
- **只單獨啟動 `cloudprint-mailer`**：
  ```bash
  cd ~/3godc/cloudprint-backend
  docker compose --profile mailer up -d --build mailer
  ```
- **檢查健康狀態與 `ffmpeg` 就緒狀態**：
  ```bash
  docker exec cloudprint-mailer curl -fsS http://localhost:8000/health
  ```
- **透過主後端管理 API 寄一封測試信**：
  ```bash
  curl -X POST https://your-api-domain/api/v1/admin/notifications/test \
    -H "Authorization: Bearer <ADMIN_TOKEN>" \
    -H "Content-Type: application/json" \
    -d '{"to_email": "you@example.com"}'
  ```

---

## 印表機端 `moonraker-timelapse` 需求

本功能透過 Moonraker 標準檔案 API 讀取縮時影片：
- 查詢清單：`GET /server/files/list?root=timelapse`
- 下載檔案：`GET /server/files/timelapse/<filename>.mp4`

請確認印表機的 `moonraker.conf` 已啟用 `[timelapse]` 且輸出格式為 `.mp4`。
若某台印表機未安裝 `moonraker-timelapse`（Moonraker 回傳 `400`/`404`）或轉檔逾時，主後端會自動降級為純文字／HTML 完工通知信，不會阻斷或延誤顧客收信。

---

## API 端點摘要（全數需要 `Authorization: Bearer <MAILER_API_KEY>`）

| Method | Path | 說明 |
| :--- | :--- | :--- |
| `GET` | `/health` | 健康檢查（回傳 `provider`、`provider_configured`、`ffmpeg_available`、`max_attachment_mb`） |
| `POST` | `/send/order-confirmed` | 寄送訂單確認信（JSON `OrderEmailPayload`） |
| `POST` | `/send/order-completed` | 寄送完工通知信（`multipart/form-data`: `payload` JSON + 選填 `timelapse` `.mp4` 檔案） |
| `POST` | `/send/test` | 寄送測試信驗證驅動設定 |

