"""
CloudPrint Backend — 管理後台 API (/api/v1/admin/*)

統一受 require_admin 雙軌驗證保護：
- Authorization: Bearer <ADMIN_TOKEN>
- 或 Cloudflare Zero Trust Access JWT (Cf-Access-Jwt-Assertion)
"""

from datetime import datetime, timezone
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
import httpx
from pydantic import BaseModel, Field

from app.commerce.providers.ecpay import ecpay_settings
from app.config import settings
from app.commerce.router import apply_verified_payment_result, get_payment_gateway
from app.services.core.admin_auth import require_admin
from app.services.notifications.mailer import (
    schedule_order_confirmed_email,
    send_order_completed_email,
    send_order_confirmed_email,
    send_test_email,
)
from app.services.printer.camera_auth import CAMERA_TICKET_TTL_SEC, issue_camera_ticket
from app.services.printer.moonraker import PrinterState, moonraker
from app.services.orders.store import order_store
from app.services.printer.dispatcher import (
    DispatchNextRequest,
    EmergencyStopRequest,
    cleanup_gcode_if_unreferenced,
    execute_cancel_print,
    execute_dispatch_next,
    execute_emergency_stop,
    mark_active_printing_orders,
    telemetry_to_dict,
)
from app.services.core.runtime_config import runtime_config
from app.services.slicing.profiles import (
    MAX_PROFILE_UPLOAD_BYTES,
    SlicerProfileError,
    profile_manager,
)

logger = logging.getLogger(__name__)

router = APIRouter()


class AdminOrderActionRequest(BaseModel):
    reason: str = Field(default="", max_length=200, description="操作備註或取消原因")


class AdminConfirmRequest(BaseModel):
    confirm: bool = Field(..., description="必須明確帶入 confirm=true 以確認機台操作")
    reason: str = Field(default="", max_length=200, description="選填操作原因")


class AdminResendEmailRequest(BaseModel):
    event: str = Field(..., pattern=r"^(order_confirmed|order_completed)$", description="重寄事件：order_confirmed 或 order_completed")


class AdminTestEmailRequest(BaseModel):
    to_email: str = Field(..., min_length=3, max_length=254, description="接收測試信的電子郵件地址")


class PricingConfigPatch(BaseModel):
    price_per_gram: int = Field(ge=1, le=500)
    min_print_fee: int = Field(ge=0, le=5000)
    cvs_shipping_fee: int = Field(ge=0, le=1000)
    free_shipping_threshold: int = Field(ge=0, le=100000)


class CommerceConfigPatch(BaseModel):
    payment_provider: str
    logistics_provider: str
    ecpay_test_mode: bool
    ecpay_payment_methods: str = Field(min_length=1, max_length=64)


class CouponItemPayload(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    discount: int = Field(ge=1, le=10000)
    description: str = Field(default="", max_length=120)
    enabled: bool = True


class SiteConfigPatch(BaseModel):
    printer_display_name: str = Field(default="", max_length=80)
    material_display_name: str = Field(default="", max_length=80)
    site_announcement: str = Field(default="", max_length=240)
    contact_email: str = Field(default="", max_length=120)
    contact_phone: str = Field(default="", max_length=40)
    contact_hours: str = Field(default="", max_length=80)
    contact_location: str = Field(default="", max_length=80)
    camera_flip_vertical: bool = True
    camera_mirror_horizontal: bool = False


class OperationsConfigPatch(BaseModel):
    max_upload_size_mb: int = Field(ge=1, le=200)
    slice_timeout_sec: int = Field(ge=15, le=600)


class AdminConfigUpdateRequest(BaseModel):
    pricing: PricingConfigPatch | None = None
    commerce: CommerceConfigPatch | None = None
    coupons: list[CouponItemPayload] | None = None
    site: SiteConfigPatch | None = None
    operations: OperationsConfigPatch | None = None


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
    printer_info = telemetry_to_dict(telemetry)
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
    schedule_order_confirmed_email(order_id)
    return {"success": True, "order": updated}


@router.post("/orders/{order_id}/resend-email", summary="管理員手動重寄訂單通知信（含縮時攝影完工信）")
async def admin_resend_order_email(
    order_id: str,
    req: AdminResendEmailRequest,
    identity: str = Depends(require_admin),
):
    order = order_store.get(order_id)
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到訂單: {order_id}")
    if not settings.mailer_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="尚未設定 MAILER_URL，請先啟用 Email 微服務。",
        )

    if req.event == "order_confirmed":
        res = await send_order_confirmed_email(order_id, force=True)
    else:
        res = await send_order_completed_email(order_id, force=True)

    if res.get("skipped"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"無法寄送通知信 ({res.get('reason')})，請確認訂單是否填有有效顧客信箱。",
        )
    if not res.get("success"):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"寄信失敗: {res.get('error')}",
        )
    logger.info(f"📧 管理員 ({identity}) 手動補寄 {req.event} 通知信: {order_id}")
    return {"success": True, "order_id": order_id, "result": res, "order": order_store.get(order_id)}


