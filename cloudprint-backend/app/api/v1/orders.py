"""
CloudPrint Backend — 訂單 API (v1)

提供本地訂單查詢與清單，整合 Moonraker 即時遙測數據。
落實存取控制（雙軌 access_token / 電話號碼驗證）與個資去識別化（脫敏）。
"""

import asyncio
from datetime import datetime, timezone
import json
import logging
import re
import secrets
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, HTTPException, Header, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.services.notifications.mailer import schedule_order_feedback_email
from app.services.notifications.telegram import (
    schedule_telegram_order_feedback,
    schedule_telegram_shipping_updated,
)
from app.services.orders.store import order_store, sanitize_order_for_public
from app.services.printer.dispatcher import resolve_timeline_status
from app.services.printer.moonraker import PrinterState
from app.services.printer.registry import printer_registry
from app.services.slicing.profiles import resolve_order_filament_meta
from app.config import settings

logger = logging.getLogger(__name__)

router = APIRouter()


class OrderLookupRequest(BaseModel):
    order_id: str = Field(..., min_length=1, max_length=128, description="訂單編號或 access_token")
    phone: Optional[str] = Field(default=None, max_length=32, description="訂購人聯絡電話（至少 8 碼）")
    token: Optional[str] = Field(default=None, max_length=128, description="訂單專屬存取權杖")


class OrderFeedbackRequest(BaseModel):
    comment: str = Field(default="", max_length=1000, description="成品回饋文字")
    tags: list[str] = Field(default_factory=list, description="回饋標籤")
    token: Optional[str] = Field(default=None, max_length=128, description="訂單專屬存取權杖")
    phone: Optional[str] = Field(default=None, max_length=32, description="訂購人聯絡電話")


class OrderShippingUpdateRequest(BaseModel):
    customer_name: Optional[str] = Field(default=None, max_length=64, description="取件人姓名")
    customer_phone: Optional[str] = Field(default=None, max_length=32, description="取件人聯絡電話")
    shipping_store_name: Optional[str] = Field(default=None, max_length=128, description="取件門市名稱")
    shipping_store_id: Optional[str] = Field(default=None, max_length=32, description="取件門市店號")
    shipping_store_address: Optional[str] = Field(default=None, max_length=256, description="取件門市地址")
    combine_notes: Optional[str] = Field(default=None, max_length=256, description="配送或合併寄件備註")
    token: Optional[str] = Field(default=None, max_length=128, description="訂單專屬存取權杖")
    phone: Optional[str] = Field(default=None, max_length=32, description="訂購人聯絡電話")


def _authorize_raw_order(
    identifier: str,
    client_token: Optional[str],
    phone: Optional[str],
    authorization: Optional[str],
) -> dict:
    order = order_store.get_by_token(identifier)
    is_authorized = False
    if order:
        is_authorized = True
    else:
        order = order_store.get(identifier)

    if not order:
        if client_token:
            secrets.compare_digest(
                client_token.encode("utf-8"),
                b"dummy_padding_token_for_timing_safety_32b",
            )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="找不到指定的訂單紀錄，或驗證資訊（Token / 電話號碼）不相符。",
        )

    if not is_authorized:
        expected_token = order.get("access_token")

        if client_token and expected_token and secrets.compare_digest(
            client_token.encode("utf-8"), expected_token.encode("utf-8")
        ):
            is_authorized = True

        if not is_authorized and phone:
            stored_phone = (
                order.get("customer", {}).get("phone")
                or order.get("customer_phone")
                or ""
            )
            clean_input = re.sub(r"\D", "", phone)
            clean_stored = re.sub(r"\D", "", str(stored_phone))
            if clean_input and clean_stored and len(clean_input) >= 8:
                if clean_input == clean_stored or clean_stored.endswith(clean_input):
                    is_authorized = True

        if not is_authorized and authorization and settings.admin_token:
            parts = authorization.strip().split()
            if len(parts) == 2 and parts[0].lower() == "bearer":
                if secrets.compare_digest(
                    parts[1].encode("utf-8"), settings.admin_token.encode("utf-8")
                ):
                    is_authorized = True

    if not is_authorized:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="找不到指定的訂單紀錄，或驗證資訊（Token / 電話號碼）不相符。",
        )

    return order


