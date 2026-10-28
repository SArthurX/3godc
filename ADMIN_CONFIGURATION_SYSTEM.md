# CloudPrint 後台管理系統與動態設定架構規格書 (Admin Configuration System)

> **版本**：v1.0.0  
> **狀態**：規劃中 (Proposed)  
> **核心目標**：徹底消除程式碼中的硬編碼路徑、私有機台設定與預設值，打造符合開源標準的「零硬編碼、通用化、網頁可視化管理」系統。

---

## 零、開源設計哲學（Zero-Hardcoded, Open-Source First）

本專案定位為任何人皆可 Clone 並直接部署的 3D 列印雲端服務開源專案。因此後台與設定架構必須嚴格遵守以下原則：

1. **無私有預設值 (No Private Presets)**：
   - 倉庫不預載任何特定品牌線材（如 Wellshow、Pancolour）、私有 UUID 資料夾路徑、硬編碼區網 IP（如 `192.168.0.156`）或特定機台型號（Ender-3 等）。
2. **冷啟動引導 (Cold Start / Setup Wizard)**：
   - 當新使用者初次啟動本專案且系統無任何設定檔時，系統不會報錯或讀取不存在的預設檔，而是自動導向或提示進入 **「初始化精靈 (Setup Wizard)」**。
   - 管理者可一鍵拖曳上傳自己 OrcaSlicer 匯出的 `.orca_printer` 或 `.json` 設定檔，即刻完成初始化。
3. **前後台職責分離 (Admin vs Public Client Separation)**：
   - **前台訪客 (Client)**：只讀取管理員設定「公開啟用」的線材選單（如 PLA、PETG）、品質選項（如 0.20mm 標準）及計價規則。
   - **後台管理者 (Admin)**：擁有密碼/Token 認證，可全權修改 Moonraker IP、攝影機方向、各設定檔 CRUD、自訂計價公式等。

---

## 一、系統配置範疇（Configuration Domains）

後台管理系統劃分為四大核心配置模組：

```mermaid
flowchart TD
    Admin[後台管理者 Web UI] -->|管理配置| API[/api/v1/admin/*]
    
    subgraph ConfigDomains [四大管理範疇]
        D1[1. 切片設定檔管理 Slicer Profiles<br>• 機台 Machine<br>• 工藝 Process<br>• 線材 Filament<br>• 支援 .orca_printer 匯入]
        D2[2. 硬體與列印機通訊 Hardware<br>• Moonraker URL<br>• 鏡頭串流/快照 URL<br>• 鏡頭畫面翻轉/旋轉設定]
        D3[3. 計價與營運規則 Pricing & Rules<br>• 每克單價 / 線材獨立單價<br>• 最低起印費<br>• 運費<br>• 最大上傳檔案大小]
        D4[4. 切片運算引擎 Slicer Engine<br>• 本機 CLI 路徑 vs 遠端微服務 URL<br>• 雲端 R2 資產網域<br>• 切片超時設定]
    end

    API --> D1
    API --> D2
    API --> D3
    API --> D4
```

### 1. 切片設定檔管理 (Slicer Profiles)
- **三元組架構**：OrcaSlicer 所需的 `machine`、`process`、`filament`。
- **匯入/匯出能力**：
  - 支援直接拖曳上傳由 OrcaSlicer 匯出的 `*.orca_printer`（本質為包含三類 JSON 的 Zip 壓縮包）。
  - 上傳時後端自動校驗 `"type"` 屬性（`machine` / `process` / `filament`），防呆並防止損壞切片引擎。
- **啟用管理 (Active & Available)**：
  - 管理者可勾選哪些線材允許出現在前台讓顧客選擇。
  - 設定預設切片機台與工藝組合。

### 2. 硬體與列印機通訊 (Hardware & Connectivity)
- **Moonraker API 位址**：支援 HTTP / WebSocket URL（例如自建 Klipper 樹莓派 IP）。
- **Webcam 視訊串流**：
  - 串流與單張快照 URL 配置。
  - **視訊方向調整**：支援視訊「上下翻轉 (Vertical Flip)」、「水平鏡像 (Horizontal Flip)」或「旋轉 90°/180°/270°」，讓使用者無論鏡頭倒裝或側裝都能在網頁上正確顯示。

### 3. 計價與營運規則 (Pricing & Operations)
- **計費模型**：
  - 基礎每克單價 (`price_per_gram`)。
  - 特殊線材加價/獨立單價（例如：一般 PLA 3元/g，碳纖維 PETG 6元/g）。
  - 最低起印費 (`min_print_fee`)。
  - 物流運費 (`shipping_fee`)。
- **限制條件**：
  - STL / 3MF 上傳檔案大小上限 (`max_upload_size_mb`)。

### 4. 切片運算引擎 (Slicer Engine)
- 切片模式切換：`local_cli`（本機執行）/ `remote_cloud`（呼叫 Cloud Run / Render 微服務）/ `mock`（開發除錯模擬）。
- 遠端切片伺服器 URL 與金鑰。
- 切片任務超時時間限制（預設 120 秒）。

