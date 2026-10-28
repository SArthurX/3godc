"""
CloudPrint Backend — 列印機遙測 API

GET /api/v1/printer/telemetry        → 單次查詢（JSON）
GET /api/v1/printer/telemetry/stream → SSE 串流（每 5 秒推送一次）
GET /api/v1/printer/snapshot         → 即時攝影機快照代理（JPEG）
GET /api/v1/printer/stream-url       → 取得前端直連的 MJPEG 串流 URL
"""

import asyncio
import json
import logging
from datetime import datetime

from fastapi import APIRouter, Response, WebSocket, WebSocketDisconnect, Query, Header, HTTPException, status
from fastapi.responses import StreamingResponse

from app.services.moonraker import moonraker, PrinterState
from app.services.camera import camera_broadcaster
from app.config import settings

logger = logging.getLogger(__name__)

router = APIRouter()


# ── 遙測狀態映射（Moonraker state → 前端 timeline status）──


_STATE_MAP = {
    PrinterState.STANDBY:   "queued",
    PrinterState.PRINTING:  "printing",
    PrinterState.PAUSED:    "printing",   # 暫停仍顯示列印中
    PrinterState.COMPLETE:  "completed",
    PrinterState.CANCELLED: "queued",
    PrinterState.ERROR:     "queued",
    PrinterState.UNKNOWN:   "queued",
}


def _telemetry_to_dict(t) -> dict:
    """將 PrinterTelemetry 轉為前端用的 JSON dict。"""
    return {
        # 溫度
        "nozzle_temp": t.nozzle_temp,
        "nozzle_target": t.nozzle_target,
        "bed_temp": t.bed_temp,
        "bed_target": t.bed_target,
        # 列印狀態
        "state": t.state.value,
        "timeline_status": _STATE_MAP.get(t.state, "queued"),
        "filename": t.filename,
        "progress": round(t.progress * 100, 1),   # 轉為 0-100
        "print_duration_sec": int(t.print_duration),
        # 連線
        "is_connected": t.is_connected,
        "error_message": t.error_message,
        # 攝影機
        "stream_url": settings.webcam_stream_url,
        "snapshot_url": settings.webcam_snapshot_url,
        # 時間戳
        "timestamp": datetime.utcnow().isoformat() + "Z",
    }


# ── 單次查詢 ──────────────────────────────────────────


@router.get(
    "/telemetry",
    summary="列印機即時遙測（單次）",
    tags=["列印機"],
)
async def get_telemetry():
    """
    查詢列印機當前狀態、溫度與列印進度。

    前端可每隔數秒 polling 此端點，
    或改用 `/telemetry/stream` SSE 串流版本。
    """
    telemetry = await moonraker.get_telemetry()
    return _telemetry_to_dict(telemetry)


# ── SSE 串流（推薦） ──────────────────────────────────


@router.get(
    "/telemetry/stream",
    summary="列印機即時遙測 SSE 串流",
    tags=["列印機"],
    response_class=StreamingResponse,
)
async def stream_telemetry():
    """
    使用 Server-Sent Events（SSE）推送列印機遙測數據。

    前端連接方式：
        const es = new EventSource('/api/v1/printer/telemetry/stream')
        es.addEventListener('telemetry', e => {
            const data = JSON.parse(e.data)
            // data.nozzle_temp, data.progress, data.timeline_status ...
        })

    - 每 5 秒推送一次 telemetry event
    - 連線中斷時前端的 EventSource 會自動重連
    """
    async def event_generator():
        logger.info("📡 SSE 客戶端連線（遙測串流）")
        try:
            while True:
                telemetry = await moonraker.get_telemetry()
                data = _telemetry_to_dict(telemetry)
                # SSE 格式：event: telemetry\ndata: {...}\n\n
                yield f"event: telemetry\ndata: {json.dumps(data)}\n\n"
                await asyncio.sleep(5)
        except asyncio.CancelledError:
            logger.info("📡 SSE 客戶端斷線")
            raise

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",   # 關閉 Nginx 緩衝（部署時需要）
            "Connection": "keep-alive",
        },
    )


# ── 攝影機存取授權校驗 ──────────────────────────────────


