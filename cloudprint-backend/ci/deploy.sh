#!/usr/bin/env bash
set -e

cd $HOME/3godc/cloudprint-backend 
echo "=== 收到 Webhook 觸發，開始更新 ==="
git fetch origin main
git reset --hard origin/main

# 重啟你的後端服務（以 systemd 或 pm2 等為例）
#sudo systemctl restart cloudprint-backend.service
echo "=== 更新完成 ==="
