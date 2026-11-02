# CloudPrint 樹莓派 CI/CD 自動部署與 systemd 服務設定

本目錄提供樹莓派（Raspberry Pi）上的自動部署腳本與 systemd 服務設定檔。

---

## 1. 核心觀念：免每次手動部署的秘訣（軟連結 Symbolic Link）

**不要用 `cp` 複製服務設定檔，而是用 `ln -sf` 建立軟連結！**

將 `/etc/systemd/system/*.service` 軟連結指向本倉庫：
```bash
sudo ln -sf /home/rpi/3godc/cloudprint-backend/ci/cloudprint-backend.service /etc/systemd/system/
sudo ln -sf /home/rpi/3godc/cloudprint-backend/ci/webhook.service /etc/systemd/system/
```
未來只要本機 `git push`：
1. 樹莓派上的 Webhook 自動執行 `deploy.sh`。
2. `git reset --hard` 更新了 `ci/*.service`，因為是軟連結，systemd 的設定檔會**自動同步更新**。
3. `deploy.sh` 會自動執行 `systemctl daemon-reload` 並重啟服務，**完全無需手動複製或 SSH 重啟**！

> ⚠️ **注意**：`deploy.sh` 腳本由 `webhook.service` 觸發，因此腳本內只重啟 `cloudprint-backend`，切勿重啟 `webhook.service` 本身，否則部署進程會被自己殺死。

---

## 2. 樹莓派一次性初始化設定

在樹莓派上執行以下設定，允許自動化腳本免密碼重啟與管理服務：

### (1) 開放窄化免密碼 sudo 權限（嚴格限定特定 systemctl 動作，杜絕任意 mv/ln 提權）
```bash
echo "rpi ALL=(ALL) NOPASSWD: /bin/systemctl daemon-reload, /usr/bin/systemctl daemon-reload, /bin/systemctl restart cloudprint-backend.service, /usr/bin/systemctl restart cloudprint-backend.service, /bin/systemctl restart webhook.service, /usr/bin/systemctl restart webhook.service" | sudo tee /etc/sudoers.d/cloudprint-deploy
```

### (2) 一次性建立軟連結與啟用服務
```bash
sudo ln -sf /home/rpi/3godc/cloudprint-backend/ci/cloudprint-backend.service /etc/systemd/system/
sudo ln -sf /home/rpi/3godc/cloudprint-backend/ci/webhook.service /etc/systemd/system/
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
