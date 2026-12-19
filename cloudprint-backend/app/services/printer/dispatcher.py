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
from app.services.printer.moonraker import PrinterState, PrinterTelemetry
from app.services.printer.registry import printer_registry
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


def resolve_timeline_status(t: PrinterTelemetry) -> str:
    """
    將 PrinterTelemetry 轉為顧客進度條狀態 (`queued` / `heating` / `printing` / `completed`)。

    當機台狀態為 PRINTING 時，依驅動預備旗標或開印前溫差精準區分「機台加熱／預熱準備中 (heating)」
    與「正在列印 (printing)」，避免 Bambu（PREPARE / 歸位 / 調平 / 預熱）或 Klipper（START_PRINT 升溫）
    在尚未開始印第一層前就過早跳入「正在列印」。
    """
    if t.state == PrinterState.PRINTING:
        if getattr(t, "is_preparing", False):
            return "heating"
        layer_num = int(getattr(t, "layer_num", 0) or 0)
        filament_used = float(getattr(t, "filament_used", 0.0) or 0.0)
        progress = float(getattr(t, "progress", 0.0) or 0.0)
        if layer_num == 0 and filament_used <= 0.0 and progress < 0.05:
            nozzle_target = float(getattr(t, "nozzle_target", 0.0) or 0.0)
            nozzle_temp = float(getattr(t, "nozzle_temp", 0.0) or 0.0)
            bed_target = float(getattr(t, "bed_target", 0.0) or 0.0)
            bed_temp = float(getattr(t, "bed_temp", 0.0) or 0.0)
            if nozzle_target > 0 and nozzle_temp < nozzle_target - 5.0:
                return "heating"
            if bed_target > 0 and bed_temp < bed_target - 3.0:
                return "heating"
    return STATE_MAP.get(t.state, "queued")


def mask_internal_text(text: str | None) -> str | None:
    """遮蔽文字中的內網 IP 與主機路徑，防止探測內網拓撲。"""
    if not text:
        return None
    t = re.sub(r"\b192\.168\.\d+\.\d+(:\d+)?\b", "[LAN_DEVICE]", str(text))
    t = re.sub(r"\b10\.\d+\.\d+\.\d+(:\d+)?\b", "[LAN_DEVICE]", t)
    t = re.sub(r"\b172\.(1[6-9]|2[0-9]|3[0-1])\.\d+\.\d+(:\d+)?\b", "[LAN_DEVICE]", t)
    t = re.sub(r"(/home/[^/\s]+|/Users/[^/\s]+|/tmp/[^/\s]+)", "[INTERNAL_PATH]", t)
    return t