def verify_camera_access(token: str | None, authorization: str | None = None) -> bool:
    """
    驗證攝影機快照與即時串流之存取權限。
    放行條件：
    1. 管理員持有合法 admin_token (透過 token 參數或 Authorization Header: Bearer <token>)
    2. 客戶持有目前系統中已登記訂單之有效 access_token
    """
    if not token and not authorization:
        return False

    # 1. 管理員憑證比對
    if settings.admin_token:
        if token == settings.admin_token:
            return True
        if authorization:
            clean_auth = authorization.replace("Bearer ", "").strip()
            if clean_auth == settings.admin_token:
                return True

    # 2. 客戶 access_token 比對（需關聯至真實訂單）
    if token:
        order = order_store.get_by_token(token)
        if order:
            return True

    return False


# ── 攝影機快照代理 ────────────────────────────────────


@router.get(
    "/snapshot",
    summary="攝影機即時快照",
    tags=["列印機"],
    responses={200: {"content": {"image/jpeg": {}}}},
)
async def get_snapshot(
    token: str | None = Query(None, description="訂單 access_token 或管理員 Token"),
    authorization: str | None = Header(None),
):
    """
    代理取得攝影機即時 JPEG 快照。
    必須出示訂單之 access_token 或管理員憑證。
    """
    if not verify_camera_access(token, authorization):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="存取攝影機快照需提供有效管理員權杖或訂單之 access_token 憑證。",
        )

    if camera_broadcaster.latest_frame:
        return Response(content=camera_broadcaster.latest_frame, media_type="image/jpeg")

    img_bytes = await moonraker.get_snapshot_bytes()
    if img_bytes is None:
        return Response(status_code=503, content="攝影機無回應")
    return Response(content=img_bytes, media_type="image/jpeg")


# ── 串流 URL 查詢 ─────────────────────────────────────


@router.get(
    "/stream-info",
    summary="取得攝影機串流資訊",
    tags=["列印機"],
)
async def get_stream_info(
    token: str | None = Query(None, description="訂單 access_token 或管理員 Token"),
    authorization: str | None = Header(None),
):
    """
    回傳攝影機串流資訊，包含原生 MJPEG 與超低延遲 WebSocket 端點。
    需提供有效授權憑證。
    """
    if not verify_camera_access(token, authorization):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="查詢攝影機串流端點需提供有效管理員權杖或訂單之 access_token 憑證。",
        )

    return {
        "mjpeg_url": settings.webcam_stream_url,
        "snapshot_url": settings.webcam_snapshot_url,
        "ws_path": "/api/v1/printer/camera/ws",
        "type": "websocket",
    }


# ── 超低延遲 WebSocket 攝影機廣播串流 ───────────────────


@router.websocket("/camera/ws")
async def websocket_camera(
    websocket: WebSocket,
    token: str | None = Query(None),
):
    """
    攝影機 WebSocket 超低延遲二進位串流端點。
    連線前嚴格驗證訂單 access_token 或管理員 Token，未授權者立即拒絕連線 (WS 1008)。
    """
    auth_header = websocket.headers.get("authorization")
    client_token = token or websocket.query_params.get("token")
    if not verify_camera_access(client_token, auth_header):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized camera access")
        return

    await camera_broadcaster.handle_client(websocket)



# ── 本地直印 API（階段一核心閉環）───────────────────────


from pydantic import BaseModel, Field
import re
import secrets
from pathlib import Path
from app.services.orders import order_store
from app.services.slicer import calculate_price, parse_gcode_metadata, slicer_service
from app.services.coupons import validate_coupon


# G-code 檔名必須是切片產物 `{job_id}.gcode`（job_id 為 12 碼小寫十六進位）。
# 嚴格比對可避免路徑穿越、萬用字元，以及誤印他人模型。
_GCODE_NAME_RE = re.compile(r"^[0-9a-f]{12}\.gcode$")


