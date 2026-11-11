# CloudPrint 樹莓派 CI/CD 自動部署與 systemd 服務設定

本目錄提供樹莓派（Raspberry Pi）上的自動部署腳本與 systemd 服務設定檔。

---

## 1. 核心觀念：由 root 擁有 systemd 服務設定檔（防範本地提權）

**切勿使用 `ln -sf` 軟連結指向 `rpi` 可寫的倉庫目錄！**

應使用 `install` 將服務設定檔複製為 `root:root` 擁有且僅 root 可寫的檔案：
```bash
sudo rm -f /etc/systemd/system/cloudprint-backend.service /etc/systemd/system/webhook.service
sudo install -o root -g root -m 644 /home/rpi/3godc/cloudprint-backend/ci/cloudprint-backend.service /etc/systemd/system/
sudo install -o root -g root -m 644 /home/rpi/3godc/cloudprint-backend/ci/webhook.service /etc/systemd/system/
sudo systemctl daemon-reload
```
若之後有修改 `ci/*.service`，請透過 SSH 手動執行上述 `install` 與 `daemon-reload`。

> ⚠️ **注意**：`deploy.sh` 腳本由 `webhook.service` 觸發，因此腳本內優先重啟 `cloudprint-backend`。

---

## 2. 樹莓派一次性初始化設定

在樹莓派上執行以下設定，允許自動化腳本免密碼重啟服務：

### (1) 開放窄化免密碼 sudo 權限（僅限 restart 指定服務，不包含 daemon-reload）
```bash
echo "rpi ALL=(ALL) NOPASSWD: /bin/systemctl restart cloudprint-backend.service, /usr/bin/systemctl restart cloudprint-backend.service, /bin/systemctl restart webhook.service, /usr/bin/systemctl restart webhook.service" | sudo tee /etc/sudoers.d/cloudprint-deploy
sudo chmod 440 /etc/sudoers.d/cloudprint-deploy
```

### (2) 一次性安裝 unit 檔與啟用服務
```bash
sudo rm -f /etc/systemd/system/cloudprint-backend.service /etc/systemd/system/webhook.service
sudo install -o root -g root -m 644 /home/rpi/3godc/cloudprint-backend/ci/cloudprint-backend.service /etc/systemd/system/
sudo install -o root -g root -m 644 /home/rpi/3godc/cloudprint-backend/ci/webhook.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable cloudprint-backend.service webhook.service
cd /home/rpi/3godc/cloudprint-backend
bash ci/deploy.sh
```

---

## 3. GitHub 倉庫 Webhook 設定

進入 GitHub 專案 `Settings` -> `Webhooks` -> `Add webhook`：
* **Payload URL**: `https://webhook.quantumiceball.com/hooks/redeploy`
* **Content type**: `application/json`
* **Secret**: 設定一組高強度的密碼（並同步寫入樹莓派 `cloudprint-backend/.env` 的 `GITHUB_WEBHOOK_SECRET`）
* **Which events would you like to trigger this webhook?**: `Just the push event`
* 點擊 **Add webhook**

> 🛡️ **資安防禦說明**：`hooks.json` 已啟用 `payload-hmac-sha256` 簽章校驗與 `refs/heads/main` 分支檢查。任何未攜帶正確 `X-Hub-Signature-256` 簽章或非 main 分支的請求都會被 `webhook` 服務直接丟棄拒絕，杜絕公網任意觸發重啟攻擊。