def telemetry_to_dict(t, *, printer_id: str | None = None, driver=None) -> dict:
    """將 PrinterTelemetry 轉為前端用的 JSON dict，遮蔽內網 IP、敏感檔名與伺服器路徑。"""
    display_filename = None
    if t.filename:
        display_filename = "model_print.gcode" if str(t.filename).endswith(".gcode") else "model_job"

    eff_pid = printer_id or (driver.printer_id if driver is not None else None)
    default_pid = printer_registry.get_default_id()
    suffix = f"?printer_id={eff_pid}" if (eff_pid and default_pid and eff_pid != default_pid) else ""

    timeline_status = resolve_timeline_status(t)
    out = {
        "nozzle_temp": t.nozzle_temp,
        "nozzle_target": t.nozzle_target,
        "bed_temp": t.bed_temp,
        "bed_target": t.bed_target,
        "state": t.state.value,
        "timeline_status": timeline_status,
        "is_preparing": bool(getattr(t, "is_preparing", False)) or timeline_status == "heating",
        "filename": display_filename,
        "progress": round(t.progress * 100, 1),
        "print_duration_sec": int(t.print_duration),
        "is_connected": t.is_connected,
        "error_message": mask_internal_text(t.error_message),
        "stream_url": f"/api/v1/printer/camera/ws{suffix}",
        "snapshot_url": f"/api/v1/printer/snapshot{suffix}",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    ams_trays = getattr(t, "ams_trays", None)
    if isinstance(ams_trays, list) and ams_trays:
        out["ams_trays"] = ams_trays
        out["ams_tray_now"] = getattr(t, "ams_tray_now", None)
    if driver is not None:
        out["printer_id"] = driver.printer_id
        out["printer_name"] = driver.name
        out["driver"] = driver.driver_type
        out["capabilities"] = driver.capabilities.to_dict()
    elif eff_pid:
        out["printer_id"] = eff_pid
    return out


# ── G-code 檔案解析、R2 串流下載與空間清理 ──────────────

GCODE_NAME_RE = re.compile(r"^[0-9a-f]{12}\.gcode$")
MAX_R2_GCODE_BYTES = 100 * 1024 * 1024  # 100MB 上限
PRINT_READY_STATES = (PrinterState.STANDBY, PrinterState.COMPLETE, PrinterState.CANCELLED)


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


async def _snapshot_timelapse_baseline(driver) -> list[str] | None:
    """開印前先快照機台既有縮時檔名清單，供完工時以差集精準比對（不受 Bambu 離線時鐘偏移影響）。"""
    if not settings.timelapse_enabled or not driver.capabilities.supports_timelapse:
        return None
    try:
        items = await asyncio.wait_for(driver.list_timelapse_files(), timeout=6.0)
        if items is None:
            return None
        names: list[str] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            name = Path(str(item.get("path") or item.get("filename") or "").strip()).name
            if name:
                names.append(name)
        return names
    except Exception as exc:
        logger.debug(f"開印前取得縮時基線清單略過 ({driver.printer_id}): {exc}")
        return None


def cleanup_gcode_if_unreferenced(gcode_filename: str, exclude_order_id: str | None = None) -> None:
    """當訂單開印完成下發或失敗時，若無其他 queued 訂單引用同一份 G-code，則刪除本地檔案釋放空間。"""
    for o in order_store.list_all(limit=None):
        oid = o.get("id") or o.get("orderId")
        if exclude_order_id and oid == exclude_order_id:
            continue
        if o.get("status") == "queued" and (o.get("gcode_filename") or o.get("filename")) == gcode_filename:
            return
    try:
        (settings.gcode_path / gcode_filename).unlink(missing_ok=True)
    except OSError:
        pass


# ── 共用 Request Schemas ───────────────────────────────


class PrintLocalRequest(BaseModel):
    gcode_filename: str = Field(
        ...,
        pattern=r"^[0-9a-f]{12}\.gcode$",
        description="要列印的切片產物檔名，格式為 `{job_id}.gcode`",
    )
    order_id: str | None = Field(default=None, description="可選（後端強制覆蓋為伺服器生成）")
    printer_id: str | None = Field(default=None, description="目標列印機 ID（選填，預設使用預設機台）")
    customer_name: str | None = Field(default="本地用戶")
    customer_phone: str | None = Field(default="")
    customer_email: str | None = Field(default="")
    shipping_store_name: str | None = Field(default="7-ELEVEN 門市")
    shipping_store_id: str | None = Field(default="")
    coupon_code: str | None = Field(default=None, description="可選折扣優惠碼（例如 WELCOME20）")


class DispatchNextRequest(BaseModel):
    order_id: str | None = Field(default=None, description="指定訂單編號（選填），未指定則以 FIFO 佇列自動取下一筆")
    printer_id: str | None = Field(default=None, description="目標列印機 ID（選填，預設依訂單綁定或系統預設機台）")


class EmergencyStopRequest(BaseModel):
    confirm: bool = Field(..., description="必須明確帶入 confirm=true 確認觸發 M112 緊急中斷")
    printer_id: str | None = Field(default=None, description="目標列印機 ID（選填，預設為系統預設機台）")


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
    print_time_sec = 0
    nozzle_target, bed_target = 205.0, 60.0
    try:
        weight_g, print_time_sec = parse_gcode_metadata(target_path)
    except Exception:
        cached = slicer_service.get_cached(Path(safe_name).stem)
        if cached:
            weight_g = cached.weight_g
            print_time_sec = cached.print_time_sec

    raw_mat, raw_ship, calculated_total = calculate_price(weight_g, print_time_sec)
    all_existing = order_store.list_all(limit=None)

    discount_amount = 0
    applied_coupon: str | None = None
    if req.coupon_code:
        coupon = validate_coupon(req.coupon_code)
        if not coupon:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"無效或已過期的優惠碼: '{req.coupon_code}'",
            )
        if coupon.max_uses > 0 and order_store.count_coupon_usage(coupon.code) >= coupon.max_uses:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"優惠碼 '{coupon.code}' 已達總兌換上限，已全數兌換完畢。",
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
        discount_amount = min(coupon.discount, calculated_total)
        applied_coupon = coupon.code

    final_total = max(0, calculated_total - discount_amount)

    now = datetime.now(timezone.utc)
    order_id = f"CP{now.strftime('%Y%m%d')}-{secrets.token_hex(3)}"
    access_token = secrets.token_urlsafe(24)

    queue_position = sum(1 for o in all_existing if o.get("status") in ("queued", "printing")) + 1
    # 即使管理員直接開印，也先以 queued 建立紀錄，待 G-code 上傳並成功啟動列印後才轉為 printing，
    # 避免上傳期間背景同步誤判機台空閒而提前將訂單標記為 completed。
    initial_status = "queued"

    active_profile_id = None
    active_config_hash = None
    try:
        active_prof = load_3mf_profile(None)
        active_profile_id = active_prof.profile_id
        active_config_hash = active_prof.config_hash
    except SlicerProfileError:
        pass

    resolved_pid = printer_registry.resolve_printer_id_for_new_order(
        printer_id=req.printer_id or "",
        profile_id=active_profile_id or "",
    )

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
        "printer_id": resolved_pid,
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
            "print_time_sec": int(print_time_sec),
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
        logger.info(f"📋 訂單 {order_id} 已成功加入排隊佇列 (機台: {resolved_pid or 'default'}, 排隊順位: 第 {queue_position} 位)")
        from app.services.notifications.mailer import schedule_order_confirmed_email
        schedule_order_confirmed_email(order_id)
        schedule_auto_dispatch_for_order(order_id)
        return {
            "success": True,
            "order_id": order_id,
            "printer_id": resolved_pid,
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

    driver = printer_registry.get(req.printer_id or resolved_pid)
    if not driver:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="目前尚未設定任何可用列印機，請先至管理後台「印表機管理」新增機台。",
        )
    if not driver.capabilities.supports_remote_dispatch:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台「{driver.name}」({driver.driver_type}) 不支援遠端直接開印。",
        )

    async with printer_registry.get_dispatch_lock(driver.printer_id):
        telemetry = await driver.get_telemetry()
        if not telemetry.is_connected:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"無法連線到列印機「{driver.name}」，請確認機台已開機並連上網路。",
            )

        if telemetry.state not in PRINT_READY_STATES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"機台「{driver.name}」目前狀態為 '{telemetry.state.value}'（非待機空閒），無法啟動新列印工作。",
            )

        baseline_tl = await _snapshot_timelapse_baseline(driver)
        order_record["printer_id"] = driver.printer_id
        if baseline_tl is not None:
            order_record["timelapse_baseline_files"] = baseline_tl
        try:
            order_store.create(order_record)
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(e),
            )

        dispatched = await driver.dispatch_artifact(target_path, order=order_record)
        if not dispatched:
            order_record["status"] = "failed"
            order_store.update(order_id, {"status": "failed"})
            cleanup_gcode_if_unreferenced(target_path.name, exclude_order_id=order_id)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"向「{driver.name}」上傳或啟動列印時失敗，請檢查機台狀態。",
            )

        started_iso = datetime.now(timezone.utc).isoformat()
        order_record["status"] = "printing"
        order_record["started_at"] = started_iso
        order_store.update(
            order_id,
            {
                "status": "printing",
                "printer_id": driver.printer_id,
                "started_at": started_iso,
            },
        )
        if driver.config.auto_dispatch_next:
            set_printer_auto_dispatch_state(driver.printer_id, False)
        from app.services.notifications.mailer import schedule_order_printing_email
        schedule_order_printing_email(order_id)
        await printer_registry.get_camera_broadcaster(driver.printer_id).disconnect_other_orders(order_id)

    cleanup_gcode_if_unreferenced(target_path.name, exclude_order_id=order_id)

    return {
        "success": True,
        "order_id": order_id,
        "printer_id": driver.printer_id,
        "access_token": access_token,
        "tracking_url": f"/order/{order_id}#token={access_token}",
        "filename": target_path.name,
        "status": "printing",
        "message": f"檔案 {target_path.name} 已成功發送至 {driver.name}，機台已開始運作！",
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


def set_printer_auto_dispatch_state(printer_id: str, enabled: bool) -> bool:
    """同步更新機台的一次性「放行下一單自動開印」設定（持久化 + 記憶體熱更新，不斷開既有機台串流）。"""
    updated = runtime_config.set_printer_auto_dispatch_next(printer_id, enabled)
    synced = printer_registry.sync_auto_dispatch_next(printer_id, enabled)
    return updated is not None or synced


def _order_belongs_to_printer(order: dict, target_printer_id: str) -> bool:
    drv = printer_registry.resolve_for_order(order)
    return bool(drv and drv.printer_id == target_printer_id)


async def execute_dispatch_next(
    target_order_id: str | None = None,
    printer_id: str | None = None,
    *,
    _auto_triggered: bool = False,
) -> dict:
    """共用多機台開印調度核心（供 /printer/dispatch-next 與 /admin/printer/dispatch 共用）。"""
    # 1. 先解析目標機台與目標訂單（若指定 order_id，直接透過機台驅動能力檢核，避免誤觸其他機台）
    preloaded_order: dict | None = None
    if target_order_id:
        preloaded_order = order_store.get(target_order_id)
        if not preloaded_order:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"找不到指定的訂單紀錄: {target_order_id}",
            )
        if preloaded_order.get("status") != "queued":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"訂單 {target_order_id} 當前狀態為 '{preloaded_order.get('status')}'，非排隊中 (queued) 狀態，無法調度開印。",
            )
        driver = printer_registry.get(printer_id) if printer_id else printer_registry.resolve_for_order(preloaded_order)
    else:
        driver = printer_registry.get(printer_id)

    if not driver:
        if printer_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"找不到指定的列印機: {printer_id}",
            )
        if target_order_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="此訂單指派的列印機尚未註冊或未支援遠端派工，請先至「印表機群組管理」新增機台或將訂單改派至可用機台。",
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="目前尚未設定任何可用列印機，請先至管理後台「印表機管理」新增機台。",
        )

    if not driver.config.enabled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台「{driver.name}」目前已停用，無法執行開印調度。",
        )

    if not driver.capabilities.supports_remote_dispatch:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"機台「{driver.name}」({driver.driver_type}) 採手動／檔案匯出履約模式，"
                f"不支援遠端自動派工，請於後台下載 .{driver.capabilities.artifact_format} 檔案操作。"
            ),
        )

    async with printer_registry.get_dispatch_lock(driver.printer_id):
        if _auto_triggered and not driver.config.auto_dispatch_next:
            return {
                "success": False,
                "dispatched": False,
                "printer_id": driver.printer_id,
                "printer_name": driver.name,
                "message": f"機台「{driver.name}」自動放行已解除，略過自動開印。",
                "remaining_queue_count": 0,
            }
        telemetry = await driver.get_telemetry()
        if not telemetry.is_connected:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"無法連線到列印機「{driver.name}」，請確認機台已開機並連上網路。",
            )
        if telemetry.state not in PRINT_READY_STATES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"機台「{driver.name}」目前狀態為 '{telemetry.state.value}'（非空閒就緒狀態），無法調度新任務。",
            )

        all_orders = order_store.list_all(limit=None)
        queued_orders = [o for o in all_orders if o.get("status") == "queued"]
        queued_orders.sort(key=lambda x: x.get("created_at", ""))

        target_order = None
        if target_order_id:
            for o in queued_orders:
                if o.get("id") == target_order_id or o.get("orderId") == target_order_id:
                    target_order = o
                    break
            if not target_order:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"訂單 {target_order_id} 狀態已變更，無法調度開印。",
                )
        else:
            printer_queued = [o for o in queued_orders if _order_belongs_to_printer(o, driver.printer_id)]
            if printer_queued:
                target_order = printer_queued[0]

        if not target_order:
            return {
                "success": False,
                "dispatched": False,
                "printer_id": driver.printer_id,
                "printer_name": driver.name,
                "message": f"機台「{driver.name}」目前排隊佇列中無待印訂單 (Queue is empty)。",
                "remaining_queue_count": 0,
            }

        actual_order_id = target_order.get("id") or target_order.get("orderId")
        gcode_filename = target_order.get("filename") or target_order.get("gcode_filename") or f"{actual_order_id}.gcode"

        # 切片設定檔相容性檢查：若機台有綁定 profile_ids 則依機台綁定比對；否則預設機台比對全域啟用 3MF
        order_prof_id = target_order.get("profile_id")
        order_cfg_hash = target_order.get("config_hash")
        if driver.config.profile_ids:
            if order_prof_id and order_prof_id not in driver.config.profile_ids:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"訂單切片檔 ({order_prof_id}) 不在機台「{driver.name}」允許之設定檔清單內。",
                )
        elif driver.config.is_default:
            try:
                current_prof = load_3mf_profile(None)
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

        baseline_tl = await _snapshot_timelapse_baseline(driver)
        dispatched = await driver.dispatch_artifact(target_path, order=target_order)
        if not dispatched:
            if _auto_triggered:
                set_printer_auto_dispatch_state(driver.printer_id, False)
                logger.warning(
                    f"⚠️ 自動放行開印失敗，已保留訂單 {actual_order_id} 於 queued 並自動解除「{driver.name}」放行狀態。"
                )
            else:
                order_store.update(actual_order_id, {"status": "failed"})
                cleanup_gcode_if_unreferenced(target_path.name, exclude_order_id=actual_order_id)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"向「{driver.name}」上傳或啟動列印時失敗，請檢查機台連線。",
            )

        order_updates = {
            "status": "printing",
            "printer_id": driver.printer_id,
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        if baseline_tl is not None:
            order_updates["timelapse_baseline_files"] = baseline_tl
        order_store.update(actual_order_id, order_updates)
        # 只要該機台成功啟動任何列印任務，立即解除一次性自動放行，避免完工後成品尚未清床又自動撞機
        if driver.config.auto_dispatch_next:
            set_printer_auto_dispatch_state(driver.printer_id, False)
        from app.services.notifications.mailer import schedule_order_printing_email
        schedule_order_printing_email(actual_order_id)
        await printer_registry.get_camera_broadcaster(driver.printer_id).disconnect_other_orders(actual_order_id)
        cleanup_gcode_if_unreferenced(target_path.name, exclude_order_id=actual_order_id)

        remaining_count = len(
            [
                o
                for o in queued_orders
                if (o.get("id") or o.get("orderId")) != actual_order_id
                and _order_belongs_to_printer(o, driver.printer_id)
            ]
        )

    logger.info(f"🚀 已成功下發開印訂單: {actual_order_id} -> {driver.name} ({driver.printer_id}, 檔案: {target_path.name})")

    return {
        "success": True,
        "dispatched": True,
        "order_id": actual_order_id,
        "printer_id": driver.printer_id,
        "printer_name": driver.name,
        "filename": target_path.name,
        "printer_state": "printing",
        "auto_dispatch_next": False,
        "remaining_queue_count": remaining_count,
        "message": f"訂單 {actual_order_id} ({target_path.name}) 已成功下發至「{driver.name}」開始列印！剩餘排隊數: {remaining_count}",
    }


async def try_auto_dispatch_order(order_id: str) -> bool:
    """
    若指定訂單歸屬之機台已開啟「放行下一單自動開印」，且處於連線空閒狀態，
    則自動下發開印並於啟動後立即解除一次性放行旗標。
    """
    order = order_store.get(order_id)
    if not order or order.get("status") != "queued":
        return False

    driver = printer_registry.resolve_for_order(order)
    if (
        driver is None
        or not driver.config.enabled
        or not driver.capabilities.supports_remote_dispatch
        or not driver.config.auto_dispatch_next
    ):
        return False

    try:
        res = await execute_dispatch_next(
            target_order_id=order_id,
            printer_id=driver.printer_id,
            _auto_triggered=True,
        )
        if res.get("dispatched"):
            logger.info(
                f"⚡ 自動放行觸發成功：訂單 {order_id} 已自動下發至「{driver.name}」開印（已自動解除放行）。"
            )
            return True
        return False
    except HTTPException as exc:
        logger.warning(
            f"⚠️ 自動放行略過 (訂單 {order_id} -> {driver.name}): {exc.detail}"
        )
        return False
    except Exception as exc:
        logger.warning(
            f"⚠️ 自動放行發生非預期錯誤 (訂單 {order_id} -> {driver.name}): {exc}"
        )
        return False


def schedule_auto_dispatch_for_order(order_id: str) -> asyncio.Task | None:
    """在訂單進入 queued 後以背景任務檢查並觸發單機一次性自動放行開印（不阻塞結帳／回呼回應）。"""
    if not order_id:
        return None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    return loop.create_task(try_auto_dispatch_order(order_id))


async def build_print_queue_snapshot(printer_id: str | None = None) -> dict:
    """查詢當前在佇列中等待開印的訂單清單與機台狀態（支援依 printer_id 篩選）。"""
    all_orders = order_store.list_all(limit=None)
    queued_orders = [o for o in all_orders if o.get("status") == "queued"]
    queued_orders.sort(key=lambda x: x.get("created_at", ""))

    driver = printer_registry.get(printer_id)
    if printer_id and driver:
        queued_orders = [o for o in queued_orders if _order_belongs_to_printer(o, driver.printer_id)]

    telemetry = await driver.get_telemetry() if driver else PrinterTelemetry(error_message="尚未設定列印機")

    queue_list = []
    for idx, o in enumerate(queued_orders, start=1):
        resolved_drv = printer_registry.resolve_for_order(o)
        queue_list.append(
            {
                "queue_position": idx,
                "order_id": o.get("id") or o.get("orderId"),
                "printer_id": resolved_drv.printer_id if resolved_drv else (o.get("printer_id") or ""),
                "printer_name": resolved_drv.name if resolved_drv else "",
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
        "printer_id": driver.printer_id if driver else None,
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
    printer_id: str | None = None,
    extra_updates: dict | None = None,
    cleanup_gcode: bool = False,
) -> list[str]:
    """將進行中的訂單標記為指定結束狀態（stopped / cancelled），多機台時僅影響該台機台訂單。"""
    now_iso = datetime.now(timezone.utc).isoformat()
    payload = {"status": target_status, "finished_at": now_iso}
    if extra_updates:
        payload.update(extra_updates)

    affected: list[dict] = []
    if active_order and (active_order.get("id") or active_order.get("orderId")):
        affected = [active_order]
    elif mark_all_printing:
        all_printing = [o for o in order_store.list_all(limit=None) if o.get("status") == "printing"]
        if printer_id:
            affected = [o for o in all_printing if _order_belongs_to_printer(o, printer_id)]
        else:
            affected = all_printing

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
                    for other in order_store.list_all(limit=None)
                )
                if not still_needed:
                    drv = printer_registry.get(printer_id) if printer_id else printer_registry.resolve_for_order(o)
                    if drv:
                        await drv.delete_remote_artifact(safe)
    return updated_ids


async def execute_emergency_stop(
    active_order: dict | None = None,
    mark_all_printing: bool = False,
    printer_id: str | None = None,
) -> dict:
    """共用的緊急停止 (M112) 與訂單狀態中止邏輯（多機台精準作用於指定機台）。"""
    driver = printer_registry.get(printer_id) if printer_id else (
        printer_registry.resolve_for_order(active_order) if active_order else printer_registry.get_default()
    )
    if not driver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到指定的列印機: {printer_id}")
    if not driver.capabilities.supports_emergency_stop:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台「{driver.name}」({driver.driver_type}) 不支援遠端 M112 急停指令。",
        )

    success = await driver.emergency_stop()
    if not success:
        return {"success": False, "printer_id": driver.printer_id, "message": f"機台「{driver.name}」緊急停止訊號發送失敗"}

    await mark_active_printing_orders(
        "stopped",
        active_order=active_order,
        mark_all_printing=mark_all_printing,
        printer_id=driver.printer_id,
    )
    return {
        "success": True,
        "printer_id": driver.printer_id,
        "message": f"已對「{driver.name}」觸發緊急停止 (M112)！MCU 已緊急停機，後續需執行韌體重啟方能復歸。",
    }


