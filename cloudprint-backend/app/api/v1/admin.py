"""
CloudPrint Backend — 管理後台 API (/api/v1/admin/*)

統一受 require_admin 雙軌驗證保護：
- Authorization: Bearer <ADMIN_TOKEN>
- 或 Cloudflare Zero Trust Access JWT (Cf-Access-Jwt-Assertion)
"""

import asyncio
from datetime import datetime, timezone
import io
import json
import logging
from pathlib import Path
import re
from typing import Any
from urllib.parse import quote
import zipfile

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, Response, StreamingResponse
import httpx
from pydantic import BaseModel, Field

from app.commerce.base import PaymentConfigError
from app.commerce.providers.ecpay import ecpay_settings
from app.config import settings
from app.commerce.router import (
    apply_verified_payment_result,
    get_payment_gateway,
    schedule_partner_status_callback,
)
from app.services.core.admin_auth import require_admin
from app.services.core.log_stream import (
    log_broadcaster,
    matches_log_filter,
    parse_level_floor,
)
from app.services.core.r2_storage import is_r2_upload_configured
from app.services.notifications.mailer import (
    schedule_order_completed_email,
    schedule_order_confirmed_email,
    schedule_order_printing_email,
    schedule_order_shipped_email,
    send_order_completed_email,
    send_order_confirmed_email,
    send_order_printing_email,
    send_order_shipped_email,
    send_payment_info_email,
    send_test_email,
)
from app.services.notifications.telegram import (
    detect_telegram_chat_id,
    send_telegram_test_message,
)
from app.services.printer.base import PrinterConfig, SENSITIVE_DRIVER_OPTION_KEYS
from app.services.printer.camera_auth import CAMERA_TICKET_TTL_SEC, issue_camera_ticket
from app.services.printer.drivers import build_printer_driver
from app.services.printer.moonraker import PrinterState, PrinterTelemetry
from app.services.printer.registry import printer_registry
from app.services.orders.store import FULFILLMENT_DIR, cleanup_fulfillment_artifact, order_store
from app.services.printer.dispatcher import (
    DispatchNextRequest,
    EmergencyStopRequest,
    PRINT_READY_STATES,
    cleanup_gcode_if_unreferenced,
    execute_cancel_print,
    execute_dispatch_next,
    execute_emergency_stop,
    mark_active_printing_orders,
    resolve_or_download_gcode,
    schedule_auto_dispatch_for_order,
    set_printer_auto_dispatch_state,
    telemetry_to_dict,
)
from app.services.core.runtime_config import runtime_config
from app.services.slicing.profiles import (
    MAX_PROFILE_UPLOAD_BYTES,
    SlicerProfileError,
    profile_manager,
    resolve_order_filament_meta,
)
from app.services.slicing.stats import slice_stats

logger = logging.getLogger(__name__)

router = APIRouter()

SOURCE_MODELS_DIR = Path("./data/source_models")
_SOURCE_MODEL_KEY_RE = re.compile(r"^[0-9a-f]{16}\.(stl|3mf)$")
_MAX_SOURCE_MODEL_BYTES = 100 * 1024 * 1024


def _build_attachment_disposition(filename: str) -> str:
    """建立符合 RFC 5987 與傳統 ASCII 備援的 Content-Disposition attachment 標頭。"""
    clean = Path(str(filename or "model.stl").replace("\\", "/")).name
    clean = re.sub(r'[\r\n"\\]+', "_", clean).strip() or "model.stl"
    ascii_fallback = re.sub(r"[^\x20-\x7e]+", "_", clean).strip("_. ")
    if not ascii_fallback or not re.search(r"[A-Za-z0-9]", ascii_fallback):
        ext = Path(clean).suffix or ".bin"
        ascii_fallback = f"model{ext}"
    encoded = quote(clean, safe="")
    return f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{encoded}'


def _read_bounded_file(path: Path, max_bytes: int = _MAX_SOURCE_MODEL_BYTES) -> bytes | None:
    if not path.is_file():
        return None
    size = path.stat().st_size
    if size <= 0 or size > max_bytes:
        return None
    return path.read_bytes()


async def _fetch_r2_source_model_bytes(key: str) -> bytes | None:
    public_domain = (settings.r2_public_domain or "").strip().rstrip("/")
    if not public_domain or not _SOURCE_MODEL_KEY_RE.fullmatch(key):
        return None
    url = f"{public_domain}/models/{key}"
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            async with client.stream("GET", url) as resp:
                if resp.status_code != 200:
                    return None
                cl_header = resp.headers.get("content-length")
                if cl_header and cl_header.isdigit() and int(cl_header) > _MAX_SOURCE_MODEL_BYTES:
                    logger.warning(f"⚠️ R2 原始模型超過 100MB 上限，已跳過: {key}")
                    return None
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > _MAX_SOURCE_MODEL_BYTES:
                        logger.warning(f"⚠️ R2 原始模型串流超過 100MB 上限，已中止: {key}")
                        return None
                    chunks.append(chunk)
                data = b"".join(chunks)
                return data if data else None
    except Exception as e:
        logger.warning(f"⚠️ 自 R2 下載原始模型失敗 ({key}): {e}")
        return None


class AdminOrderActionRequest(BaseModel):
    reason: str = Field(default="", max_length=200, description="操作備註或取消原因")


class AdminConfirmRequest(BaseModel):
    confirm: bool = Field(..., description="必須明確帶入 confirm=true 以確認機台操作")
    reason: str = Field(default="", max_length=200, description="選填操作原因")
    printer_id: str | None = Field(default=None, description="目標列印機 ID（選填，預設為系統預設機台）")


class AdminPrinterActionRequest(BaseModel):
    printer_id: str | None = Field(default=None, description="目標列印機 ID（選填，預設為系統預設機台）")


class AdminAssignPrinterRequest(BaseModel):
    printer_id: str = Field(..., min_length=2, max_length=32, description="目標列印機 ID")


class AdminPrinterPayload(BaseModel):
    id: str | None = Field(default=None, min_length=2, max_length=32, description="機台唯一代號（小寫英數/底線/連字號）")
    name: str = Field(..., min_length=1, max_length=80, description="顯示名稱")
    driver: str = Field(default="moonraker", description="驅動類型：moonraker、bambu_bridge 或 manual")
    enabled: bool = True
    is_default: bool = False
    artifact_format: str = Field(default="", description="檔案格式：gcode 或 3mf（留空自動依驅動決定）")
    max_colors: int = Field(default=1, ge=1, le=16)
    material_label: str | None = Field(default=None, max_length=80, description="前台顯示之自訂耗材名稱（選填）")
    profile_ids: list[str] = Field(default_factory=list, description="綁定之 .3mf 切片設定檔 ID 清單")
    tags: list[str] = Field(default_factory=list, description="機台標籤（例：klipper, bambu_ams）")
    host: str = Field(default="", max_length=512, description="列印機連線位址（如 http://192.168.0.156:7125）")
    timeout_sec: float = Field(default=10.0, ge=2.0, le=60.0)
    webcam_stream_url: str = Field(default="", max_length=512)
    webcam_snapshot_url: str = Field(default="", max_length=512)
    camera_flip_vertical: bool = True
    camera_mirror_horizontal: bool = False
    timelapse_enabled: bool = True
    use_global_auth: bool = True
    api_key: str | None = Field(default=None, max_length=256)
    cf_access_client_id: str | None = Field(default=None, max_length=256)
    cf_access_client_secret: str | None = Field(default=None, max_length=256)
    clear_api_key: bool = False
    clear_cf_access: bool = False
    clear_driver_secret: bool = False
    driver_options: dict[str, str] | None = None


class AdminResendEmailRequest(BaseModel):
    event: str = Field(
        ...,
        pattern=r"^(payment_info_issued|order_confirmed|order_printing|order_completed|order_shipped)$",
        description="重寄事件：payment_info_issued、order_confirmed、order_printing、order_completed 或 order_shipped",
    )


class AdminShipOrderRequest(BaseModel):
    tracking_number: str = Field(default="", max_length=64, description="7-ELEVEN 交貨便單號／物流追蹤編號（選填）")
    note: str = Field(default="", max_length=200, description="出貨備註（選填）")
    send_email: bool = Field(default=True, description="標記已出貨時是否自動寄送出貨通知信")


class AdminReprintOrderRequest(BaseModel):
    dispatch_immediately: bool = Field(default=False, description="是否重新排隊後立即下發開印（預設 false，確認清床後再手動開印）")
    printer_id: str | None = Field(default=None, description="選填：改派至指定列印機重印")
    reason: str = Field(default="", max_length=200, description="重印原因備註（選填）")


class AdminTestEmailRequest(BaseModel):
    to_email: str = Field(..., min_length=3, max_length=254, description="接收測試信的電子郵件地址")


