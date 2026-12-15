# bambu-bridge — Bambu Lab 居家區網橋接閘道

輕量級 Python FastAPI 橋接服務（使用 `uv` 管理版本與相依套件），負責在**居家區網**直連 Bambu Lab (LAN Only + Developer Mode) 的 **MQTTS (8883)**、**Implicit FTPS (990)** 與 **Port 6000 鏡頭**，對外只開一個標準 HTTP 端點 (`:8090`) 給既有 `cloudflared` 轉發至 CloudPrint 後端。

> **免寫死 `.env`**：每台 Bambu 的區網 IP、Serial 與 8 碼 Access Code 統一在 CloudPrint 後台 `/admin → 印表機群組管理` 填寫（支援動態多台 Bambu 機台，Access Code 採唯寫遮罩保存）。

---

## 1. 印表機端前置設定（Bambu A1 Mini）
1. 在機台觸控螢幕開啟 **區域網路模式 (LAN Only Mode)** 與 **開發者模式 (Developer Mode)**。
2. 記下螢幕上的 **IP 位址**、**機台序號 (Serial)** 與 **8 碼存取碼 (Access Code)**。

---

## 2. 在家裡 RPi Zero 2 W 用 `uv` 直接啟動（推薦，最省記憶體）

### 2.1 安裝 `uv`（若尚未安裝）
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.local/bin/env
```

### 2.2 同步鎖定版本並前台測試
```bash
cd ~/3godc/bambu-bridge
uv sync --frozen
uv run --frozen uvicorn main:app --host 127.0.0.1 --port 8090 --workers 1
```
另開終端驗證健康檢查與機台連線：
```bash
curl http://127.0.0.1:8090/health
```

### 2.3 設為 `systemd` 開機自動常駐
範本檔位於 `bambu-bridge.service.example`（請依實際使用者名稱與路徑確認 `User`、`WorkingDirectory`、`ExecStart`）：
```bash
sudo cp bambu-bridge.service.example /etc/systemd/system/bambu-bridge.service
sudo systemctl daemon-reload
sudo systemctl enable --now bambu-bridge
sudo systemctl status bambu-bridge
```

> **若偏好 Docker Compose**：本目錄亦提供 `docker-compose.yml`（同樣使用 `uv sync --frozen` 建置）：
> ```bash
> cd bambu-bridge && docker compose up -d --build
> ```

---

## 3. 在既有的 Cloudflare Tunnel 新增一筆路由
不用重裝或動到原本獨立執行的 `cloudflared`，只要在 Cloudflare Zero Trust 後台幫家裡那條 Tunnel 加一筆 Public Hostname：
- **Subdomain**：`bambu`（`bambu.quantumiceball.com`）
- **Service**：`HTTP` → `127.0.0.1:8090`
- 套用與 `moonraker.quantumiceball.com` 相同的 **Zero Trust Service Token** Access Policy。

---

## 4. 在 CloudPrint `/admin` 新增 Bambu 機台
1. **3MF 設定檔與材質** → 上傳 OrcaSlicer 匯出的 A1 Mini 單色 `.3mf`。
2. **印表機群組管理** → 點 **`+ 新增 Bambu 機台 (Bridge)`**，填入：
   - **Bambu Bridge 網址**：`https://bambu.quantumiceball.com`
   - **Bambu 區網 IP**、**機台序號 (Serial)**、**8 碼存取碼 (Access Code)**
   - **對外顯示線材名稱（選填）**
   - 勾選剛上傳的 A1 Mini `.3mf` → 按 **測試連線** → 儲存！
