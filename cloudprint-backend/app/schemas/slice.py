"""
CloudPrint Backend — Pydantic Schemas for Slice Estimate
"""

from pydantic import BaseModel, Field


class SliceEstimateResponse(BaseModel):
    """切片試算回應。

    前端根據此回應顯示報價與預估時間，
    讓客戶確認後再進入結帳流程。
    """

    # ── 切片結果 ────────────────────────────────
    model_weight_g: float = Field(
        ...,
        description="模型耗材克重（克）",
        examples=[23.45],
    )
    estimated_print_time_sec: int = Field(
        ...,
        description="預估列印時間（秒）",
        examples=[5400],
    )
    estimated_print_time_human: str = Field(
        ...,
        description="預估列印時間（人類可讀格式）",
        examples=["1 小時 30 分鐘"],
    )

    # ── 預備溫度 ────────────────────────────────
    nozzle_target: float | None = Field(
        default=None,
        description="噴嘴準備/目標溫度（°C，來自啟用之 3MF 設定檔）",
        examples=[215.0],
    )
    bed_target: float | None = Field(
        default=None,
        description="熱床準備/目標溫度（°C，來自啟用之 3MF 設定檔）",
        examples=[60.0],
    )

    # ── 計價明細 ────────────────────────────────
    # 計費公式：
    #   材料費 = max(最低起印費, 克重 × 每克單價)
    #   總價   = 材料費 + 運費
    material_cost: int = Field(
        ...,
        description="材料費（新台幣），已套用最低起印費",
        examples=[80],
    )
    shipping_cost: int = Field(
        ...,
        description="運費（新台幣）",
        examples=[60],
    )
    total_price: int = Field(
        ...,
        description="總價（新台幣）＝材料費 + 運費",
        examples=[140],
    )

    # ── 額外資訊 ────────────────────────────────
    is_mock: bool = Field(
        default=False,
        description="是否為模擬數據（Mock Mode）",
    )
    warnings: list[str] = Field(
        default_factory=list,
        description="警告訊息列表，例如切片時的非致命警告",
    )
    job_id: str | None = Field(
        default=None,
        description="切片任務 ID",
    )
    remote_job_id: str | None = Field(
        default=None,
        description="遠端切片伺服器任務 ID（供雲端邊緣同步與下載使用）",
    )
    stl_filename: str | None = Field(
        default=None,
        description="原始 STL 檔案名稱",
    )
    gcode_filename: str | None = Field(
        default=None,
        description="切片生成的 G-code 檔案名稱（供列印調度使用）",
    )
    orientation: str | None = Field(
        default="original",
        description="擺放策略 (original | ground_largest | algorithm_best)",
    )
    strength: str | None = Field(
        default="standard",
        description="強度預設檔 (standard | durable | strong)",
    )
    profile_id: str | None = Field(
        default=None,
        description="此次切片所使用的 3MF 設定檔 ID",
    )
    printer_id: str | None = Field(
        default=None,
        description="此次切片對應的列印機 ID",
    )
    filament_slot: int | None = Field(
        default=None,
        description="多槽 3MF 本次切片所使用的耗材槽位 (0-based)",
    )
    filament_color: str | None = Field(
        default=None,
        description="此次切片對應耗材之色票 (#RRGGBB)",
    )
    source_models: list[dict] = Field(
        default_factory=list,
        description="已保存的原始上傳模型清單 ([{key, r2_key, filename}])",
    )


class SliceErrorResponse(BaseModel):
    """切片錯誤回應。"""

    error: str = Field(..., description="錯誤類型代碼")
    detail: str = Field(..., description="錯誤詳細說明")
