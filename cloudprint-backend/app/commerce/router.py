"""
CloudPrint Commerce — 獨立金流與物流 API 路由 (/api/v1/commerce/*)

端點總覽（與特定金流/物流品牌解耦）：
- GET  /api/v1/commerce/config                  -> 查詢當前啟用的金流與物流供應商模式
- POST /api/v1/commerce/checkout                -> 統一結帳入口（支援免付款直入佇列 或 跳轉金流收銀台）
- POST /api/v1/commerce/webhook/{provider}      -> 接收金流商 Server-to-Server 背景付款通知 (ReturnURL)
- POST /api/v1/commerce/logistics/map           -> 產生超商電子地圖 (7-11 C2C) 選店跳轉表單
- POST /api/v1/commerce/logistics/map/callback  -> 接收超商電子地圖選店回傳並將門市資訊傳回前端視窗
"""

import asyncio
from datetime import datetime, timezone
import hashlib
import hmac
import html
import json
import logging
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Any
import urllib.parse

from fastapi import APIRouter, Header, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, PlainTextResponse
import httpx
from pydantic import BaseModel, Field

from app.commerce.base import PaymentConfigError, PaymentGateway, LogisticsGateway, WebhookVerifyResult
from app.commerce.providers.ecpay import ECPayPaymentGateway, ECPayLogisticsGateway
from app.config import settings
from app.services.orders.coupons import validate_coupon
from app.services.notifications.mailer import (
    schedule_order_confirmed_email,
    schedule_payment_info_email,
)
from app.services.slicing.gcode_utils import scan_gcode_safety
from app.services.orders.store import order_store
from app.services.core.runtime_config import calculate_order_pricing, runtime_config
from app.services.slicing.profiles import normalize_color_hex
from app.services.slicing.slicer import (
    SlicerProfileError,
    load_3mf_profile,
    parse_gcode_metadata,
    profile_manager,
    slicer_service,
)
from app.services.printer.dispatcher import (
    GCODE_NAME_RE,
    cleanup_gcode_if_unreferenced,
    resolve_or_download_gcode,
    schedule_auto_dispatch_for_order,
)

logger = logging.getLogger(__name__)

router = APIRouter()

_PAYMENT_PROVIDERS: dict[str, PaymentGateway] = {
    "ecpay": ECPayPaymentGateway(),
}

_LOGISTICS_PROVIDERS: dict[str, LogisticsGateway] = {
    "ecpay": ECPayLogisticsGateway(),
}

# ── 7-11 電子地圖短 Session 記憶（12 碼 hex 存於綠界 ExtraData，2 小時過期）──
_MAP_SESSION_TTL_SEC = 7200.0
_map_sessions_lock = threading.Lock()
_map_sessions: dict[str, tuple[str, str, float]] = {}  # session_id -> (target_origin, fallback_url, created_ts)
_partner_callback_tasks: set[asyncio.Task[Any]] = set()


def _origin_from_url(raw_url: str) -> str:
    parsed = urllib.parse.urlparse((raw_url or "").strip())
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return "*"


def register_map_session(target_origin: str, fallback_url: str) -> str:
    """註冊 12 碼短 session 供綠界 ExtraData 回傳精準 postMessage targetOrigin。"""
    now = time.time()
    sid = secrets.token_hex(6)
    clean_origin = _origin_from_url(target_origin)
    clean_fallback = (fallback_url or "").strip() or (clean_origin.rstrip("/") + "/checkout" if clean_origin != "*" else "/")
    with _map_sessions_lock:
        expired = [k for k, (_, _, ts) in _map_sessions.items() if now - ts > _MAP_SESSION_TTL_SEC]
        for k in expired:
            _map_sessions.pop(k, None)
        _map_sessions[sid] = (clean_origin, clean_fallback, now)
    return sid


def resolve_map_session(extra_data: str) -> tuple[str, str]:
    """依綠界回傳的 ExtraData 解析目標 postMessage origin 與 fallback 網址。"""
    key = (extra_data or "").strip()
    now = time.time()
    if key:
        with _map_sessions_lock:
            entry = _map_sessions.get(key)
            if entry and (now - entry[2]) <= _MAP_SESSION_TTL_SEC:
                return entry[0], entry[1]
            if entry:
                _map_sessions.pop(key, None)
    default_base = (settings.public_frontend_url or "").strip().rstrip("/")
    return _origin_from_url(default_base), (f"{default_base}/checkout" if default_base else "/checkout")


def compute_partner_signature(raw_body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


async def _deliver_partner_callback(callback_url: str, payload: dict[str, Any]) -> None:
    raw_body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ts = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        "X-Partner-Timestamp": ts,
    }
    secret = (settings.partner_webhook_secret or "").strip()
    if secret:
        headers["X-Partner-Signature"] = compute_partner_signature(raw_body, secret)

    delays = (1.0, 3.0)
    for attempt in range(len(delays) + 1):
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(callback_url, content=raw_body, headers=headers)
            if 200 <= resp.status_code < 300:
                logger.info(
                    f"🔔 Partner 回呼成功 ({payload.get('source_app')} / {payload.get('external_order_id')} -> {payload.get('event')})"
                )
                return
            logger.warning(f"⚠️ Partner 回呼回傳 HTTP {resp.status_code} (第 {attempt + 1} 次): {callback_url}")
        except Exception as e:
            logger.warning(f"⚠️ Partner 回呼連線異常 (第 {attempt + 1} 次): {e}")
        if attempt < len(delays):
            await asyncio.sleep(delays[attempt])