class AdminTelegramTestRequest(BaseModel):
    bot_token: str | None = Field(default=None, max_length=256, description="選填草稿 Bot Token（留空使用已儲存設定）")
    chat_id: str | None = Field(default=None, max_length=64, description="選填草稿 Chat ID（留空使用已儲存設定）")


class AdminTelegramDetectRequest(BaseModel):
    bot_token: str | None = Field(default=None, max_length=256, description="選填草稿 Bot Token（留空使用已儲存設定）")


class AdminMarkStatusRequest(BaseModel):
    status: str = Field(..., pattern=r"^(printing|completed)$", description="目標狀態：printing 或 completed")
    send_completion_email: bool = Field(default=True, description="標記為 completed 時是否自動寄送完工通知信")


class PricingConfigPatch(BaseModel):
    price_per_gram: int = Field(ge=1, le=500)
    price_per_hour: int = Field(default=30, ge=0, le=500)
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
    max_uses: int = Field(default=0, ge=0, le=100000)


class SiteConfigPatch(BaseModel):
    printer_display_name: str = Field(default="", max_length=80)
    material_display_name: str = Field(default="", max_length=80)
    site_announcement: str = Field(default="", max_length=240)
    contact_email: str = Field(default="", max_length=120)
    contact_phone: str = Field(default="", max_length=40)
    contact_line_url: str | None = Field(default=None, max_length=200)
    contact_hours: str = Field(default="", max_length=80)
    contact_location: str = Field(default="", max_length=80)
    camera_flip_vertical: bool = True
    camera_mirror_horizontal: bool = False


class OperationsConfigPatch(BaseModel):
    max_upload_size_mb: int = Field(ge=1, le=200)
    slice_timeout_sec: int = Field(ge=15, le=600)


class NotificationsConfigPatch(BaseModel):
    telegram_enabled: bool = True
    telegram_bot_token: str | None = Field(default=None, max_length=256)
    clear_telegram_bot_token: bool = False
    telegram_chat_id: str | None = Field(default=None, max_length=64)
    admin_order_email_enabled: bool = True


class AdminConfigUpdateRequest(BaseModel):
    pricing: PricingConfigPatch | None = None
    commerce: CommerceConfigPatch | None = None
    coupons: list[CouponItemPayload] | None = None
    site: SiteConfigPatch | None = None
    operations: OperationsConfigPatch | None = None
    notifications: NotificationsConfigPatch | None = None


async def _build_fleet_status_list(all_orders: list[dict]) -> list[dict]:
    """並行查詢群組中所有已註冊列印機之即時狀態、佇列數與能力宣告（憑證欄位已遮罩）。"""
    drivers = printer_registry.list_printers(include_disabled=True)

    async def _fetch_one(drv) -> tuple[str, PrinterTelemetry]:
        if not drv.config.enabled:
            return drv.printer_id, PrinterTelemetry(error_message="機台已停用")
        try:
            return drv.printer_id, await drv.get_telemetry()
        except Exception as e:
            logger.warning(f"查詢機台即時狀態失敗 ({drv.printer_id}): {e}")
            return drv.printer_id, PrinterTelemetry(error_message=str(e))

    pairs = await asyncio.gather(*(_fetch_one(d) for d in drivers)) if drivers else []
    telemetry_map = dict(pairs)

    queue_counts: dict[str, int] = {}
    printing_orders: dict[str, str] = {}
    for o in all_orders:
        st = o.get("status")
        if st not in ("queued", "printing"):
            continue
        assigned = printer_registry.resolve_for_order(o)
        if not assigned:
            continue
        pid = assigned.printer_id
        if st == "queued":
            queue_counts[pid] = queue_counts.get(pid, 0) + 1
        elif st == "printing" and pid not in printing_orders:
            printing_orders[pid] = str(o.get("id") or o.get("orderId") or "")

    fleet: list[dict] = []
    for drv in drivers:
        t = telemetry_map.get(drv.printer_id) or PrinterTelemetry()
        t_dict = telemetry_to_dict(t, driver=drv)
        t_dict["raw_filename"] = Path(t.filename or "").name if t.filename else None
        entry = drv.config.to_admin_dict(capabilities=drv.capabilities)
        entry["telemetry"] = t_dict
        entry["queue_count"] = queue_counts.get(drv.printer_id, 0)
        entry["printing_order_id"] = printing_orders.get(drv.printer_id)
        entry["camera_stream_paused"] = printer_registry.get_camera_broadcaster(drv.printer_id).customer_stream_paused
        fleet.append(entry)
    return fleet


def _enrich_admin_order(order: dict) -> dict:
    """為後台訂單清單附掛正向解析之機台 ID、名稱、驅動與能力，讓前端不需硬編碼機種特例。"""
    enriched = dict(order)
    drv = printer_registry.resolve_for_order(order)
    if drv:
        enriched["resolved_printer_id"] = drv.printer_id
        enriched["printer_name"] = drv.name
        enriched["printer_driver"] = drv.driver_type
        enriched["printer_capabilities"] = drv.capabilities.to_dict()
    else:
        enriched["resolved_printer_id"] = str(order.get("printer_id") or "")
        enriched["printer_name"] = str(order.get("printer_id") or order.get("printer_tag") or "未指派機台")
        enriched["printer_driver"] = "manual"
        enriched["printer_capabilities"] = {
            "supports_remote_dispatch": False,
            "supports_telemetry": False,
            "supports_camera": False,
            "supports_timelapse": False,
            "supports_manual_status": True,
            "artifact_format": "3mf" if order.get("source_3mf_filename") else "gcode",
            "max_colors": 1,
        }
    gcode_stem = Path(str(order.get("gcode_filename") or "")).stem
    enriched["has_source_models"] = bool(
        order.get("source_models")
        or order.get("source_3mf_filename")
        or (gcode_stem and (settings.upload_path / f"{gcode_stem}.stl").is_file())
    )
    enriched.update(resolve_order_filament_meta(enriched, driver=drv))
    return enriched


@router.get("/orders", summary="管理員取得所有訂單與多機台群組即時狀態")
async def admin_list_orders(
    status_filter: str | None = Query(default=None, alias="status", description="依訂單狀態篩選"),
    printer_id: str | None = Query(default=None, description="依指派列印機 ID 篩選（選填）"),
    limit: int = Query(default=200, ge=1, le=500),
    identity: str = Depends(require_admin),
):
    all_orders = order_store.list_all(limit=None)
    counts: dict[str, int] = {
        "all": len(all_orders),
        "pending_payment": 0,
        "queued": 0,
        "printing": 0,
        "completed": 0,
        "shipped": 0,
        "payment_failed": 0,
        "cancelled": 0,
        "failed": 0,
        "stopped": 0,
    }
    for o in all_orders:
        st = str(o.get("status") or "")
        if st in counts:
            counts[st] += 1

    enriched_all = [_enrich_admin_order(o) for o in all_orders]
    filtered = enriched_all
    if status_filter and status_filter != "all":
        filtered = [o for o in filtered if o.get("status") == status_filter]
    if printer_id and printer_id != "all":
        clean_pid = printer_id.strip().lower()
        filtered = [o for o in filtered if (o.get("resolved_printer_id") or "").lower() == clean_pid]
    filtered = filtered[:limit]

    fleet = await _build_fleet_status_list(all_orders)
    default_pid = printer_registry.get_default_id()

    return {
        "success": True,
        "identity": identity,
        "counts": counts,
        "orders": filtered,
        "printers": fleet,
        "default_printer_id": default_pid,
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
        "progress": 0,
        "seen_on_printer": False,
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
    schedule_auto_dispatch_for_order(order_id)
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

    if req.event == "payment_info_issued":
        res = await send_payment_info_email(order_id, force=True)
    elif req.event == "order_confirmed":
        res = await send_order_confirmed_email(order_id, force=True)
    elif req.event == "order_printing":
        res = await send_order_printing_email(order_id, force=True)
    elif req.event == "order_shipped":
        res = await send_order_shipped_email(order_id, force=True)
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


@router.post("/notifications/telegram/test", summary="管理員發送 Telegram Bot 測試推播")
async def admin_send_telegram_test(
    req: AdminTelegramTestRequest | None = None,
    identity: str = Depends(require_admin),
):
    draft_token = (req.bot_token or "").strip() if req and req.bot_token else None
    draft_chat = (req.chat_id or "").strip() if req and req.chat_id else None
    try:
        res = await send_telegram_test_message(bot_token=draft_token, chat_id=draft_chat)
    except RuntimeError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    logger.info(f"🔔 管理員 ({identity}) 觸發 Telegram Bot 測試推播成功")
    return res


@router.post("/notifications/telegram/detect-chat", summary="管理員自動偵測 Telegram Bot 最近對話的 Chat ID")
async def admin_detect_telegram_chat(
    req: AdminTelegramDetectRequest | None = None,
    identity: str = Depends(require_admin),
):
    draft_token = (req.bot_token or "").strip() if req and req.bot_token else None
    try:
        res = await detect_telegram_chat_id(bot_token=draft_token)
    except RuntimeError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    logger.info(f"🔍 管理員 ({identity}) 偵測到 Telegram Chat ID: {res.get('chat_id')}")
    return res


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
        except PaymentConfigError as e:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e)) from e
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
    cleanup_fulfillment_artifact(order_id)

    logger.info(f"🗑️ 管理員 ({identity}) 已刪除訂單紀錄 {order_id}")
    return {"success": True, "deleted_order_id": order_id}


