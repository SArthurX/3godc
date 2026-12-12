"""
CloudPrint SaaS — 三階方案權限矩陣 (Free / Pro / Studio) 與多租戶計價核心
------------------------------------------------------------------------
- free   : 純幾何演算法即時報價（0 OrcaSlicer CPU 消耗）、無 G-code 預覽、僅手動履約
- pro    : OrcaSlicer 雲端精準切片 ＋ 3D G-code 路徑預覽 ＋ 多材質 .3mf 檔
- studio : 含 Pro 全部功能 ＋ Outbound Edge Agent 機台直連驅動、即時鏡頭與縮時攝影
"""

from __future__ import annotations

import math
from typing import Any

DEFAULT_PRICING_DEFAULTS: dict[str, int] = {
    "price_per_gram": 3,
    "price_per_hour": 30,  # NT$ 30/時 = 精確 NT$ 0.5/分鐘
    "min_print_fee": 80,
    "cvs_shipping_fee": 60,
    "flat_shipping_fee": 100,
    "free_shipping_threshold": 0,
}

PLAN_ENTITLEMENTS: dict[str, dict[str, Any]] = {
    "free": {
        "plan": "free",
        "name": "免費入門版",
        "name_en": "Free",
        "monthly_price_twd": 0,
        "quote_engine": "geometric",
        "gcode_preview": False,
        "printer_agent": False,
        "live_camera_timelapse": False,
        "max_printers": 1,
        "max_profiles": 3,
        "slice_quota_monthly": 0,
        "summary": "純幾何算法極速報價（免切片算力）、專屬接單頁、下載客人原檔手動印製",
    },
    "pro": {
        "plan": "pro",
        "name": "進階切片版",
        "name_en": "Pro",
        "monthly_price_twd": 299,
        "quote_engine": "orca",
        "gcode_preview": True,
        "printer_agent": False,
        "live_camera_timelapse": False,
        "max_printers": 5,
        "max_profiles": 15,
        "slice_quota_monthly": 500,
        "summary": "OrcaSlicer 真實精準切片報價、3D G-code 逐層路徑預覽、多材質 .3mf 設定檔",
    },
    "studio": {
        "plan": "studio",
        "name": "專業連線版",
        "name_en": "Studio",
        "monthly_price_twd": 799,
        "quote_engine": "orca",
        "gcode_preview": True,
        "printer_agent": True,
        "live_camera_timelapse": True,
        "max_printers": 25,
        "max_profiles": 50,
        "slice_quota_monthly": 3000,
        "summary": "含進階版全部功能 ＋ 雲端 Edge Agent 直連機台一鍵開印、即時溫度／鏡頭與自動縮時",
    },
}


def normalize_plan(plan: str | None) -> str:
    key = (plan or "free").strip().lower()
    return key if key in PLAN_ENTITLEMENTS else "free"


def get_plan_entitlements(plan: str | None) -> dict[str, Any]:
    return dict(PLAN_ENTITLEMENTS[normalize_plan(plan)])


def merge_pricing_defaults(raw: dict[str, Any] | None) -> dict[str, int]:
    merged = dict(DEFAULT_PRICING_DEFAULTS)
    if not isinstance(raw, dict):
        return merged
    bounds = {
        "price_per_gram": (1, 500),
        "price_per_hour": (0, 500),
        "min_print_fee": (0, 5000),
        "cvs_shipping_fee": (0, 1000),
        "flat_shipping_fee": (0, 5000),
        "free_shipping_threshold": (0, 100000),
    }
    for key, (lo, hi) in bounds.items():
        if key in raw and raw[key] is not None:
            try:
                merged[key] = max(lo, min(hi, int(raw[key])))
            except (TypeError, ValueError):
                pass
    return merged


def calculate_tenant_pricing(
    *,
    weight_g: float,
    print_time_sec: int,
    pricing_defaults: dict[str, Any] | None,
    shipping_method: str = "cvs",
    price_per_gram_override: int | None = None,
    price_per_hour_override: int | None = None,
    min_print_fee_override: int | None = None,
) -> dict[str, Any]:
    """依租戶預設計價與個別材質覆寫計算印製費、運費與小計。"""
    p = merge_pricing_defaults(pricing_defaults)
    ppg = price_per_gram_override if price_per_gram_override is not None else p["price_per_gram"]
    pph = price_per_hour_override if price_per_hour_override is not None else p["price_per_hour"]
    min_fee = min_print_fee_override if min_print_fee_override is not None else p["min_print_fee"]

    raw_material = max(0.0, float(weight_g)) * max(1, int(ppg))
    raw_time = (max(0.0, float(print_time_sec)) / 3600.0) * max(0, int(pph))
    material_cost = max(max(0, int(min_fee)), math.ceil(raw_material + raw_time))

    method = (shipping_method or "cvs").strip().lower()
    if method == "pickup":
        base_ship = 0
    elif method == "flat_address":
        base_ship = p["flat_shipping_fee"]
    else:
        base_ship = p["cvs_shipping_fee"]

    threshold = p["free_shipping_threshold"]
    free_shipping_applied = bool(base_ship > 0 and threshold > 0 and material_cost >= threshold)
    shipping_cost = 0 if free_shipping_applied else base_ship

    return {
        "material_cost": material_cost,
        "shipping_cost": shipping_cost,
        "subtotal": material_cost + shipping_cost,
        "free_shipping_applied": free_shipping_applied,
        "price_per_gram": ppg,
        "price_per_hour": pph,
        "min_print_fee": min_fee,
    }
