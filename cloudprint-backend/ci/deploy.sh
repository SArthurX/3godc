#!/usr/bin/env bash
set -e

REPO_DIR="/home/rpi/3godc/cloudprint-backend"
cd "$REPO_DIR"

echo "=== [1/4] Webhook Triggered & Pulling Latest Code ==="
git fetch origin main
git reset --hard origin/main

echo "=== [2/4] Syncing Python Environment with uv ==="
/home/rpi/.local/bin/uv sync

echo "=== [3/4] Ensuring Services & Dependencies ==="
# 自動檢測並安裝 go2rtc binary（若尚未安裝）
if [ ! -f /usr/local/bin/go2rtc ]; then
    echo ">>> 自動下載安裝 go2rtc (Linux ARM64)..."
    curl -L -s https://github.com/AlexxIT/go2rtc/releases/latest/download/go2rtc_linux_arm64 -o /tmp/go2rtc
    chmod +x /tmp/go2rtc
    sudo mv /tmp/go2rtc /usr/local/bin/go2rtc
fi

# 自動建立 systemd 軟連結（指向 repo，未來修改免手動複製）
for svc in cloudprint-backend.service go2rtc.service webhook.service; do
    if [ -f "$REPO_DIR/ci/$svc" ]; then
        sudo ln -sf "$REPO_DIR/ci/$svc" "/etc/systemd/system/$svc"
    fi
done

sudo systemctl daemon-reload
sudo systemctl enable cloudprint-backend.service || true
sudo systemctl enable go2rtc.service || true
sudo systemctl enable webhook.service || true

echo "=== [4/4] Restarting Services ==="

sudo systemctl restart cloudprint-backend.service
sudo systemctl restart go2rtc.service

echo "=== Deployment Completed Successfully! ==="