def schedule_partner_status_callback(order: dict[str, Any], event: str) -> asyncio.Task[Any] | None:
    """若訂單屬已註冊 Partner 且有設定 callback_url，非同步發送 HMAC-SHA256 狀態事件通知。"""
    source_app = str(order.get("source_app") or "").strip().lower()
    if not source_app:
        return None
    app_cfg = settings.get_partner_apps().get(source_app)
    callback_url = (app_cfg or {}).get("callback_url", "").strip()
    if not callback_url:
        return None

    payload = {
        "event": event,
        "source_app": source_app,
        "order_id": str(order.get("id") or order.get("orderId") or ""),
        "external_order_id": str(order.get("external_order_id") or ""),
        "status": str(order.get("status") or ""),
        "payment_status": str(order.get("payment_status") or ""),
        "merchant_trade_no": str(order.get("merchant_trade_no") or ""),
        "trade_no": str(order.get("trade_no") or ""),
        "paid_amount": int((order.get("pricing") or {}).get("total_price") or 0),
        "error_message": str(order.get("payment_error") or ""),
        "timestamp": int(time.time()),
    }
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    task = loop.create_task(_deliver_partner_callback(callback_url, payload))
    _partner_callback_tasks.add(task)
    task.add_done_callback(_partner_callback_tasks.discard)
    return task


def get_payment_gateway(provider_name: str | None = None) -> PaymentGateway | None:
    effective = runtime_config.get_commerce()["payment_provider"]
    target = (provider_name or effective or "none").strip().lower()
    if target in ("none", "mock", "direct", ""):
        return None
    return _PAYMENT_PROVIDERS.get(target)


def get_logistics_gateway(provider_name: str | None = None) -> LogisticsGateway | None:
    effective = runtime_config.get_commerce()["logistics_provider"]
    target = (provider_name or effective or "mock").strip().lower()
    if target in ("none", "mock", ""):
        return None
    return _LOGISTICS_PROVIDERS.get(target)


class ValidateCouponRequest(BaseModel):
    code: str = Field(..., max_length=32, description="欲驗證的優惠碼")


class ValidateCombineOrderRequest(BaseModel):
    order_id: str = Field(..., min_length=3, max_length=64, description="欲合併的既有未出貨訂單編號")
    phone: str = Field(..., min_length=8, max_length=32, description="訂購人手機號碼（須與原訂單相符）")


_COMBINE_ELIGIBLE_STATUSES = {"queued", "printing", "completed"}


def _validate_combine_parent_order(raw_order_id: str, norm_phone: str) -> tuple[dict[str, Any] | None, str]:
    """
    驗證欲合併寄送的主訂單是否合法且尚未出貨：
    1. 訂單必須存在且訂購人手機號碼完全一致（防止猜測他人單號套利免運或探測狀態）
    2. 狀態必須為已付款且未出貨 (queued / printing / completed)
    """
    clean_id = (raw_order_id or "").strip()
    if not clean_id or len(clean_id) > 64:
        return None, "請輸入有效的原訂單編號。"

    parent = order_store.get(clean_id)
    if not parent:
        return None, "找不到符合條件的未出貨訂單，請確認訂單編號與訂購手機號碼是否一致。"

    parent_customer = parent.get("customer") if isinstance(parent.get("customer"), dict) else {}
    parent_phone = re.sub(r"\D", "", str(parent_customer.get("phone") or parent.get("customer_phone") or ""))
    if not parent_phone or not secrets.compare_digest(parent_phone, norm_phone):
        return None, "找不到符合條件的未出貨訂單，請確認訂單編號與訂購手機號碼是否一致。"

    parent_status = str(parent.get("status") or "").strip().lower()
    resolved_id = str(parent.get("id") or parent.get("orderId") or clean_id)
    if parent_status == "shipped":
        return None, f"訂單 #{resolved_id} 已經出貨，無法再合併寄送。"
    if parent_status not in _COMBINE_ELIGIBLE_STATUSES:
        return None, f"訂單 #{resolved_id} 目前尚未完成付款或已取消，無法合併寄送。"

    return parent, ""


_SOURCE_MODEL_KEY_RE = re.compile(r"^[0-9a-f]{16}\.(stl|3mf)$")


def _sanitize_source_models(raw: Any) -> list[dict[str, str]]:
    """驗證並正規化原始模型清單（最多 20 件，防止路徑穿越與非法 key）。"""
    if not isinstance(raw, list):
        return []
    cleaned: list[dict[str, str]] = []
    for item in raw[:20]:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip().lower()
        if not _SOURCE_MODEL_KEY_RE.fullmatch(key):
            continue
        raw_name = str(item.get("filename") or key).replace("\\", "/")
        safe_name = Path(raw_name).name[:128] or key
        cleaned.append({
            "key": key,
            "r2_key": f"models/{key}",
            "filename": safe_name,
        })
    return cleaned


class UnifiedCheckoutRequest(BaseModel):
    gcode_filename: str = Field(
        ...,
        pattern=r"^[0-9a-f]{12}\.gcode$",
        description="要列印的切片產物檔名 `{job_id}.gcode`",
    )
    shipping_method: str = Field(default="cvs", description="'cvs' (7-11 店到店門市取貨)")
    customer_name: str | None = Field(default="工藝訪客", max_length=64)
    customer_phone: str | None = Field(default="", max_length=32)
    customer_email: str | None = Field(default="", max_length=128)
    shipping_store_name: str | None = Field(default="7-ELEVEN 門市", max_length=128)
    shipping_store_id: str | None = Field(default="", max_length=32)
    shipping_store_address: str | None = Field(default="", max_length=256)
    combine_notes: str | None = Field(default="", max_length=256)
    combine_order_id: str | None = Field(default=None, max_length=64, description="欲合併寄送之未出貨主訂單編號（驗證通過即免運）")
    coupon_code: str | None = Field(default=None, max_length=32)
    printer_id: str | None = Field(default=None, max_length=64)
    profile_id: str | None = Field(default=None, max_length=64)
    filament_slot: int | None = Field(default=None, ge=0, le=15)
    ams_slot: int | None = Field(default=None, ge=0, le=15)
    source_models: list[dict] | None = Field(default=None, description="已保存的原始上傳模型清單")