@router.get("/orders/{order_id}/artifact-3mf", summary="管理員下載訂單附帶之 .3mf 工程檔")
async def admin_download_order_artifact_3mf(
    order_id: str,
    identity: str = Depends(require_admin),
):
    order = order_store.get(order_id)
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到訂單: {order_id}")

    artifact_name = Path(str(order.get("source_3mf_filename") or "")).name
    if not artifact_name:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="此訂單未附帶 .3mf 工程檔。")

    target_path = (FULFILLMENT_DIR / artifact_name).resolve()
    fulfillment_root = FULFILLMENT_DIR.resolve()
    if fulfillment_root not in target_path.parents or not target_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到對應的 .3mf 檔案，可能已被清理。")

    ext_id = str(order.get("external_order_id") or order_id).strip()
    safe_dl_name = f"{Path(ext_id).name}.3mf"
    logger.info(f"⬇️ 管理員 ({identity}) 下載訂單 .3mf: {order_id} ({artifact_name})")
    return FileResponse(
        path=target_path,
        filename=safe_dl_name,
        media_type="model/3mf",
    )


@router.get("/orders/{order_id}/source-model", summary="管理員下載訂單原始上傳模型（單檔直下或批次 ZIP）")
async def admin_download_order_source_model(
    order_id: str,
    identity: str = Depends(require_admin),
):
    order = order_store.get(order_id)
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到訂單: {order_id}")

    safe_order_id = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(order_id).name).strip("_") or "order"
    collected: list[tuple[str, bytes]] = []

    raw_entries = order.get("source_models")
    if isinstance(raw_entries, list) and raw_entries:
        src_root = SOURCE_MODELS_DIR.resolve()
        upload_root = settings.upload_path.resolve()
        for entry in raw_entries[:20]:
            if not isinstance(entry, dict):
                continue
            key = str(entry.get("key") or "").strip().lower()
            if not _SOURCE_MODEL_KEY_RE.fullmatch(key):
                continue
            orig_name = Path(str(entry.get("filename") or key).replace("\\", "/")).name[:128] or key

            raw_bytes: bytes | None = None
            src_candidate = (SOURCE_MODELS_DIR / key).resolve()
            if src_root in src_candidate.parents:
                raw_bytes = _read_bounded_file(src_candidate)

            if raw_bytes is None:
                upload_candidate = (settings.upload_path / key).resolve()
                if upload_root in upload_candidate.parents:
                    raw_bytes = _read_bounded_file(upload_candidate)

            if raw_bytes is None:
                raw_bytes = await _fetch_r2_source_model_bytes(key)

            if raw_bytes:
                collected.append((orig_name, raw_bytes))

    # 舊訂單備援路徑：1) FULFILLMENT_DIR/{order_id}.3mf  2) uploads/{job_id}.stl 或 uploads/{job_id}_*.stl
    if not collected:
        fulfillment_root = FULFILLMENT_DIR.resolve()
        fulfillment_candidate = (FULFILLMENT_DIR / f"{Path(order_id).name}.3mf").resolve()
        if fulfillment_root in fulfillment_candidate.parents:
            raw_3mf = _read_bounded_file(fulfillment_candidate)
            if raw_3mf:
                collected.append((fulfillment_candidate.name, raw_3mf))

    if not collected:
        raw_ref = str(order.get("gcode_filename") or order.get("filename") or "").strip()
        job_id = Path(raw_ref).stem
        if job_id and re.fullmatch(r"[A-Za-z0-9_-]+", job_id):
            upload_root = settings.upload_path.resolve()
            single_stl = (settings.upload_path / f"{job_id}.stl").resolve()
            if upload_root in single_stl.parents:
                raw_stl = _read_bounded_file(single_stl)
                if raw_stl:
                    collected.append((single_stl.name, raw_stl))

            if not collected and settings.upload_path.is_dir():
                for part_path in sorted(settings.upload_path.glob(f"{job_id}_*.stl")):
                    resolved_part = part_path.resolve()
                    if upload_root in resolved_part.parents:
                        part_bytes = _read_bounded_file(resolved_part)
                        if part_bytes:
                            collected.append((resolved_part.name, part_bytes))

    if not collected:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="找不到此訂單的原始模型檔案（舊訂單或檔案已過期清理）",
        )

    logger.info(f"⬇️ 管理員 ({identity}) 下載訂單原始模型: {order_id} (共 {len(collected)} 件)")
    if len(collected) == 1:
        orig_name, raw_bytes = collected[0]
        safe_orig_name = Path(orig_name.replace("\\", "/")).name[:128] or "model.stl"
        return Response(
            content=raw_bytes,
            media_type="application/octet-stream",
            headers={"Content-Disposition": _build_attachment_disposition(f"{safe_order_id}_{safe_orig_name}")},
        )

    buf = io.BytesIO()
    seen_names: set[str] = set()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, (orig_name, raw_bytes) in enumerate(collected, start=1):
            base_name = Path(orig_name.replace("\\", "/")).name[:128] or f"model_{idx}.stl"
            arcname = base_name
            if arcname in seen_names:
                stem = Path(base_name).stem
                suffix = Path(base_name).suffix
                n = 2
                while f"{stem}_{n}{suffix}" in seen_names:
                    n += 1
                arcname = f"{stem}_{n}{suffix}"
            seen_names.add(arcname)
            zf.writestr(arcname, raw_bytes)

    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{safe_order_id}_models.zip"'},
    )


@router.post("/orders/{order_id}/assign-printer", summary="管理員將未開印訂單指派至指定列印機")
async def admin_assign_order_printer(
    order_id: str,
    req: AdminAssignPrinterRequest,
    identity: str = Depends(require_admin),
):
    order = order_store.get(order_id)
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到訂單: {order_id}")

    cur_status = str(order.get("status") or "")
    if cur_status in ("printing", "completed", "shipped"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"訂單目前為 '{cur_status}'，無法在列印中或完工後更換指派機台。",
        )

    driver = printer_registry.get(req.printer_id)
    if not driver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到指定的列印機: {req.printer_id}")
    if not driver.config.enabled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台「{driver.name}」目前為停用狀態，請先啟用再指派訂單。",
        )

    updated = order_store.update(
        order_id,
        {
            "printer_id": driver.printer_id,
            "updated_by": identity,
        },
    )
    logger.info(f"🔀 管理員 ({identity}) 將訂單 {order_id} 改派至機台 {driver.printer_id} ({driver.name})")
    return {
        "success": True,
        "order": _enrich_admin_order(updated or order),
        "message": f"已將訂單 {order_id} 指派至「{driver.name}」。",
    }


@router.post("/orders/{order_id}/mark-status", summary="管理員手動更新手動履約型機台工單狀態")
async def admin_mark_manual_order_status(
    order_id: str,
    req: AdminMarkStatusRequest,
    identity: str = Depends(require_admin),
):
    order = order_store.get(order_id)
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到訂單: {order_id}")

    driver = printer_registry.resolve_for_order(order)
    if driver and not driver.capabilities.supports_manual_status:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"機台「{driver.name}」支援自動化遙測與遠端派工，請透過「開印此筆」與機台狀態自動流轉，無需手動標記。",
        )

    cur_status = str(order.get("status") or "")
    if req.status == "printing" and cur_status not in ("queued", "failed", "stopped"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"訂單目前狀態為 '{cur_status}'，僅排隊中工單可標記為列印中。",
        )
    if req.status == "completed" and cur_status not in ("queued", "printing"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"訂單目前狀態為 '{cur_status}'，無法標記為已完工。",
        )

    now_iso = datetime.now(timezone.utc).isoformat()
    updates: dict = {"status": req.status, "updated_by": identity}
    if driver and not order.get("printer_id"):
        updates["printer_id"] = driver.printer_id
    if req.status == "printing":
        updates["started_at"] = order.get("started_at") or now_iso
        updates["progress"] = 5
    else:
        updates["finished_at"] = now_iso
        updates["progress"] = 100

    updated = order_store.update(order_id, updates)
    logger.info(
        f"🏷️ 管理員 ({identity}) 手動標記工單 {order_id} "
        f"(printer={driver.printer_id if driver else (order.get('printer_id') or 'unassigned')}) -> {req.status}"
    )

    if req.status == "printing":
        schedule_order_printing_email(order_id)
        if driver:
            await printer_registry.get_camera_broadcaster(driver.printer_id).disconnect_other_orders(order_id)
    elif req.status == "completed" and req.send_completion_email:
        schedule_order_completed_email(order_id)
    if updated:
        schedule_partner_status_callback(updated, f"order_{req.status}")

    return {"success": True, "order": _enrich_admin_order(updated or order)}


