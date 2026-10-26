# CloudPrint 樹莓派 CI/CD 自動部署與 Cloudflare Tunnel 設定

本目錄提供樹莓派（Raspberry Pi）上的自動部署腳本與 systemd 服務設定檔。

---

## 1. Cloudflare Named Tunnel 設定 (`~/.cloudflared/config.yml`)

---

## 2. 自動部署服務設定 (Webhook)

### (1) 允許 rpi 免密碼重啟後端服務
執行以下指令，讓 `deploy.sh` 能順利重啟服務：
```bash
echo "rpi ALL=(ALL) NOPASSWD: /bin/systemctl restart cloudprint-backend.service" | sudo tee /etc/sudoers.d/cloudprint-deploy
```

### (2) 安裝 systemd 服務
```bash
# 複製服務設定檔
sudo cp /home/rpi/3godc/cloudprint-backend/ci/cloudprint-backend.service /etc/systemd/system/
sudo cp /home/rpi/3godc/cloudprint-backend/ci/webhook.service /etc/systemd/system/

# 重新載入並啟用服務
sudo systemctl daemon-reload
sudo systemctl enable --now cloudprint-backend.service
sudo systemctl enable --now webhook.service
```

---

## 3. GitHub 倉庫 Webhook 設定

進入 GitHub 專案 `Settings` -> `Webhooks` -> `Add webhook`：
* **Payload URL**: `https://webhook.quantumiceball.com/hooks/redeploy`
* **Content type**: `application/json`
* **Which events would you like to trigger this webhook?**: `Just the push event`
* 點擊 **Add webhook**