---

## 二、資料庫與儲存架構設計 (Storage Architecture)

為兼顧「開箱即用、無須外掛繁重服務」與「未來可直接同步至 Cloudflare D1 / 雲端部署」，採 SQLite + JSON 混合架構：

```mermaid
erDiagram
    SYSTEM_SETTINGS {
        string key PK
        string value
        string category
        string description
        datetime updated_at
    }

    SLICER_PROFILES {
        string id PK
        string name
        string type "machine | process | filament"
        json content "完整 OrcaSlicer JSON 設定"
        string content_hash "SHA256 8碼指紋"
        boolean is_default "是否為全域預設"
        boolean is_public "前台是否開放顧客選用"
        float unit_price "每克單價(線材專屬，為空時套用全域計價)"
        datetime created_at
        datetime updated_at
    }

    ACTIVE_RECIPE {
        string id PK "default"
        string machine_id FK
        string process_id FK
        string filament_id FK
        datetime updated_at
    }

    SLICER_PROFILES ||--o{ ACTIVE_RECIPE : "組合構成"
```

### 1. `system_settings` 表（系統鍵值設定）
儲存非切片類的系統與硬體設定：
- `moonraker_host`
- `webcam_stream_url`
- `webcam_snapshot_url`
- `webcam_flip_v` (boolean)
- `webcam_flip_h` (boolean)
- `price_per_gram`
- `min_print_fee`
- `shipping_fee`
- `max_upload_size_mb`
- `remote_slicer_url`
- `admin_password_hash`

### 2. `slicer_profiles` 表（切片設定檔主庫）
儲存匯入或編輯的所有 OrcaSlicer 設定檔：
- `id`: UUID 或 slug（如 `ender3_v3_ke_machine`）。
- `name`: 顯示名稱（例如 `Creality Ender-3 V3 KE` 或 `黑色 PETG`）。
- `type`: `machine` | `process` | `filament`（嚴格防呆校驗）。
- `content`: 完整 JSON 結構。
- `content_hash`: 每次內容更動自動計算 SHA256 前 8 碼，作為切片指紋來源。
- `is_public`: 顧客端是否可見（僅限 filament 或特定 process）。
- `unit_price`: 該材料每克專屬售價（選填，若有設定則取代全域單價）。

### 3. `active_recipe` 表（切片工作預設配方）
指向當前伺服器預設使用的：
- `machine_id`
- `process_id`
- `filament_id`

---

## 三、API 端點設計 (RESTful API Specs)

所有管理者端點均需攜帶 Header `Authorization: Bearer <ADMIN_TOKEN>` 或 Session Cookie。

### 1. 後台管理者端點 (Admin Endpoints)

| 方法 | 路徑 | 說明 |
| :--- | :--- | :--- |
| `POST` | `/api/v1/admin/auth/login` | 管理員登入，換取 Token |
| `GET` | `/api/v1/admin/settings` | 獲取當前所有系統設定（計價、硬體、切片引擎） |
| `PUT` | `/api/v1/admin/settings` | 批量更新系統設定 |
| `POST` | `/api/v1/admin/settings/test-connection` | 測試 Moonraker / Webcam 連線狀態 |
| `GET` | `/api/v1/admin/profiles` | 取得所有設定檔清單（支援 `?type=filament` 篩選） |
| `POST` | `/api/v1/admin/profiles/import` | 拖曳上傳 `.orca_printer` 或 `.json`，自動解析並批次建立 |
| `GET` | `/api/v1/admin/profiles/{id}` | 取得指定設定檔詳情（含完整 JSON） |
| `PUT` | `/api/v1/admin/profiles/{id}` | 更新設定檔名稱、單價、是否公開或 JSON 內容 |
| `DELETE`| `/api/v1/admin/profiles/{id}` | 刪除設定檔 |
| `GET` | `/api/v1/admin/active-recipe` | 取得當前運作的切片配方組合 |
| `PUT` | `/api/v1/admin/active-recipe` | 切換預設機台、工藝、線材 |

### 2. 前台公開端點 (Public Endpoints)

訪客與一般顧客僅能存取脫敏後的公開配置：

| 方法 | 路徑 | 說明 |
| :--- | :--- | :--- |
| `GET` | `/api/v1/config/options` | 回傳前台選單：可用線材清單（名稱、材質、顏色、克價）、品質選單、基本起印價與運費 |
| `GET` | `/api/v1/config/printer-status` | 取得鏡頭 URL 與翻轉設定（不暴露 Moonraker 內網完整 IP） |

---

## 四、動態切片引擎改造與防呆機制

徹底替換現有 `slicer.py` 中寫死的路徑搜尋：