@router.post("/orders/{order_id}/ship", summary="管理員標記訂單為已出貨並寄送出貨通知信")
async def admin_ship_order(
    order_id: str,
    req: AdminShipOrderRequest | None = None,
    identity: str = Depends(require_admin),
):
    order = order_store.get(order_id)
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到訂單: {order_id}")

    cur_status = str(order.get("status") or "")
    if cur_status not in ("completed", "shipped"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"訂單目前狀態為 '{cur_status}'，僅已完成列印的訂單可標記為已出貨。",
        )

    clean_tracking = (req.tracking_number if req else "").strip()
    clean_note = (req.note if req else "").strip()
    should_send_email = True if req is None else bool(req.send_email)

    now_iso = datetime.now(timezone.utc).isoformat()
    updates: dict = {
        "status": "shipped",
        "progress": 100,
        "shipped_at": order.get("shipped_at") or now_iso,
        "shipped_by": identity,
        "updated_by": identity,
    }
    if clean_tracking or cur_status == "completed":
        updates["tracking_number"] = clean_tracking or str(order.get("tracking_number") or "")
    if clean_note:
        updates["admin_note"] = clean_note

    updated = order_store.update(order_id, updates)
    logger.info(
        f"📦 管理員 ({identity}) 已標記訂單 {order_id} 為已出貨"
        + (f" (物流單號: {updates.get('tracking_number')})" if updates.get("tracking_number") else "")
    )

    if should_send_email:
        schedule_order_shipped_email(order_id)
    if updated and cur_status != "shipped":
        schedule_partner_status_callback(updated, "order_shipped")

    return {"success": True, "order": _enrich_admin_order(updated or order)}


@router.post("/orders/{order_id}/reprint", summary="管理員重新列印訂單（自動自本機或 R2 還原切片檔並重排佇列）")
async def admin_reprint_order(
    order_id: str,
    req: AdminReprintOrderRequest | None = None,
    identity: str = Depends(require_admin),
):
    order = order_store.get(order_id)
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到訂單: {order_id}")

    cur_status = str(order.get("status") or "")
    if cur_status not in ("completed", "failed", "stopped", "cancelled"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"訂單目前狀態為 '{cur_status}'，僅已完成、失敗、急停或已取消之訂單可執行重印。",
        )

    target_pid = (req.printer_id if req else None) or None
    driver = printer_registry.get(target_pid) if target_pid else printer_registry.resolve_for_order(order)
    if target_pid and not driver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到指定的列印機: {target_pid}")
    if driver and not driver.config.enabled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台「{driver.name}」目前已停用，無法指派重印。",
        )

    # 若為一般 G-code 訂單，先確認本機或 R2 仍找得到切片檔（避免重排後變成無檔可印的死單）
    is_manual_3mf = bool(order.get("source_3mf_filename")) and (
        not driver or not driver.capabilities.supports_remote_dispatch
    )
    gcode_name = str(order.get("gcode_filename") or order.get("filename") or "").strip()
    if not is_manual_3mf:
        if not gcode_name:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="此訂單沒有對應的 G-code 切片檔名，無法重印。",
            )
        restored = await resolve_or_download_gcode(Path(gcode_name).name)
        if not restored or not restored.exists():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"找不到切片檔 ({Path(gcode_name).name})，本機與 R2 皆無存檔，無法直接重印。",
            )

    now_iso = datetime.now(timezone.utc).isoformat()
    next_reprint_count = int(order.get("reprint_count") or 0) + 1
    notifications = dict(order.get("notifications") or {})
    # 清除舊的完工通知紀錄，讓重印完工後能重新上傳新縮時並寄出完工信（保留已付款確認信紀錄避免重複寄）
    notifications.pop("order_completed", None)

    updates: dict = {
        "status": "queued",
        "progress": 0,
        "seen_on_printer": False,
        "started_at": "",
        "finished_at": "",
        "timelapse_url": "",
        "timelapse_key": "",
        "error_message": "",
        "reprint_count": next_reprint_count,
        "last_reprint_at": now_iso,
        "last_reprint_by": identity,
        "updated_by": identity,
        "notifications": notifications,
    }
    if driver:
        updates["printer_id"] = driver.printer_id
    reason = (req.reason if req else "").strip()
    if reason:
        updates["admin_note"] = reason

    updated = order_store.update(order_id, updates)
    logger.info(
        f"🔄 管理員 ({identity}) 已將訂單 {order_id} 加入重印佇列 (第 {next_reprint_count} 次重印"
        + (f", 原因: {reason}" if reason else "")
        + ")"
    )

    dispatch_immediately = bool(req and req.dispatch_immediately)
    if dispatch_immediately and driver and driver.capabilities.supports_remote_dispatch:
        try:
            dispatch_res = await execute_dispatch_next(target_order_id=order_id, printer_id=driver.printer_id)
            latest = order_store.get(order_id) or updated or order
            return {
                "success": True,
                "dispatched": bool(dispatch_res.get("dispatched")),
                "reprint_count": next_reprint_count,
                "order": _enrich_admin_order(latest),
                "message": f"訂單 {order_id} 已啟動第 {next_reprint_count} 次重印並下發至「{driver.name}」！",
            }
        except HTTPException as exc:
            latest = order_store.get(order_id) or updated or order
            return {
                "success": True,
                "dispatched": False,
                "reprint_count": next_reprint_count,
                "order": _enrich_admin_order(latest),
                "message": f"訂單 {order_id} 已重新排入佇列（第 {next_reprint_count} 次重印），但尚未立即開印：{exc.detail}",
            }

    return {
        "success": True,
        "dispatched": False,
        "reprint_count": next_reprint_count,
        "order": _enrich_admin_order(updated or order),
        "message": f"訂單 {order_id} 已重新排入列印佇列（第 {next_reprint_count} 次重印），清理熱床後即可按「開印此筆」。",
    }


# ── 多印表機群組管理 API (/api/v1/admin/printers/*) ────────────────


@router.get("/printers", summary="管理員取得所有已註冊列印機、能力與即時狀態")
async def admin_list_printers(identity: str = Depends(require_admin)):
    all_orders = order_store.list_all(limit=None)
    fleet = await _build_fleet_status_list(all_orders)
    return {
        "success": True,
        "identity": identity,
        "default_printer_id": printer_registry.get_default_id(),
        "printers": fleet,
    }


@router.post("/printers/test-connection", summary="管理員測試草稿或既有列印機連線（支援未儲存前驗證）")
async def admin_test_printer_draft(
    req: AdminPrinterPayload,
    identity: str = Depends(require_admin),
):
    raw = req.model_dump()
    if not raw.get("id"):
        raw["id"] = "probe_draft"

    # 若針對既有已儲存機台進行測試且未重填機密欄位，補回既有機密以利真實測試
    existing = runtime_config.get_printer(raw["id"]) if req.id else None
    if existing:
        if not raw.get("clear_api_key") and not raw.get("api_key"):
            raw["api_key"] = existing.get("api_key", "")
        if not raw.get("clear_cf_access"):
            if not raw.get("cf_access_client_id"):
                raw["cf_access_client_id"] = existing.get("cf_access_client_id", "")
            if not raw.get("cf_access_client_secret"):
                raw["cf_access_client_secret"] = existing.get("cf_access_client_secret", "")
        if not raw.get("clear_driver_secret") and existing.get("driver_options"):
            merged_opts = dict(raw.get("driver_options") or {})
            for sk in SENSITIVE_DRIVER_OPTION_KEYS:
                if not merged_opts.get(sk) and existing["driver_options"].get(sk):
                    merged_opts[sk] = existing["driver_options"][sk]
            raw["driver_options"] = merged_opts

    try:
        cfg = PrinterConfig.from_dict(raw)
        if cfg.driver in ("moonraker", "bambu_bridge") and not cfg.host:
            raise ValueError("Moonraker / Bambu Bridge 機台必須填寫主機網址（host）才能測試連線")
        ephemeral_drv = build_printer_driver(cfg)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    try:
        result = await ephemeral_drv.test_connection()
    finally:
        await ephemeral_drv.close()

    return {
        "success": bool(result.get("connected")),
        "printer_id": cfg.id,
        "driver": cfg.driver,
        **result,
    }