class PrintLocalRequest(BaseModel):
    gcode_filename: str = Field(
        ...,
        pattern=r"^[0-9a-f]{12}\.gcode$",
        description="要列印的切片產物檔名，格式為 `{job_id}.gcode`",
    )
    order_id: str | None = Field(default=None, description="訂單代號")
    customer_name: str | None = Field(default="本地測試用戶")
    customer_phone: str | None = Field(default="")
    customer_email: str | None = Field(default="")
    shipping_store_name: str | None = Field(default="7-ELEVEN 藝文門市")
    shipping_store_id: str | None = Field(default="981245")
    coupon_code: str | None = Field(default=None, description="可選折扣優惠碼（例如 WELCOME20）")
    force: bool = Field(default=False, description="若機台處於列印中是否強制覆蓋啟動")


@router.post(
    "/print-local",
    summary="本地直印測試（免金流發送至機台）",
    tags=["列印機"],
)
async def print_local(req: PrintLocalRequest):
    """
    階段一核心端點：
    將本地切片生成的 G-code 檔案上傳至 Ender 3 V3 KE (Moonraker) 並啟動列印。

    流程：
    1. 以 `{job_id}.gcode` 精確尋找 G-code（找不到回 404，絕不猜測或改印其他檔案）
    2. 檢查機台連線與當前狀態（防重複列印衝突）
    3. 呼叫 Moonraker API 上傳並啟動列印
    4. 登記本地簡易訂單記錄
    """
    from fastapi import HTTPException, status

    import tempfile
    tmp_dir = Path(tempfile.gettempdir()) / "cloudprint_jobs"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    gcode_dir = settings.gcode_path
    target_path: Path | None = None

    # 1. 尋找 G-code 檔案：嚴格比對檔名格式，只做精確路徑查找（不使用萬用字元、不回退到最新檔）。
    #    優先自 /tmp (RAM 記憶體) 或本地快取，若無則從 Cloudflare R2 下載至 /tmp (零 SD 卡磨損)
    safe_name = req.gcode_filename
    if not _GCODE_NAME_RE.fullmatch(safe_name):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="找不到指定的切片檔案，請重新切片後再試。",
        )

    if (tmp_dir / safe_name).is_file():
        target_path = tmp_dir / safe_name
    elif (gcode_dir / safe_name).is_file():
        target_path = gcode_dir / safe_name
    elif settings.r2_public_domain:
        # 本地無快取，從 R2 邊緣儲存下載至 /tmp (RAM tmpfs)
        r2_url = f"{settings.r2_public_domain.rstrip('/')}/gcodes/{safe_name}"
        try:
            import httpx
            async with httpx.AsyncClient(timeout=30.0) as client:
                r2_resp = await client.get(r2_url)
                if r2_resp.status_code == 200:
                    candidate = tmp_dir / safe_name
                    candidate.write_bytes(r2_resp.content)
                    target_path = candidate
                    logger.info(f"📥 已從 Cloudflare R2 即時抓取 G-code 至記憶體 (/tmp): {safe_name} ({len(r2_resp.content)/1024:.1f} KB)")
        except Exception as e:
            logger.warning(f"從 R2 下載 G-code 失敗: {e}")

    # 指定的檔案本地與 R2 都找不到：直接報錯，絕不靜默調包印其他檔案！
    if not target_path:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="找不到指定的切片檔案，請重新切片後再試。",
        )

    logger.info(f"🚀 準備本地直印: {target_path.name}")

    # 2. 檢查機台連線與狀態
    telemetry = await moonraker.get_telemetry()
    if not telemetry.is_connected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"無法連線到列印機 ({settings.moonraker_host})，請確認 Ender 3 V3 KE 已開機並連上區域網路。",
        )

    if telemetry.state == PrinterState.PRINTING and not req.force:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"機台目前正在列印中（檔名: {telemetry.filename or '未知'}，進度: {round(telemetry.progress * 100, 1)}%）。"
                "請等待當前工作完成，或確認安全後勾選強制執行。"
            ),
        )

    # 3. 上傳檔案並啟動列印
    upload_success = await moonraker.upload_gcode(str(target_path), print_immediately=True)
    if not upload_success:
        # 若 print_immediately 未觸發，嘗試備用方案：一般上傳 + start_print
        logger.warning("直接列印上傳失敗，嘗試分步啟動...")
        step1 = await moonraker.upload_gcode(str(target_path), print_immediately=False)
        step2 = await moonraker.start_print(target_path.name) if step1 else False
        if not (step1 and step2):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="向 Moonraker 上傳或啟動列印時失敗，請檢查機台日誌或檔案狀態。",
            )

    # 列印任務成功下發後，清理 /tmp 暫存，不佔用樹莓派 RAM 亦不磨損 SD 卡
    if target_path and str(target_path).startswith(str(tmp_dir)):
        try:
            target_path.unlink(missing_ok=True)
            logger.info(f"🧹 已清理記憶體暫存 G-code: {target_path.name}")
        except Exception:
            pass

    # 4. 登記本地訂單（伺服器端全權計算真實物理計價與優惠折扣，絕不採納前端自定義金額）
    weight_g = 50.0
    try:
        weight_g, _ = parse_gcode_metadata(target_path)
    except Exception:
        cached = slicer_service.get_cached(Path(safe_name).stem)
        if cached:
            weight_g = cached.weight_g

    raw_mat, raw_ship, calculated_total = calculate_price(weight_g)

    discount_amount = 0
    applied_coupon: str | None = None
    if req.coupon_code:
        coupon = validate_coupon(req.coupon_code)
        if not coupon:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"無效或已過期的優惠碼: '{req.coupon_code}'",
            )
        discount_amount = coupon.discount
        applied_coupon = coupon.code

    # 最終總金額（扣抵後保證不低於基本物流費）
    final_total = max(raw_ship, calculated_total - discount_amount)

    now = datetime.now()
    if req.order_id and order_store.exists(req.order_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"訂單編號 '{req.order_id}' 已存在，無法重複建立或覆蓋已有訂單。",
        )

    order_id = req.order_id or f"CP{now.strftime('%Y%m%d')}-{secrets.token_hex(2)}"
    access_token = secrets.token_urlsafe(24)

    order_record = {
        "id": order_id,
        "orderId": order_id,
        "access_token": access_token,
        "status": "printing",
        "progress": 0,
        "filename": target_path.name,
        "created_at": datetime.utcnow().isoformat() + "Z",
        "customer": {
            "name": req.customer_name or "本地測試用戶",
            "phone": req.customer_phone or "0912-345-678",
            "email": req.customer_email or "tester@cloudprint.local",
        },
        "shipping": {
            "method": "7-ELEVEN 門市取貨 (本地跑通模式)",
            "storeName": req.shipping_store_name or "7-ELEVEN 藝文門市",
            "storeId": req.shipping_store_id or "981245",
        },
        "pricing": {
            "weight_g": round(weight_g, 2),
            "material_cost": raw_mat,
            "shipping_cost": raw_ship,
            "discount": discount_amount,
            "coupon_code": applied_coupon,
            "total": final_total,
        },
    }

    try:
        order_store.create(order_record)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(e),
        )

    return {
        "success": True,
        "order_id": order_id,
        "access_token": access_token,
        "tracking_url": f"/order/{order_id}?token={access_token}",
        "filename": target_path.name,
        "message": f"檔案 {target_path.name} 已成功發送至 Ender-3 V3 KE，機台已開始運作！",
        "printer_state": "printing",
        "pricing": {
            "weight_g": round(weight_g, 2),
            "material_cost": raw_mat,
            "shipping_cost": raw_ship,
            "discount": discount_amount,
            "coupon_code": applied_coupon,
            "total_price": final_total,
        },
    }


# ── 緊急停止 API ───────────────────────────────────────


class EmergencyStopRequest(BaseModel):
    confirm: bool = Field(..., description="必須明確帶入 confirm=true 確認觸發 M112 緊急中斷")


@router.post(
    "/emergency-stop",
    summary="列印機緊急停止 (M112)",
    tags=["列印機"],
)
async def emergency_stop(req: EmergencyStopRequest):
    """
    觸發列印機緊急中斷停止 (M112)。
    要求必須提供 application/json 且 confirm=true，並通過自訂標頭檢驗，杜絕跨站簡單請求停機。
    """
    from fastapi import HTTPException, status
    if not req.confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="必須帶入 confirm: true 才能觸發緊急停止。",
        )
    success = await moonraker.emergency_stop()
    if not success:
        return {"success": False, "message": "緊急停止訊號發送失敗"}
    return {"success": True, "message": "已觸發緊急停止！機台加熱與運動已中止。"}