### 1. 動態組裝 CLI 參數
切片請求 (`POST /api/v1/slice`) 接收可選的 `filament_id` 與 `process_id`：
1. 若前端未指定，自動讀取 `active_recipe` 中的預設組合。
2. 從資料庫讀取該三組 Profile 的 JSON 內容，動態寫入暫存檔或記憶體虛擬路徑。
3. 動態計算真實 `config_hash = SHA256(machine_json + process_json + filament_json)[:8]`。
4. 呼叫 CLI：
   ```bash
   OrcaSlicer --slice 0 \
     --load-settings "/tmp/run_{req_id}/machine.json;/tmp/run_{req_id}/process.json" \
     --load-filaments "/tmp/run_{req_id}/filament.json" \
     --outputdir "/tmp/run_{req_id}/" input.stl
   ```
5. 完成後清理暫存檔，G-code 綁定此動態 `config_hash`。

### 2. 嚴格防呆（OrcaSlicer "type" 檢查）
上傳或更新 JSON 設定檔時，後端驗證模組：
```python
def validate_orca_profile(data: dict) -> str:
    profile_type = data.get("type")
    if profile_type not in ("machine", "process", "filament"):
        raise ValueError("Invalid OrcaSlicer profile: missing or illegal 'type' field.")
    return profile_type
```
確保絕不遺漏 `"type"` 屬性，避免導致切片引擎崩潰。

---

## 五、前端管理後台 UI/UX 規劃

在 `cloudprint-frontend` 中新增 `/admin` 獨立模組：

### 1. 頁面架構
- **`/admin/login`**：簡潔質感的管理者登入入口。
- **`/admin` (首頁/概況)**：
  - 系統當前狀態（Moonraker 連線狀態、切片引擎健康度）。
  - 當前啟用的機台與線材配方卡片。
- **`/admin/profiles` (切片配置中心)**：
  - **拖曳匯入區**：拖入 `.orca_printer` 或多個 `.json`，即時解析預覽並確認存入。
  - **三頁籤瀏覽**：機台庫 (Machines)、工藝庫 (Processes)、線材庫 (Filaments)。
  - **卡片操作**：設為預設、設為公開選單、修改每克售價、檢視/修改 Raw JSON。
- **`/admin/hardware` (硬體與通訊)**：
  - Moonraker Host 輸入與「連線測試」按鈕。
  - Webcam 串流設定：包含即時影像預覽視窗，以及「垂直翻轉」、「水平鏡像」即時切換按鈕，所見即所得。
- **`/admin/pricing` (計價與規則)**：
  - 每克單價、起印費、運費、檔案大小上限數值輸入與儲存。

### 2. 冷啟動引導精靈 (First-Time Setup Wizard)
當進入系統發現 `slicer_profiles` 為空時：
- 顯示引導視窗：「歡迎使用 CloudPrint！請匯入您的第一個 OrcaSlicer 設定檔（可直接拖入 .orca_printer 檔案）」。
- 匯入成功後，系統自動將匯入的機台、工藝與線材設為初始 active recipe，完成零門檻開箱即用！

---

## 六、實施路徑與分階段推進 (Phase Rollout)

### Phase 1：後端資料層與配置服務解耦 (Backend Decoupling)
- [ ] 建立 SQLite / 資料庫模型 (`SystemSetting`, `SlicerProfile`, `ActiveRecipe`)。
- [ ] 將 `config.py` 中的寫死參數改為「資料庫優先，環境變數次之」的動態讀取機制。
- [ ] 移除 `slicer.py` 中的硬編碼機台、線材檔名與固定 UUID 路徑。
- [ ] 實作動態 `compute_slicer_config_hash()`，改從資料庫中被選定的設定檔計算。

### Phase 2：後端 Admin API 與匯入模組 (Admin APIs)
- [ ] 實作 Profile 上傳與 `.orca_printer` Zip 檔案解析器（嚴格校驗 `"type"` 屬性）。
- [ ] 實作 Profile CRUD 與 Active Recipe 切換 API。
- [ ] 實作系統設定讀寫與 Moonraker 連線測試 API。
- [ ] 建立基礎認證保護機制（`ADMIN_TOKEN` / 密碼校驗）。

### Phase 3：前端 Admin 介面與即時預覽 (Admin Frontend)
- [ ] 建立 Vue Router `/admin` 子路由與認證 Guard。
- [ ] 建立設定檔匯入與管理介面（支援拖曳上傳與列表切換）。
- [ ] 建立硬體配置頁（含 Webcam 即時翻轉預覽與 Moonraker 狀態檢測）。
- [ ] 建立營運與計價規則設定頁。

### Phase 4：前台選單聯動與全鏈路驗收 (Frontend Client Integration)
- [ ] 前台模型試算頁引入「線材材質選單」（動態讀取後台公開的 Filaments）。
- [ ] 切片請求帶入選定的線材 ID，動態觸發報價與切片。
- [ ] 驗收端到端：從後台匯入全新機台與線材 ➔ 前台即時看見並切片 ➔ 驗證 G-code 正確性。