@router.post("/notifications/test", summary="管理員測試 Email 微服務寄信連線")
async def admin_send_test_email(
    req: AdminTestEmailRequest,
    identity: str = Depends(require_admin),
):
    if not settings.mailer_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="尚未設定 MAILER_URL，請先啟用 Email 微服務。",
        )
    try:
        res = await send_test_email(req.to_email)
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))
    logger.info(f"📧 管理員 ({identity}) 觸發 Email 微服務測試信成功 (provider={res.get('provider')})")
    return {"success": True, **res}


@router.post("/orders/{order_id}/sync-payment", summary="向金流商主動查詢付款狀態並補單")
async def admin_sync_order_payment(
    order_id: str,
    identity: str = Depends(require_admin),
):
    order = order_store.get(order_id)
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到訂單: {order_id}")

    if order.get("payment_status") == "paid":
        return {
            "success": True,
            "synced": False,
            "status": order.get("status"),
            "payment_status": order.get("payment_status"),
            "message": "此訂單已標記為付款完成",
            "order": order,
        }

    gateway = get_payment_gateway(order.get("payment_provider"))
    if not gateway:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="此訂單未綁定線上金流供應商")

    attempts: list[str] = []
    if order.get("merchant_trade_no"):
        attempts.append(str(order["merchant_trade_no"]))
    for mtn in reversed(list(order.get("trade_attempts") or [])):
        if mtn and mtn not in attempts:
            attempts.append(str(mtn))

    if not attempts:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="此訂單缺少交易編號 (MerchantTradeNo)，無法向金流商查單（可能為舊版訂單）",
        )

    last_msg = "尚未付款"
    for mtn in attempts[:3]:
        try:
            result = await gateway.query_trade_info(mtn, order_id=order_id)
        except NotImplementedError as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="此金流供應商尚未支援主動查單") from e
        except Exception as e:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"向金流商查詢失敗: {e}") from e

        if not result.is_valid:
            last_msg = result.error_message or "查詢回應驗證失敗"
            continue

        ok, msg = apply_verified_payment_result(order_id, result)
        if not ok:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"金額檢核異常: {msg}")
        last_msg = msg
        if result.is_paid:
            break

    updated = order_store.get(order_id) or order
    return {
        "success": True,
        "synced": bool(updated.get("payment_status") == "paid"),
        "status": updated.get("status"),
        "payment_status": updated.get("payment_status"),
        "message": last_msg,
        "order": updated,
    }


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
            detail="此訂單目前正在機台列印中，請先在機台控制列執行「終止列印」或緊急停止後再操作。",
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
        cleanup_gcode_if_unreferenced(Path(gcode_name).name, exclude_order_id=order_id)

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
            detail="列印中訂單禁止直接刪除，請先「終止列印」後再操作。",
        )

    gcode_name = order.get("gcode_filename") or order.get("filename")
    order_store.delete(order_id)
    if gcode_name:
        cleanup_gcode_if_unreferenced(Path(gcode_name).name, exclude_order_id=order_id)

    logger.info(f"🗑️ 管理員 ({identity}) 已刪除訂單紀錄 {order_id}")
    return {"success": True, "deleted_order_id": order_id}