async def execute_cancel_print(
    identity: str | None = None,
    reason: str = "",
    printer_id: str | None = None,
) -> dict:
    """溫和終止指定機台目前列印任務（不觸發 M112 韌體重啟），並同步標記該機台印中訂單為 cancelled。"""
    driver = printer_registry.get(printer_id)
    if not driver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到指定的列印機: {printer_id}")
    if not driver.capabilities.supports_cancel:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台「{driver.name}」({driver.driver_type}) 不支援遠端終止列印指令。",
        )

    telemetry = await driver.get_telemetry()
    if not telemetry.is_connected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"無法連線到列印機「{driver.name}」，請確認機台連線狀態。",
        )
    if telemetry.state not in (PrinterState.PRINTING, PrinterState.PAUSED):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台「{driver.name}」目前為 '{telemetry.state.value}'，並非列印中或暫停狀態，無法執行終止列印。",
        )

    success = await driver.cancel_print()
    if not success:
        return {"success": False, "printer_id": driver.printer_id, "message": f"「{driver.name}」終止列印指令發送失敗，請檢查機台狀態。"}

    extra = {"cancelled_at": datetime.now(timezone.utc).isoformat()}
    if identity:
        extra["cancelled_by"] = identity
    if reason:
        extra["admin_note"] = reason
    cancelled_ids = await mark_active_printing_orders(
        "cancelled",
        mark_all_printing=True,
        printer_id=driver.printer_id,
        extra_updates=extra,
        cleanup_gcode=True,
    )
    return {
        "success": True,
        "printer_id": driver.printer_id,
        "cancelled_orders": cancelled_ids,
        "message": f"已對「{driver.name}」發送 CANCEL_PRINT 溫和終止目前列印，韌體保持連線無須重啟。",
    }

