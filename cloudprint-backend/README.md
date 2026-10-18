# CloudPrint Backend

無人化 3D 列印服務平台 — 後端 API。

## Quick Start

```bash
# 1. 建立虛擬環境
python3 -m venv .venv
source .venv/bin/activate

# 2. 安裝依賴
pip install -r requirements.txt

# 3. 建立 .env
cp .env.example .env
# 編輯 .env 填入你的 OrcaSlicer 路徑

# 4. 啟動開發伺服器
uvicorn app.main:app --reload --port 8000
```

## API 文件

啟動後開啟：
- Swagger UI: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc

## 目前已實作端點

| 方法 | 路徑 | 說明 |
|------|------|------|
| GET | `/health` | 健康檢查 |
| POST | `/api/v1/slice-estimate` | STL 切片試算（上傳 STL → 回傳克重、時間、報價）|

## Mock Mode

開發時若無 OrcaSlicer，在 `.env` 設定：

```
MOCK_SLICER=true
```

API 會回傳模擬數據，方便前端開發。

## 計費公式

```
材料費 = max(最低起印費, 克重 × 每克單價)
總價   = 材料費 + 運費
```

預設參數（可透過 `.env` 調整）：
- `PRICE_PER_GRAM=3` — 每克 3 元
- `MIN_PRINT_FEE=80` — 最低起印 80 元
- `SHIPPING_FEE=60` — 運費 60 元
