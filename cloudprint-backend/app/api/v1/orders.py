"""
CloudPrint Backend — 訂單 API (v1)

提供本地訂單查詢與清單，整合 Moonraker 即時遙測數據。
落實存取控制（雙軌 access_token / 電話號碼驗證）與個資去識別化（脫敏）。
"""

import logging
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, HTTPException, Query, Header, status

from app.services.orders import order_store, sanitize_order_for_public
from app.services.moonraker import moonraker, PrinterState
from app.config import settings

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get(
    "/{identifier}",
    summary="查詢訂單詳情",
    tags=["訂單"],
)
async def get_order_by_id(
    identifier: str,
    token: Optional[str] = Query(None, description="訂單專屬隨機存取權杖 (access_token)"),
    phone: Optional[str] = Query(None, description="訂購人聯絡電話（輔助驗證身分）"),
    x_order_token: Optional[str] = Header(None, alias="X-Order-Token"),
    authorization: Optional[str] = Header(None),
):
    """
    查詢訂單詳情：
    支援透過 128-bit 不可猜測之 access_token 直連，
    或透過人類可讀之 order_id 搭配 token / phone / admin 憑證查詢。
    回傳結果自動脫敏顧客個人資料（姓名、電話、Email 去識別化）。
    """
    order = None
    is_authorized = False

    # 1. 先檢驗 identifier 本身是否直接就是 access_token
    order = order_store.get_by_token(identifier)
    if order:
        is_authorized = True
    else:
        # 2. identifier 為 order_id，嘗試由 order_store 取得
        order = order_store.get(identifier)

    client_token = token or x_order_token

    if not order:
        # 常數時間虛擬運算以防止計時側錄判定訂單是否存在
        if client_token:
            secrets.compare_digest(client_token, "dummy_padding_token_for_timing_safety_32b")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="找不到指定的訂單紀錄，或驗證資訊（Token / 電話號碼）不相符。",
        )

    # 3. 驗證身分授權
    if not is_authorized:
        expected_token = order.get("access_token")

        # 方式 A：核對 access_token（常數時間比對防計時攻擊）
        if client_token and expected_token and secrets.compare_digest(client_token, expected_token):
            is_authorized = True

        # 方式 B：核對訂單編號 + 完整聯絡電話（需至少 8 碼以上比對，防止爆破末三碼）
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

        # 方式 C：管理員 Authorization Header（Bearer <token> 常數時間比對）
        if not is_authorized and authorization and settings.admin_token:
            parts = authorization.strip().split()
            if len(parts) == 2 and parts[0].lower() == "bearer":
                if secrets.compare_digest(parts[1], settings.admin_token):
                    is_authorized = True

    if not is_authorized:
        # 統一回傳 404，防止攻擊者利用 403 vs 404 狀態碼差異探測枚舉合法訂單編號
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="找不到指定的訂單紀錄，或驗證資訊（Token / 電話號碼）不相符。",
        )

    # 4. 組合實時資訊（脫敏內部檔案名稱與內網 IP）
    telemetry = await moonraker.get_telemetry()
    enriched = dict(order)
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

    # 僅在機台正在列印該筆訂單時合併即時進度與狀態，並持久化寫入 finished_at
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
    elif order.get("status") == "completed":
        enriched["progress"] = 100

    enriched["stream_url"] = "/api/v1/printer/camera/ws"
    if "filename" in enriched and enriched["filename"]:
        enriched["filename"] = "model_print.gcode"

    # 5. 回傳去識別化（脫敏）的公開訂單數據（已剔除 access_token）
    return sanitize_order_for_public(enriched)