async def _resolve_and_authorize_order(
    identifier: str,
    client_token: Optional[str],
    phone: Optional[str],
    authorization: Optional[str],
) -> dict:
    order = _authorize_raw_order(identifier, client_token, phone, authorization)

    # 4. 依訂單綁定之列印機驅動組合實時資訊（脫敏內部檔案名稱與內網 IP）
    driver = printer_registry.resolve_for_order(order)
    enriched = dict(order)
    if driver:
        enriched["printer_id"] = driver.printer_id
        enriched["printer_name"] = driver.name
        enriched["printer_capabilities"] = driver.capabilities.to_dict()

    if driver and driver.capabilities.supports_telemetry:
        telemetry = await driver.get_telemetry()
        enriched["is_printer_connected"] = telemetry.is_connected
        enriched["nozzle_temp"] = telemetry.nozzle_temp
        enriched["nozzle_target"] = (
            telemetry.nozzle_target
            if telemetry.nozzle_target > 0
            else order.get("nozzle_target", 205.0)
        )
        enriched["bed_temp"] = telemetry.bed_temp
        enriched["bed_target"] = (
            telemetry.bed_target
            if telemetry.bed_target > 0
            else order.get("bed_target", 60.0)
        )
        enriched["printer_state"] = telemetry.state.value

        order_file = Path(order.get("gcode_filename") or order.get("filename") or "").name
        current_file = Path(telemetry.filename or "").name
        is_mine = bool(order_file and order_file == current_file)

        # 查詢端點保持唯讀，不直接改寫訂單狀態；由背景 _order_status_sync 單一權威路徑負責
        # 狀態轉移、完工通知信、合作夥伴 webhook 回調與遠端 G-code 清理，避免競態與漏發。
        if order.get("status") == "printing":
            if is_mine and telemetry.state in (PrinterState.PRINTING, PrinterState.PAUSED):
                enriched["status"] = "printing"
                enriched["timeline_status"] = resolve_timeline_status(telemetry)
                enriched["progress"] = round(telemetry.progress * 100, 1)
            elif is_mine and telemetry.state == PrinterState.COMPLETE:
                enriched["progress"] = 100
    else:
        enriched["is_printer_connected"] = bool(driver)
        enriched["printer_state"] = "manual" if driver else "unknown"

    if order.get("status") == "completed":
        enriched["progress"] = 100

    default_pid = printer_registry.get_default_id()
    cam_suffix = (
        f"?printer_id={driver.printer_id}"
        if (driver and default_pid and driver.printer_id != default_pid)
        else ""
    )
    enriched["stream_url"] = (
        f"/api/v1/printer/camera/ws{cam_suffix}"
        if (not driver or driver.capabilities.supports_camera)
        else ""
    )
    if "filename" in enriched and enriched["filename"]:
        enriched["filename"] = "model_print.gcode"
    enriched.update(resolve_order_filament_meta(enriched, driver=driver))

    return sanitize_order_for_public(enriched)


@router.post(
    "/lookup",
    summary="以訂單編號與電話／權杖查詢訂單（避免敏感資訊出現在網址）",
    tags=["訂單"],
)
async def lookup_order(
    req: OrderLookupRequest,
    x_order_token: Optional[str] = Header(None, alias="X-Order-Token"),
    authorization: Optional[str] = Header(None),
):
    return await _resolve_and_authorize_order(
        identifier=req.order_id.strip(),
        client_token=req.token or x_order_token,
        phone=req.phone,
        authorization=authorization,
    )


@router.get(
    "/{identifier}/stream",
    summary="訂閱單筆訂單即時狀態變更 SSE 串流（透過 X-Order-Token 或 Authorization 標頭驗證）",
    tags=["訂單"],
)
async def stream_order_updates(
    identifier: str,
    x_order_token: Optional[str] = Header(None, alias="X-Order-Token"),
    authorization: Optional[str] = Header(None),
):
    initial = await _resolve_and_authorize_order(
        identifier=identifier.strip(),
        client_token=x_order_token,
        phone=None,
        authorization=authorization,
    )
    oid = initial.get("id") or initial.get("orderId") or identifier.strip()
    queue = order_store.subscribe(oid)

    def _mask_payload(data: dict) -> dict:
        out = dict(data)
        if out.get("filename"):
            out["filename"] = "model_print.gcode"
        out.update(resolve_order_filament_meta(out, driver=printer_registry.resolve_for_order(out)))
        return out

    async def event_generator():
        try:
            yield f"event: order\ndata: {json.dumps(_mask_payload(initial), ensure_ascii=False)}\n\n"
            while True:
                try:
                    updated = await asyncio.wait_for(queue.get(), timeout=25.0)
                    yield f"event: order\ndata: {json.dumps(_mask_payload(updated), ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            order_store.unsubscribe(oid, queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/{identifier}",
    summary="查詢訂單詳情（透過 X-Order-Token 或 Authorization 標頭驗證）",
    tags=["訂單"],
)
async def get_order_by_id(
    identifier: str,
    x_order_token: Optional[str] = Header(None, alias="X-Order-Token"),
    authorization: Optional[str] = Header(None),
):
    return await _resolve_and_authorize_order(
        identifier=identifier.strip(),
        client_token=x_order_token,
        phone=None,
        authorization=authorization,
    )