@router.post("/printers", summary="管理員新增列印機至群組（持久化寫入 data/runtime_config.json）")
async def admin_create_printer(
    req: AdminPrinterPayload,
    identity: str = Depends(require_admin),
):
    if not (req.id or "").strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="新增列印機必須提供機台代號 (id)")
    try:
        saved = runtime_config.upsert_printer(req.model_dump(), is_create=True)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    printer_registry.reload()
    all_orders = order_store.list_all(limit=None)
    fleet = await _build_fleet_status_list(all_orders)
    created_entry = next((p for p in fleet if p["id"] == saved["id"]), None)
    logger.info(f"🖨️ 管理員 ({identity}) 新增列印機: {saved['id']} ({saved['driver']} / {saved['name']})")
    return {
        "success": True,
        "printer": created_entry,
        "printers": fleet,
        "default_printer_id": printer_registry.get_default_id(),
        "message": f"已新增列印機「{saved['name']}」({saved['id']}) 並即時套用！",
    }


@router.put("/printers/{printer_id}", summary="管理員更新既有列印機設定（含 IP、鏡頭、綁定設定檔與憑證）")
async def admin_update_printer(
    printer_id: str,
    req: AdminPrinterPayload,
    identity: str = Depends(require_admin),
):
    payload = req.model_dump()
    payload["id"] = printer_id
    try:
        saved = runtime_config.upsert_printer(payload, is_create=False)
    except KeyError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    printer_registry.reload()
    all_orders = order_store.list_all(limit=None)
    fleet = await _build_fleet_status_list(all_orders)
    updated_entry = next((p for p in fleet if p["id"] == saved["id"]), None)
    logger.info(f"🖨️ 管理員 ({identity}) 更新列印機: {saved['id']} ({saved['driver']} / {saved['name']})")
    return {
        "success": True,
        "printer": updated_entry,
        "printers": fleet,
        "default_printer_id": printer_registry.get_default_id(),
        "message": f"已儲存列印機「{saved['name']}」設定並熱重載完成！",
    }


@router.delete("/printers/{printer_id}", summary="管理員自群組移除列印機")
async def admin_delete_printer(
    printer_id: str,
    identity: str = Depends(require_admin),
):
    clean_id = printer_id.strip().lower()
    all_orders = order_store.list_all(limit=None)
    for o in all_orders:
        if o.get("status") != "printing":
            continue
        assigned = printer_registry.resolve_for_order(o)
        if assigned and assigned.printer_id == clean_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"機台 '{clean_id}' 目前有進行中的列印訂單 ({o.get('id') or o.get('orderId')})，無法移除。",
            )

    try:
        runtime_config.delete_printer(clean_id)
    except KeyError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))

    printer_registry.reload()
    fleet = await _build_fleet_status_list(all_orders)
    logger.info(f"🗑️ 管理員 ({identity}) 已移除列印機: {clean_id}")
    return {
        "success": True,
        "deleted_printer_id": clean_id,
        "printers": fleet,
        "default_printer_id": printer_registry.get_default_id(),
        "message": f"已移除列印機「{clean_id}」。",
    }


class AdminAutoDispatchNextRequest(BaseModel):
    enabled: bool = Field(..., description="是否開啟一次性「放行下一單自動開印」")
    dispatch_if_queued: bool = Field(
        default=True,
        description="開啟當下若該機台佇列已有待印訂單且機台空閒，是否立即自動開印並自動解除放行",
    )


@router.post(
    "/printers/{printer_id}/auto-dispatch-next",
    summary="切換單台列印機的一次性「放行下一單自動開印」（開印後自動解除）",
)
async def admin_set_printer_auto_dispatch_next(
    printer_id: str,
    req: AdminAutoDispatchNextRequest,
    identity: str = Depends(require_admin),
):
    drv = printer_registry.get(printer_id)
    if not drv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到列印機: {printer_id}")

    if not req.enabled:
        set_printer_auto_dispatch_state(drv.printer_id, False)
        logger.info(f"🛑 管理員 ({identity}) 已取消機台「{drv.name}」({drv.printer_id}) 的自動放行下一單")
        return {
            "success": True,
            "printer_id": drv.printer_id,
            "printer_name": drv.name,
            "auto_dispatch_next": False,
            "dispatched_immediately": False,
            "message": f"已取消「{drv.name}」的自動放行下一單設定。",
        }

    if not drv.config.enabled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台「{drv.name}」目前已停用，無法開啟自動放行。",
        )
    if not drv.capabilities.supports_remote_dispatch:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台「{drv.name}」不支援遠端自動開印，無法開啟自動放行。",
        )

    telemetry = await drv.get_telemetry()
    if telemetry.is_connected and telemetry.state in (PrinterState.PRINTING, PrinterState.PAUSED):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台「{drv.name}」目前仍在列印中，請待完工並清理熱床後再開啟自動放行下一單。",
        )

    set_printer_auto_dispatch_state(drv.printer_id, True)
    logger.info(f"⚡ 管理員 ({identity}) 已開啟機台「{drv.name}」({drv.printer_id}) 一次性自動放行下一單")

    if req.dispatch_if_queued and telemetry.is_connected and telemetry.state in PRINT_READY_STATES:
        queued_for_printer = [
            o
            for o in order_store.list_all(limit=None)
            if o.get("status") == "queued"
            and (assigned := printer_registry.resolve_for_order(o)) is not None
            and assigned.printer_id == drv.printer_id
        ]
        if queued_for_printer:
            res = await execute_dispatch_next(printer_id=drv.printer_id, _auto_triggered=True)
            if res.get("dispatched"):
                return {
                    "success": True,
                    "printer_id": drv.printer_id,
                    "printer_name": drv.name,
                    "auto_dispatch_next": False,
                    "dispatched_immediately": True,
                    "order_id": res.get("order_id"),
                    "message": (
                        f"已立即自動開印佇列訂單 {res.get('order_id')} 至「{drv.name}」，"
                        "並已自動解除一次性放行。"
                    ),
                }

    return {
        "success": True,
        "printer_id": drv.printer_id,
        "printer_name": drv.name,
        "auto_dispatch_next": True,
        "dispatched_immediately": False,
        "message": f"已開啟「{drv.name}」自動放行：下一筆新單入列將自動開印（開印後自動解除）。",
    }


@router.post("/printers/{printer_id}/test", summary="管理員測試指定已儲存列印機連線")
async def admin_test_saved_printer(
    printer_id: str,
    identity: str = Depends(require_admin),
):
    drv = printer_registry.get(printer_id)
    if not drv:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到列印機: {printer_id}")
    result = await drv.test_connection()
    return {
        "success": bool(result.get("connected")),
        "printer_id": drv.printer_id,
        "driver": drv.driver_type,
        **result,
    }


# ── 機台即時控制 API (/api/v1/admin/printer/*，皆支援指定 printer_id) ────


@router.post("/printer/dispatch", summary="管理員開印下一筆或指定訂單")
async def admin_dispatch_print(
    req: DispatchNextRequest | None = None,
    identity: str = Depends(require_admin),
):
    logger.info(
        f"🚀 管理員 ({identity}) 觸發開印調度 "
        f"(order_id={req.order_id if req else None}, printer_id={req.printer_id if req else None})"
    )
    return await execute_dispatch_next(
        req.order_id if req else None,
        printer_id=req.printer_id if req else None,
    )


@router.post("/printer/pause", summary="管理員暫停目前列印任務（不關閉韌體）")
async def admin_pause_print(
    req: AdminPrinterActionRequest | None = None,
    printer_id: str | None = Query(default=None, description="目標列印機 ID（選填）"),
    identity: str = Depends(require_admin),
):
    target_pid = (req.printer_id if req and req.printer_id else None) or printer_id
    driver = printer_registry.get(target_pid)
    if not driver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到列印機: {target_pid}")
    if not driver.capabilities.supports_pause_resume:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"機台「{driver.name}」不支援遠端暫停指令。")

    telemetry = await driver.get_telemetry()
    if not telemetry.is_connected:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"機台「{driver.name}」目前未連線，無法暫停。")
    if telemetry.state != PrinterState.PRINTING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台「{driver.name}」目前為 '{telemetry.state.value}'，僅列印中狀態可執行暫停。",
        )
    ok = await driver.pause_print()
    if not ok:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"「{driver.name}」暫停指令發送失敗。")
    logger.info(f"⏸️ 管理員 ({identity}) 已暫停機台 {driver.printer_id} 之目前列印任務")
    return {"success": True, "printer_id": driver.printer_id, "message": f"已對「{driver.name}」發送暫停指令，熱床與噴頭保持待命狀態。"}


@router.post("/printer/resume", summary="管理員繼續已暫停的列印任務")
async def admin_resume_print(
    req: AdminPrinterActionRequest | None = None,
    printer_id: str | None = Query(default=None, description="目標列印機 ID（選填）"),
    identity: str = Depends(require_admin),
):
    target_pid = (req.printer_id if req and req.printer_id else None) or printer_id
    driver = printer_registry.get(target_pid)
    if not driver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到列印機: {target_pid}")
    if not driver.capabilities.supports_pause_resume:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"機台「{driver.name}」不支援遠端繼續指令。")

    telemetry = await driver.get_telemetry()
    if not telemetry.is_connected:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"機台「{driver.name}」目前未連線，無法繼續列印。")
    if telemetry.state != PrinterState.PAUSED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台「{driver.name}」目前為 '{telemetry.state.value}'，僅暫停狀態可繼續列印。",
        )
    ok = await driver.resume_print()
    if not ok:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"「{driver.name}」繼續列印指令發送失敗。")
    logger.info(f"▶️ 管理員 ({identity}) 已繼續機台 {driver.printer_id} 列印任務")
    return {"success": True, "printer_id": driver.printer_id, "message": f"已對「{driver.name}」發送繼續列印指令！"}


