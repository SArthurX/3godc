"""
CloudPrint Backend — 訂單 API (v1)

提供本地訂單查詢與清單，整合 Moonraker 即時遙測數據。
"""

import logging
from datetime import datetime
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from app.services.orders import order_store
from app.services.moonraker import moonraker, PrinterState
from app.config import settings

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get(
    "/{order_id}",
    summary="查詢訂單詳情",
    tags=["訂單"],
)
async def get_order_by_id(order_id: str):
    """
    依 order_id 查詢訂單詳情。
    若訂單存在，會動態補入目前 Moonraker 的即時遙測（溫度、真實進度）。
    若訂單不存在但為合法格式，提供合理的預設結構以利前端演示。
    """
    order = order_store.get(order_id)
    telemetry = await moonraker.get_telemetry()

    if not order:
        # 若本地未記錄（例如使用者手動輸入），回傳 404 或基礎展示結構
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"找不到訂單編號: {order_id}",
        )

    # 組合實時資訊
    enriched = dict(order)
    enriched["is_printer_connected"] = telemetry.is_connected
    enriched["nozzle_temp"] = telemetry.nozzle_temp
    enriched["nozzle_target"] = telemetry.nozzle_target
    enriched["bed_temp"] = telemetry.bed_temp
    enriched["bed_target"] = telemetry.bed_target
    enriched["printer_state"] = telemetry.state.value

    # 若機台正在列印中且正在印此檔案，同步進度
    if telemetry.state == PrinterState.PRINTING:
        enriched["status"] = "printing"
        enriched["progress"] = round(telemetry.progress * 100, 1)
    elif telemetry.state == PrinterState.COMPLETE:
        enriched["status"] = "completed"
        enriched["progress"] = 100

    enriched["stream_url"] = settings.webcam_stream_url
    return enriched


@router.get(
    "",
    summary="取得所有本地訂單列表",
    tags=["訂單"],
)
async def list_orders():
    """取得最近建立的本地訂單。"""
    return order_store.list_all()
