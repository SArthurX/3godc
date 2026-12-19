"""
CloudPrint Backend — 列印機遙測、攝影機串流與控制 API 路由 (/api/v1/printer/*)

端點總覽：
- GET  /api/v1/printer/telemetry        → 單次遙測查詢（JSON）
- GET  /api/v1/printer/telemetry/stream → SSE 遙測串流（由後端單一排程廣播）
- POST /api/v1/printer/camera/ticket    → 換取 60 秒單次有效 WebSocket 票券
- GET  /api/v1/printer/snapshot         → 即時攝影機快照代理（JPEG）
- GET  /api/v1/printer/stream-info      → 取得安全串流代理端點
- WS   /api/v1/printer/camera/ws        → 超低延遲二進位攝影機串流
- POST /api/v1/printer/print-local      → 本地直印 / 免付款排隊建單
- POST /api/v1/printer/dispatch-next    → 管理員調度開印下一筆待印訂單
- GET  /api/v1/printer/queue            → 管理員查詢當前排隊佇列
- POST /api/v1/printer/emergency-stop   → 列印機緊急停止 (M112)
"""

from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, Header, HTTPException, Query, Response, WebSocket, status
from fastapi.responses import StreamingResponse

from app.services.core.runtime_config import runtime_config
from app.services.notifications.telegram import schedule_telegram_order_alert
from app.services.printer.camera_auth import (
    CAMERA_TICKET_TTL_SEC,
    consume_camera_ticket_details,
    is_order_on_printer,
    issue_camera_ticket,
    resolve_camera_access,
    resolve_camera_access_with_order,
    verify_admin_auth,
)
from app.services.printer.moonraker import PrinterTelemetry
from app.services.printer.registry import printer_registry
from app.services.orders.store import order_store
from app.services.printer.dispatcher import (
    DispatchNextRequest,
    EmergencyStopRequest,
    PrintLocalRequest,
    build_print_queue_snapshot,
    execute_dispatch_next,
    execute_emergency_stop,
    execute_print_local,
    telemetry_to_dict,
)

logger = logging.getLogger(__name__)

router = APIRouter()

_active_sse_connections = 0
_MAX_SSE_CONNECTIONS = 50


# ── 即時遙測查詢與 SSE 串流 ───────────────────────────


@router.get(
    "/telemetry",
    summary="列印機即時遙測（單次）",
    tags=["列印機"],
)
async def get_telemetry(
    printer_id: str | None = Query(default=None, description="指定列印機 ID（選填，預設為系統預設機台）"),
):
    """查詢列印機當前狀態、溫度與列印進度。"""
    driver = printer_registry.get(printer_id)
    if not driver:
        if printer_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到列印機: {printer_id}")
        return telemetry_to_dict(PrinterTelemetry(error_message="尚未設定列印機"))
    telemetry = await driver.get_telemetry()
    return telemetry_to_dict(telemetry, driver=driver)


@router.get(
    "/telemetry/stream",
    summary="列印機即時遙測 SSE 串流",
    tags=["列印機"],
    response_class=StreamingResponse,
)
async def stream_telemetry(
    printer_id: str | None = Query(default=None, description="指定列印機 ID（選填，預設為系統預設機台）"),
):
    """
    使用 Server-Sent Events（SSE）推送列印機遙測數據。
    限制最多 _MAX_SSE_CONNECTIONS (50) 個並行連線，防止客戶端連線未釋放耗盡資源。
    """
    global _active_sse_connections
    if _active_sse_connections >= _MAX_SSE_CONNECTIONS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"即時遙測串流連線數已達上限 ({_MAX_SSE_CONNECTIONS})，請稍後再試或使用 Polling 端點。",
        )

    driver = printer_registry.get(printer_id)
    if printer_id and not driver:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到列印機: {printer_id}")
    target_pid = driver.printer_id if driver else None
    broadcaster = printer_registry.get_broadcaster(target_pid)

    async def event_generator():
        global _active_sse_connections
        _active_sse_connections += 1
        queue = broadcaster.subscribe()
        logger.info(f"📡 SSE 客戶端連線 ({target_pid or 'default'}, 當前活躍連線數: {_active_sse_connections})")
        try:
            initial = broadcaster.latest_telemetry
            if initial is None:
                initial = await driver.get_telemetry() if driver else PrinterTelemetry()
                broadcaster.publish(initial)
            yield f"event: telemetry\ndata: {json.dumps(telemetry_to_dict(initial, driver=driver))}\n\n"

            while True:
                try:
                    telemetry = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield f"event: telemetry\ndata: {json.dumps(telemetry_to_dict(telemetry, driver=driver))}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            logger.info("📡 SSE 客戶端正常斷線")
            raise
        finally:
            broadcaster.unsubscribe(queue)
            _active_sse_connections = max(0, _active_sse_connections - 1)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