@router.post("/printer/dispatch", summary="管理員開印下一筆或指定訂單")
async def admin_dispatch_print(
    req: DispatchNextRequest | None = None,
    identity: str = Depends(require_admin),
):
    logger.info(f"🚀 管理員 ({identity}) 觸發開印調度 (order_id={req.order_id if req else None})")
    return await execute_dispatch_next(req.order_id if req else None)


@router.post("/printer/pause", summary="管理員暫停目前列印任務（不關閉韌體）")
async def admin_pause_print(identity: str = Depends(require_admin)):
    telemetry = await moonraker.get_telemetry()
    if not telemetry.is_connected:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="機台目前未連線，無法暫停。")
    if telemetry.state != PrinterState.PRINTING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台目前為 '{telemetry.state.value}'，僅列印中狀態可執行暫停。",
        )
    ok = await moonraker.pause_print()
    if not ok:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Moonraker 暫停指令發送失敗。")
    logger.info(f"⏸️ 管理員 ({identity}) 已暫停目前列印任務")
    return {"success": True, "message": "已發送暫停指令，熱床與噴頭保持待命狀態（不會重啟韌體）。"}


@router.post("/printer/resume", summary="管理員繼續已暫停的列印任務")
async def admin_resume_print(identity: str = Depends(require_admin)):
    telemetry = await moonraker.get_telemetry()
    if not telemetry.is_connected:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="機台目前未連線，無法繼續列印。")
    if telemetry.state != PrinterState.PAUSED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台目前為 '{telemetry.state.value}'，僅暫停狀態可繼續列印。",
        )
    ok = await moonraker.resume_print()
    if not ok:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Moonraker 繼續列印指令發送失敗。")
    logger.info(f"▶️ 管理員 ({identity}) 已繼續列印任務")
    return {"success": True, "message": "已發送繼續列印指令！"}


@router.post("/printer/cancel", summary="管理員溫和終止目前列印任務（CANCEL_PRINT，不重啟韌體）")
async def admin_cancel_print(
    req: AdminConfirmRequest | None = None,
    identity: str = Depends(require_admin),
):
    reason = req.reason.strip() if req and req.reason else ""
    logger.warning(f"⏹️ 管理員 ({identity}) 觸發溫和終止列印 (CANCEL_PRINT)")
    return await execute_cancel_print(identity=identity, reason=reason)


@router.post("/printer/firmware-restart", summary="管理員執行 Klipper 韌體重啟（M112 後復歸用）")
async def admin_firmware_restart(
    req: AdminConfirmRequest,
    identity: str = Depends(require_admin),
):
    if not req.confirm:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="必須帶入 confirm: true 才能重啟韌體。")
    telemetry = await moonraker.get_telemetry()
    if telemetry.state == PrinterState.PRINTING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="機台目前正在列印中，請先暫停或終止列印後再重啟韌體。",
        )
    ok = await moonraker.firmware_restart()
    if not ok:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Moonraker 韌體重啟指令發送失敗。")
    await mark_active_printing_orders("stopped", mark_all_printing=True)
    logger.warning(f"🔄 管理員 ({identity}) 已執行 Klipper FIRMWARE_RESTART")
    return {"success": True, "message": "已發送 FIRMWARE_RESTART 指令，Klipper MCU 將於數秒內重新就緒。"}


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


@router.post("/printer/camera/ticket", summary="管理員不限狀態隨時取得即時攝影機連線票券")
async def admin_camera_ticket(identity: str = Depends(require_admin)):
    return {
        "ticket": issue_camera_ticket(),
        "expires_in": int(CAMERA_TICKET_TTL_SEC),
        "identity": identity,
    }


def _remote_slicer_base_url() -> str:
    raw = (settings.remote_slicer_url or "").strip().rstrip("/")
    if not raw:
        return ""
    if raw.endswith("/slice"):
        raw = raw[: -len("/slice")].rstrip("/")
    return raw


def _remote_slicer_headers() -> dict[str, str]:
    api_key = (settings.orca_api_key or "").strip()
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