@router.get("/config", summary="查詢當前啟用的金流與物流設定")
async def get_commerce_config():
    commerce_cfg = runtime_config.get_commerce()
    pricing_cfg = runtime_config.get_pricing()
    return {
        "payment_provider": commerce_cfg["payment_provider"],
        "logistics_provider": commerce_cfg["logistics_provider"],
        "ecpay_test_mode": commerce_cfg["ecpay_test_mode"],
        "ecpay_payment_methods": commerce_cfg["ecpay_payment_methods"],
        "pricing": pricing_cfg,
    }


@router.post("/validate-coupon", summary="驗證優惠碼與折抵金額")
async def check_coupon(req: ValidateCouponRequest):
    info = validate_coupon(req.code)
    if not info:
        return {
            "valid": False,
            "code": req.code.strip().upper(),
            "discount": 0,
            "description": "",
            "detail": f"無效、未啟用或已過期的優惠碼: {req.code.strip().upper()}",
        }
    if info.max_uses > 0 and order_store.count_coupon_usage(info.code) >= info.max_uses:
        return {
            "valid": False,
            "code": info.code,
            "discount": 0,
            "description": "",
            "detail": f"優惠碼 '{info.code}' 已達總兌換上限，已全數兌換完畢。",
        }
    return {
        "valid": True,
        "code": info.code,
        "discount": info.discount,
        "description": info.description,
    }


@router.post("/combine/validate", summary="驗證既有未出貨訂單是否符合合併寄送免運資格")
async def validate_combine_order(req: ValidateCombineOrderRequest):
    norm_phone = re.sub(r"\D", "", req.phone or "")
    if not re.fullmatch(r"09\d{8}", norm_phone):
        return {
            "valid": False,
            "detail": "請先填寫有效的台灣手機號碼（09 開頭共 10 碼），以便驗證原訂單歸屬。",
        }
    parent, err_msg = _validate_combine_parent_order(req.order_id, norm_phone)
    if not parent:
        return {"valid": False, "detail": err_msg}

    parent_id = str(parent.get("id") or parent.get("orderId") or req.order_id.strip())
    parent_ship = parent.get("shipping") if isinstance(parent.get("shipping"), dict) else {}
    store_id = str(parent_ship.get("storeId") or "").strip()
    store_name = str(parent_ship.get("storeName") or "").strip()
    store_address = str(parent_ship.get("storeAddress") or "").strip()
    return {
        "valid": True,
        "order_id": parent_id,
        "status": str(parent.get("status") or ""),
        "store": (
            {
                "storeId": store_id,
                "storeName": store_name or "7-ELEVEN 門市",
                "storeAddress": store_address,
            }
            if store_id
            else None
        ),
    }


