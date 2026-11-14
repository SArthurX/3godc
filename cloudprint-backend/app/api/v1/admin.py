"""
CloudPrint Backend — 管理後台 API (/api/v1/admin/*)

統一受 require_admin 雙軌驗證保護：
- Authorization: Bearer <ADMIN_TOKEN>
- 或 Cloudflare Zero Trust Access JWT (Cf-Access-Jwt-Assertion)
"""

from datetime import datetime, timezone
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.api.v1.printer import (
    DispatchNextRequest,
    EmergencyStopRequest,
    _cleanup_gcode_if_unreferenced,
    _telemetry_to_dict,
    execute_dispatch_next,
    execute_emergency_stop,
)
from app.commerce.providers.ecpay import ecpay_settings
from app.config import settings
from app.services.admin_auth import require_admin
from app.services.moonraker import moonraker
from app.services.orders import order_store

logger = logging.getLogger(__name__)

router = APIRouter()


class AdminOrderActionRequest(BaseModel):
    reason: str = Field(default="", max_length=200, description="操作備註或取消原因")


@router.get("/orders", summary="管理員取得所有訂單與機台狀態")
async def admin_list_orders(
    status_filter: str | None = Query(default=None, alias="status", description="依訂單狀態篩選"),
    limit: int = Query(default=200, ge=1, le=500),
    identity: str = Depends(require_admin),
):
    all_orders = order_store.list_all(limit=500)
    counts: dict[str, int] = {
        "all": len(all_orders),
        "pending_payment": 0,
        "queued": 0,
        "printing": 0,
        "completed": 0,
        "payment_failed": 0,
        "cancelled": 0,
        "failed": 0,
        "stopped": 0,
    }
    for o in all_orders:
        st = str(o.get("status") or "")
        if st in counts:
            counts[st] += 1

    filtered = (
        [o for o in all_orders if o.get("status") == status_filter]
        if status_filter and status_filter != "all"
        else all_orders
    )[:limit]

    telemetry = await moonraker.get_telemetry()
    printer_info = _telemetry_to_dict(telemetry)
    printer_info["raw_filename"] = Path(telemetry.filename or "").name if telemetry.filename else None

    return {
        "success": True,
        "identity": identity,
        "counts": counts,
        "orders": filtered,
        "printer": printer_info,
    }


@router.post("/orders/{order_id}/approve", summary="管理員手動放行訂單進入排隊佇列")
async def admin_approve_order(
    order_id: str,
    req: AdminOrderActionRequest | None = None,
    identity: str = Depends(require_admin),
):
    order = order_store.get(order_id)
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到訂單: {order_id}")

    cur_status = order.get("status")
    if cur_status in ("printing", "completed", "shipped"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"訂單目前為 '{cur_status}'，無法重複放行排隊。",
        )

    now_iso = datetime.now(timezone.utc).isoformat()
    updates = {
        "status": "queued",
        "payment_status": "paid",
        "payment_error": "",
        "paid_at": order.get("paid_at") or now_iso,
        "approved_at": now_iso,
        "approved_by": identity,
    }
    if req and req.reason.strip():
        updates["admin_note"] = req.reason.strip()

    updated = order_store.update(order_id, updates)
    logger.info(f"✅ 管理員 ({identity}) 已放行訂單 {order_id} 進入排隊佇列 (queued)")
    return {"success": True, "order": updated}


@router.post("/orders/{order_id}/cancel", summary="管理員取消訂單")
async def admin_cancel_order(
    order_id: str,
    req: AdminOrderActionRequest | None = None,
    identity: str = Depends(require_admin),
):
    order = order_store.get(order_id)
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到訂單: {order_id}")

    cur_status = order.get("status")
    if cur_status == "printing":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="此訂單目前正在機台列印中，請先執行緊急停止 (M112) 後再取消。",
        )
    if cur_status in ("completed", "shipped"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"訂單已為 '{cur_status}'，無法取消。",
        )

    reason = req.reason.strip() if req and req.reason else ""
    now_iso = datetime.now(timezone.utc).isoformat()
    updates = {
        "status": "cancelled",
        "cancelled_at": now_iso,
        "cancelled_by": identity,
    }
    if reason:
        updates["payment_error"] = reason
        updates["admin_note"] = reason

    updated = order_store.update(order_id, updates)
    gcode_name = order.get("gcode_filename") or order.get("filename")
    if gcode_name:
        _cleanup_gcode_if_unreferenced(Path(gcode_name).name, exclude_order_id=order_id)

    logger.info(f"🛑 管理員 ({identity}) 已取消訂單 {order_id}")
    return {"success": True, "order": updated}


@router.delete("/orders/{order_id}", summary="管理員刪除測試或已終止訂單紀錄")
async def admin_delete_order(
    order_id: str,
    identity: str = Depends(require_admin),
):
    order = order_store.get(order_id)
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到訂單: {order_id}")

    if order.get("status") == "printing":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="列印中訂單禁止直接刪除，請先緊急停止後再操作。",
        )

    gcode_name = order.get("gcode_filename") or order.get("filename")
    order_store.delete(order_id)
    if gcode_name:
        _cleanup_gcode_if_unreferenced(Path(gcode_name).name, exclude_order_id=order_id)

    logger.info(f"🗑️ 管理員 ({identity}) 已刪除訂單紀錄 {order_id}")
    return {"success": True, "deleted_order_id": order_id}


@router.post("/printer/dispatch", summary="管理員開印下一筆或指定訂單")
async def admin_dispatch_print(
    req: DispatchNextRequest | None = None,
    identity: str = Depends(require_admin),
):
    logger.info(f"🚀 管理員 ({identity}) 觸發開印調度 (order_id={req.order_id if req else None})")
    return await execute_dispatch_next(req.order_id if req else None)


@router.post("/printer/emergency-stop", summary="管理員觸發機台緊急停止 (M112)")
async def admin_emergency_stop(
    req: EmergencyStopRequest,
    identity: str = Depends(require_admin),
):
    if not req.confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="必須帶入 confirm: true 才能觸發緊急停止。",
        )
    logger.warning(f"🚨 管理員 ({identity}) 觸發機台緊急停止 (M112)！")
    return await execute_emergency_stop(mark_all_printing=True)


@router.get("/config", summary="管理員檢視當前非敏感環境與計價設定")
async def admin_get_config(identity: str = Depends(require_admin)):
    return {
        "success": True,
        "identity": identity,
        "pricing": {
            "price_per_gram": settings.price_per_gram,
            "min_print_fee": settings.min_print_fee,
            "shipping_fee": settings.shipping_fee,
        },
        "commerce": {
            "payment_provider": settings.payment_provider,
            "logistics_provider": settings.logistics_provider,
            "ecpay_test_mode": ecpay_settings.ecpay_test_mode,
            "ecpay_payment_methods": ecpay_settings.ecpay_payment_methods,
        },
        "slicer": {
            "mock_slicer": settings.mock_slicer,
            "orca_active_profile": settings.orca_active_profile,
            "remote_slicer_configured": bool(settings.remote_slicer_url),
        },
        "endpoints": {
            "public_frontend_url": settings.public_frontend_url,
            "public_backend_url": settings.public_backend_url,
            "r2_public_domain": settings.r2_public_domain,
            "moonraker_configured": bool(settings.moonraker_host),
        },
        "security": {
            "admin_token_configured": bool(settings.admin_token),
            "zero_trust_jwt_configured": bool(settings.cf_access_team_domain and settings.cf_access_aud),
            "cf_access_team_domain": settings.cf_access_team_domain,
        },
    }