async def _sync_profile_to_remote(profile_id: str, raw_bytes: bytes) -> tuple[bool, str | None]:
    base_url = _remote_slicer_base_url()
    if not base_url:
        return True, None
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{base_url}/profiles",
                headers=_remote_slicer_headers(),
                files={"file": (f"{profile_id}.3mf", raw_bytes, "application/octet-stream")},
                data={"profile_id": profile_id},
            )
        if resp.status_code >= 400:
            return False, f"遠端切片服務同步失敗 (HTTP {resp.status_code}): {resp.text[:200]}"
        return True, None
    except Exception as e:
        return False, f"遠端切片服務同步連線異常: {e}"


async def _delete_profile_from_remote(profile_id: str) -> tuple[bool, str | None]:
    base_url = _remote_slicer_base_url()
    if not base_url:
        return True, None
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.delete(
                f"{base_url}/profiles/{profile_id}",
                headers=_remote_slicer_headers(),
            )
        if resp.status_code >= 400:
            return False, f"遠端切片服務刪除同步失敗 (HTTP {resp.status_code})"
        return True, None
    except Exception as e:
        return False, f"遠端切片服務刪除同步連線異常: {e}"


@router.get("/slicer/profiles", summary="管理員列出所有 3MF 設定檔與完整材質規格")
async def admin_list_profiles(identity: str = Depends(require_admin)):
    active_id, profiles = profile_manager.list_profiles()
    return {
        "success": True,
        "active_profile_id": active_id,
        "profiles": [p.to_dict(active_id=active_id) for p in profiles],
    }


@router.post("/slicer/profiles", summary="管理員上傳並驗證 OrcaSlicer .3mf 切片設定檔")
async def admin_upload_profile(
    file: UploadFile = File(..., description="從 OrcaSlicer 匯出的 .3mf 專案檔（上限 25MB）"),
    profile_id: str | None = Form(None, description="設定檔代號（選填，預設使用檔名）"),
    set_active: bool = Form(False, description="上傳後是否立即設為預設啟用設定檔"),
    identity: str = Depends(require_admin),
):
    raw_name = (file.filename or "").strip()
    if not raw_name.lower().endswith(".3mf"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="僅接受副檔名為 .3mf 的 OrcaSlicer 專案設定檔",
        )

    candidate_id = (profile_id or "").strip() or Path(raw_name).stem
    chunks: list[bytes] = []
    total_bytes = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > MAX_PROFILE_UPLOAD_BYTES:
            chunks.clear()
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="3MF 設定檔大小不可超過 25MB",
            )
        chunks.append(chunk)

    raw_bytes = b"".join(chunks)
    chunks.clear()

    try:
        prof = profile_manager.save_profile(raw_bytes, candidate_id, set_active=set_active)
    except SlicerProfileError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))

    synced, sync_warning = await _sync_profile_to_remote(prof.profile_id, raw_bytes)
    active_id, profiles = profile_manager.list_profiles()
    logger.info(
        f"🧵 管理員 ({identity}) 上傳 3MF 設定檔 '{prof.profile_id}.3mf' "
        f"(set_active={set_active}, synced={synced})"
    )
    return {
        "success": True,
        "active_profile_id": active_id,
        "profile": prof.to_dict(active_id=active_id),
        "profiles": [p.to_dict(active_id=active_id) for p in profiles],
        "orca_synced": synced,
        "orca_sync_warning": sync_warning,
        "message": (
            f"已安全驗證並儲存「{prof.profile_id}.3mf」（{prof.filament_type}・{prof.filament_name}）"
            + ("，並設為目前預設！" if set_active else "！")
        ),
    }


@router.delete("/slicer/profiles/{profile_id}", summary="管理員刪除後台上傳的 .3mf 設定檔")
async def admin_delete_profile(
    profile_id: str,
    identity: str = Depends(require_admin),
):
    try:
        clean_id = profile_manager.validate_profile_id(profile_id)
        profile_manager.delete_profile(clean_id)
    except SlicerProfileError as e:
        if e.code == "PROFILE_NOT_FOUND":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
        if e.code in {"PROFILE_IN_USE", "BUILTIN_PROFILE_READONLY"}:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))

    synced, sync_warning = await _delete_profile_from_remote(clean_id)
    active_id, profiles = profile_manager.list_profiles()
    logger.info(f"🗑️ 管理員 ({identity}) 刪除 3MF 設定檔 '{clean_id}.3mf' (synced={synced})")
    return {
        "success": True,
        "profile_id": clean_id,
        "active_profile_id": active_id,
        "profiles": [p.to_dict(active_id=active_id) for p in profiles],
        "orca_synced": synced,
        "orca_sync_warning": sync_warning,
        "message": f"已刪除設定檔「{clean_id}.3mf」。",
    }