@router.post("/checkout", summary="統一結帳入口（支援可插拔金流跳轉或免付款排隊）")
async def create_checkout(req: UnifiedCheckoutRequest):
    norm_phone = re.sub(r"\D", "", req.customer_phone or "")
    if not re.fullmatch(r"09\d{8}", norm_phone):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="請填寫有效的台灣手機號碼（09 開頭共 10 碼）。",
        )

    # 若指定合併寄送主訂單，於伺服器端權威驗證（須同門號、已付款且尚未出貨）並同步取貨門市
    combine_order_id_clean = (req.combine_order_id or "").strip()
    combined_parent_id: str | None = None
    effective_store_id = (req.shipping_store_id or "").strip()
    effective_store_name = (req.shipping_store_name or "7-ELEVEN 門市").strip()
    effective_store_address = (req.shipping_store_address or "").strip()

    if combine_order_id_clean:
        parent_order, combine_err = _validate_combine_parent_order(combine_order_id_clean, norm_phone)
        if not parent_order:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=combine_err,
            )
        combined_parent_id = str(parent_order.get("id") or parent_order.get("orderId") or combine_order_id_clean)
        parent_ship = parent_order.get("shipping") if isinstance(parent_order.get("shipping"), dict) else {}
        parent_store_id = str(parent_ship.get("storeId") or "").strip()
        if parent_store_id:
            effective_store_id = parent_store_id
            effective_store_name = str(parent_ship.get("storeName") or effective_store_name or "7-ELEVEN 門市").strip()
            effective_store_address = str(parent_ship.get("storeAddress") or effective_store_address).strip()

    if not effective_store_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="請選擇 7-ELEVEN 取貨門市（缺少門市店號）。",
        )

    # 1. 檢索與驗證 G-code 檔案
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
        cleanup_gcode_if_unreferenced(safe_name)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"G-code 安全檢查未通過: {scan_err}",
        )

    # 2. 伺服器端權威計算價格
    weight_g = 50.0
    print_time_sec = 0
    nozzle_target: float | None = None
    bed_target: float | None = None
    try:
        weight_g, print_time_sec = parse_gcode_metadata(target_path)
    except Exception:
        cached = slicer_service.get_cached(Path(safe_name).stem)
        if cached:
            weight_g = cached.weight_g
            print_time_sec = cached.print_time_sec
            nozzle_target = cached.nozzle_target
            bed_target = cached.bed_target

    pricing_calc = calculate_order_pricing(weight_g, "cvs", print_time_sec=print_time_sec)
    raw_mat = pricing_calc["material_cost"]
    combine_shipping_applied = bool(combined_parent_id)
    raw_ship = 0 if combine_shipping_applied else pricing_calc["shipping_cost"]
    subtotal = raw_mat + raw_ship

    all_existing = order_store.list_all(limit=None)

    # 3. 驗證優惠碼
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
        if order_store.has_coupon_usage(norm_phone, coupon.code):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"此手機號碼已使用過優惠碼 '{coupon.code}'，每組門號限折抵一次。",
            )
        discount_amount = min(coupon.discount, subtotal)
        applied_coupon = coupon.code

    final_total = max(0, subtotal - discount_amount)

    # 4. 決定是否啟用外部金流供應商（若優惠碼全額折抵至 0 元則免跳轉直接入隊；線上金流最低金額保護為 6 元）
    gateway = get_payment_gateway()
    if gateway and final_total <= 0:
        gateway = None
    elif gateway and final_total < 6:
        final_total = 6
    now = datetime.now(timezone.utc)
    order_id = f"CP{now.strftime('%Y%m%d')}-{secrets.token_hex(3)}"
    access_token = secrets.token_urlsafe(24)

    queue_position = sum(1 for o in all_existing if o.get("status") in ("queued", "printing")) + 1
    initial_status = "pending_payment" if gateway else "queued"

    from app.services.printer.registry import printer_registry

    preferred_driver = None
    req_printer_id = (req.printer_id or "").strip().lower()
    if req_printer_id:
        cand_drv = printer_registry.get(req_printer_id)
        if cand_drv and not cand_drv.config.enabled:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"列印機「{cand_drv.name}」目前已停用，無法建立訂單。",
            )
        if cand_drv and cand_drv.config.enabled:
            preferred_driver = cand_drv

    enabled_printers = printer_registry.list_printers()
    active_default_prof_id = profile_manager.get_active_profile_id()

    target_profile_id: str | None = None
    req_profile_id = (req.profile_id or "").strip()
    if req_profile_id:
        bound_to_enabled = any(req_profile_id in d.config.profile_ids for d in enabled_printers)
        if req_profile_id == active_default_prof_id or bound_to_enabled:
            target_profile_id = req_profile_id

    if target_profile_id is None and preferred_driver is not None:
        for cand_pid in preferred_driver.config.profile_ids:
            try:
                load_3mf_profile(cand_pid)
                target_profile_id = cand_pid
                break
            except SlicerProfileError:
                continue

    active_prof = None
    active_profile_id = None
    active_config_hash = None
    resolved_slot = req.ams_slot if req.ams_slot is not None else req.filament_slot
    resolved_slot_meta: dict | None = None
    try:
        try:
            active_prof = load_3mf_profile(target_profile_id)
        except SlicerProfileError:
            active_prof = load_3mf_profile(None)
        active_profile_id = active_prof.profile_id
        active_config_hash = active_prof.config_hash
        if resolved_slot is not None:
            try:
                resolved_slot_meta = active_prof.get_slot(resolved_slot)
            except SlicerProfileError:
                resolved_slot = None
        if nozzle_target is None:
            nozzle_target = resolved_slot_meta["nozzle_target"] if resolved_slot_meta else active_prof.nozzle_target
        if bed_target is None:
            bed_target = resolved_slot_meta["bed_target"] if resolved_slot_meta else active_prof.bed_target
    except SlicerProfileError:
        pass

    if preferred_driver is not None:
        resolved_pid = preferred_driver.printer_id
    else:
        resolved_pid = printer_registry.resolve_printer_id_for_new_order(
            profile_id=active_profile_id or "",
        )

    assigned_drv = preferred_driver or printer_registry.get(resolved_pid)
    resolved_filament_color = normalize_color_hex(
        (resolved_slot_meta or {}).get("filament_color")
        or (active_prof.filament_color if active_prof is not None else "")
    )
    resolved_filament_type = str(
        (resolved_slot_meta or {}).get("filament_type")
        or (active_prof.filament_type if active_prof is not None else "")
    ).strip()
    resolved_build_volume = (
        {
            "x": active_prof.build_volume[0],
            "y": active_prof.build_volume[1],
            "z": active_prof.build_volume[2],
        }
        if active_prof is not None
        else None
    )

    slot_display_name = ""
    if resolved_slot is not None:
        if assigned_drv is not None:
            slot_display_name = str(
                (assigned_drv.config.driver_options or {}).get(f"slot_label_{resolved_slot}", "")
            ).strip()
        if not slot_display_name and resolved_slot_meta:
            raw_slot_name = str(resolved_slot_meta.get("filament_name") or "").strip()
            slot_display_name = re.sub(r"\s*@.*$", "", raw_slot_name).strip() or resolved_filament_type
    else:
        if assigned_drv is not None:
            slot_display_name = str(assigned_drv.config.material_label or "").strip()
        if not slot_display_name and active_prof is not None:
            raw_prof_name = str(active_prof.filament_name or "").strip()
            slot_display_name = re.sub(r"\s*@.*$", "", raw_prof_name).strip() or resolved_filament_type

    clean_source_models = _sanitize_source_models(req.source_models)

    order_record = {
        "id": order_id,
        "orderId": order_id,
        "access_token": access_token,
        "status": initial_status,
        "payment_provider": gateway.provider_name if gateway else "none",
        "payment_status": "unpaid" if gateway else "paid",
        "queue_position": queue_position,
        "progress": 0,
        "nozzle_target": nozzle_target,
        "bed_target": bed_target,
        "filename": target_path.name,
        "gcode_filename": target_path.name,
        "profile_id": active_profile_id,
        "config_hash": active_config_hash,
        "printer_id": resolved_pid,
        **({"combine_order_id": combined_parent_id} if combined_parent_id else {}),
        **({"source_models": clean_source_models} if clean_source_models else {}),
        **({"filament_type": resolved_filament_type} if resolved_filament_type else {}),
        **({"filament_color": resolved_filament_color} if resolved_filament_color else {}),
        **({"filament_display_name": slot_display_name} if slot_display_name else {}),
        **({"build_volume": resolved_build_volume} if resolved_build_volume else {}),
        **(
            {
                "filament_slot": resolved_slot,
                "ams_slot": resolved_slot,
                "filament_slot_label": (resolved_slot_meta or {}).get("label") or f"A{resolved_slot + 1}",
            }
            if resolved_slot is not None
            else {}
        ),
        "created_at": now.isoformat(),
        "customer": {
            "name": req.customer_name or "工藝訪客",
            "phone": norm_phone,
            "email": req.customer_email or "",
        },
        "shipping": {
            "method": "7-ELEVEN 店到店門市取貨",
            "shippingMethod": "cvs",
            "combineOrderId": combined_parent_id or "",
            "combineNotes": (
                (req.combine_notes or "").strip()
                or (f"合併寄送（併入 #{combined_parent_id}）" if combined_parent_id else "")
            ),
            "storeName": effective_store_name or "7-ELEVEN 門市",
            "storeId": effective_store_id,
            "storeAddress": effective_store_address,
        },
        "pricing": {
            "weight_g": round(weight_g, 2),
            "print_time_sec": int(print_time_sec),
            "material_cost": raw_mat,
            "shipping_cost": raw_ship,
            "combine_shipping_applied": combine_shipping_applied,
            "discount": discount_amount,
            "coupon_code": applied_coupon,
            "total": final_total,
            "total_price": final_total,
        },
    }

    order_store.create(order_record)
    tracking_url = f"/order/{order_id}#token={access_token}"

    # 情况 A：未啟用外部金流（直接進入 queued 排隊佇列）
    if not gateway:
        schedule_order_confirmed_email(order_id)
        schedule_auto_dispatch_for_order(order_id)
        return {
            "success": True,
            "action": "direct",
            "provider": "none",
            "order_id": order_id,
            "printer_id": resolved_pid,
            "filament_color": resolved_filament_color,
            "access_token": access_token,
            "tracking_url": tracking_url,
            "status": "queued",
            "queue_position": queue_position,
            "pricing": order_record["pricing"],
        }

    # 情況 B：啟用外部金流（例如 ECPay AioCheckOut）
    try:
        return _start_gateway_session(order_record, gateway)
    except HTTPException:
        order_store.delete(order_id)
        raise


