#!/usr/bin/env bash
set -e

cd /home/rpi/3godc/cloudprint-backend 
echo "=== Webhook Triggered ==="
git fetch origin main
git reset --hard origin/main

/home/rpi/.local/bin/uv sync

sudo systemctl restart cloudprint-backend.service
echo "=== Deployment Completed ==="
