# CloudPrint (3godc)

**[English](./README.md) | 繁體中文**

3D 列印自動化租借與日常美學雲端列印平台。

以日系溫潤選物工藝風（Japanese Atelier & Ceramic Craft）為美學核心（支援繁體中文／English 雙語切換），結合現代雲原生邊緣運算（Cloudflare Workers + R2 + D1）、Oracle Cloud A1 (ARM64) 全棧雲端主後端與無頭 OrcaSlicer 切片微服務，以及 Klipper/Moonraker 與 Bambu Lab LAN Bridge (`bambu-bridge`) 跨網多機台自動化控制。

---

## 專案文檔導覽

所有專案文檔已整合收錄至 [`docs/`](./docs/) 目錄：

- 📘 **[願景與架構設計 (VISION.md)](./docs/VISION.md)**：產品願景、美學風格、系統架構、金流/物流/後台規格與路線圖。
- ⚙️ **[系統工作流程 (WORKFLOW.md)](./docs/WORKFLOW.md)**：端到端切片流程、雙層快取、結帳金流回呼、待機確認頁、派工排程與安全防護架構。
- 🔐 **[API 權限與金鑰手冊 (API_AUTH.md)](./docs/API_AUTH.md)**：全系統 API 認證邊界、`ADMIN_TOKEN`、Cloudflare Zero Trust JWT 與訂單 `access_token` 管理。
- 🔌 **[外掛品牌整合手冊 (PARTNER_INTEGRATION.md)](./docs/PARTNER_INTEGRATION.md)**：外部品牌站內網整合架構、API 與 HMAC 回呼規格。
- 📜 **[開發紀錄與修復追蹤 (CHANGELOG.md)](./docs/CHANGELOG.md)**：現行功能矩陣、資安審計報告 (SEC-01~12)、回歸修復歷程與近期更新紀錄。
- 🗺️ **[文件索引 (README.md)](./docs/README.md)**：文檔庫總覽與模組導讀。
- 🖨️ **[Bambu Lab 居家橋接閘道 (bambu-bridge/README.md)](./bambu-bridge/README.md)**：樹莓派 `uv` 啟動 Bambu A1 Mini LAN (MQTTS / FTPS / 鏡頭) 橋接設定。

---

## 快速啟動

### 後端 (FastAPI)
```bash
cd cloudprint-backend
uv run uvicorn app.main:app --reload --port 8000
# 或啟用既有虛擬環境後執行：
# source .venv/bin/activate && uvicorn app.main:app --reload --port 8000
```

### 前端 (Vue 3)
```bash
cd cloudprint-frontend
npm run dev
```

---

## 授權條款 (License)

本專案採用 **[GNU General Public License v3.0 (GPL-3.0)](./LICENSE)** 授權。
