# CloudPrint (3godc)

3D 列印自動化租借與日常美學工藝代印平台。

以日系溫潤選物工藝風（Japanese Atelier & Ceramic Craft）為美學核心，結合現代雲原生邊緣運算（Cloudflare Workers + R2 + D1）、Oracle Cloud A1 (ARM64) 全棧雲端主後端與無頭 OrcaSlicer 切片微服務，以及 Klipper/Moonraker 跨網安全硬體控制。

---

## 專案文檔導覽

所有專案文檔已整合收錄至 [`docs/`](./docs/) 目錄：

- 📘 **[願景與架構設計 (VISION.md)](./docs/VISION.md)**：產品願景、美學風格、系統架構、動態設定規格與未來路線圖。
- ⚙️ **[系統工作流程 (WORKFLOW.md)](./docs/WORKFLOW.md)**：端到端切片流程、雙層快取、邊緣直出、派工排程與安全防護架構。
- 📜 **[開發紀錄與修復追蹤 (CHANGELOG.md)](./docs/CHANGELOG.md)**：現行功能矩陣、資安審計報告 (SEC-01~12)、回歸修復歷程與驗收清單。
- 🗺️ **[文件索引 (README.md)](./docs/README.md)**：文檔庫總覽與模組導讀。

---

## 快速啟動

### 後端 (FastAPI)
```bash
cd cloudprint-backend
source .venv/bin/activate
uvicorn app.main:app --reload --port 8000
```

### 前端 (Vue 3)
```bash
cd cloudprint-frontend
npm run dev
```