# ── 攝影機票券、快照與 WebSocket 串流 ──────────────────


def _resolve_camera_orientation(printer_id: str | None) -> tuple[bool, bool]:
    """回傳指定機台之鏡頭上下翻轉／水平鏡像設定；查無指定機台時回退至全站預設值。"""
    driver = printer_registry.get(printer_id)
    if driver is not None:
        return bool(driver.config.camera_flip_vertical), bool(driver.config.camera_mirror_horizontal)
    site = runtime_config.get_site()
    return bool(site.get("camera_flip_vertical", True)), bool(site.get("camera_mirror_horizontal", False))


@router.post(
    "/camera/ticket",
    summary="換取攝影機 WebSocket 一次性連線票券 (60 秒有效)",
    tags=["列印機"],
)
async def create_camera_ticket(
    printer_id: str | None = Query(default=None, description="目標列印機 ID（選填，一般客戶會自動依訂單對應機台）"),
    x_order_token: str | None = Header(None, alias="X-Order-Token", description="訂單 access_token"),
    authorization: str | None = Header(None, description="管理員 Bearer Token"),
    cf_access_jwt: str | None = Header(None, alias="Cf-Access-Jwt-Assertion"),
):
    """以 X-Order-Token 或管理員憑證換取 60 秒單次有效的 WebSocket ticket，避免 token 出現在網址中。"""
    allowed, resolved_pid, resolved_order_id = await resolve_camera_access_with_order(
        x_order_token,
        authorization,
        cf_access_jwt,
        requested_printer_id=printer_id,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="目前無權限觀看機台攝影機畫面。",
        )
    flip_v, mirror_h = _resolve_camera_orientation(resolved_pid)
    return {
        "ticket": issue_camera_ticket(resolved_pid, order_id=resolved_order_id),
        "printer_id": resolved_pid,
        "expires_in": int(CAMERA_TICKET_TTL_SEC),
        "camera_flip_vertical": flip_v,
        "camera_mirror_horizontal": mirror_h,
    }


@router.get(
    "/snapshot",
    summary="攝影機即時快照",
    tags=["列印機"],
    responses={200: {"content": {"image/jpeg": {}}}},
)
async def get_snapshot(
    printer_id: str | None = Query(default=None, description="目標列印機 ID（選填）"),
    x_order_token: str | None = Header(None, alias="X-Order-Token", description="訂單 access_token"),
    authorization: str | None = Header(None, description="管理員 Bearer Token"),
    cf_access_jwt: str | None = Header(None, alias="Cf-Access-Jwt-Assertion"),
):
    """代理取得攝影機即時 JPEG 快照（須出示訂單 access_token 或管理員憑證）。"""
    allowed, resolved_pid = await resolve_camera_access(
        x_order_token,
        authorization,
        cf_access_jwt,
        requested_printer_id=printer_id,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="存取攝影機快照需提供有效管理員權杖 (Authorization) 或訂單之有效 X-Order-Token 憑證。",
        )

    cam_bc = printer_registry.get_camera_broadcaster(resolved_pid)
    if cam_bc.customer_stream_paused and not verify_admin_auth(authorization, cf_access_jwt):
        return Response(status_code=503, content="工坊巡檢與機台微調中，即時影像暫時關閉")
    if cam_bc.latest_frame:
        return Response(content=cam_bc.latest_frame, media_type="image/jpeg")

    driver = printer_registry.get(resolved_pid)
    img_bytes = await driver.get_snapshot_bytes() if driver else None
    if img_bytes is None:
        return Response(status_code=503, content="攝影機無回應")
    return Response(content=img_bytes, media_type="image/jpeg")


@router.get(
    "/stream-info",
    summary="取得攝影機串流資訊",
    tags=["列印機"],
)
async def get_stream_info(
    printer_id: str | None = Query(default=None, description="目標列印機 ID（選填）"),
    x_order_token: str | None = Header(None, alias="X-Order-Token", description="訂單 access_token"),
    authorization: str | None = Header(None, description="管理員 Bearer Token"),
    cf_access_jwt: str | None = Header(None, alias="Cf-Access-Jwt-Assertion"),
):
    """回傳攝影機串流安全代理端點，杜絕內網 LAN IP 外洩。需提供有效授權憑證。"""
    allowed, resolved_pid = await resolve_camera_access(
        x_order_token,
        authorization,
        cf_access_jwt,
        requested_printer_id=printer_id,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="查詢攝影機串流端點需提供有效管理員權杖或訂單之 X-Order-Token 憑證。",
        )

    default_pid = printer_registry.get_default_id()
    suffix = f"?printer_id={resolved_pid}" if (resolved_pid and default_pid and resolved_pid != default_pid) else ""
    return {
        "printer_id": resolved_pid,
        "mjpeg_url": f"/api/v1/printer/camera/ws{suffix}",
        "snapshot_url": f"/api/v1/printer/snapshot{suffix}",
        "ws_path": f"/api/v1/printer/camera/ws{suffix}",
        "type": "websocket",
    }