def _start_gateway_session(order_record: dict, gateway: PaymentGateway) -> dict:
    """建立或重試外部金流結帳工作階段，並記錄最新的 MerchantTradeNo 供後續查單補單。"""
    order_id = str(order_record.get("id") or order_record.get("orderId"))
    access_token = str(order_record.get("access_token") or "")
    tracking_url = f"/order/{order_id}#token={access_token}"
    weight_g = float((order_record.get("pricing") or {}).get("weight_g") or 0)

    backend_base = (settings.public_backend_url or "").strip().rstrip("/")
    frontend_base = (settings.public_frontend_url or "").strip().rstrip("/")
    if not backend_base.startswith(("https://", "http://")):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="尚未設定有效的 PUBLIC_BACKEND_URL，無法建立外部金流回呼網址。",
        )
    return_url = f"{backend_base}/api/v1/commerce/webhook/{gateway.provider_name}"
    payment_info_url = f"{backend_base}/api/v1/commerce/payment-info/{gateway.provider_name}"

    custom_tracking = str(order_record.get("tracking_url") or "").strip()
    if custom_tracking.startswith(("https://", "http://")):
        client_back_url = custom_tracking
    else:
        if not frontend_base.startswith(("https://", "http://")):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="尚未設定有效的 PUBLIC_FRONTEND_URL，無法建立付款完成導回網址。",
            )
        client_back_url = f"{frontend_base}{tracking_url}"

    custom_item_name = str(order_record.get("item_name") or "").strip()
    if custom_item_name:
        item_name = custom_item_name
    elif order_record.get("brand_name"):
        item_name = f"{order_record['brand_name']} 3D 客製作品"
    else:
        item_name = f"CloudPrint 3D 雲端列印 ({round(weight_g, 1)}g)"

    try:
        session = gateway.build_checkout_session(
            order_record=order_record,
            item_name=item_name,
            return_url=return_url,
            client_back_url=client_back_url,
            payment_info_url=payment_info_url,
        )
    except PaymentConfigError as e:
        logger.error(f"🚨 金流設定不完整 ({gateway.provider_name}): {e}")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e)) from e

    if session.merchant_trade_no:
        attempts = list(order_record.get("trade_attempts") or [])
        if session.merchant_trade_no not in attempts:
            attempts.append(session.merchant_trade_no)
        order_store.update(
            order_id,
            {
                "status": "pending_payment",
                "payment_provider": session.provider,
                "payment_status": "unpaid",
                "payment_error": "",
                "merchant_trade_no": session.merchant_trade_no,
                "trade_attempts": attempts[-10:],
            },
        )

    return {
        "success": True,
        "action": session.action,
        "provider": session.provider,
        "order_id": order_id,
        "printer_id": str(order_record.get("printer_id") or ""),
        "filament_color": str(order_record.get("filament_color") or ""),
        "access_token": access_token,
        "tracking_url": tracking_url,
        "status": "pending_payment",
        "queue_position": order_record.get("queue_position", 1),
        "merchant_trade_no": session.merchant_trade_no,
        "checkout_url": session.checkout_url,
        "form_fields": session.form_fields,
        "pricing": order_record.get("pricing") or {},
    }


