#!/usr/bin/env bash
set -e

REPO_DIR="/home/rpi/3godc/cloudprint-backend"
cd "$REPO_DIR"

echo "=== Webhook Triggered & Pulling Latest Code ==="
git fetch origin main
git reset --hard origin/main

echo "=== Syncing Python Environment with uv ==="
/home/rpi/.local/bin/uv sync


# 自動建立 systemd 軟連結（指向 repo）
for svc in cloudprint-backend.service webhook.service; do
    if [ -f "$REPO_DIR/ci/$svc" ]; then
        sudo ln -sf "$REPO_DIR/ci/$svc" "/etc/systemd/system/$svc"
    fi
done

sudo systemctl daemon-reload
sudo systemctl enable cloudprint-backend.service || true
sudo systemctl enable webhook.service || true

echo "=== Restarting Services ==="
sudo systemctl restart cloudprint-backend.service

echo "=== Deployment Completed Successfully! ==="
