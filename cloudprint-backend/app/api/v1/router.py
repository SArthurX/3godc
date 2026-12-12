"""
CloudPrint Backend — API v1 路由聚合器
"""

from fastapi import APIRouter

from app.api.v1.slice import router as slice_router
from app.api.v1.printer import router as printer_router
from app.api.v1.orders import router as orders_router
from app.api.v1.printables import router as printables_router
from app.api.v1.admin import router as admin_router
from app.api.v1.auth import router as auth_router
from app.api.v1.dashboard import router as dashboard_router
from app.api.v1.shops import router as shops_router
from app.commerce.router import router as commerce_router
from app.services.core.runtime_config import runtime_config
from app.services.slicing.slicer import SlicerProfileError, load_3mf_profile, profile_manager

router = APIRouter(prefix="/api/v1")


@router.get("/site-config", summary="取得公開商店設定、啟用材質規格與計價規則", tags=["系統"])
async def get_public_site_config():
    """回傳非敏感的商店前後端共享設定，同步首頁展示、結帳試算與邊緣 Worker。"""
    pricing = runtime_config.get_pricing()
    commerce = runtime_config.get_commerce()
    site = runtime_config.get_site()
    ops = runtime_config.get_operations()

    active_id = profile_manager.get_active_profile_id()
    slicer_info: dict = {
        "configured": False,
        "active_profile_id": active_id,
        "config_hash": None,
        "machine_name": site["printer_display_name"],
        "process_name": "",
        "filament_name": site["material_display_name"],
        "filament_type": "",
        "filament_color": "",
        "filament_vendor": "",
        "layer_height": None,
        "infill_density": "",
        "nozzle_diameter": None,
        "nozzle_target": None,
        "bed_target": None,
        "build_volume": None,
    }
    try:
        prof = load_3mf_profile(active_id)
        slicer_info.update({
            "configured": True,
            "active_profile_id": prof.profile_id,
            "config_hash": prof.config_hash,
            "machine_name": site["printer_display_name"] or prof.machine_name,
            "process_name": prof.process_name,
            "filament_name": site["material_display_name"] or prof.filament_name,
            "filament_type": prof.filament_type,
            "filament_color": prof.filament_color,
            "filament_vendor": prof.filament_vendor,
            "layer_height": prof.layer_height,
            "infill_density": prof.infill_density,
            "nozzle_diameter": prof.nozzle_diameter,
            "nozzle_target": prof.nozzle_target,
            "bed_target": prof.bed_target,
            "build_volume": {
                "x": prof.build_volume[0],
                "y": prof.build_volume[1],
                "z": prof.build_volume[2],
            },
        })
    except SlicerProfileError:
        pass

    return {
        "email": site["contact_email"],
        "phone": site["contact_phone"],
        "hours": site["contact_hours"],
        "location": site["contact_location"],
        "announcement": site["site_announcement"],
        "camera": {
            "flip_vertical": site["camera_flip_vertical"],
            "mirror_horizontal": site["camera_mirror_horizontal"],
        },
        "pricing": pricing,
        "commerce": {
            "payment_provider": commerce["payment_provider"],
            "logistics_provider": commerce["logistics_provider"],
            "ecpay_test_mode": commerce["ecpay_test_mode"],
            "ecpay_payment_methods": commerce["ecpay_payment_methods"],
        },
        "slicer": slicer_info,
        "operations": {
            "max_upload_size_mb": ops["max_upload_size_mb"],
            "slice_timeout_sec": ops["slice_timeout_sec"],
        },
    }

# 掛載 SaaS 多租戶核心路由
router.include_router(auth_router, prefix="/auth", tags=["SaaS 認證"])
router.include_router(dashboard_router, prefix="/dashboard", tags=["SaaS 租戶後台"])
router.include_router(shops_router, prefix="/shops", tags=["SaaS 多租戶賣場"])

# 保留工具與機台核心端點
router.include_router(slice_router, tags=["切片試算"])
router.include_router(printer_router, prefix="/printer", tags=["列印機"])
router.include_router(orders_router, prefix="/orders", tags=["訂單"])
router.include_router(printables_router, prefix="/printables", tags=["Printables 匯入"])
router.include_router(commerce_router, prefix="/commerce", tags=["金流與物流 (Commerce)"])
router.include_router(admin_router, prefix="/admin", tags=["系統管理後台"])