@router.post("/printer/cancel", summary="管理員溫和終止目前列印任務（CANCEL_PRINT，不重啟韌體）")
async def admin_cancel_print(
    req: AdminConfirmRequest | None = None,
    printer_id: str | None = Query(default=None, description="目標列印機 ID（選填）"),
    identity: str = Depends(require_admin),
):
    reason = req.reason.strip() if req and req.reason else ""
    target_pid = (req.printer_id if req and req.printer_id else None) or printer_id
    logger.warning(f"⏹️ 管理員 ({identity}) 觸發溫和終止列印 (CANCEL_PRINT, printer={target_pid})")
    return await execute_cancel_print(identity=identity, reason=reason, printer_id=target_pid)


@router.post("/printer/firmware-restart", summary="管理員執行 Klipper 韌體重啟（M112 後復歸用）")
async def admin_firmware_restart(
    req: AdminConfirmRequest,
    identity: str = Depends(require_admin),
):
    if not req.confirm:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="必須帶入 confirm: true 才能重啟韌體。")
    driver = printer_registry.get(req.printer_id)
    if not driver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到列印機: {req.printer_id}")
    if not driver.capabilities.supports_firmware_restart:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"機台「{driver.name}」不支援韌體重啟指令。")

    telemetry = await driver.get_telemetry()
    if telemetry.state == PrinterState.PRINTING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台「{driver.name}」目前正在列印中，請先暫停或終止列印後再重啟韌體。",
        )
    ok = await driver.firmware_restart()
    if not ok:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"「{driver.name}」韌體重啟指令發送失敗。")
    await mark_active_printing_orders("stopped", mark_all_printing=True, printer_id=driver.printer_id)
    logger.warning(f"🔄 管理員 ({identity}) 已執行 {driver.printer_id} FIRMWARE_RESTART")
    return {
        "success": True,
        "printer_id": driver.printer_id,
        "message": f"已對「{driver.name}」發送 FIRMWARE_RESTART 指令，MCU 將於數秒內重新就緒。",
    }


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
    logger.warning(f"🚨 管理員 ({identity}) 觸發機台緊急停止 (M112, printer={req.printer_id})！")
    return await execute_emergency_stop(mark_all_printing=True, printer_id=req.printer_id)


class CameraPauseRequest(BaseModel):
    paused: bool = Field(..., description="True 暫停顧客端即時串流，False 恢復顧客端即時串流")


@router.post("/printers/{printer_id}/camera-pause", summary="管理員暫停或恢復指定機台對顧客端之即時影像串流")
async def admin_toggle_customer_camera_pause(
    printer_id: str,
    req: CameraPauseRequest,
    identity: str = Depends(require_admin),
):
    driver = printer_registry.get(printer_id)
    if not driver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到指定的列印機: {printer_id}")
    cam_bc = printer_registry.get_camera_broadcaster(driver.printer_id)
    paused = await cam_bc.set_customer_stream_paused(req.paused)
    if paused:
        logger.info(f"🙈 管理員 ({identity}) 已暫停機台「{driver.name}」({driver.printer_id}) 顧客端即時串流")
    else:
        logger.info(f"👁️ 管理員 ({identity}) 已恢復機台「{driver.name}」({driver.printer_id}) 顧客端即時串流")
    return {
        "success": True,
        "printer_id": driver.printer_id,
        "camera_stream_paused": paused,
        "message": (
            f"已暫停「{driver.name}」顧客端即時畫面（管理員監控維持可見）"
            if paused
            else f"已恢復「{driver.name}」顧客端即時畫面！"
        ),
    }


@router.post("/printer/camera/ticket", summary="管理員不限狀態隨時取得指定機台即時攝影機連線票券")
async def admin_camera_ticket(
    printer_id: str | None = Query(default=None, description="目標列印機 ID（選填，預設為系統預設機台）"),
    identity: str = Depends(require_admin),
):
    driver = printer_registry.get(printer_id)
    resolved_pid = driver.printer_id if driver else printer_id
    if driver is not None:
        if not driver.config.enabled:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"機台「{driver.name}」已停用，暫不啟動攝影機抓流。",
            )
        if driver.capabilities.supports_telemetry:
            latest_t = printer_registry.get_broadcaster(driver.printer_id).latest_telemetry
            if latest_t is not None and not latest_t.is_connected:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"機台「{driver.name}」目前離線或關機中，暫不啟動攝影機抓流。",
                )
        flip_v = bool(driver.config.camera_flip_vertical)
        mirror_h = bool(driver.config.camera_mirror_horizontal)
    else:
        site = runtime_config.get_site()
        flip_v = bool(site.get("camera_flip_vertical", True))
        mirror_h = bool(site.get("camera_mirror_horizontal", False))
    return {
        "ticket": issue_camera_ticket(resolved_pid),
        "printer_id": resolved_pid,
        "expires_in": int(CAMERA_TICKET_TTL_SEC),
        "camera_flip_vertical": flip_v,
        "camera_mirror_horizontal": mirror_h,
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


class ProfileActivateRequest(BaseModel):
    printer_id: str | None = Field(default=None, max_length=64, description="要綁定此 3MF 設定檔的目標列印機 ID")


@router.post("/slicer/profiles", summary="管理員上傳並驗證 OrcaSlicer .3mf 切片設定檔")
async def admin_upload_profile(
    file: UploadFile = File(..., description="從 OrcaSlicer 匯出的 .3mf 專案檔（上限 25MB）"),
    profile_id: str | None = Form(None, description="設定檔代號（選填，預設使用檔名）"),
    set_active: bool = Form(False, description="上傳後是否立即設為預設啟用設定檔"),
    printer_id: str | None = Form(None, description="上傳後要直接綁定的列印機 ID（選填）"),
    identity: str = Depends(require_admin),
):
    raw_name = (file.filename or "").strip()
    if not raw_name.lower().endswith(".3mf"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="僅接受副檔名為 .3mf 的 OrcaSlicer 專案設定檔",
        )

    target_printer_id = (printer_id or "").strip().lower()
    target_printer_cfg = None
    if target_printer_id:
        target_printer_cfg = runtime_config.get_printer(target_printer_id)
        if not target_printer_cfg:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"找不到指定的列印機: {target_printer_id}",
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

    should_set_active = bool(set_active or (target_printer_cfg and target_printer_cfg.get("is_default")))
    try:
        prof = profile_manager.save_profile(raw_bytes, candidate_id, set_active=should_set_active)
    except SlicerProfileError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))

    bound_printer_name = ""
    fleet_out = None
    if target_printer_cfg is not None:
        saved_printer = runtime_config.upsert_printer(
            {"id": target_printer_id, "profile_ids": [prof.profile_id]},
            is_create=False,
        )
        bound_printer_name = str(saved_printer.get("name") or target_printer_id)
        printer_registry.reload()
        fleet_out = await _build_fleet_status_list(order_store.list_all(limit=None))

    synced, sync_warning = await _sync_profile_to_remote(prof.profile_id, raw_bytes)
    active_id, profiles = profile_manager.list_profiles()
    logger.info(
        f"🧵 管理員 ({identity}) 上傳 3MF 設定檔 '{prof.profile_id}.3mf' "
        f"(set_active={should_set_active}, printer_id={target_printer_id or '-'}, synced={synced})"
    )
    slot_summary = (
        f"共 {len(prof.filament_slots)} 槽："
        + " / ".join(f"{s['label']} {s['filament_type']}" for s in prof.filament_slots)
        if len(prof.filament_slots) > 1
        else f"{prof.filament_type}・{prof.filament_name}"
    )
    suffix_msg = (
        f"，並綁定至機台「{bound_printer_name}」！"
        if bound_printer_name
        else ("，並設為目前預設！" if set_active else "！")
    )
    resp_body: dict[str, Any] = {
        "success": True,
        "active_profile_id": active_id,
        "profile": prof.to_dict(active_id=active_id),
        "profiles": [p.to_dict(active_id=active_id) for p in profiles],
        "orca_synced": synced,
        "orca_sync_warning": sync_warning,
        "message": f"已安全驗證並儲存「{prof.profile_id}.3mf」（{slot_summary}）{suffix_msg}",
    }
    if fleet_out is not None:
        resp_body["printers"] = fleet_out
    return resp_body