def apply_verified_payment_result(
    order_id: str,
    result: WebhookVerifyResult,
    raw_err_msg: str = "",
) -> tuple[bool, str]:
    """
    將已驗章的金流結果套用至訂單（供 Webhook 與後台主動查單共用）：
    回傳 (ok, message)。金額不符時回傳 (False, "Amount Mismatch")。
    """
    existing = order_store.get(order_id)
    if not existing:
        return True, "Order not found locally"

    if result.is_paid:
        if existing.get("payment_status") == "paid" and existing.get("status") not in ("pending_payment", "payment_failed"):
            return True, "Already paid"

        expected_total = int((existing.get("pricing") or {}).get("total_price") or 0)
        if result.paid_amount < expected_total:
            logger.error(
                f"🚨 金流金額不符！訂單 {order_id} 應付 {expected_total}，實付 {result.paid_amount}"
            )
            return False, "Amount Mismatch"

        now_iso = datetime.now(timezone.utc).isoformat()
        updates = {
            "payment_status": "paid",
            "paid_at": existing.get("paid_at") or now_iso,
            "trade_no": result.trade_no or existing.get("trade_no") or "",
            "payment_type": result.payment_type or existing.get("payment_type") or "",
            "payment_error": "",
        }
        if result.merchant_trade_no:
            updates["merchant_trade_no"] = result.merchant_trade_no
        if existing.get("status") in ("pending_payment", "payment_failed"):
            updates["status"] = "queued"
        elif existing.get("status") == "cancelled" and existing.get("payment_status") == "expired":
            updates["status"] = "queued"
            logger.warning(f"⚠️ 訂單 {order_id} 原逾時取消但已收到實付入帳，已自動恢復並排入佇列 (queued)。")
        updated = order_store.update(order_id, updates)
        logger.info(f"💰 訂單 {order_id} 付款成功 (交易號: {result.trade_no})，已排入待印佇列 (queued)！")
        schedule_order_confirmed_email(order_id)
        if updated:
            schedule_partner_status_callback(updated, "payment_paid")
            if updated.get("status") == "queued":
                schedule_auto_dispatch_for_order(order_id)
        return True, "Paid and queued"

    if result.is_pending:
        return True, result.error_message or "Payment still pending"

    latest_mtn = str(existing.get("merchant_trade_no") or "")
    if result.merchant_trade_no and latest_mtn and result.merchant_trade_no != latest_mtn:
        return True, "Ignored stale failed attempt"

    if existing.get("status") == "pending_payment":
        err_msg = (raw_err_msg or result.error_message or "付款未完成或授權失敗").strip()
        failed_order = order_store.update(
            order_id,
            {
                "payment_status": "failed",
                "status": "payment_failed",
                "trade_no": result.trade_no or existing.get("trade_no") or "",
                "payment_type": result.payment_type or existing.get("payment_type") or "",
                "payment_error": err_msg[:200],
            },
        )
        logger.warning(f"❌ 訂單 {order_id} 金流付款失敗 (Msg={err_msg})，已攔截不進入排隊。")
        if failed_order:
            schedule_partner_status_callback(failed_order, "payment_failed")
        return True, err_msg

    return True, "No status transition"


@router.post("/orders/{order_id}/repay", summary="為未付款或付款失敗訂單重新建立金流結帳工作階段")
async def repay_order(
    order_id: str,
    x_order_token: str | None = Header(None, alias="X-Order-Token"),
    authorization: str | None = Header(None),
):
    order = order_store.get(order_id)
    is_authorized = False
    expected_token = order.get("access_token") if order else None

    if order and x_order_token and expected_token:
        if secrets.compare_digest(x_order_token.encode("utf-8"), str(expected_token).encode("utf-8")):
            is_authorized = True

    if order and not is_authorized and authorization and settings.admin_token:
        parts = authorization.strip().split()
        if len(parts) == 2 and parts[0].lower() == "bearer":
            if secrets.compare_digest(parts[1].encode("utf-8"), settings.admin_token.encode("utf-8")):
                is_authorized = True

    if not order or not is_authorized:
        if x_order_token:
            secrets.compare_digest(x_order_token.encode("utf-8"), b"dummy_padding_token_for_timing_safety_32b")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="找不到指定的訂單紀錄，或驗證權杖不相符。",
        )

    if order.get("payment_status") == "paid" or order.get("status") not in ("pending_payment", "payment_failed"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="此訂單已完成付款或目前狀態無法重新付款。",
        )

    gateway = get_payment_gateway(order.get("payment_provider"))
    if not gateway:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="目前系統未啟用線上金流付款。",
        )

    return _start_gateway_session(order, gateway)


def _fix_latin1_utf8(val: str) -> str:
    """還原 Starlette 以 latin-1 誤解碼的 UTF-8 表單欄位字串。"""
    try:
        return val.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return val


