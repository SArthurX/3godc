# Bambu Bridge 居家閘道服務 (`bambu-bridge`)

專為 **Raspberry Pi Zero 2 W**（記憶體佔用 ≤ 30MB）設計的輕量級 Python 3.12 FastAPI 閘道，負責在居家區網內直接與 **Bambu Lab A1 Mini（LAN Only + Developer Mode）** 通訊，並透過既有的 **Cloudflare Tunnel** 提供給雲端 CloudPrint 後端呼叫。

## 功能一覽

- **MQTT 遙測與控制 (`8883/TLS`)**：即時追蹤噴嘴／熱床溫度、進度百分比、層數、剩餘時間，支援開印 (`project_file`)、暫停、繼續、取消。
- **自動 `.gcode` → `.gcode.3mf` 打包**：純標準庫即時封裝 `Metadata/plate_1.gcode` + MD5；若傳入已是 `.3mf` 則原樣透傳。
- **Implicit FTPS (`990/TLS`, Session Reuse)**：自動上傳至 SD 卡根目錄、清理舊檔，並支援讀取／下載／刪除 `/timelapse` 縮時影片。
- **按需原生攝影機串流 (`6000/TLS`)**：支援單張快照 `/camera/snapshot` 與即時 MJPEG `/camera/stream`，無觀看者時自動中斷連線。

---

## 一、Bambu Lab A1 Mini 端前置設定

1. 在 A1 Mini 觸控螢幕進入 **設定 (Settings) → 區域網路模式 (LAN Only Mode)** 並開啟。
2. 在同一選單開啟 **開發者模式 (Developer Mode)**（最新版韌體若未開啟此項，將拒絕第三方 MQTT 遠端控制指令）。
3. 記下螢幕顯示的三個參數：
   - **IP 位址** (`BAMBU_IP`，建議於家中路由器綁定 DHCP 靜態 IP，例如 `192.168.0.180`)
   - **序號 (Serial Number)** (`BAMBU_SERIAL`)
   - **存取碼 (Access Code)** (`BAMBU_ACCESS_CODE`，8 碼英數)

---

## 二、於 Raspberry Pi Zero 2 W 安裝與啟動

### 方式 A：直接以 Python venv 執行（最省記憶體，約 25~30MB RAM）

```bash
cd ~/3godc/bambu-bridge
cp .env.example .env
nano .env  # 填入 BAMBU_IP / BAMBU_SERIAL / BAMBU_ACCESS_CODE / BRIDGE_API_KEY

python3 -m venv .venv
source .venv/bin/activate
pip install --no-cache-dir -r requirements.txt

# 啟動測試
uvicorn main:app --host 0.0.0.0 --port 8090
```

建議建立 `systemd` 服務常駐開機自啟（`/etc/systemd/system/bambu-bridge.service`）：

```ini
[Unit]
Description=CloudPrint Bambu Bridge Gateway
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=pi
WorkingDirectory=/home/pi/3godc/bambu-bridge
ExecStart=/home/pi/3godc/bambu-bridge/.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8090 --workers 1
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now bambu-bridge
curl http://127.0.0.1:8090/health
```

### 方式 B：Docker Compose

```bash
cd ~/3godc/bambu-bridge
cp .env.example .env
nano .env
docker compose up -d --build
```

---

## 三、設定 Cloudflare Tunnel（`bambu.quantumiceball.com`）

在既有的樹莓派 `cloudflared` 設定中新增一條 Public Hostname：

- **Public Hostname**：`bambu.quantumiceball.com`
- **Service**：`http://127.0.0.1:8090`

若使用 Cloudflare Zero Trust Access Service Token 保護（強烈建議與 `BRIDGE_API_KEY` 雙重防護）：
1. 為 `bambu.quantumiceball.com` 套用既有的 Service Auth Policy。
2. 進入 CloudPrint 管理後台 → **系統設定 → 印表機群組 → 新增列印機**：
   - **驅動類型**：選擇 `Bambu Bridge (bambu_bridge)`
   - **主機位址 (Host)**：`https://bambu.quantumiceball.com`
   - **認證模式**：可選擇獨立認證填入 `BRIDGE_API_KEY`（API Key）與 Cloudflare Service Token，或共用全域認證。
   - 點擊 **測試連線**，確認回報 `connected: true` 與即時噴嘴／熱床溫度即可儲存啟用！

---

## 四、HTTP API 端點摘要

| Method | Path | 說明 |
| --- | --- | --- |
| `GET` | `/health` | 服務健康狀態與 MQTT 連線檢查 |
| `GET` | `/telemetry` | 取得即時溫度、進度、層數與狀態 |
| `POST` | `/print` | Multipart 上傳 `.gcode` / `.3mf` 並 FTPS 上傳 + MQTT 開印 |
| `DELETE` | `/files/{filename}` | 刪除 SD 卡根目錄暫存列印檔 |
| `POST` | `/pause` / `/resume` / `/cancel` | 暫停、繼續、取消列印 |
| `GET` | `/timelapses` | 列出 `/timelapse` 內縮時影片 |
| `GET` / `DELETE` | `/timelapses/{filename}` | 下載或刪除縮時影片 |
| `GET` | `/camera/snapshot` | 擷取單張即時 JPEG 快照 |
| `GET` | `/camera/stream` | 按需 MJPEG 即時影像串流 |
