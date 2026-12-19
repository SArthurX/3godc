"""
CloudPrint Backend — 外部品牌 Partner 內部整合介面 (/api/v1/internal/partner/*)

設計目標：
不拆動既有金流與訂單核心架構，讓同機內網上的外部品牌業務站（如岳印 ToTrail）透過
Bearer PARTNER_API_KEY 與白名單 PARTNER_APPS_JSON 直接複用 CloudPrint 的：
1. 綠界 7-11 C2C 電子地圖選店（透過 12 碼 ExtraData 精準 postMessage 回原品牌網域）
2. 綠界 AioCheckOut V5 刷卡結帳與失敗重付（ClientBackURL 直接導回外部品牌追蹤頁）
3. 統一工坊製造排程、/admin .3mf 下載與多品牌郵件通知
4. 即時單一權威訂單狀態查詢（免雙資料庫裂腦）

邊緣安全：Cloudflare Worker (worker.js) 於公網層一律對 /api/v1/internal/* 回傳 404。
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import secrets
from typing import Any
import urllib.parse

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field, ValidationError

from app.commerce.base import PaymentConfigError
from app.commerce.router import (
    _origin_from_url,
    _start_gateway_session,
    get_logistics_gateway,
    get_payment_gateway,
    register_map_session,
)
from app.config import settings
from app.services.notifications.mailer import schedule_order_confirmed_email
from app.services.printer.dispatcher import schedule_auto_dispatch_for_order
from app.services.orders.store import (
    FULFILLMENT_DIR,
    cleanup_fulfillment_artifact,
    order_store,
)
from app.services.printer.registry import printer_registry
from app.services.slicing.gcode_utils import scan_gcode_safety

logger = logging.getLogger(__name__)

router = APIRouter()
_partner_checkout_lock = asyncio.Lock()
_MAX_ARTIFACT_BYTES = 100 * 1024 * 1024  # 100 MB


def require_partner_auth(authorization: str | None = Header(None)) -> None:
    """常數時間驗證 PARTNER_API_KEY（Fail-Closed：未設回 503、未帶回 401、帶錯回 403）。"""
    expected = (settings.partner_api_key or "").strip()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="尚未設定 PARTNER_API_KEY，拒絕外部品牌內部介面存取。",
        )
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="缺少授權憑證 (Authorization: Bearer <PARTNER_API_KEY>)",
        )
    parts = authorization.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="授權格式錯誤，必須為 Bearer <token>",
        )
    if not secrets.compare_digest(parts[1].encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="無效的 PARTNER_API_KEY",
        )


def _require_registered_app(app_id: str) -> tuple[str, dict[str, str]]:
    clean = (app_id or "").strip().lower()
    apps = settings.get_partner_apps()
    if not clean or clean not in apps:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"未於 PARTNER_APPS_JSON 註冊的來源應用: '{app_id}'",
        )
    return clean, apps[clean]


def _validate_tracking_url(tracking_url: str, app_cfg: dict[str, str]) -> str:
    clean = (tracking_url or "").strip()
    if not clean:
        return ""
    parsed = urllib.parse.urlparse(clean)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="tracking_url 必須為有效的 http(s) 網址。",
        )
    origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
    allowed_origin = (app_cfg.get("allowed_origin") or "").strip().rstrip("/")
    is_local_dev = settings.environment == "development" and parsed.hostname in ("localhost", "127.0.0.1")
    if allowed_origin and origin != allowed_origin and not is_local_dev:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"tracking_url 網域 ({origin}) 與白名單 allowed_origin ({allowed_origin}) 不符，已阻擋開放重導向。",
        )
    return clean


async def _read_upload_capped(upload: UploadFile, max_bytes: int, label: str) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            chunks.clear()
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"{label} 檔案大小超過上限 ({max_bytes // 1024 // 1024} MB)",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _find_partner_order(app_id: str, identifier: str) -> dict[str, Any] | None:
    clean_app = app_id.strip().lower()
    clean_id = (identifier or "").strip()
    if not clean_id:
        return None
    found = order_store.find_by_external_id(clean_app, clean_id)
    if found:
        return found
    direct = order_store.get(clean_id)
    if direct and str(direct.get("source_app") or "").strip().lower() == clean_app:
        return direct
    return None


# ── Request Models ────────────────────────────────────────────────────


class PartnerLogisticsMapRequest(BaseModel):
    app_id: str = Field(..., min_length=1, max_length=64)
    sub_type: str = Field(default="UNIMARTC2C", max_length=32)
    is_collection: str = Field(default="N", max_length=4)
    device: str = Field(default="0", pattern=r"^[01]$")


class PartnerCustomer(BaseModel):
    name: str = Field(default="貴賓", max_length=64)
    phone: str = Field(default="", max_length=32)
    email: str = Field(default="", max_length=128)


class PartnerShipping(BaseModel):
    method: str = Field(default="7-ELEVEN 店到店門市取貨", max_length=128)
    storeName: str = Field(default="7-ELEVEN 門市", max_length=128)
    storeId: str = Field(default="", max_length=32)
    storeAddress: str = Field(default="", max_length=256)
    combineNotes: str = Field(default="", max_length=256)


class PartnerPricing(BaseModel):
    weight_g: float = Field(default=0.0, ge=0.0)
    material_cost: int = Field(default=0, ge=0)
    shipping_cost: int = Field(default=0, ge=0)
    discount: int = Field(default=0, ge=0)
    total_price: int = Field(..., ge=1, le=500000)


class PartnerPaymentMeta(BaseModel):
    provider: str = Field(default="ecpay", max_length=32)
    merchant_trade_no: str = Field(default="", max_length=64)
    trade_no: str = Field(default="", max_length=64)


class PartnerCheckoutPayload(BaseModel):
    source_app: str = Field(..., min_length=1, max_length=64)
    external_order_id: str = Field(..., min_length=1, max_length=64)
    brand_name: str = Field(default="", max_length=80)
    item_name: str = Field(default="", max_length=200)
    tracking_url: str = Field(default="", max_length=512)
    profile_id: str = Field(default="", max_length=64)
    printer_id: str = Field(default="", max_length=32, description="目標列印機 ID（選填，優先於 profile_id / printer_tag 匹配）")
    printer_tag: str = Field(default="", max_length=32, description="目標機台標籤或驅動提示（選填，例：bambu_ams）")
    customer: PartnerCustomer = Field(default_factory=PartnerCustomer)
    shipping: PartnerShipping = Field(default_factory=PartnerShipping)
    pricing: PartnerPricing
    payment: PartnerPaymentMeta | None = None
    product_metadata: dict[str, Any] = Field(default_factory=dict)
    skip_payment: bool = Field(
        default=False,
        description="若外部站已完成收款僅推入工坊排程，設為 true 直接建立已付款 queued 工單",
    )
    send_confirmation_email: bool = Field(default=True)


# ── Routes ────────────────────────────────────────────────────────────


@router.post(
    "/logistics/map",
    summary="外部品牌取得 7-11 電子地圖表單（精準回傳至原品牌網域）",
    dependencies=[Depends(require_partner_auth)],
)
async def partner_logistics_map(req: PartnerLogisticsMapRequest):
    app_id, app_cfg = _require_registered_app(req.app_id)
    gateway = get_logistics_gateway()
    if not gateway:
        return {"provider": "mock", "action": "mock", "app_id": app_id}

    session_id = register_map_session(
        target_origin=app_cfg.get("allowed_origin") or settings.public_frontend_url,
        fallback_url=app_cfg.get("fallback_checkout_url") or "",
    )
    backend_base = settings.public_backend_url.rstrip("/")
    reply_url = f"{backend_base}/api/v1/commerce/logistics/map/callback"
    try:
        res = gateway.build_map_Redirect(
            sub_type=req.sub_type,
            is_collection=req.is_collection,
            server_reply_url=reply_url,
            extra_data=session_id,
            device=req.device,
        )
    except PaymentConfigError as e:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e)) from e
    res["app_id"] = app_id
    res["callback_origin"] = _origin_from_url(backend_base)
    return res


@router.post(
    "/checkout",
    summary="外部品牌建立結帳／製造工單（支援綠界收銀台或已付款直入佇列）",
    dependencies=[Depends(require_partner_auth)],
)
async def partner_checkout(
    payload: str = Form(..., description="PartnerCheckoutPayload JSON 字串"),
    gcode_file: UploadFile | None = File(None, description="選填：已切片 .gcode（經寬容安全掃描後存於 gcodes/）"),
    source_3mf: UploadFile | None = File(None, description="選填：原始多色 .3mf 工程檔（存於 data/fulfillment/ 供 /admin 下載）"),
):
    try:
        parsed = PartnerCheckoutPayload.model_validate(json.loads(payload))
    except (json.JSONDecodeError, ValidationError) as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"無效的工單請求格式: {e}",
        )

    source_app, app_cfg = _require_registered_app(parsed.source_app)
    safe_tracking_url = _validate_tracking_url(parsed.tracking_url, app_cfg)

    gcode_bytes = await _read_upload_capped(gcode_file, _MAX_ARTIFACT_BYTES, "gcode_file") if gcode_file else b""
    source_3mf_bytes = await _read_upload_capped(source_3mf, _MAX_ARTIFACT_BYTES, "source_3mf") if source_3mf else b""

    if source_3mf_bytes and not source_3mf_bytes.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="source_3mf 不是有效的 ZIP/3MF 封裝檔。",
        )

    async with _partner_checkout_lock:
        existing = order_store.find_by_external_id(source_app, parsed.external_order_id)
        if existing:
            oid = str(existing.get("id") or existing.get("orderId"))
            gateway = None if parsed.skip_payment else get_payment_gateway()
            if (
                gateway
                and existing.get("payment_status") != "paid"
                and existing.get("status") in ("pending_payment", "payment_failed")
            ):
                session_resp = _start_gateway_session(existing, gateway)
                session_resp["external_order_id"] = parsed.external_order_id
                session_resp["source_app"] = source_app
                session_resp["idempotent"] = True
                return session_resp
            return {
                "success": True,
                "action": "direct",
                "idempotent": True,
                "source_app": source_app,
                "order_id": oid,
                "external_order_id": parsed.external_order_id,
                "access_token": existing.get("access_token", ""),
                "status": existing.get("status", "queued"),
                "payment_status": existing.get("payment_status", "paid"),
                "queue_position": existing.get("queue_position", 1),
                "pricing": existing.get("pricing") or {},
            }

        now = datetime.now(timezone.utc)
        order_id = f"CP{now.strftime('%Y%m%d')}-{secrets.token_hex(3)}"
        access_token = secrets.token_urlsafe(24)

        saved_gcode_name = ""
        saved_gcode_path: Path | None = None
        if gcode_bytes:
            settings.gcode_path.mkdir(parents=True, exist_ok=True)
            saved_gcode_name = f"{secrets.token_hex(6)}.gcode"
            saved_gcode_path = settings.gcode_path / saved_gcode_name
            saved_gcode_path.write_bytes(gcode_bytes)
            is_safe, scan_err = scan_gcode_safety(saved_gcode_path)
            if not is_safe:
                saved_gcode_path.unlink(missing_ok=True)
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"G-code 安全檢查未通過: {scan_err}",
                )

        saved_3mf_name = ""
        if source_3mf_bytes:
            FULFILLMENT_DIR.mkdir(parents=True, exist_ok=True)
            saved_3mf_name = f"{order_id}.3mf"
            tmp_3mf = FULFILLMENT_DIR / f".{order_id}.{secrets.token_hex(4)}.tmp"
            target_3mf = FULFILLMENT_DIR / saved_3mf_name
            try:
                tmp_3mf.write_bytes(source_3mf_bytes)
                os.replace(tmp_3mf, target_3mf)
            except OSError as e:
                tmp_3mf.unlink(missing_ok=True)
                if saved_gcode_path:
                    saved_gcode_path.unlink(missing_ok=True)
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"儲存 source_3mf 失敗: {e}",
                )

        gateway = None if parsed.skip_payment else get_payment_gateway()
        all_existing = order_store.list_all(limit=None)
        queue_position = sum(1 for o in all_existing if o.get("status") in ("queued", "printing")) + 1
        initial_status = "pending_payment" if gateway else "queued"
        initial_pay_status = "unpaid" if gateway else "paid"

        brand_name = parsed.brand_name.strip() or source_app
        meta_mtn = str(parsed.payment.merchant_trade_no or "").strip() if parsed.payment else ""
        meta_trade_no = str(parsed.payment.trade_no or "").strip() if parsed.payment else ""
        meta_provider = (
            gateway.provider_name
            if gateway
            else (str(parsed.payment.provider or "external").strip() if parsed.payment else "none")
        )

        printer_hint = (parsed.printer_tag or "").strip().lower()
        resolved_pid = printer_registry.resolve_printer_id_for_new_order(
            printer_id=parsed.printer_id,
            profile_id=parsed.profile_id.strip(),
            printer_hint=printer_hint,
        )

        order_record: dict[str, Any] = {
            "id": order_id,
            "orderId": order_id,
            "access_token": access_token,
            "source_app": source_app,
            "external_order_id": parsed.external_order_id.strip(),
            "brand_name": brand_name,
            "item_name": parsed.item_name.strip(),
            "tracking_url": safe_tracking_url,
            "printer_id": resolved_pid,
            "printer_tag": printer_hint,
            "profile_id": parsed.profile_id.strip() or None,
            "product_metadata": parsed.product_metadata,
            "source_3mf_filename": saved_3mf_name,
            "filename": saved_gcode_name,
            "gcode_filename": saved_gcode_name,
            "status": initial_status,
            "payment_provider": meta_provider,
            "payment_status": initial_pay_status,
            "merchant_trade_no": meta_mtn,
            "trade_no": meta_trade_no,
            "queue_position": queue_position,
            "progress": 0,
            "created_at": now.isoformat(),
            "customer": {
                "name": parsed.customer.name or "貴賓",
                "phone": parsed.customer.phone or "",
                "email": parsed.customer.email or "",
            },
            "shipping": {
                "method": parsed.shipping.method or "7-ELEVEN 店到店門市取貨",
                "shippingMethod": "cvs",
                "combineNotes": parsed.shipping.combineNotes or "",
                "storeName": parsed.shipping.storeName or "7-ELEVEN 門市",
                "storeId": parsed.shipping.storeId or "",
                "storeAddress": parsed.shipping.storeAddress or "",
            },
            "pricing": {
                "weight_g": round(float(parsed.pricing.weight_g), 2),
                "material_cost": parsed.pricing.material_cost,
                "shipping_cost": parsed.pricing.shipping_cost,
                "discount": parsed.pricing.discount,
                "total": parsed.pricing.total_price,
                "total_price": parsed.pricing.total_price,
            },
        }
        if not gateway:
            order_record["paid_at"] = now.isoformat()

        try:
            order_store.create(order_record)
        except Exception:
            if saved_gcode_path:
                saved_gcode_path.unlink(missing_ok=True)
            if saved_3mf_name:
                cleanup_fulfillment_artifact(order_id)
            raise

    logger.info(
        f"🏔️ Partner ({source_app}) 建立工單 {order_id} (ext={parsed.external_order_id}, "
        f"printer_id={order_record['printer_id'] or 'unassigned'}, status={initial_status}, 3mf={bool(saved_3mf_name)})"
    )

    if not gateway:
        if parsed.send_confirmation_email:
            schedule_order_confirmed_email(order_id)
        schedule_auto_dispatch_for_order(order_id)
        return {
            "success": True,
            "action": "direct",
            "source_app": source_app,
            "order_id": order_id,
            "external_order_id": parsed.external_order_id,
            "access_token": access_token,
            "status": "queued",
            "payment_status": "paid",
            "queue_position": queue_position,
            "pricing": order_record["pricing"],
        }

    try:
        session_resp = _start_gateway_session(order_record, gateway)
    except HTTPException:
        order_store.delete(order_id)
        if saved_gcode_path:
            saved_gcode_path.unlink(missing_ok=True)
        if saved_3mf_name:
            cleanup_fulfillment_artifact(order_id)
        raise
    session_resp["source_app"] = source_app
    session_resp["external_order_id"] = parsed.external_order_id
    return session_resp


@router.post(
    "/orders/{identifier}/repay",
    summary="外部品牌待付款或付款失敗訂單重新產生綠界收銀台表單",
    dependencies=[Depends(require_partner_auth)],
)
async def partner_repay_order(
    identifier: str,
    app_id: str = Query(..., min_length=1, max_length=64),
):
    clean_app, _ = _require_registered_app(app_id)
    order = _find_partner_order(clean_app, identifier)
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到指定的外部品牌訂單。")

    if order.get("payment_status") == "paid" or order.get("status") not in ("pending_payment", "payment_failed"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="此訂單已完成付款或目前狀態無法重新付款。",
        )

    gateway = get_payment_gateway(order.get("payment_provider"))
    if not gateway:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="目前系統未啟用線上金流付款。")

    session_resp = _start_gateway_session(order, gateway)
    session_resp["source_app"] = clean_app
    session_resp["external_order_id"] = order.get("external_order_id", "")
    return session_resp


@router.get(
    "/orders/{identifier}",
    summary="外部品牌查詢單筆訂單最新權威狀態與進度",
    dependencies=[Depends(require_partner_auth)],
)
async def partner_get_order(
    identifier: str,
    app_id: str = Query(..., min_length=1, max_length=64),
):
    clean_app, _ = _require_registered_app(app_id)
    order = _find_partner_order(clean_app, identifier)
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到指定的外部品牌訂單。")

    resolved_drv = printer_registry.resolve_for_order(order)
    return {
        "success": True,
        "source_app": clean_app,
        "order_id": order.get("id") or order.get("orderId"),
        "external_order_id": order.get("external_order_id", ""),
        "brand_name": order.get("brand_name", ""),
        "printer_id": resolved_drv.printer_id if resolved_drv else (order.get("printer_id") or ""),
        "printer_driver": resolved_drv.driver_type if resolved_drv else "",
        "status": order.get("status", "queued"),
        "payment_status": order.get("payment_status", "unpaid"),
        "payment_provider": order.get("payment_provider", "none"),
        "merchant_trade_no": order.get("merchant_trade_no", ""),
        "trade_no": order.get("trade_no", ""),
        "payment_error": order.get("payment_error", ""),
        "progress": order.get("progress", 0),
        "queue_position": order.get("queue_position", 0),
        "has_source_3mf": bool(order.get("source_3mf_filename")),
        "timelapse_url": order.get("timelapse_url") or "",
        "created_at": order.get("created_at"),
        "paid_at": order.get("paid_at"),
        "started_at": order.get("started_at"),
        "finished_at": order.get("finished_at"),
        "shipping": order.get("shipping") or {},
        "pricing": order.get("pricing") or {},
        "product_metadata": order.get("product_metadata") or {},
    }

