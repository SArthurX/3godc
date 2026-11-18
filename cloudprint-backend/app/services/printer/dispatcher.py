"""
CloudPrint Backend — 列印機任務調度、G-code 資產同步與急停／終止服務

職責：
1. 遙測資料去識別化與序列化 (`telemetry_to_dict`)
2. G-code 本地讀取、Cloudflare R2 串流下載與無引用檔案清理 (`resolve_or_download_gcode`, `cleanup_gcode_if_unreferenced`)
3. 本地直印、FIFO 排隊開印調度 (`execute_print_local`, `execute_dispatch_next`, `build_print_queue_snapshot`)
4. 溫和終止 (`execute_cancel_print`) 與 M112 緊急停止 (`execute_emergency_stop`)
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from pathlib import Path
import re
import secrets

from fastapi import HTTPException, status
import httpx
from pydantic import BaseModel, Field

from app.config import settings
from app.services.orders.coupons import validate_coupon
from app.services.slicing.gcode_metadata import calculate_price, parse_gcode_metadata
from app.services.slicing.gcode_utils import scan_gcode_safety
from app.services.printer.moonraker import PrinterState, moonraker
from app.services.orders.store import order_store
from app.services.core.runtime_config import runtime_config
from app.services.slicing.slicer import slicer_service
from app.services.slicing.profiles import SlicerProfileError, load_3mf_profile

logger = logging.getLogger(__name__)

# ── 遙測狀態映射與內網資訊遮蔽 ────────────────────────

STATE_MAP = {
    PrinterState.STANDBY: "queued",
    PrinterState.PRINTING: "printing",
    PrinterState.PAUSED: "printing",  # 暫停仍顯示列印中
    PrinterState.COMPLETE: "completed",
    PrinterState.CANCELLED: "queued",
    PrinterState.ERROR: "queued",
    PrinterState.UNKNOWN: "queued",
}
_STATE_MAP = STATE_MAP


def mask_internal_text(text: str | None) -> str | None:
    """遮蔽文字中的內網 IP 與主機路徑，防止探測內網拓撲。"""
    if not text:
        return None
    t = re.sub(r"\b192\.168\.\d+\.\d+(:\d+)?\b", "[LAN_DEVICE]", str(text))
    t = re.sub(r"\b10\.\d+\.\d+\.\d+(:\d+)?\b", "[LAN_DEVICE]", t)
    t = re.sub(r"\b172\.(1[6-9]|2[0-9]|3[0-1])\.\d+\.\d+(:\d+)?\b", "[LAN_DEVICE]", t)
    t = re.sub(r"(/home/[^/\s]+|/Users/[^/\s]+|/tmp/[^/\s]+)", "[INTERNAL_PATH]", t)
    return t


def telemetry_to_dict(t) -> dict:
    """將 PrinterTelemetry 轉為前端用的 JSON dict，遮蔽內網 IP、敏感檔名與伺服器路徑。"""
    display_filename = None
    if t.filename:
        display_filename = "model_print.gcode" if str(t.filename).endswith(".gcode") else "model_job"

    return {
        "nozzle_temp": t.nozzle_temp,
        "nozzle_target": t.nozzle_target,
        "bed_temp": t.bed_temp,
        "bed_target": t.bed_target,
        "state": t.state.value,
        "timeline_status": STATE_MAP.get(t.state, "queued"),
        "filename": display_filename,
        "progress": round(t.progress * 100, 1),
        "print_duration_sec": int(t.print_duration),
        "is_connected": t.is_connected,
        "error_message": mask_internal_text(t.error_message),
        "stream_url": "/api/v1/printer/camera/ws",
        "snapshot_url": "/api/v1/printer/snapshot",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


_mask_internal_text = mask_internal_text
_telemetry_to_dict = telemetry_to_dict


# ── G-code 檔案解析、R2 串流下載與空間清理 ──────────────

GCODE_NAME_RE = re.compile(r"^[0-9a-f]{12}\.gcode$")
_GCODE_NAME_RE = GCODE_NAME_RE
MAX_R2_GCODE_BYTES = 100 * 1024 * 1024  # 100MB 上限
_MAX_R2_GCODE_BYTES = MAX_R2_GCODE_BYTES
_print_lock = asyncio.Lock()
PRINT_READY_STATES = (PrinterState.STANDBY, PrinterState.COMPLETE, PrinterState.CANCELLED)
_PRINT_READY_STATES = PRINT_READY_STATES


async def resolve_or_download_gcode(safe_name: str) -> Path | None:
    """從 settings.gcode_path 尋找 G-code；若無則以串流方式從 R2 下載（上限 100MB），不再寫入 /tmp。"""
    if not GCODE_NAME_RE.fullmatch(safe_name):
        return None

    gcode_dir = settings.gcode_path
    gcode_dir.mkdir(parents=True, exist_ok=True)
    target = gcode_dir / safe_name
    if target.is_file() and target.stat().st_size > 0:
        return target

    if settings.r2_public_domain:
        r2_url = f"{settings.r2_public_domain.rstrip('/')}/gcodes/{safe_name}"
        tmp_part = gcode_dir / f"{safe_name}.part.{secrets.token_hex(4)}"
        try:
            total = 0
            async with httpx.AsyncClient(timeout=30.0) as client:
                async with client.stream("GET", r2_url, follow_redirects=False) as resp:
                    if resp.status_code != 200:
                        logger.warning(f"⚠️  G-code Download Fail ({r2_url}): HTTP {resp.status_code}")
                        return None
                    with open(tmp_part, "wb") as f:
                        async for chunk in resp.aiter_bytes(256 * 1024):
                            total += len(chunk)
                            if total > MAX_R2_GCODE_BYTES:
                                raise ValueError("R2 G-code 超過 100MB 上限")
                            f.write(chunk)
            if total > 0:
                tmp_part.replace(target)
                logger.info(f"📥 已從 Cloudflare R2 串流下載 G-code 至 SD 卡: {safe_name} ({total / 1024:.1f} KB)")
                return target
        except Exception as e:
            logger.warning(f"從 R2 下載 G-code 失敗: {e}")
        finally:
            tmp_part.unlink(missing_ok=True)
    else:
        logger.warning(f"⚠️ 本地找不到 {safe_name} 且 R2_PUBLIC_DOMAIN 未設定，無法下載。")

    return None


def cleanup_gcode_if_unreferenced(gcode_filename: str, exclude_order_id: str | None = None) -> None:
    """當訂單開印完成下發或失敗時，若無其他 queued 訂單引用同一份 G-code，則刪除本地檔案釋放空間。"""
    for o in order_store.list_all(limit=500):
        oid = o.get("id") or o.get("orderId")
        if exclude_order_id and oid == exclude_order_id:
            continue
        if o.get("status") == "queued" and (o.get("gcode_filename") or o.get("filename")) == gcode_filename:
            return
    try:
        (settings.gcode_path / gcode_filename).unlink(missing_ok=True)
    except OSError:
        pass


_resolve_or_download_gcode = resolve_or_download_gcode
_cleanup_gcode_if_unreferenced = cleanup_gcode_if_unreferenced


# ── 共用 Request Schemas ───────────────────────────────


class PrintLocalRequest(BaseModel):
    gcode_filename: str = Field(
        ...,
        pattern=r"^[0-9a-f]{12}\.gcode$",
        description="要列印的切片產物檔名，格式為 `{job_id}.gcode`",
    )
    order_id: str | None = Field(default=None, description="可選（後端強制覆蓋為伺服器生成）")
    customer_name: str | None = Field(default="本地用戶")
    customer_phone: str | None = Field(default="")
    customer_email: str | None = Field(default="")
    shipping_store_name: str | None = Field(default="7-ELEVEN 門市")
    shipping_store_id: str | None = Field(default="")
    coupon_code: str | None = Field(default=None, description="可選折扣優惠碼（例如 WELCOME20）")


class DispatchNextRequest(BaseModel):
    order_id: str | None = Field(default=None, description="指定訂單編號（選填），未指定則以 FIFO 佇列自動取下一筆")


class EmergencyStopRequest(BaseModel):
    confirm: bool = Field(..., description="必須明確帶入 confirm=true 確認觸發 M112 緊急中斷")


# ── 本地直印與佇列調度核心 ──────────────────────────────


async def execute_print_local(req: PrintLocalRequest, *, is_admin: bool) -> dict:
    """執行本地直印或排隊建單流程（伺服器權威計價、安全掃描與開印）。"""
    payment_mode = (runtime_config.get_commerce()["payment_provider"] or "none").strip().lower()
    if payment_mode not in ("none", "mock", "direct", "") and not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="目前系統已啟用線上金流，請透過結帳流程完成付款下單。",
        )

    safe_name = req.gcode_filename
    if not GCODE_NAME_RE.fullmatch(safe_name):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="切片檔案檔名格式無效，請重新切片後再試。",
        )

    target_path = await resolve_or_download_gcode(safe_name)
    if not target_path or not target_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="找不到指定的切片檔案，請重新切片後再試。",
        )

    is_safe, scan_err = scan_gcode_safety(target_path)
    if not is_safe:
        logger.error(f"🚨 阻擋危險 G-code 上傳: {scan_err}")
        cleanup_gcode_if_unreferenced(safe_name)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"G-code 包含非法或危險指令，已拒絕發送至機台: {scan_err}",
        )

    weight_g = 50.0
    nozzle_target, bed_target = 205.0, 60.0
    try:
        weight_g, _ = parse_gcode_metadata(target_path)
    except Exception:
        cached = slicer_service.get_cached(Path(safe_name).stem)
        if cached:
            weight_g = cached.weight_g

    raw_mat, raw_ship, calculated_total = calculate_price(weight_g)
    all_existing = order_store.list_all(limit=500)

    discount_amount = 0
    applied_coupon: str | None = None
    if req.coupon_code:
        coupon = validate_coupon(req.coupon_code)
        if not coupon:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"無效或已過期的優惠碼: '{req.coupon_code}'",
            )
        norm_phone = re.sub(r"\D", "", req.customer_phone or "")
        if norm_phone:
            for existing_order in all_existing:
                if existing_order.get("status") in ("failed", "cancelled", "stopped"):
                    continue
                existing_phone = re.sub(r"\D", "", str((existing_order.get("customer") or {}).get("phone") or ""))
                existing_coupon = (existing_order.get("pricing") or {}).get("coupon_code")
                if existing_phone == norm_phone and existing_coupon == coupon.code:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"此手機號碼已使用過優惠碼 '{coupon.code}'，每組門號限折抵一次。",
                    )
        discount_amount = coupon.discount
        applied_coupon = coupon.code

    final_total = max(raw_ship, calculated_total - discount_amount)

    now = datetime.now(timezone.utc)
    order_id = f"CP{now.strftime('%Y%m%d')}-{secrets.token_hex(3)}"
    access_token = secrets.token_urlsafe(24)

    queue_position = sum(1 for o in all_existing if o.get("status") in ("queued", "printing")) + 1
    initial_status = "printing" if is_admin else "queued"

    active_profile_id = None
    active_config_hash = None
    try:
        active_prof = load_3mf_profile(None)
        active_profile_id = active_prof.profile_id
        active_config_hash = active_prof.config_hash
    except SlicerProfileError:
        pass

    order_record = {
        "id": order_id,
        "orderId": order_id,
        "access_token": access_token,
        "status": initial_status,
        "queue_position": queue_position if not is_admin else 0,
        "progress": 0,
        "nozzle_target": nozzle_target,
        "bed_target": bed_target,
        "filename": target_path.name,
        "gcode_filename": target_path.name,
        "profile_id": active_profile_id,
        "config_hash": active_config_hash,
        "created_at": now.isoformat(),
        "customer": {
            "name": req.customer_name or "本地用戶",
            "phone": req.customer_phone or "",
            "email": req.customer_email or "",
        },
        "shipping": {
            "method": "7-ELEVEN 門市取貨",
            "storeName": req.shipping_store_name or "7-ELEVEN 門市",
            "storeId": req.shipping_store_id or "",
        },
        "pricing": {
            "weight_g": round(weight_g, 2),
            "material_cost": raw_mat,
            "shipping_cost": raw_ship,
            "discount": discount_amount,
            "coupon_code": applied_coupon,
            "total": final_total,
            "total_price": final_total,
        },
    }

    if not is_admin:
        try:
            order_store.create(order_record)
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(e),
            )
        logger.info(f"📋 訂單 {order_id} 已成功加入排隊佇列 (排隊順位: 第 {queue_position} 位)")
        from app.services.notifications.mailer import schedule_order_confirmed_email
        schedule_order_confirmed_email(order_id)
        return {
            "success": True,
            "order_id": order_id,
            "access_token": access_token,
            "tracking_url": f"/order/{order_id}#token={access_token}",
            "filename": target_path.name,
            "status": "queued",
            "queue_position": queue_position,
            "message": f"訂單 {order_id} 已成功送出！目前已排入列印佇列（排隊順位：第 {queue_position} 位），等待工坊下發開印。",
            "printer_state": "standby",
            "nozzle_target": nozzle_target,
            "bed_target": bed_target,
            "pricing": {
                "weight_g": round(weight_g, 2),
                "material_cost": raw_mat,
                "shipping_cost": raw_ship,
                "discount": discount_amount,
                "coupon_code": applied_coupon,
                "total_price": final_total,
            },
        }

    async with _print_lock:
        telemetry = await moonraker.get_telemetry()
        if not telemetry.is_connected:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="無法連線到列印機，請確認 Ender 3 V3 KE 已開機並連上區域網路。",
            )

        if telemetry.state not in PRINT_READY_STATES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"機台目前狀態為 '{telemetry.state.value}'（非待機空閒），無法啟動新列印工作。",
            )

        try:
            order_store.create(order_record)
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(e),
            )

        upload_success = await moonraker.upload_gcode(str(target_path), print_immediately=True)
        if not upload_success:
            logger.warning("直接列印上傳失敗，嘗試分步啟動...")
            step1 = await moonraker.upload_gcode(str(target_path), print_immediately=False)
            step2 = await moonraker.start_print(target_path.name) if step1 else False
            if not (step1 and step2):
                order_record["status"] = "failed"
                order_store.update(order_id, {"status": "failed"})
                cleanup_gcode_if_unreferenced(target_path.name, exclude_order_id=order_id)
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="向 Moonraker 上傳或啟動列印時失敗，請檢查機台狀態。",
                )

    cleanup_gcode_if_unreferenced(target_path.name, exclude_order_id=order_id)

    return {
        "success": True,
        "order_id": order_id,
        "access_token": access_token,
        "tracking_url": f"/order/{order_id}#token={access_token}",
        "filename": target_path.name,
        "status": "printing",
        "message": f"檔案 {target_path.name} 已成功發送至 Ender-3 V3 KE，機台已開始運作！",
        "printer_state": "printing",
        "nozzle_target": nozzle_target,
        "bed_target": bed_target,
        "pricing": {
            "weight_g": round(weight_g, 2),
            "material_cost": raw_mat,
            "shipping_cost": raw_ship,
            "discount": discount_amount,
            "coupon_code": applied_coupon,
            "total_price": final_total,
        },
    }


async def execute_dispatch_next(target_order_id: str | None = None) -> dict:
    """共用開印調度核心（供 /printer/dispatch-next 與 /admin/printer/dispatch 共用）。"""
    async with _print_lock:
        telemetry = await moonraker.get_telemetry()
        if not telemetry.is_connected:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="無法連線到列印機，請確認機台已開機並連上網路。",
            )
        if telemetry.state not in PRINT_READY_STATES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"機台目前狀態為 '{telemetry.state.value}'（非空閒就緒狀態），無法調度新任務。",
            )

        all_orders = order_store.list_all(limit=500)
        queued_orders = [o for o in all_orders if o.get("status") == "queued"]
        queued_orders.sort(key=lambda x: x.get("created_at", ""))

        target_order = None
        if target_order_id:
            for o in queued_orders:
                if o.get("id") == target_order_id or o.get("orderId") == target_order_id:
                    target_order = o
                    break
            if not target_order:
                existing = order_store.get(target_order_id)
                if not existing:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"找不到指定的訂單紀錄: {target_order_id}",
                    )
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"訂單 {target_order_id} 當前狀態為 '{existing.get('status')}'，非排隊中 (queued) 狀態，無法調度開印。",
                )
        elif queued_orders:
            target_order = queued_orders[0]

        if not target_order:
            return {
                "success": False,
                "dispatched": False,
                "message": "目前排隊佇列中無待印訂單 (Queue is empty)。",
                "remaining_queue_count": 0,
            }

        actual_order_id = target_order.get("id") or target_order.get("orderId")
        gcode_filename = target_order.get("filename") or target_order.get("gcode_filename") or f"{actual_order_id}.gcode"

        try:
            current_prof = load_3mf_profile(None)
            order_prof_id = target_order.get("profile_id")
            order_cfg_hash = target_order.get("config_hash")
            if (order_prof_id and order_prof_id != current_prof.profile_id) or (
                order_cfg_hash and order_cfg_hash != current_prof.config_hash
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="訂單切片設定檔與當前機台設定檔不一致，請重新切片後再試。",
                )
        except SlicerProfileError:
            pass

        target_path = await resolve_or_download_gcode(gcode_filename)
        if not target_path or not target_path.exists():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"找不到訂單 {actual_order_id} 對應之 G-code 切片檔案 ({gcode_filename})，請確認切片產物是否存在。",
            )

        is_safe, error_msg = scan_gcode_safety(target_path)
        if not is_safe:
            order_store.update(actual_order_id, {"status": "failed", "error_message": error_msg})
            cleanup_gcode_if_unreferenced(target_path.name, exclude_order_id=actual_order_id)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"G-code 安全掃描未通過: {error_msg}",
            )

        upload_success = await moonraker.upload_gcode(str(target_path), print_immediately=True)
        if not upload_success:
            step1 = await moonraker.upload_gcode(str(target_path), print_immediately=False)
            step2 = await moonraker.start_print(target_path.name) if step1 else False
            if not (step1 and step2):
                order_store.update(actual_order_id, {"status": "failed"})
                cleanup_gcode_if_unreferenced(target_path.name, exclude_order_id=actual_order_id)
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="向 Moonraker 上傳或啟動列印時失敗，請檢查機台連線。",
                )

        order_store.update(
            actual_order_id,
            {
                "status": "printing",
                "started_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        cleanup_gcode_if_unreferenced(target_path.name, exclude_order_id=actual_order_id)

        remaining_count = len([o for o in queued_orders if (o.get("id") or o.get("orderId")) != actual_order_id])

    logger.info(f"🚀 管理員已成功下發開印訂單: {actual_order_id} (檔案: {target_path.name})")

    return {
        "success": True,
        "dispatched": True,
        "order_id": actual_order_id,
        "filename": target_path.name,
        "printer_state": "printing",
        "remaining_queue_count": remaining_count,
        "message": f"訂單 {actual_order_id} ({target_path.name}) 已成功下發至 Ender-3 V3 KE 開始列印！剩餘排隊數: {remaining_count}",
    }


async def build_print_queue_snapshot() -> dict:
    """查詢當前所有在佇列中等待開印的訂單清單與機台狀態。"""
    all_orders = order_store.list_all(limit=500)
    queued_orders = [o for o in all_orders if o.get("status") == "queued"]
    queued_orders.sort(key=lambda x: x.get("created_at", ""))

    telemetry = await moonraker.get_telemetry()

    queue_list = []
    for idx, o in enumerate(queued_orders, start=1):
        queue_list.append(
            {
                "queue_position": idx,
                "order_id": o.get("id") or o.get("orderId"),
                "customer_name": o.get("customer", {}).get("name", "顧客"),
                "customer_phone": o.get("customer", {}).get("phone", ""),
                "filename": o.get("filename"),
                "weight_g": o.get("pricing", {}).get("weight_g"),
                "total_price": o.get("pricing", {}).get("total") or o.get("pricing", {}).get("total_price"),
                "created_at": o.get("created_at"),
            }
        )

    return {
        "success": True,
        "queue_count": len(queue_list),
        "printer_connected": telemetry.is_connected,
        "printer_state": telemetry.state.value,
        "queue": queue_list,
    }


# ── 溫和終止與 M112 緊急停止 ───────────────────────────


async def mark_active_printing_orders(
    target_status: str,
    *,
    active_order: dict | None = None,
    mark_all_printing: bool = False,
    extra_updates: dict | None = None,
    cleanup_gcode: bool = False,
) -> list[str]:
    """將進行中的訂單標記為指定結束狀態（stopped / cancelled）並可選清理無引用 G-code。"""
    now_iso = datetime.now(timezone.utc).isoformat()
    payload = {"status": target_status, "finished_at": now_iso}
    if extra_updates:
        payload.update(extra_updates)

    affected: list[dict] = []
    if active_order and (active_order.get("id") or active_order.get("orderId")):
        affected = [active_order]
    elif mark_all_printing:
        affected = [o for o in order_store.list_all(limit=500) if o.get("status") == "printing"]

    updated_ids: list[str] = []
    for o in affected:
        oid = o.get("id") or o.get("orderId")
        if not oid:
            continue
        order_store.update(oid, dict(payload))
        updated_ids.append(oid)
        if cleanup_gcode:
            gcode_name = o.get("gcode_filename") or o.get("filename")
            if gcode_name:
                safe = Path(gcode_name).name
                cleanup_gcode_if_unreferenced(safe, exclude_order_id=oid)
                still_needed = any(
                    (other.get("id") or other.get("orderId")) != oid
                    and other.get("status") in ("queued", "printing")
                    and Path(other.get("gcode_filename") or other.get("filename") or "").name == safe
                    for other in order_store.list_all(limit=500)
                )
                if not still_needed:
                    await moonraker.delete_gcode(safe)
    return updated_ids


async def execute_emergency_stop(
    active_order: dict | None = None,
    mark_all_printing: bool = False,
) -> dict:
    """共用的緊急停止 (M112) 與訂單狀態中止邏輯。"""
    success = await moonraker.emergency_stop()
    if not success:
        return {"success": False, "message": "緊急停止訊號發送失敗"}

    await mark_active_printing_orders(
        "stopped",
        active_order=active_order,
        mark_all_printing=mark_all_printing,
    )
    return {"success": True, "message": "已觸發緊急停止 (M112)！MCU 已緊急停機，後續需執行韌體重啟方能復歸。"}


async def execute_cancel_print(identity: str | None = None, reason: str = "") -> dict:
    """溫和終止機台目前列印任務（不觸發 M112 韌體重啟），並同步標記印中訂單為 cancelled。"""
    telemetry = await moonraker.get_telemetry()
    if not telemetry.is_connected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="無法連線到列印機，請確認機台連線狀態。",
        )
    if telemetry.state not in (PrinterState.PRINTING, PrinterState.PAUSED):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台目前為 '{telemetry.state.value}'，並非列印中或暫停狀態，無法執行終止列印。",
        )

    success = await moonraker.cancel_print()
    if not success:
        return {"success": False, "message": "終止列印指令發送失敗，請檢查 Moonraker 狀態。"}

    extra = {"cancelled_at": datetime.now(timezone.utc).isoformat()}
    if identity:
        extra["cancelled_by"] = identity
    if reason:
        extra["admin_note"] = reason
    cancelled_ids = await mark_active_printing_orders(
        "cancelled",
        mark_all_printing=True,
        extra_updates=extra,
        cleanup_gcode=True,
    )
    return {
        "success": True,
        "cancelled_orders": cancelled_ids,
        "message": "已發送 CANCEL_PRINT 溫和終止目前列印，韌體保持連線無須重啟。",
    }