async def _parse_form_payload(request: Request) -> dict[str, str]:
    """
    解析外部供應商送入的表單回呼參數。
    綠界常送出不帶 charset 的 application/x-www-form-urlencoded，Starlette request.form()
    預設以 latin-1 解碼會把中文 RtnMsg 變成亂碼並破壞 CheckMacValue，因此此處直接以 UTF-8 解析。
    """
    content_type = (request.headers.get("content-type") or "").lower()
    if "multipart/form-data" in content_type:
        form_data = await request.form()
        return {k: _fix_latin1_utf8(str(v)) for k, v in form_data.items()}

    raw_body = await request.body()
    pairs = urllib.parse.parse_qsl(
        raw_body.decode("utf-8", errors="replace"),
        keep_blank_values=True,
        encoding="utf-8",
        errors="replace",
    )
    return {k: v for k, v in pairs}


@router.post(
    "/webhook/{provider}",
    summary="接收金流商背景付款回呼 (Server-to-Server ReturnURL)",
    response_class=PlainTextResponse,
)
async def payment_webhook(provider: str, request: Request):
    """
    接收金流商（如綠界 ECPay）刷卡完成後的背景通知：
    1. 嚴格驗證 CheckMacValue 簽章（防偽造免單攻擊 SEC-12）
    2. 核對訂單應付總額與實付金額一致
    3. 將訂單狀態由 pending_payment 升級為 queued（正式排入待印佇列）
    """
    gateway = get_payment_gateway(provider)
    if not gateway:
        return PlainTextResponse("0|Provider Not Enabled", status_code=400)

    payload = await _parse_form_payload(request)

    try:
        result = gateway.verify_webhook(payload)
    except PaymentConfigError as e:
        logger.error(f"🚨 金流 Webhook 驗證中止 ({provider}): {e}")
        return PlainTextResponse("0|Provider Misconfigured", status_code=503)
    if not result.is_valid:
        logger.warning(f"🚨 金流 Webhook 簽章驗證失敗 ({provider}): {result.error_message}")
        return PlainTextResponse(result.response_body, status_code=400)

    resolved_order_id = result.order_id
    if not resolved_order_id and result.merchant_trade_no:
        matched = order_store.find_by_merchant_trade_no(result.merchant_trade_no)
        if matched:
            resolved_order_id = str(matched.get("id") or matched.get("orderId") or "").strip()

    if resolved_order_id:
        ok, msg = apply_verified_payment_result(
            resolved_order_id,
            result,
            raw_err_msg=str(payload.get("RtnMsg") or "").strip(),
        )
        if not ok:
            return PlainTextResponse(f"0|{msg}", status_code=400)

    return PlainTextResponse(result.response_body)


@router.post(
    "/payment-info/{provider}",
    summary="接收離線付款（ATM 虛擬帳號 / 超商代碼）取號背景回呼 (PaymentInfoURL)",
    response_class=PlainTextResponse,
)
async def payment_info_webhook(provider: str, request: Request):
    """接收綠界 ATM / 超商取號通知，驗章後寫入訂單 payment_info 並即時推播 SSE 顯示於追蹤頁。"""
    gateway = get_payment_gateway(provider)
    if not gateway:
        return PlainTextResponse("0|Provider Not Enabled", status_code=400)

    payload = await _parse_form_payload(request)
    try:
        info = gateway.verify_payment_info(payload)
    except NotImplementedError:
        return PlainTextResponse("1|OK")
    except PaymentConfigError as e:
        logger.error(f"🚨 金流取號回呼驗證中止 ({provider}): {e}")
        return PlainTextResponse("0|Provider Misconfigured", status_code=503)

    if not info.is_valid:
        logger.warning(f"🚨 金流取號回呼簽章驗證失敗 ({provider}): {info.error_message}")
        return PlainTextResponse(info.response_body, status_code=400)

    resolved_order_id = info.order_id
    if not resolved_order_id and info.merchant_trade_no:
        matched = order_store.find_by_merchant_trade_no(info.merchant_trade_no)
        if matched:
            resolved_order_id = str(matched.get("id") or matched.get("orderId") or "").strip()

    if resolved_order_id and info.is_issued:
        existing = order_store.get(resolved_order_id)
        if existing and existing.get("payment_status") != "paid":
            kind = "atm" if info.v_account else "cvs"
            payment_info_obj = {
                "kind": kind,
                "payment_type": info.payment_type,
                "bank_code": info.bank_code,
                "v_account": info.v_account,
                "payment_no": info.payment_no,
                "expire_date": info.expire_date,
                "amount": info.amount or int((existing.get("pricing") or {}).get("total_price") or 0),
                "trade_no": info.trade_no,
                "merchant_trade_no": info.merchant_trade_no,
                "issued_at": datetime.now(timezone.utc).isoformat(),
            }
            order_store.update(
                resolved_order_id,
                {
                    "payment_type": info.payment_type or existing.get("payment_type") or "",
                    "payment_info": payment_info_obj,
                },
            )
            logger.info(
                f"🏦 訂單 {resolved_order_id} 已完成 {kind.upper()} 取號 "
                f"(期限: {info.expire_date or '依綠界規定'})"
            )
            schedule_payment_info_email(resolved_order_id)

    return PlainTextResponse(info.response_body)


class LogisticsMapRequest(BaseModel):
    sub_type: str = Field(default="UNIMARTC2C", description="超商類型：UNIMARTC2C (7-11 店到店)")
    is_collection: str = Field(default="N", description="是否取貨付款 (Y/N)")
    device: str = Field(default="0", pattern=r"^[01]$", description="裝置類型：0=PC 電腦版、1=Mobile 行動版")
    return_path: str = Field(
        default="/checkout",
        max_length=256,
        description="選店完成後同頁導回之前端相對路徑",
    )