@router.delete("/slicer/profiles/{profile_id}", summary="管理員刪除後台上傳的 .3mf 設定檔")
async def admin_delete_profile(
    profile_id: str,
    identity: str = Depends(require_admin),
):
    try:
        clean_id = profile_manager.validate_profile_id(profile_id)
    except SlicerProfileError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))

    bound_printers = [
        str(p.get("name") or p.get("id"))
        for p in runtime_config.get_printers()
        if clean_id in (p.get("profile_ids") or [])
    ]
    if bound_printers:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"設定檔「{clean_id}.3mf」目前正綁定於機台「{'、'.join(bound_printers)}」，請先為該機台切換其他設定檔後再刪除。",
        )

    try:
        profile_manager.delete_profile(clean_id)
    except SlicerProfileError as e:
        if e.code == "PROFILE_NOT_FOUND":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
        if e.code == "PROFILE_IN_USE":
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


@router.post("/slicer/profiles/{profile_id}/activate", summary="管理員將 3MF 切片設定檔綁定至指定機台或設為保底預設")
async def admin_activate_profile(
    profile_id: str,
    req: ProfileActivateRequest | None = Body(default=None),
    identity: str = Depends(require_admin),
):
    target_printer_id = ((req.printer_id if req else None) or "").strip().lower()
    if target_printer_id:
        printer_cfg = runtime_config.get_printer(target_printer_id)
        if not printer_cfg:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"找不到指定的列印機: {target_printer_id}",
            )
        try:
            prof = profile_manager.get_profile(profile_id)
        except SlicerProfileError as e:
            code = status.HTTP_404_NOT_FOUND if e.code == "PROFILE_NOT_FOUND" else status.HTTP_422_UNPROCESSABLE_CONTENT
            raise HTTPException(status_code=code, detail=str(e))

        saved_printer = runtime_config.upsert_printer(
            {"id": target_printer_id, "profile_ids": [prof.profile_id]},
            is_create=False,
        )
        if saved_printer.get("is_default"):
            profile_manager.set_active_profile_id(prof.profile_id)
        printer_registry.reload()
        fleet_out = await _build_fleet_status_list(order_store.list_all(limit=None))
        active_id, profiles = profile_manager.list_profiles()
        printer_name = str(saved_printer.get("name") or target_printer_id)
        logger.info(
            f"🧵 管理員 ({identity}) 已將 3MF 設定檔 '{prof.profile_id}' 綁定至機台 '{target_printer_id}' ({printer_name})"
        )
        return {
            "success": True,
            "printer_id": target_printer_id,
            "active_profile_id": active_id,
            "profile": prof.to_dict(active_id=active_id),
            "profiles": [p.to_dict(active_id=active_id) for p in profiles],
            "printers": fleet_out,
            "message": f"已將「{prof.profile_id}.3mf」綁定至機台「{printer_name}」！",
        }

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

    fleet_drivers = printer_registry.list_printers(include_disabled=True)
    has_moonraker = any(d.driver_type == "moonraker" and bool(d.config.host) for d in fleet_drivers)

    return {
        "success": True,
        "identity": identity,
        "active_profile_id": active_id,
        "active_profile": active_profile,
        "pricing": all_cfg["pricing"],
        "commerce": all_cfg["commerce"],
        "coupons": [
            {
                **c,
                "used_count": order_store.count_coupon_usage(str(c.get("code") or "")),
            }
            for c in all_cfg["coupons"]
        ],
        "site": all_cfg["site"],
        "operations": all_cfg["operations"],
        "notifications": all_cfg["notifications"],
        "printers": all_cfg.get("printers") or [],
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
            "r2_upload_configured": is_r2_upload_configured(),
            "moonraker_configured": has_moonraker,
            "printers_count": len(fleet_drivers),
            "mailer_configured": bool(settings.mailer_url),
            "timelapse_enabled": settings.timelapse_enabled,
            "partner_api_configured": bool(settings.partner_api_key),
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


@router.get("/stats/slices", summary="管理員查詢全站切片使用統計與轉換率")
async def admin_get_slice_stats(
    days: int = Query(default=14, ge=7, le=60),
    identity: str = Depends(require_admin),
):
    all_orders = order_store.list_all(limit=None)
    paid_statuses = {"queued", "printing", "completed", "shipped"}
    paid_orders = [o for o in all_orders if str(o.get("status") or "") in paid_statuses]

    from datetime import timedelta as _td
    tw_today = (datetime.now(timezone.utc) + _td(hours=8)).strftime("%Y-%m-%d")
    today_paid = 0
    for o in paid_orders:
        raw_ts = str(o.get("paid_at") or o.get("created_at") or "").strip()
        if not raw_ts:
            continue
        try:
            dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if (dt + _td(hours=8)).strftime("%Y-%m-%d") == tw_today:
                today_paid += 1
        except ValueError:
            continue

    summary = slice_stats.get_summary(
        paid_order_count=len(paid_orders),
        today_paid_orders=today_paid,
        days=days,
    )
    return {
        "success": True,
        "identity": identity,
        **summary,
    }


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


# ── 即時系統日誌監測 API（支援跨機彙總 Backend / Orca / Mailer） ─────


_VALID_LOG_SERVICES = ("all", "backend", "orca", "mailer")


def _normalize_log_service(service: str | None) -> str:
    val = (service or "all").strip().lower()
    return val if val in _VALID_LOG_SERVICES else "all"


def _resolve_remote_log_targets() -> dict[str, tuple[str, str]]:
    """依據已設定之 REMOTE_SLICER_URL 與 MAILER_URL 解析遠端微服務日誌端點（同機 Compose 或跨機 HTTPS 皆適用）。"""
    targets: dict[str, tuple[str, str]] = {}
    raw_orca = (settings.remote_slicer_url or "").strip().rstrip("/")
    if raw_orca:
        base_orca = raw_orca[:-6] if raw_orca.endswith("/slice") else raw_orca
        targets["orca"] = (base_orca, (settings.orca_api_key or "").strip())
    raw_mailer = (settings.mailer_url or "").strip().rstrip("/")
    if raw_mailer:
        targets["mailer"] = (raw_mailer, (settings.mailer_api_key or "").strip())
    return targets


def _normalize_remote_entry(service_name: str, entry: dict) -> dict:
    item = dict(entry)
    item["service"] = service_name
    item["uid"] = f"{service_name}:{item.get('id', '')}"
    return item


async def _fetch_remote_log_snapshot(
    service_name: str,
    base_url: str,
    api_key: str,
    *,
    limit: int,
    level: str,
    q: str,
) -> tuple[list[dict], dict]:
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        async with httpx.AsyncClient(timeout=3.5) as client:
            resp = await client.get(
                f"{base_url}/logs",
                headers=headers,
                params={"limit": min(limit, 800), "level": level, "q": q},
            )
        if resp.status_code != 200:
            return [], {"state": "error", "detail": f"HTTP {resp.status_code}"}
        data = resp.json()
        raw_entries = data.get("entries") if isinstance(data, dict) else []
        entries = [
            _normalize_remote_entry(service_name, e)
            for e in (raw_entries or [])
            if isinstance(e, dict)
        ]
        return entries, {"state": "connected", "detail": ""}
    except Exception as e:
        return [], {"state": "error", "detail": str(e)[:120]}


@router.get("/logs", summary="管理員查詢最近系統日誌（支援彙總 Backend / Orca / Mailer）")
async def admin_get_logs(
    limit: int = Query(default=200, ge=1, le=3000, description="回傳最近筆數"),
    level: str = Query(default="ALL", max_length=16, description="最低等級：ALL / DEBUG / INFO / WARNING / ERROR"),
    q: str = Query(default="", max_length=120, description="關鍵字過濾"),
    service: str = Query(default="all", max_length=16, description="來源服務：all / backend / orca / mailer"),
    identity: str = Depends(require_admin),
):
    target_service = _normalize_log_service(service)
    remote_targets = _resolve_remote_log_targets()
    services_status: dict[str, dict] = {
        "backend": {"state": "connected", "detail": ""},
        "orca": {"state": "unconfigured", "detail": "未設定 REMOTE_SLICER_URL"},
        "mailer": {"state": "unconfigured", "detail": "未設定 MAILER_URL"},
    }

    merged: list[dict] = []
    if target_service in ("all", "backend"):
        merged.extend(log_broadcaster.snapshot(limit=limit, level=level, query=q))

    remote_tasks: list[tuple[str, asyncio.Task]] = []
    for svc_name in ("orca", "mailer"):
        if svc_name in remote_targets:
            if target_service in ("all", svc_name):
                base_url, api_key = remote_targets[svc_name]
                remote_tasks.append(
                    (
                        svc_name,
                        asyncio.create_task(
                            _fetch_remote_log_snapshot(svc_name, base_url, api_key, limit=limit, level=level, q=q)
                        ),
                    )
                )
            else:
                services_status[svc_name] = {"state": "configured", "detail": ""}

    for svc_name, task in remote_tasks:
        entries, st = await task
        services_status[svc_name] = st
        merged.extend(entries)

    merged.sort(key=lambda e: (str(e.get("ts") or ""), int(e.get("id") or 0)))
    return {
        "success": True,
        "identity": identity,
        "service": target_service,
        "services": services_status,
        "entries": merged[-limit:],
        **log_broadcaster.stats(),
    }


@router.get("/logs/stream", summary="管理員即時訂閱多服務日誌串流 (SSE：Backend + Orca + Mailer)")
async def admin_stream_logs(
    tail: int = Query(default=200, ge=0, le=3000, description="連線初期回填最近幾筆日誌"),
    level: str = Query(default="ALL", max_length=16, description="最低等級過濾"),
    q: str = Query(default="", max_length=120, description="關鍵字過濾"),
    service: str = Query(default="all", max_length=16, description="來源服務：all / backend / orca / mailer"),
    identity: str = Depends(require_admin),
):
    target_service = _normalize_log_service(service)
    min_levelno = parse_level_floor(level)
    remote_targets = _resolve_remote_log_targets()
    services_status: dict[str, dict] = {
        "backend": {"state": "connected", "detail": ""},
        "orca": {"state": "unconfigured", "detail": "未設定 REMOTE_SLICER_URL"},
        "mailer": {"state": "unconfigured", "detail": "未設定 MAILER_URL"},
    }

    want_backend = target_service in ("all", "backend")
    local_sub_id: int | None = None
    local_queue: asyncio.Queue[dict] | None = None
    if want_backend:
        try:
            local_sub_id, local_queue = log_broadcaster.subscribe()
        except RuntimeError as e:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(e))

    # 1. 平行拉取初始歷史日誌（遠端設有 3.5s 逾時上限，避免單一微服務異常拖慢開頁）
    initial_entries: list[dict] = []
    last_ids: dict[str, int] = {"backend": 0, "orca": 0, "mailer": 0}
    if want_backend and tail > 0:
        local_init = log_broadcaster.snapshot(limit=tail, level=level, query=q)
        initial_entries.extend(local_init)
        if local_init:
            last_ids["backend"] = int(local_init[-1].get("id") or 0)

    active_remotes: list[tuple[str, str, str]] = []
    init_remote_tasks: list[tuple[str, asyncio.Task]] = []
    for svc_name in ("orca", "mailer"):
        if svc_name in remote_targets:
            base_url, api_key = remote_targets[svc_name]
            if target_service in ("all", svc_name):
                active_remotes.append((svc_name, base_url, api_key))
                if tail > 0:
                    init_remote_tasks.append(
                        (
                            svc_name,
                            asyncio.create_task(
                                _fetch_remote_log_snapshot(svc_name, base_url, api_key, limit=tail, level=level, q=q)
                            ),
                        )
                    )
                else:
                    services_status[svc_name] = {"state": "connecting", "detail": ""}
            else:
                services_status[svc_name] = {"state": "configured", "detail": ""}

    for svc_name, task in init_remote_tasks:
        entries, st = await task
        services_status[svc_name] = st
        initial_entries.extend(entries)
        if entries:
            last_ids[svc_name] = max(int(e.get("id") or 0) for e in entries)

    initial_entries.sort(key=lambda e: (str(e.get("ts") or ""), int(e.get("id") or 0)))
    if tail > 0 and len(initial_entries) > tail:
        initial_entries = initial_entries[-tail:]

    merged_queue: asyncio.Queue[tuple[str, dict]] = asyncio.Queue(maxsize=400)

    def _push_merged(kind: str, payload: dict) -> None:
        if merged_queue.full():
            try:
                merged_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            merged_queue.put_nowait((kind, payload))
        except asyncio.QueueFull:
            pass

    async def _pump_local() -> None:
        assert local_queue is not None
        while True:
            entry = await local_queue.get()
            eid = int(entry.get("id") or 0)
            if eid <= last_ids["backend"]:
                continue
            last_ids["backend"] = eid
            if matches_log_filter(entry, min_levelno=min_levelno, query=q):
                _push_merged("log", entry)

    async def _pump_remote(svc_name: str, base_url: str, api_key: str) -> None:
        headers = {"Accept": "text/event-stream"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        first_connect = True
        while True:
            try:
                # 首次連線已經由 init 快照補齊，只需 tail=0；斷線重連時補抓 tail=30 並靠 last_ids 去重
                req_tail = 0 if first_connect else 30
                first_connect = False
                async with httpx.AsyncClient(timeout=httpx.Timeout(connect=5.0, read=None, write=5.0, pool=5.0)) as client:
                    async with client.stream(
                        "GET",
                        f"{base_url}/logs/stream",
                        headers=headers,
                        params={"tail": req_tail, "level": level, "q": q},
                    ) as resp:
                        if resp.status_code != 200:
                            services_status[svc_name] = {"state": "error", "detail": f"HTTP {resp.status_code}"}
                            _push_merged("status", {"services": dict(services_status)})
                            await asyncio.sleep(5.0)
                            continue

                        if services_status.get(svc_name, {}).get("state") != "connected":
                            services_status[svc_name] = {"state": "connected", "detail": ""}
                            _push_merged("status", {"services": dict(services_status)})

                        event_type = "message"
                        data_lines: list[str] = []
                        async for line in resp.aiter_lines():
                            if line == "":
                                if data_lines:
                                    try:
                                        payload = json.loads("\n".join(data_lines))
                                        if event_type == "log" and isinstance(payload, dict):
                                            eid = int(payload.get("id") or 0)
                                            if eid > last_ids[svc_name]:
                                                last_ids[svc_name] = eid
                                                norm = _normalize_remote_entry(svc_name, payload)
                                                if matches_log_filter(norm, min_levelno=min_levelno, query=q):
                                                    _push_merged("log", norm)
                                        elif event_type == "init" and isinstance(payload, dict):
                                            for raw_e in payload.get("entries") or []:
                                                if not isinstance(raw_e, dict):
                                                    continue
                                                eid = int(raw_e.get("id") or 0)
                                                if eid > last_ids[svc_name]:
                                                    last_ids[svc_name] = eid
                                                    norm = _normalize_remote_entry(svc_name, raw_e)
                                                    if matches_log_filter(norm, min_levelno=min_levelno, query=q):
                                                        _push_merged("log", norm)
                                    except Exception:
                                        pass
                                event_type = "message"
                                data_lines = []
                            elif line.startswith("event:"):
                                event_type = line[6:].strip()
                            elif line.startswith("data:"):
                                data_lines.append(line[5:].strip())
            except asyncio.CancelledError:
                raise
            except Exception as e:
                services_status[svc_name] = {"state": "error", "detail": str(e)[:120]}
                _push_merged("status", {"services": dict(services_status)})
                await asyncio.sleep(5.0)

    async def event_generator():
        tasks: list[asyncio.Task] = []
        try:
            init_payload = {
                "service": target_service,
                "services": dict(services_status),
                "entries": initial_entries,
                **log_broadcaster.stats(),
            }
            yield f"event: init\ndata: {json.dumps(init_payload, ensure_ascii=False)}\n\n"

            if want_backend and local_queue is not None:
                tasks.append(asyncio.create_task(_pump_local()))
            for svc_name, base_url, api_key in active_remotes:
                tasks.append(asyncio.create_task(_pump_remote(svc_name, base_url, api_key)))

            while True:
                try:
                    kind, payload = await asyncio.wait_for(merged_queue.get(), timeout=20.0)
                    yield f"event: {kind}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            for t in tasks:
                t.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            if local_sub_id is not None:
                log_broadcaster.unsubscribe(local_sub_id)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/logs/clear", summary="管理員清空即時日誌緩衝區（可指定服務或全部）")
async def admin_clear_logs(
    service: str = Query(default="all", max_length=16, description="all / backend / orca / mailer"),
    identity: str = Depends(require_admin),
):
    target_service = _normalize_log_service(service)
    cleared_map: dict[str, int] = {}

    if target_service in ("all", "backend"):
        cleared_map["backend"] = log_broadcaster.clear()
        logger.info(f"🧹 管理員 ({identity}) 已清空 Backend 即時日誌緩衝區（清除 {cleared_map['backend']} 筆）")

    remote_targets = _resolve_remote_log_targets()
    for svc_name in ("orca", "mailer"):
        if target_service in ("all", svc_name) and svc_name in remote_targets:
            base_url, api_key = remote_targets[svc_name]
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
            try:
                async with httpx.AsyncClient(timeout=4.0) as client:
                    resp = await client.post(f"{base_url}/logs/clear", headers=headers)
                if resp.status_code == 200:
                    cleared_map[svc_name] = int(resp.json().get("cleared") or 0)
            except Exception as e:
                logger.warning(f"⚠️ 清空遠端 {svc_name} 日誌緩衝區失敗: {e}")

    return {"success": True, "cleared": sum(cleared_map.values()), "by_service": cleared_map}