@router.post(
    "/{order_id}/feedback",
    summary="送出已完成訂單之成品回饋",
    tags=["訂單"],
)
async def submit_order_feedback(
    order_id: str,
    req: OrderFeedbackRequest,
    x_order_token: Optional[str] = Header(default=None, alias="X-Order-Token"),
    authorization: Optional[str] = Header(default=None),
):
    order = _authorize_raw_order(
        identifier=order_id.strip(),
        client_token=req.token or x_order_token,
        phone=req.phone,
        authorization=authorization,
    )
    if order.get("status") not in ("completed", "shipped"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="訂單列印完成後才可填寫成品回饋",
        )

    oid = str(order.get("id") or order.get("orderId") or order_id.strip())
    clean_tags: list[str] = []
    seen_tags: set[str] = set()
    for raw_tag in req.tags:
        tag = str(raw_tag or "").strip()[:24]
        if tag and tag not in seen_tags:
            seen_tags.add(tag)
            clean_tags.append(tag)
        if len(clean_tags) >= 8:
            break

    clean_comment = req.comment.strip()
    if not clean_comment and not clean_tags:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="請至少選擇一個標籤或填寫回饋內容。",
        )

    now_iso = datetime.now(timezone.utc).isoformat()
    existing_fb = order.get("feedback") if isinstance(order.get("feedback"), dict) else {}
    existing_ts = str(existing_fb.get("submitted_at") or "").strip()
    feedback = {
        "comment": clean_comment,
        "tags": clean_tags,
        "submitted_at": existing_ts or now_iso,
        "updated_at": now_iso,
    }
    order_store.update(oid, {"feedback": feedback})
    schedule_order_feedback_email(oid, feedback)
    fb_customer = order.get("customer") if isinstance(order.get("customer"), dict) else {}
    schedule_telegram_order_feedback(
        order_id=oid,
        customer_name=str(fb_customer.get("name") or order.get("customer_name") or "貴賓"),
        tags=clean_tags,
        comment=clean_comment,
    )

    return {
        "success": True,
        "feedback": feedback,
        "message": "感謝您的寶貴回饋！",
    }


@router.put(
    "/{order_id}/shipping",
    summary="更正訂單取件門市與收件資訊（出貨或取消前可用）",
    tags=["訂單"],
)
async def update_order_shipping(
    order_id: str,
    req: OrderShippingUpdateRequest,
    x_order_token: Optional[str] = Header(default=None, alias="X-Order-Token"),
    authorization: Optional[str] = Header(default=None),
):
    order = _authorize_raw_order(
        identifier=order_id.strip(),
        client_token=req.token or x_order_token,
        phone=req.phone,
        authorization=authorization,
    )
    if order.get("status") in ("shipped", "cancelled"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="此訂單已出貨或已取消，無法再更正收件資訊，請透過「聯絡我們」聯繫客服。",
        )

    clean_phone: Optional[str] = None
    if req.customer_phone is not None:
        clean_phone = re.sub(r"\D", "", req.customer_phone)
        if not (re.fullmatch(r"09\d{8}", clean_phone) or len(clean_phone) >= 8):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="聯絡電話格式不正確，請輸入有效的手機號碼或市話。",
            )

    clean_name: Optional[str] = None
    if req.customer_name is not None:
        clean_name = req.customer_name.strip()
        if not clean_name:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="取件人姓名不可為空。",
            )

    oid = str(order.get("id") or order.get("orderId") or order_id.strip())
    shipping = dict(order.get("shipping") or {})
    if req.shipping_store_name is not None:
        shipping["storeName"] = req.shipping_store_name.strip()
    if req.shipping_store_id is not None:
        shipping["storeId"] = req.shipping_store_id.strip()
    if req.shipping_store_address is not None:
        shipping["storeAddress"] = req.shipping_store_address.strip()
    if req.combine_notes is not None:
        shipping["combineNotes"] = req.combine_notes.strip()

    customer = dict(order.get("customer") or {})
    updates: dict = {
        "shipping": shipping,
        "shipping_updated_at": datetime.now(timezone.utc).isoformat(),
    }
    if clean_name is not None:
        customer["name"] = clean_name
        if "customer_name" in order:
            updates["customer_name"] = clean_name
    if clean_phone is not None:
        customer["phone"] = clean_phone
        if "customer_phone" in order:
            updates["customer_phone"] = clean_phone
    updates["customer"] = customer

    updated = order_store.update(oid, updates) or {**order, **updates}
    schedule_telegram_shipping_updated(
        order_id=oid,
        customer_name=str(customer.get("name") or updated.get("customer_name") or ""),
        shipping=shipping,
    )
    enriched_updated = dict(updated)
    enriched_updated.update(
        resolve_order_filament_meta(enriched_updated, driver=printer_registry.resolve_for_order(enriched_updated))
    )
    return {
        "success": True,
        "order": sanitize_order_for_public(enriched_updated),
        "message": "已成功更新您的取件門市與收件資訊！",
    }