def _sanitize_map_return_path(raw_path: str | None) -> str:
    """僅允許站內相對路徑（以單一 / 開頭且不含空白與換行），防止開放重導向。"""
    cleaned = (raw_path or "").strip().split("#", 1)[0]
    if (
        not cleaned
        or not cleaned.startswith("/")
        or cleaned.startswith("//")
        or any(ch.isspace() for ch in cleaned)
        or "\\" in cleaned
    ):
        return "/checkout"
    return cleaned


@router.post("/logistics/map", summary="取得超商電子地圖 (7-11) 選店跳轉表單")
async def create_logistics_map(req: LogisticsMapRequest, request: Request):
    gateway = get_logistics_gateway()
    if not gateway:
        return {"provider": "mock", "action": "mock"}

    backend_base = (settings.public_backend_url or "").strip().rstrip("/")
    if not backend_base.startswith(("https://", "http://")):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="尚未設定有效的 PUBLIC_BACKEND_URL，無法開啟超商電子地圖回呼。",
        )
    frontend_base = (settings.public_frontend_url or "").strip().rstrip("/")
    if not frontend_base.startswith(("https://", "http://")):
        req_origin = _origin_from_url(request.headers.get("origin") or "")
        frontend_base = req_origin if req_origin != "*" else ""
    clean_return_path = _sanitize_map_return_path(req.return_path)
    fallback_url = f"{frontend_base}{clean_return_path}" if frontend_base else clean_return_path
    target_origin = _origin_from_url(frontend_base)
    map_sid = register_map_session(target_origin, fallback_url)

    reply_url = f"{backend_base}/api/v1/commerce/logistics/map/callback"
    try:
        res = gateway.build_map_Redirect(
            sub_type=req.sub_type,
            is_collection=req.is_collection,
            server_reply_url=reply_url,
            extra_data=map_sid,
            device=req.device,
        )
    except PaymentConfigError as e:
        logger.error(f"🚨 物流地圖設定不完整 ({gateway.provider_name}): {e}")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e)) from e
    res["callback_origin"] = _origin_from_url(backend_base)
    return res


def _safe_json_for_script(obj: Any) -> str:
    """安全序列化為可嵌入 <script> 區塊的 JSON，防止 </script> 跳出與行終止符注入 (XSS)。"""
    return (
        json.dumps(obj, ensure_ascii=False)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


@router.post(
    "/logistics/map/callback",
    summary="接收超商電子地圖選店結果並回傳給前端視窗",
    response_class=HTMLResponse,
)
async def logistics_map_callback(request: Request):
    """
    當使用者在綠界 7-11 電子地圖選好門市後，綠界會 POST 到此端點（帶 CVSStoreID, CVSStoreName, CVSAddress）。
    此端點回傳一段極簡 HTML，透過 window.opener.postMessage 將門市資訊傳回原結帳分頁並自動關閉地圖彈窗；
    若行動裝置無 window.opener（例如同頁跳轉或內建瀏覽器），則透過 URL fragment (#cvs_store=...) 跨網域安全帶回門市。
    """
    form = await _parse_form_payload(request)
    store_id = str(form.get("CVSStoreID") or "").strip()
    store_name = str(form.get("CVSStoreName") or "").strip()
    store_address = str(form.get("CVSAddress") or "").strip()
    extra_data = str(form.get("ExtraData") or "").strip()
    target_origin, fallback_url = resolve_map_session(extra_data)

    if not fallback_url.startswith(("https://", "http://", "/")):
        fallback_url = "/checkout"

    store_obj = {
        "storeId": store_id,
        "storeName": store_name,
        "storeAddress": store_address,
        "address": store_address,
    }
    store_payload = _safe_json_for_script(
        {
            "type": "CLOUDPRINT_CVS_STORE_SELECTED",
            "store": store_obj,
        }
    )
    encoded_store = urllib.parse.quote(json.dumps(store_obj, ensure_ascii=False), safe="")
    fallback_with_store = f"{fallback_url.split('#', 1)[0]}#cvs_store={encoded_store}" if store_id else fallback_url
    safe_target_origin = _safe_json_for_script(target_origin)
    safe_fallback_href = _safe_json_for_script(fallback_with_store)
    safe_name = html.escape(store_name or "7-ELEVEN 門市")
    safe_id = html.escape(store_id)

    html_content = f"""<!DOCTYPE html>
<html lang="zh-TW">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>門市選擇完成 — CloudPrint</title>
  <style>
    body {{ font-family: sans-serif; background: #FAF7F2; color: #2C2623; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; text-align: center; }}
    .card {{ background: #F3EDE2; border: 1px solid #DFD5C6; padding: 2rem; border-radius: 8px; max-width: 360px; }}
  </style>
</head>
<body>
  <div class="card">
    <h3>✓ 已選取 {safe_name} ({safe_id})</h3>
    <p>正在返回原頁面...</p>
  </div>
  <script>
    (function() {{
      var data = {store_payload};
      try {{
        localStorage.setItem('cloudprint_selected_cvs_store', JSON.stringify(data.store));
      }} catch (e) {{}}
      if (window.opener && !window.opener.closed) {{
        window.opener.postMessage(data, {safe_target_origin});
        window.close();
      }} else {{
        window.location.href = {safe_fallback_href};
      }}
    }})();
  </script>
</body>
</html>"""
    return HTMLResponse(
        content=html_content,
        headers={"X-Content-Type-Options": "nosniff"},
    )

