# CloudPrint Backend

無人化 3D 列印服務平台 — 後端 API。

## Quick Start

```bash
# 1. 安裝依賴（推薦使用 uv）
uv sync --locked

# 2. 建立 .env
cp .env.example .env
# 編輯 .env 填入你的 OrcaSlicer 路徑與 ORCA_PROFILES_DIR / ORCA_ACTIVE_PROFILE

# 3. 確認 3MF 切片設定檔
# 將 OrcaSlicer 匯出的 .3mf 設定檔放入 orca/profiles/{profile_id}.3mf
# 並在 orca/profiles/active.json 指定啟用設定檔，例如：{"active_profile_id": "ke"}

# 4. 啟動開發伺服器
uv run uvicorn app.main:app --reload --port 8000
```

## API 文件

啟動後開啟：
- Swagger UI: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc

## 目前已實作端點

| 方法 | 路徑 | 說明 |
|------|------|------|
| GET | `/health` | 健康檢查 |
| POST | `/api/v1/slice-estimate` | STL/3MF 切片試算（支援選填 `profile_id`，依 `.3mf` 檢查尺寸並回傳克重、時間、報價）|
| GET | `/api/v1/slicer/profiles` | 列出所有可用 `.3mf` 切片設定檔與目前啟用之 `active_profile_id` |
| PUT | `/api/v1/slicer/profiles/active` | 切換預設啟用之 `.3mf` 設定檔（需管理員認證） |
| POST | `/api/v1/slicer/profiles` | 上傳新增或覆寫 `.3mf` 切片設定檔（需管理員認證） |
| DELETE | `/api/v1/slicer/profiles/{profile_id}` | 刪除指定 `.3mf` 設定檔（需管理員認證） |
| GET | `/api/v1/gcode/{job_id}` | 下載切片 G-code |
| GET/POST | `/api/v1/printer/*` | Moonraker 機台遙測、SSE 串流、攝影機快照、排隊調度開印、緊急停止 |
| GET/POST | `/api/v1/orders/*` | 訂單建立與查詢（需 `access_token` 驗證） |

## 3MF 切片設定檔管理 (`orca/profiles/`)

系統直接讀取 OrcaSlicer 儲存之 `.3mf` 專案檔內的 `Metadata/project_settings.config`（包含完整機台、工藝、線材攤平參數），無需維護傳統 `datadir` 下的數十個 JSON 檔案：
- **存放路徑**：`cloudprint-backend/orca/profiles/{profile_id}.3mf`
- **預設啟用設定**：`cloudprint-backend/orca/profiles/active.json`（或環境變數 `ORCA_ACTIVE_PROFILE`）
- **嚴格指定原則**：若切片請求未指定 `profile_id` 且系統未設定 `active_profile_id`（或指定的 `.3mf` 不存在），API 將直接回傳 HTTP 422 報錯，絕不隨意挑選其他 `.3mf` 檔案。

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
- `SHIPPING_FEE=60` — 運費 38 元