@router.post("/slicer/profiles/{profile_id}/activate", summary="管理員切換目前啟用的 3MF 切片設定檔")
async def admin_activate_profile(
    profile_id: str,
    identity: str = Depends(require_admin),
):
    try:
        prof = profile_manager.set_active_profile_id(profile_id)
    except SlicerProfileError as e:
        code = status.HTTP_404_NOT_FOUND if e.code == "PROFILE_NOT_FOUND" else status.HTTP_422_UNPROCESSABLE_CONTENT
        raise HTTPException(status_code=code, detail=str(e))

    active_id, profiles = profile_manager.list_profiles()
    logger.info(f"🧵 管理員 ({identity}) 已切換啟用 3MF 設定檔為 '{prof.profile_id}' ({prof.filament_type} / {prof.filament_name})")
    return {
        "success": True,
        "active_profile_id": active_id,
        "profile": prof.to_dict(active_id=active_id),
        "profiles": [p.to_dict(active_id=active_id) for p in profiles],
        "message": f"已切換啟用「{prof.profile_id}.3mf」（{prof.filament_type}・{prof.filament_name}）！",
    }


def _build_admin_config_response(identity: str) -> dict:
    all_cfg = runtime_config.get_all()
    active_id = profile_manager.get_active_profile_id()
    active_profile = None
    try:
        active_profile = profile_manager.get_profile(active_id).to_dict(active_id=active_id)
    except SlicerProfileError:
        pass

    return {
        "success": True,
        "identity": identity,
        "active_profile_id": active_id,
        "active_profile": active_profile,
        "pricing": all_cfg["pricing"],
        "commerce": all_cfg["commerce"],
        "coupons": all_cfg["coupons"],
        "site": all_cfg["site"],
        "operations": all_cfg["operations"],
        "updated_at": all_cfg["updated_at"],
        "slicer": {
            "mock_slicer": settings.mock_slicer,
            "orca_active_profile": active_id or settings.orca_active_profile,
            "remote_slicer_configured": bool(settings.remote_slicer_url),
        },
        "endpoints": {
            "public_frontend_url": settings.public_frontend_url,
            "public_backend_url": settings.public_backend_url,
            "r2_public_domain": settings.r2_public_domain,
            "moonraker_configured": bool(settings.moonraker_host),
            "mailer_configured": bool(settings.mailer_url),
            "timelapse_enabled": settings.timelapse_enabled,
        },
        "security": {
            "admin_token_configured": bool(settings.admin_token),
            "zero_trust_jwt_configured": bool(settings.cf_access_team_domain and settings.cf_access_aud),
            "cf_access_team_domain": settings.cf_access_team_domain,
            "ecpay_merchant_keys_configured": bool(
                ecpay_settings.ecpay_merchant_id and ecpay_settings.ecpay_hash_key and ecpay_settings.ecpay_hash_iv
            ),
            "ecpay_logistics_keys_configured": bool(ecpay_settings.ecpay_logistics_merchant_id),
        },
    }


@router.get("/config", summary="管理員檢視完整系統與營運設定")
async def admin_get_config(identity: str = Depends(require_admin)):
    return _build_admin_config_response(identity)


@router.put("/config", summary="管理員更新計價公式、金流開關、優惠碼與網站設定")
async def admin_update_config(
    req: AdminConfigUpdateRequest,
    identity: str = Depends(require_admin),
):
    patch = req.model_dump(exclude_none=True)
    try:
        runtime_config.update(patch)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    logger.info(f"⚙️ 管理員 ({identity}) 已更新執行期系統設定: {list(patch.keys())}")
    return _build_admin_config_response(identity)

