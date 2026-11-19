"""
CloudPrint Backend — 全域設定

所有設定值透過環境變數或 .env 檔案注入，
方便在不同機台間切換而不需修改程式碼。
"""

import json
from pathlib import Path
from typing import Any
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """應用程式設定，自動從 .env 檔案讀取。"""

    model_config = SettingsConfigDict(
        env_file=(".env", ".env.commerce"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Server ──────────────────────────────────
    port: int = 8000
    environment: str = "production"   # "development" | "production"
    enable_docs: bool = False         # 生產環境預設關閉 /docs 與 OpenAPI 文件，避免架構外洩

    # ── 安全與 CORS 白名單 ───────────────────────
    # 允許跨站請求的來源（逗號分隔）
    allowed_origins: str = (
        "https://cloudprint.quantumiceball.com,"
        "https://quantumiceball.com,"
        "https://api.quantumiceball.com,"
        "http://localhost:5173,"
        "http://127.0.0.1:5173,"
        "http://localhost:3000"
    )
    # 管理員金鑰（用於緊急停止與後續管理 API）
    admin_token: str = ""

    @property
    def allowed_origins_list(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    # ── OrcaSlicer CLI ──────────────────────────
    # 設為 True 時不呼叫真實 OrcaSlicer，回傳模擬數據（開發/測試用）
    mock_slicer: bool = False

    # OrcaSlicer 可執行檔路徑
    orca_slicer_path: str = "/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer"

    # 3MF 專案設定檔目錄（隨版本庫唯讀基底）與管理後台上傳目錄（持久化於 data/profiles）
    orca_profiles_dir: str = "./orca/profiles"
    custom_profiles_dir: str = "./data/profiles"
    orca_active_profile: str = ""

    # 相容舊版：OrcaSlicer --datadir / --load-settings / --load-filaments（若未提供 3MF 時備用）
    orca_slicer_datadir: str = ""
    orca_settings_paths: str = ""
    orca_filament_path: str = ""

    # 遠端切片伺服器 URL（若設定則優先轉發給雲端微服務切片，如 Render / HuggingFace，適合樹莓派）
    # 例: "https://your-orca-cloud.onrender.com/slice"
    remote_slicer_url: str = ""
    # 遠端切片服務驗證金鑰（若設定則附帶 Authorization: Bearer <key>）
    orca_api_key: str = ""

    # Cloudflare R2 資產網域與物件儲存上傳憑證（供 G-code 下載與列印完工縮時 .mp4 上傳）
    r2_public_domain: str = ""
    r2_account_id: str = ""              # Cloudflare Account ID（預設組成 https://{account_id}.r2.cloudflarestorage.com）
    r2_access_key_id: str = ""           # R2 S3 API Token Access Key ID
    r2_secret_access_key: str = ""       # R2 S3 API Token Secret Access Key
    r2_bucket_name: str = ""             # 例: "cloudprint-assets" 或 "cloudprint-assets-dev"
    r2_endpoint_url: str = ""            # 選填：自架 MinIO / AWS S3 時可自訂端點覆寫 R2_ACCOUNT_ID
    # 切片超時秒數
    slice_timeout_sec: int = 120

    # ── 檔案儲存 ────────────────────────────────
    upload_dir: str = "./uploads"
    gcode_dir: str = "./gcodes"

    # ── 計價參數 ────────────────────────────────
    # ┌──────────────────────────────────────────┐
    # │  計費公式：                                │
    # │  材料費 = max(最低起印費, 克重 × 每克單價)   │
    # │  總價   = 材料費 + 運費                     │
    # │                                           │
    # │  修改商業模型時，調整以下三個參數即可。        │
    # └──────────────────────────────────────────┘
    price_per_gram: int = 3       # 每克單價（新台幣）
    min_print_fee: int = 80       # 最低起印費（新台幣）
    shipping_fee: int = 60        # 運費（新台幣）

    max_upload_size_mb: int = 50  # 上傳檔案大小上限（MB），保護記憶體有限的嵌入式節點 (Pi Zero 2W)

    # ── Cloudflare Access 與 Moonraker 全域共用憑證（選填：機台於 /admin 選擇「共用 .env」時自動帶入；機台 IP 與鏡頭網址統一存於 data/runtime_config.json）──
    moonraker_api_key: str = ""
    cf_access_client_id: str = ""
    cf_access_client_secret: str = ""

    # ── Cloudflare Zero Trust Access 管理後台 JWT 驗證（選填：設定後管理後台可免貼 ADMIN_TOKEN）──
    cf_access_team_domain: str = ""      # 例: "quantumiceball.cloudflareaccess.com"
    cf_access_aud: str = ""              # Zero Trust Application Audience (AUD) Tag
    cf_access_allowed_emails: str = ""   # 選填：允許的管理員 Email 白名單（逗號分隔）

    # ── 金流與物流外掛切換 (預設 none / mock，不耦合任何特定廠商) ──
    payment_provider: str = "none"
    logistics_provider: str = "mock"
    public_frontend_url: str = "https://cloudprint.quantumiceball.com"
    public_backend_url: str = "https://api.quantumiceball.com"

    # ── Email 通知微服務與縮時攝影設定（未設定 MAILER_URL 時自動靜默略過）──
    mailer_url: str = ""                 # 例: "http://mailer:8000" 或 "http://cloudprint-mailer:8000"
    mailer_api_key: str = ""             # 需與 mailer 容器的 MAILER_API_KEY 一致
    mailer_brand_name: str = "CloudPrint 3D"
    timelapse_enabled: bool = True       # 列印完工時是否自動向機台抓取縮時並上傳 R2 提供高畫質連結
    timelapse_wait_timeout_sec: int = 90 # 完工後等待 Moonraker 轉檔完成之最長秒數
    timelapse_poll_interval_sec: float = 5.0
    timelapse_retention_days: int = 30   # 縮時影片於 R2 保留天數說明（需搭配 R2 Lifecycle Rule 過期自動清理）
    timelapse_delete_after_send: bool = False  # 上傳 R2 成功後是否順手刪除印表機端原縮時檔

    # ── 外部品牌 Partner 內部整合介面（選填，留空則 /api/v1/internal/partner/* 回 503 Fail-Closed）──
    partner_api_key: str = ""            # 內部呼叫驗證金鑰 (Authorization: Bearer <PARTNER_API_KEY>)
    partner_webhook_secret: str = ""     # 選填：發送狀態回呼給外部品牌站之 HMAC-SHA256 共享金鑰
    partner_apps_json: str = ""          # 外部應用白名單 JSON（限制 allowed_origin / fallback_checkout_url / callback_url）

    def get_partner_apps(self) -> dict[str, dict[str, str]]:
        """解析 PARTNER_APPS_JSON 白名單；格式錯誤或留空時安全退回空字典 (Fail-Closed)。"""
        raw = (self.partner_apps_json or "").strip()
        if not raw:
            return {}
        try:
            parsed: Any = json.loads(raw)
        except Exception:
            return {}
        if not isinstance(parsed, dict):
            return {}
        out: dict[str, dict[str, str]] = {}
        for app_id, cfg in parsed.items():
            if not isinstance(app_id, str) or not isinstance(cfg, dict):
                continue
            key = app_id.strip().lower()
            if not key:
                continue
            out[key] = {
                "allowed_origin": str(cfg.get("allowed_origin") or "").strip().rstrip("/"),
                "fallback_checkout_url": str(cfg.get("fallback_checkout_url") or "").strip(),
                "callback_url": str(cfg.get("callback_url") or "").strip(),
            }
        return out

    @property
    def cf_access_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.moonraker_api_key:
            headers["X-Api-Key"] = self.moonraker_api_key
        if self.cf_access_client_id and self.cf_access_client_secret:
            headers["CF-Access-Client-Id"] = self.cf_access_client_id
            headers["CF-Access-Client-Secret"] = self.cf_access_client_secret
        return headers

    @property
    def upload_path(self) -> Path:
        return Path(self.upload_dir)

    @property
    def gcode_path(self) -> Path:
        return Path(self.gcode_dir)

    @property
    def custom_profiles_path(self) -> Path:
        return Path(self.custom_profiles_dir)

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024


# 全域 singleton，其他模組直接 import 使用
settings = Settings()
