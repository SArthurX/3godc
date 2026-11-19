"""
CloudPrint Backend — 訂單 API (v1)

提供本地訂單查詢與清單，整合 Moonraker 即時遙測數據。
落實存取控制（雙軌 access_token / 電話號碼驗證）與個資去識別化（脫敏）。
"""

import asyncio
import json
import logging
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, HTTPException, Header, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.services.notifications.mailer import schedule_order_completed_email
from app.services.orders.store import order_store, sanitize_order_for_public
from app.services.printer.moonraker import PrinterState
from app.services.printer.registry import printer_registry
from app.config import settings

logger = logging.getLogger(__name__)

router = APIRouter()


class OrderLookupRequest(BaseModel):
    order_id: str = Field(..., min_length=1, max_length=128, description="訂單編號或 access_token")
    phone: Optional[str] = Field(default=None, max_length=32, description="訂購人聯絡電話（至少 8 碼）")
    token: Optional[str] = Field(default=None, max_length=128, description="訂單專屬存取權杖")


async def _resolve_and_authorize_order(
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

        oid = order.get("id") or order.get("orderId")
        order_file = Path(order.get("gcode_filename") or order.get("filename") or "").name
        current_file = Path(telemetry.filename or "").name
        is_mine = bool(order_file and order_file == current_file)

        if order.get("status") == "printing":
            if is_mine and telemetry.state in (PrinterState.PRINTING, PrinterState.PAUSED):
                enriched["status"] = "printing"
                enriched["progress"] = round(telemetry.progress * 100, 1)
            elif is_mine and telemetry.state == PrinterState.COMPLETE:
                now_iso = datetime.now(timezone.utc).isoformat()
                enriched["status"] = "completed"
                enriched["progress"] = 100
                enriched["finished_at"] = now_iso
                if oid:
                    order_store.update(oid, {"status": "completed", "finished_at": now_iso})
                    order["status"] = "completed"
                    order["finished_at"] = now_iso
                    schedule_order_completed_email(oid)
            elif is_mine and telemetry.state in (PrinterState.ERROR, PrinterState.CANCELLED):
                now_iso = datetime.now(timezone.utc).isoformat()
                enriched["status"] = "failed"
                enriched["finished_at"] = now_iso
                if oid:
                    order_store.update(oid, {"status": "failed", "finished_at": now_iso})
                    order["status"] = "failed"
                    order["finished_at"] = now_iso
            elif not is_mine and telemetry.is_connected:
                now_iso = datetime.now(timezone.utc).isoformat()
                enriched["status"] = "completed"
                enriched["progress"] = 100
                enriched["finished_at"] = now_iso
                if oid:
                    order_store.update(oid, {"status": "completed", "finished_at": now_iso})
                    order["status"] = "completed"
                    order["finished_at"] = now_iso
                    schedule_order_completed_email(oid)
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
