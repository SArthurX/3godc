#!/usr/bin/env bash
set -e

# Concurrency guard: 防止多個 webhook 觸發並行執行導致 git 或 uv 衝突
exec 200>/tmp/deploy.lock
if ! flock -n 200; then
    echo "Deployment is already running in another process. Exiting."
    exit 0
fi

REPO_DIR="/home/rpi/3godc/cloudprint-backend"
cd "$REPO_DIR"

echo "=== Webhook Triggered & Pulling Latest Code ==="
git fetch origin main
git reset --hard origin/main

echo "=== Syncing Python Environment with uv ==="
/home/rpi/.local/bin/uv sync --locked

echo "=== Reloading systemd & Restarting Services ==="
sudo systemctl daemon-reload
sudo systemctl restart cloudprint-backend.service
sudo systemctl restart webhook.service || true

echo "=== Deployment Completed Successfully! ==="