@router.websocket("/camera/ws")
async def websocket_camera(
    websocket: WebSocket,
    ticket: str | None = Query(None),
    printer_id: str | None = Query(None),
):
    """攝影機 WebSocket 超低延遲二進位串流端點（連線前驗證一次性 ticket 或管理員授權 Header）。"""
    auth_header = websocket.headers.get("authorization")
    cf_jwt = websocket.headers.get("cf-access-jwt-assertion")
    client_ticket = ticket or websocket.query_params.get("ticket")
    ticket_ok, ticket_pid, ticket_order_id = consume_camera_ticket_details(client_ticket)
    is_admin = verify_admin_auth(auth_header, cf_jwt)
    if not (ticket_ok or is_admin):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized camera access")
        return

    resolved_pid = ticket_pid if ticket_ok else (printer_id or websocket.query_params.get("printer_id"))
    bound_order_id = None if is_admin else ticket_order_id
    cam_bc = printer_registry.get_camera_broadcaster(resolved_pid)
    await cam_bc.handle_client(websocket, order_id=bound_order_id)


# ── 本地直印與佇列調度 API ────────────────────────────


@router.post(
    "/print-local",
    summary="本地直印測試（伺服器權威計價與下發開印）",
    tags=["列印機"],
)
async def print_local(
    req: PrintLocalRequest,
    authorization: str | None = Header(None, description="管理員 Bearer 憑證"),
):
    """驗證 G-code 安全與計價後，一般訪客排入佇列 (`queued`)，管理員直印啟動目標列印機。"""
    is_admin = verify_admin_auth(authorization)
    return await execute_print_local(req, is_admin=is_admin)


@router.post(
    "/dispatch-next",
    summary="管理員調度開印下一筆待印訂單",
    tags=["列印機"],
)
async def dispatch_next_print(
    req: DispatchNextRequest | None = None,
    authorization: str | None = Header(None, description="管理員 Bearer 憑證"),
):
    """管理員於後台或透過 API 觸發開印下一批排隊訂單。"""
    if not verify_admin_auth(authorization):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="調度開印端點需要管理員授權憑證 (Authorization: Bearer <token>)。",
        )
    return await execute_dispatch_next(
        req.order_id if req else None,
        printer_id=req.printer_id if req else None,
    )


@router.get(
    "/queue",
    summary="管理員查詢當前排隊佇列",
    tags=["列印機"],
)
async def get_print_queue(
    printer_id: str | None = Query(default=None, description="篩選指定列印機之佇列（選填）"),
    authorization: str | None = Header(None, description="管理員 Bearer 憑證"),
):
    """查詢當前所有在佇列中等待開印的訂單清單（需要管理員權限）。"""
    if not verify_admin_auth(authorization):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="查詢排隊佇列需要管理員授權憑證 (Authorization: Bearer <token>)。",
        )
    return await build_print_queue_snapshot(printer_id=printer_id)


# ── 緊急停止 API ───────────────────────────────────────


@router.post(
    "/emergency-stop",
    summary="列印機緊急停止 (M112)",
    tags=["列印機"],
)
async def emergency_stop(
    req: EmergencyStopRequest,
    authorization: str | None = Header(None, description="管理員 Bearer 憑證"),
    x_order_token: str | None = Header(None, alias="X-Order-Token", description="當前列印任務之 access_token"),
):
    """觸發列印機緊急中斷停止 (M112)，僅限管理員或當前列印訂單之合法持有者。"""
    if not req.confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="必須帶入 confirm: true 才能觸發緊急停止。",
        )

    is_admin = verify_admin_auth(authorization)
    is_authorized = is_admin
    active_order = None
    target_pid = req.printer_id
    if not is_authorized and x_order_token:
        active_order = order_store.get_by_token(x_order_token)
        if active_order:
            drv = printer_registry.resolve_for_order(active_order)
            if drv and drv.capabilities.supports_emergency_stop:
                telemetry = await drv.get_telemetry()
                is_authorized = is_order_on_printer(active_order, telemetry)
                target_pid = drv.printer_id

    if not is_authorized:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="只有管理員或當前列印訂單之合法持有者可以觸發緊急停止。",
        )

    result = await execute_emergency_stop(
        active_order=active_order,
        mark_all_printing=is_admin,
        printer_id=target_pid,
    )
    if not is_admin:
        oid = str((active_order or {}).get("id") or (active_order or {}).get("orderId") or "")
        schedule_telegram_order_alert(
            oid,
            "顧客觸發緊急停止 (M112)",
            f"機台 {target_pid or '預設機台'} 已被顧客觸發緊急停止，請立即檢視機台狀態。",
        )
    return result
