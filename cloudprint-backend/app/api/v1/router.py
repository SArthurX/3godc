"""
CloudPrint Backend — API v1 路由聚合器
"""

from fastapi import APIRouter

from app.api.v1.slice import router as slice_router
from app.api.v1.printer import router as printer_router
from app.api.v1.orders import router as orders_router
from app.api.v1.printables import router as printables_router
from app.api.v1.contact import router as contact_router
from app.api.v1.admin import router as admin_router
from app.api.v1.partner import router as partner_router
from app.commerce.router import router as commerce_router
from app.services.core.runtime_config import runtime_config
from app.services.printer.registry import printer_registry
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
        "material_display_name": site["material_display_name"],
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
    default_prof = None
    try:
        prof = load_3mf_profile(active_id)
        default_prof = prof
        slicer_info.update({
            "configured": True,
            "active_profile_id": prof.profile_id,
            "config_hash": prof.config_hash,
            "machine_name": site["printer_display_name"] or prof.machine_name,
            "process_name": prof.process_name,
            "material_display_name": site["material_display_name"],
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

    all_printers = printer_registry.list_printers(include_disabled=True)
    enabled_printers = [d for d in all_printers if d.config.enabled]
    public_printers: list[dict] = []
    for drv in all_printers:
        resolved_prof = None
        for cand_pid in drv.config.profile_ids:
            try:
                resolved_prof = load_3mf_profile(cand_pid)
                break
            except SlicerProfileError:
                continue
        if resolved_prof is None:
            resolved_prof = default_prof

        mat_label = (drv.config.material_label or "").strip()
        if not mat_label and len(enabled_printers) == 1:
            mat_label = site["material_display_name"]

        opts = drv.config.driver_options or {}
        raw_slots = list(resolved_prof.filament_slots) if resolved_prof else []
        public_slots: list[dict] = []
        for s in raw_slots:
            idx = int(s.get("slot", 0))
            is_hidden = str(opts.get(f"slot_hidden_{idx}", "")).strip().lower() in ("1", "true", "yes", "on")
            if is_hidden:
                continue
            custom_name = str(opts.get(f"slot_label_{idx}", "")).strip()
            public_slots.append({
                "slot": idx,
                "label": s.get("label") or f"A{idx + 1}",
                "display_name": custom_name,
                "filament_type": s.get("filament_type") or "",
                "filament_name": s.get("filament_name") or "",
                "filament_color": s.get("filament_color") or "",
                "nozzle_target": s.get("nozzle_target"),
                "bed_target": s.get("bed_target"),
            })
        if not public_slots and raw_slots:
            s0 = raw_slots[0]
            public_slots.append({
                "slot": int(s0.get("slot", 0)),
                "label": s0.get("label") or "A1",
                "display_name": str(opts.get(f"slot_label_{s0.get('slot', 0)}", "")).strip(),
                "filament_type": s0.get("filament_type") or "",
                "filament_name": s0.get("filament_name") or "",
                "filament_color": s0.get("filament_color") or "",
                "nozzle_target": s0.get("nozzle_target"),
                "bed_target": s0.get("bed_target"),
            })

        public_printers.append({
            "id": drv.printer_id,
            "name": drv.name,
            "driver": drv.driver_type,
            "enabled": bool(drv.config.enabled),
            "is_default": drv.config.is_default,
            "profile_id": resolved_prof.profile_id if resolved_prof else None,
            "config_hash": resolved_prof.config_hash if resolved_prof else None,
            "material_label": mat_label,
            "filament_type": resolved_prof.filament_type if resolved_prof else "",
            "filament_name": resolved_prof.filament_name if resolved_prof else "",
            "filament_color": resolved_prof.filament_color if resolved_prof else "",
            "filament_slots": public_slots,
            "layer_height": resolved_prof.layer_height if resolved_prof else None,
            "infill_density": resolved_prof.infill_density if resolved_prof else "",
            "nozzle_diameter": resolved_prof.nozzle_diameter if resolved_prof else None,
            "nozzle_target": resolved_prof.nozzle_target if resolved_prof else None,
            "bed_target": resolved_prof.bed_target if resolved_prof else None,
            "build_volume": (
                {
                    "x": resolved_prof.build_volume[0],
                    "y": resolved_prof.build_volume[1],
                    "z": resolved_prof.build_volume[2],
                }
                if resolved_prof
                else None
            ),
        })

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
        "printers": public_printers,
        "operations": {
            "max_upload_size_mb": ops["max_upload_size_mb"],
            "slice_timeout_sec": ops["slice_timeout_sec"],
        },
    }

# 掛載各模組路由
router.include_router(slice_router, tags=["切片試算"])
router.include_router(printer_router, prefix="/printer", tags=["列印機"])
router.include_router(orders_router, prefix="/orders", tags=["訂單"])
router.include_router(printables_router, prefix="/printables", tags=["Printables 匯入"])
router.include_router(contact_router, tags=["聯絡客服"])
router.include_router(commerce_router, prefix="/commerce", tags=["金流與物流 (Commerce)"])
router.include_router(admin_router, prefix="/admin", tags=["管理後台"])
router.include_router(partner_router, prefix="/internal/partner", tags=["外部品牌整合 (Partner)"])

