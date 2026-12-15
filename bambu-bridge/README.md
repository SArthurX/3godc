# bambu-bridge — Bambu Lab 居家區網橋接閘道

輕量級 Python FastAPI 橋接服務，專為居家閘道（Raspberry Pi Zero 2 W 或同機 Docker 環境）設計：
將 Bambu Lab LAN Only + Developer Mode 的 **MQTTS (8883)**、**Implicit FTPS (990)** 與 **Port 6000 鏡頭** 轉成標準 HTTP API，透過既有 Cloudflare Tunnel 讓雲端 OCI 後端全自動控制。

> **免寫死 `.env`**：每台 Bambu 的區網 IP、Serial 與 8 碼 Access Code 統一在 CloudPrint 後台 `/admin → 印表機群組管理` 填寫（支援動態多台 Bambu 機台，Access Code 採唯寫遮罩保存）。

---

## 1. 印表機端前置設定（Bambu A1 Mini）
1. 在機台觸控螢幕進入 **設定 → 區域網路模式 (LAN Only Mode)** 並開啟。
2. 開啟 **開發者模式 (Developer Mode)**（允許區網 MQTT 遠端開印與暫停控制）。
3. 記下螢幕上的 **IP 位址**、**機台序號 (Serial)** 與 **8 碼存取碼 (Access Code)**，稍後直接填進 `/admin` 即可。

---

## 2. Docker Compose 一鍵部署（推薦）

### 情境 A：在 RPi Zero 2 W 單獨跑（或連同家裡 `cloudflared` 一起管）
```bash
cd bambu-bridge
cp .env.example .env

# 僅啟動 bambu-bridge（若機器上已有其他 cloudflared）
docker compose up -d --build

# 或連同家裡 cloudflared 一起由同一份 Docker Compose 管理（先在 .env 填入 CF_TUNNEL_TOKEN）
docker compose --profile tunnel up -d --build
```
驗證啟動狀態：
```bash
curl http://127.0.0.1:8090/health
```

### 情境 B：與 `cloudprint-backend` 同機部署（一份 Docker Compose 管全部）
在 `cloudprint-backend/` 目錄啟動時加上 `--profile bambu` 即可一起管理：
```bash
cd cloudprint-backend
docker compose --profile full --profile bambu up -d --build
```
（同機內網時，`/admin` 的 Bambu Bridge 網址直接填 `http://bambu-bridge:8090` 即可，免繞外網！）

---

## 3. Cloudflare Tunnel 設定（跨網連線時）
在 Cloudflare Zero Trust → Tunnels → 你的家裡 Tunnel 新增一筆 Public Hostname：
- **Subdomain**：`bambu`（例如 `bambu.quantumiceball.com`）
- **Service**：`HTTP` → `127.0.0.1:8090`
- 建議套用與 `moonraker.quantumiceball.com` 相同的 **Zero Trust Service Token** Access Policy。

---

## 4. 在 CloudPrint `/admin` 新增 Bambu 機台
1. 進入 **3MF 設定檔與材質** → 上傳一份從 OrcaSlicer 匯出的 A1 Mini 單色 `.3mf` 設定檔。
2. 進入 **印表機群組管理** → 點 **`+ 新增 Bambu 機台`**，填入：
   - **Bambu Bridge 網址**：`https://bambu.quantumiceball.com`（同機 Docker 則填 `http://bambu-bridge:8090`）
   - **Bambu 區網 IP**：例 `192.168.0.180`
   - **機台序號 (Serial)**：機台螢幕上的序號
   - **8 碼存取碼 (Access Code)**：機台螢幕上的 8 碼存取碼
   - **對外顯示線材名稱（選填）**：想讓客人看到的乾淨材質名稱
   - 勾選剛上傳的 A1 Mini `.3mf` 設定檔 → 按 **測試連線** → 儲存完成！
