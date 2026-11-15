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
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Response, WebSocket, WebSocketDisconnect, Query, Header, HTTPException, status
from fastapi.responses import StreamingResponse

from app.services.admin_auth import verify_admin_access, verify_admin_bearer
from app.services.moonraker import moonraker, PrinterState, telemetry_broadcaster
from app.services.camera import camera_broadcaster
from app.services.gcode_utils import scan_gcode_safety
from app.services.orders import order_store
from app.services.slicer import calculate_price, parse_gcode_metadata, slicer_service, load_3mf_profile, SlicerProfileError
from app.services.coupons import validate_coupon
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

_active_sse_connections = 0
_MAX_SSE_CONNECTIONS = 50


def _mask_internal_text(text: str | None) -> str | None:
    """遮蔽文字中的內網 IP 與主機路徑，防止探測內網拓撲。"""
    if not text:
        return None
    # 遮蔽內網 IP (192.168.x.x, 10.x.x.x, 172.16-31.x.x)
    t = re.sub(r"\b192\.168\.\d+\.\d+(:\d+)?\b", "[LAN_DEVICE]", str(text))
    t = re.sub(r"\b10\.\d+\.\d+\.\d+(:\d+)?\b", "[LAN_DEVICE]", t)
    t = re.sub(r"\b172\.(1[6-9]|2[0-9]|3[0-1])\.\d+\.\d+(:\d+)?\b", "[LAN_DEVICE]", t)
    # 遮蔽系統主機絕對路徑
    t = re.sub(r"(/home/[^/\s]+|/Users/[^/\s]+|/tmp/[^/\s]+)", "[INTERNAL_PATH]", t)
    return t


def _telemetry_to_dict(t) -> dict:
    """將 PrinterTelemetry 轉為前端用的 JSON dict，遮蔽內網 IP、敏感檔名與伺服器路徑。"""
    display_filename = None
    if t.filename:
        # 只顯示遮蔽後的模型名稱，避免暴露 job_id 或主機目錄
        display_filename = "model_print.gcode" if str(t.filename).endswith(".gcode") else "model_job"

    return {
        # 溫度
        "nozzle_temp": t.nozzle_temp,
        "nozzle_target": t.nozzle_target,
        "bed_temp": t.bed_temp,
        "bed_target": t.bed_target,
        # 列印狀態
        "state": t.state.value,
        "timeline_status": _STATE_MAP.get(t.state, "queued"),
        "filename": display_filename,
        "progress": round(t.progress * 100, 1),   # 轉為 0-100
        "print_duration_sec": int(t.print_duration),
        # 連線
        "is_connected": t.is_connected,
        "error_message": _mask_internal_text(t.error_message),
        # 攝影機端點：不回傳原始內網 URL (192.168.0.156)，回傳平台安全代理相對路徑
        "stream_url": "/api/v1/printer/camera/ws",
        "snapshot_url": "/api/v1/printer/snapshot",
        # 時間戳
        "timestamp": datetime.now(timezone.utc).isoformat(),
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
    限制最多 _MAX_SSE_CONNECTIONS (50) 個並行連線，防止客戶端連線未釋放耗盡資源。
    """
    global _active_sse_connections
    if _active_sse_connections >= _MAX_SSE_CONNECTIONS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"即時遙測串流連線數已達上限 ({_MAX_SSE_CONNECTIONS})，請稍後再試或使用 Polling 端點。",
        )

    async def event_generator():
        global _active_sse_connections
        _active_sse_connections += 1
        queue = telemetry_broadcaster.subscribe()
        logger.info(f"📡 SSE 客戶端連線（當前活躍連線數: {_active_sse_connections}）")
        try:
            initial = telemetry_broadcaster.latest_telemetry
            if initial is None:
                initial = await moonraker.get_telemetry()
                telemetry_broadcaster.publish(initial)
            yield f"event: telemetry\ndata: {json.dumps(_telemetry_to_dict(initial))}\n\n"

            while True:
                try:
                    telemetry = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield f"event: telemetry\ndata: {json.dumps(_telemetry_to_dict(telemetry))}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            logger.info("📡 SSE 客戶端正常斷線")
            raise
        finally:
            telemetry_broadcaster.unsubscribe(queue)
            _active_sse_connections = max(0, _active_sse_connections - 1)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",   # 關閉 Nginx 緩衝（部署時需要）
            "Connection": "keep-alive",
        },
    )


# ── 管理員與攝影機存取授權校驗 ──────────────────────────


def is_order_on_printer(order: dict, telemetry) -> bool:
    """訂單必須是 printing，且機台當下正在印這張訂單的 G-code。"""
    if order.get("status") != "printing":
        return False
    if telemetry.state not in (PrinterState.PRINTING, PrinterState.PAUSED):
        return False
    expected_name = order.get("gcode_filename") or order.get("filename")
    if not expected_name:
        return False
    return Path(telemetry.filename or "").name == Path(expected_name).name


def verify_admin_auth(
    authorization: str | None,
    cf_access_jwt: str | None = None,
) -> bool:
    """檢查管理員憑證（支援 Bearer ADMIN_TOKEN 或 Cloudflare Zero Trust JWT）。"""
    return bool(verify_admin_access(authorization, cf_access_jwt))


async def verify_camera_access(
    token: str | None,
    authorization: str | None = None,
    cf_access_jwt: str | None = None,
) -> bool:
    """
    驗證攝影機快照與即時串流之存取權限。
    放行條件：
    1. 管理員持有合法憑證（Authorization: Bearer <token> 或 Cf-Access-Jwt-Assertion）
    2. 客戶持有目前正在機台上列印中的有效訂單 access_token，或該訂單完工後 30 分鐘內（防止排隊訂單或過期訂單窺探機台環境）
    """
    if verify_admin_auth(authorization, cf_access_jwt):
        return True

    if token:
        order = order_store.get_by_token(token)
        if order:
            order_status = order.get("status")
            if order_status == "printing":
                telemetry = await moonraker.get_telemetry()
                return is_order_on_printer(order, telemetry)
            if order_status == "completed":
                finished_at_str = order.get("finished_at")
                if finished_at_str:
                    try:
                        dt = datetime.fromisoformat(finished_at_str.replace("Z", "+00:00"))
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        now = datetime.now(timezone.utc)
                        if 0 <= (now - dt).total_seconds() < 1800:
                            return True
                    except Exception:
                        pass

    return False


# ── 攝影機一次性 Ticket 與快照／串流代理 ─────────────────

_CAMERA_TICKET_TTL_SEC = 60.0
_camera_tickets: dict[str, float] = {}


def _issue_camera_ticket() -> str:
    now = time.monotonic()
    expired = [t for t, exp in _camera_tickets.items() if exp <= now]
    for t in expired:
        _camera_tickets.pop(t, None)
    ticket = secrets.token_urlsafe(24)
    _camera_tickets[ticket] = now + _CAMERA_TICKET_TTL_SEC
    return ticket


def _consume_camera_ticket(ticket: str | None) -> bool:
    if not ticket:
        return False
    now = time.monotonic()
    exp = _camera_tickets.pop(ticket, None)
    return exp is not None and exp > now


@router.post(
    "/camera/ticket",
    summary="換取攝影機 WebSocket 一次性連線票券 (60 秒有效)",
    tags=["列印機"],
)
async def create_camera_ticket(
    x_order_token: str | None = Header(None, alias="X-Order-Token", description="訂單 access_token"),
    authorization: str | None = Header(None, description="管理員 Bearer Token"),
    cf_access_jwt: str | None = Header(None, alias="Cf-Access-Jwt-Assertion"),
):
    """以 X-Order-Token 或管理員憑證換取 60 秒單次有效的 WebSocket ticket，避免 token 出現在網址中。"""
    if not await verify_camera_access(x_order_token, authorization, cf_access_jwt):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="目前無權限觀看機台攝影機畫面。",
        )
    return {"ticket": _issue_camera_ticket(), "expires_in": int(_CAMERA_TICKET_TTL_SEC)}


@router.get(
    "/snapshot",
    summary="攝影機即時快照",
    tags=["列印機"],
    responses={200: {"content": {"image/jpeg": {}}}},
)
async def get_snapshot(
    x_order_token: str | None = Header(None, alias="X-Order-Token", description="訂單 access_token"),
    authorization: str | None = Header(None, description="管理員 Bearer Token"),
    cf_access_jwt: str | None = Header(None, alias="Cf-Access-Jwt-Assertion"),
):
    """
    代理取得攝影機即時 JPEG 快照。
    必須透過標頭出示訂單有效之 access_token 或管理員憑證。
    """
    if not await verify_camera_access(x_order_token, authorization, cf_access_jwt):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="存取攝影機快照需提供有效管理員權杖 (Authorization) 或訂單之有效 X-Order-Token 憑證。",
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
    x_order_token: str | None = Header(None, alias="X-Order-Token", description="訂單 access_token"),
    authorization: str | None = Header(None, description="管理員 Bearer Token"),
    cf_access_jwt: str | None = Header(None, alias="Cf-Access-Jwt-Assertion"),
):
    """
    回傳攝影機串流安全代理端點，杜絕內網 LAN IP 外洩。需提供有效授權憑證。
    """
    if not await verify_camera_access(x_order_token, authorization, cf_access_jwt):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="查詢攝影機串流端點需提供有效管理員權杖或訂單之 X-Order-Token 憑證。",
        )

    return {
        "mjpeg_url": "/api/v1/printer/camera/ws",
        "snapshot_url": "/api/v1/printer/snapshot",
        "ws_path": "/api/v1/printer/camera/ws",
        "type": "websocket",
    }


# ── 超低延遲 WebSocket 攝影機廣播串流 ───────────────────


@router.websocket("/camera/ws")
async def websocket_camera(
    websocket: WebSocket,
    ticket: str | None = Query(None),
):
    """
    攝影機 WebSocket 超低延遲二進位串流端點。
    連線前嚴格驗證一次性 ticket 或管理員授權 Header，未授權者立即拒絕連線 (WS 1008)。
    """
    auth_header = websocket.headers.get("authorization")
    cf_jwt = websocket.headers.get("cf-access-jwt-assertion")
    client_ticket = ticket or websocket.query_params.get("ticket")
    is_allowed = _consume_camera_ticket(client_ticket) or verify_admin_auth(auth_header, cf_jwt)
    if not is_allowed:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized camera access")
        return

    await camera_broadcaster.handle_client(websocket)



# ── 本地直印 API（階段一核心閉環）───────────────────────


from pydantic import BaseModel, Field


# G-code 檔名必須是切片產物 `{job_id}.gcode`（job_id 為 12 碼小寫十六進位）。
# 嚴格比對可避免路徑穿越、萬用字元，以及誤印他人模型。
_GCODE_NAME_RE = re.compile(r"^[0-9a-f]{12}\.gcode$")
_MAX_R2_GCODE_BYTES = 100 * 1024 * 1024  # 100MB 上限
_print_lock = asyncio.Lock()
_PRINT_READY_STATES = (PrinterState.STANDBY, PrinterState.COMPLETE, PrinterState.CANCELLED)


async def _resolve_or_download_gcode(safe_name: str) -> Path | None:
    """從 settings.gcode_path 尋找 G-code；若無則以串流方式從 R2 下載（上限 100MB），不再寫入 /tmp。"""
    if not _GCODE_NAME_RE.fullmatch(safe_name):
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
            import httpx
            total = 0
            async with httpx.AsyncClient(timeout=30.0) as client:
                async with client.stream("GET", r2_url, follow_redirects=False) as resp:
                    if resp.status_code != 200:
                        logger.warning(f"⚠️  G-code Download Fail ({r2_url}): HTTP {resp.status_code}")
                        return None
                    with open(tmp_part, "wb") as f:
                        async for chunk in resp.aiter_bytes(256 * 1024):
                            total += len(chunk)
                            if total > _MAX_R2_GCODE_BYTES:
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


def _cleanup_gcode_if_unreferenced(gcode_filename: str, exclude_order_id: str | None = None) -> None:
    """當訂單開印完成下發或失敗時，若無其他 queued 訂單引用同一份 G-code，則刪除本地檔案釋放空間。"""
    for o in order_store.list_all(limit=500):
        oid = o.get("id") or o.get("orderId")
        if exclude_order_id and oid == exclude_order_id:
            continue
        if o.get("status") == "queued" and (o.get("gcode_filename") or o.get("filename")) == gcode_filename:
            return
    try:
        (settings.gcode_path / gcode_filename).unlink(missing_ok=True)
    except OSError:
        pass


class PrintLocalRequest(BaseModel):
    gcode_filename: str = Field(
        ...,
        pattern=r"^[0-9a-f]{12}\.gcode$",
        description="要列印的切片產物檔名，格式為 `{job_id}.gcode`",
    )
    # 訂單代號完全由伺服器權威生成，客戶端傳入將被忽略以杜絕 ID 衝突與枚舉
    order_id: str | None = Field(default=None, description="可選（後端強制覆蓋為伺服器生成）")
    customer_name: str | None = Field(default="本地用戶")
    customer_phone: str | None = Field(default="")
    customer_email: str | None = Field(default="")
    shipping_store_name: str | None = Field(default="7-ELEVEN 門市")
    shipping_store_id: str | None = Field(default="")
    coupon_code: str | None = Field(default=None, description="可選折扣優惠碼（例如 WELCOME20）")


@router.post(
    "/print-local",
    summary="本地直印測試（伺服器權威計價與下發開印）",
    tags=["列印機"],
)
async def print_local(
    req: PrintLocalRequest,
    authorization: str | None = Header(None, description="管理員 Bearer 憑證"),
):
    """
    階段一核心端點：
    將本地切片生成的 G-code 檔案上傳至 Ender 3 V3 KE (Moonraker) 並啟動列印。

    嚴格安全流程：
    1. 以 `{job_id}.gcode` 精確尋找 G-code（本地或 R2，絕不猜測或印最新檔）
    2. G-code 安全掃描（防止 M112 急停、M81 斷電、M28 覆寫檔案等惡意注入）
    3. 伺服器端解析克重與計價、核銷優惠碼（所有驗證在開印前完成！）
    4. 建立伺服器端不可篡改之訂單紀錄（由後端產生 high-entropy order_id 與 access_token）
    5. 管理員直印時透過互斥鎖確認機台為待機狀態，再呼叫 Moonraker 上傳並啟動列印
    """
    is_admin = verify_admin_auth(authorization)
    from app.services.runtime_config import runtime_config
    payment_mode = (runtime_config.get_commerce()["payment_provider"] or "none").strip().lower()
    if payment_mode not in ("none", "mock", "direct", "") and not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="目前系統已啟用線上金流，請透過結帳流程完成付款下單。",
        )

    # 1. 尋找 G-code 檔案（存放於 settings.gcode_path，不再寫入 /tmp）
    safe_name = req.gcode_filename
    if not _GCODE_NAME_RE.fullmatch(safe_name):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="切片檔案檔名格式無效，請重新切片後再試。",
        )

    target_path = await _resolve_or_download_gcode(safe_name)
    if not target_path or not target_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="找不到指定的切片檔案，請重新切片後再試。",
        )

    # 2. 開印前掃描 G-code 安全性（防範 M112 急停、M81 斷電、M28 覆寫檔案注入攻擊）
    is_safe, scan_err = scan_gcode_safety(target_path)
    if not is_safe:
        logger.error(f"🚨 阻擋危險 G-code 上傳: {scan_err}")
        _cleanup_gcode_if_unreferenced(safe_name)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"G-code 包含非法或危險指令，已拒絕發送至機台: {scan_err}",
        )

    # 3. 伺服器端解析真實物理克重與計價（此時檔案完整存在，絕不提前刪除）
    weight_g = 50.0
    nozzle_target, bed_target = 205.0, 60.0
    try:
        weight_g, _ = parse_gcode_metadata(target_path)
    except Exception:
        cached = slicer_service.get_cached(Path(safe_name).stem)
        if cached:
            weight_g = cached.weight_g

    raw_mat, raw_ship, calculated_total = calculate_price(weight_g)

    all_existing = order_store.list_all(limit=500)

    # 4. 驗證優惠碼（在開印前完整校驗，若無效或已使用過立即 400 退出，絕不開印！）
    discount_amount = 0
    applied_coupon: str | None = None
    if req.coupon_code:
        coupon = validate_coupon(req.coupon_code)
        if not coupon:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"無效或已過期的優惠碼: '{req.coupon_code}'",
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
        discount_amount = coupon.discount
        applied_coupon = coupon.code

    final_total = max(raw_ship, calculated_total - discount_amount)

    # 5. 後端生成不可猜測的高熵值訂單序號與存取權杖（絕不採用前端指定 order_id）
    now = datetime.now(timezone.utc)
    order_id = f"CP{now.strftime('%Y%m%d')}-{secrets.token_hex(3)}"
    access_token = secrets.token_urlsafe(24)

    queue_position = sum(1 for o in all_existing if o.get("status") in ("queued", "printing")) + 1
    initial_status = "printing" if is_admin else "queued"

    active_profile_id = None
    active_config_hash = None
    try:
        active_prof = load_3mf_profile(None)
        active_profile_id = active_prof.profile_id
        active_config_hash = active_prof.config_hash
    except SlicerProfileError:
        pass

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
            "material_cost": raw_mat,
            "shipping_cost": raw_ship,
            "discount": discount_amount,
            "coupon_code": applied_coupon,
            "total": final_total,
            "total_price": final_total,
        },
    }

    # 方案 A：一般訪客/顧客下單，建立排隊待審訂單 (queued)，不直接啟動實體印表機硬體！
    if not is_admin:
        try:
            order_store.create(order_record)
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(e),
            )
        logger.info(f"📋 訂單 {order_id} 已成功加入排隊佇列 (排隊順位: 第 {queue_position} 位)")
        return {
            "success": True,
            "order_id": order_id,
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

    # 6. 若為管理員授權呼叫，在互斥鎖內確認機台就緒、建立訂單、上傳檔案並啟動列印
    async with _print_lock:
        telemetry = await moonraker.get_telemetry()
        if not telemetry.is_connected:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="無法連線到列印機，請確認 Ender 3 V3 KE 已開機並連上區域網路。",
            )

        if telemetry.state not in _PRINT_READY_STATES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"機台目前狀態為 '{telemetry.state.value}'（非待機空閒），無法啟動新列印工作。",
            )

        try:
            order_store.create(order_record)
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(e),
            )

        upload_success = await moonraker.upload_gcode(str(target_path), print_immediately=True)
        if not upload_success:
            logger.warning("直接列印上傳失敗，嘗試分步啟動...")
            step1 = await moonraker.upload_gcode(str(target_path), print_immediately=False)
            step2 = await moonraker.start_print(target_path.name) if step1 else False
            if not (step1 and step2):
                order_record["status"] = "failed"
                order_store.update(order_id, {"status": "failed"})
                _cleanup_gcode_if_unreferenced(target_path.name, exclude_order_id=order_id)
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="向 Moonraker 上傳或啟動列印時失敗，請檢查機台狀態。",
                )

    _cleanup_gcode_if_unreferenced(target_path.name, exclude_order_id=order_id)

    return {
        "success": True,
        "order_id": order_id,
        "access_token": access_token,
        "tracking_url": f"/order/{order_id}#token={access_token}",
        "filename": target_path.name,
        "status": "printing",
        "message": f"檔案 {target_path.name} 已成功發送至 Ender-3 V3 KE，機台已開始運作！",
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


# ── 方案 A：管理員佇列調度與開印 API ───────────────────


class DispatchNextRequest(BaseModel):
    order_id: str | None = Field(default=None, description="指定訂單編號（選填），未指定則以 FIFO 佇列自動取下一筆")


async def execute_dispatch_next(target_order_id: str | None = None) -> dict:
    """共用開印調度核心（供 /printer/dispatch-next 與 /admin/printer/dispatch 共用）。"""
    async with _print_lock:
        # 1. 檢查機台連線與當前狀態
        telemetry = await moonraker.get_telemetry()
        if not telemetry.is_connected:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="無法連線到列印機，請確認機台已開機並連上網路。",
            )
        if telemetry.state not in _PRINT_READY_STATES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"機台目前狀態為 '{telemetry.state.value}'（非空閒就緒狀態），無法調度新任務。",
            )

        # 2. 獲取排隊中訂單
        all_orders = order_store.list_all(limit=500)
        queued_orders = [o for o in all_orders if o.get("status") == "queued"]
        # 依建立時間正序排列 (FIFO)
        queued_orders.sort(key=lambda x: x.get("created_at", ""))

        target_order = None
        if target_order_id:
            for o in queued_orders:
                if o.get("id") == target_order_id or o.get("orderId") == target_order_id:
                    target_order = o
                    break
            if not target_order:
                existing = order_store.get(target_order_id)
                if not existing:
                    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"找不到指定的訂單紀錄: {target_order_id}")
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"訂單 {target_order_id} 當前狀態為 '{existing.get('status')}'，非排隊中 (queued) 狀態，無法調度開印。",
                )
        else:
            if queued_orders:
                target_order = queued_orders[0]

        if not target_order:
            return {
                "success": False,
                "dispatched": False,
                "message": "目前排隊佇列中無待印訂單 (Queue is empty)。",
                "remaining_queue_count": 0,
            }

        actual_order_id = target_order.get("id") or target_order.get("orderId")
        gcode_filename = target_order.get("filename") or target_order.get("gcode_filename") or f"{actual_order_id}.gcode"

        # 確認訂單記錄的切片設定檔與機台當前啟用的設定檔一致
        try:
            current_prof = load_3mf_profile(None)
            order_prof_id = target_order.get("profile_id")
            order_cfg_hash = target_order.get("config_hash")
            if (order_prof_id and order_prof_id != current_prof.profile_id) or (
                order_cfg_hash and order_cfg_hash != current_prof.config_hash
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="訂單切片設定檔與當前機台設定檔不一致，請重新切片後再試。",
                )
        except SlicerProfileError:
            pass

        target_path = await _resolve_or_download_gcode(gcode_filename)
        if not target_path or not target_path.exists():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"找不到訂單 {actual_order_id} 對應之 G-code 切片檔案 ({gcode_filename})，請確認切片產物是否存在。",
            )

        # 3. G-code 安全掃描
        is_safe, error_msg = scan_gcode_safety(target_path)
        if not is_safe:
            order_store.update(actual_order_id, {"status": "failed", "error_message": error_msg})
            _cleanup_gcode_if_unreferenced(target_path.name, exclude_order_id=actual_order_id)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"G-code 安全掃描未通過: {error_msg}",
            )

        # 4. 上傳並開印
        upload_success = await moonraker.upload_gcode(str(target_path), print_immediately=True)
        if not upload_success:
            step1 = await moonraker.upload_gcode(str(target_path), print_immediately=False)
            step2 = await moonraker.start_print(target_path.name) if step1 else False
            if not (step1 and step2):
                order_store.update(actual_order_id, {"status": "failed"})
                _cleanup_gcode_if_unreferenced(target_path.name, exclude_order_id=actual_order_id)
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="向 Moonraker 上傳或啟動列印時失敗，請檢查機台連線。",
                )

        # 5. 更新訂單狀態為 printing 並清理本地暫存 G-code（若無其他排隊訂單共用）
        order_store.update(actual_order_id, {
            "status": "printing",
            "started_at": datetime.now(timezone.utc).isoformat(),
        })
        _cleanup_gcode_if_unreferenced(target_path.name, exclude_order_id=actual_order_id)

        remaining_count = len([o for o in queued_orders if (o.get("id") or o.get("orderId")) != actual_order_id])

    logger.info(f"🚀 管理員已成功下發開印訂單: {actual_order_id} (檔案: {target_path.name})")

    return {
        "success": True,
        "dispatched": True,
        "order_id": actual_order_id,
        "filename": target_path.name,
        "printer_state": "printing",
        "remaining_queue_count": remaining_count,
        "message": f"訂單 {actual_order_id} ({target_path.name}) 已成功下發至 Ender-3 V3 KE 開始列印！剩餘排隊數: {remaining_count}",
    }


@router.post(
    "/dispatch-next",
    summary="管理員調度開印下一筆待印訂單",
    tags=["列印機"],
)
async def dispatch_next_print(
    req: DispatchNextRequest | None = None,
    authorization: str | None = Header(None, description="管理員 Bearer 憑證"),
):
    """
    方案 A 核心端點：
    管理員於後台或透過 API 觸發開印下一批排隊訂單。
    """
    if not verify_admin_auth(authorization):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="調度開印端點需要管理員授權憑證 (Authorization: Bearer <token>)。",
        )

    return await execute_dispatch_next(req.order_id if req else None)


@router.get(
    "/queue",
    summary="管理員查詢當前排隊佇列",
    tags=["列印機"],
)
async def get_print_queue(
    authorization: str | None = Header(None, description="管理員 Bearer 憑證"),
):
    """查詢當前所有在佇列中等待開印的訂單清單（需要管理員權限）。"""
    if not verify_admin_auth(authorization):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="查詢排隊佇列需要管理員授權憑證 (Authorization: Bearer <token>)。",
        )

    all_orders = order_store.list_all(limit=500)
    queued_orders = [o for o in all_orders if o.get("status") == "queued"]
    queued_orders.sort(key=lambda x: x.get("created_at", ""))

    telemetry = await moonraker.get_telemetry()

    queue_list = []
    for idx, o in enumerate(queued_orders, start=1):
        queue_list.append({
            "queue_position": idx,
            "order_id": o.get("id") or o.get("orderId"),
            "customer_name": o.get("customer", {}).get("name", "顧客"),
            "customer_phone": o.get("customer", {}).get("phone", ""),
            "filename": o.get("filename"),
            "weight_g": o.get("pricing", {}).get("weight_g"),
            "total_price": o.get("pricing", {}).get("total") or o.get("pricing", {}).get("total_price"),
            "created_at": o.get("created_at"),
        })

    return {
        "success": True,
        "queue_count": len(queue_list),
        "printer_connected": telemetry.is_connected,
        "printer_state": telemetry.state.value,
        "queue": queue_list,
    }


# ── 緊急停止 API ───────────────────────────────────────


class EmergencyStopRequest(BaseModel):
    confirm: bool = Field(..., description="必須明確帶入 confirm=true 確認觸發 M112 緊急中斷")


async def mark_active_printing_orders(
    target_status: str,
    *,
    active_order: dict | None = None,
    mark_all_printing: bool = False,
    extra_updates: dict | None = None,
    cleanup_gcode: bool = False,
) -> list[str]:
    """將進行中的訂單標記為指定結束狀態（stopped / cancelled）並可選清理無引用 G-code。"""
    now_iso = datetime.now(timezone.utc).isoformat()
    payload = {"status": target_status, "finished_at": now_iso}
    if extra_updates:
        payload.update(extra_updates)

    affected: list[dict] = []
    if active_order and (active_order.get("id") or active_order.get("orderId")):
        affected = [active_order]
    elif mark_all_printing:
        affected = [o for o in order_store.list_all(limit=500) if o.get("status") == "printing"]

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
                _cleanup_gcode_if_unreferenced(safe, exclude_order_id=oid)
                still_needed = any(
                    (other.get("id") or other.get("orderId")) != oid
                    and other.get("status") in ("queued", "printing")
                    and Path(other.get("gcode_filename") or other.get("filename") or "").name == safe
                    for other in order_store.list_all(limit=500)
                )
                if not still_needed:
                    await moonraker.delete_gcode(safe)
    return updated_ids


async def execute_emergency_stop(
    active_order: dict | None = None,
    mark_all_printing: bool = False,
) -> dict:
    """共用的緊急停止 (M112) 與訂單狀態中止邏輯。"""
    success = await moonraker.emergency_stop()
    if not success:
        return {"success": False, "message": "緊急停止訊號發送失敗"}

    await mark_active_printing_orders(
        "stopped",
        active_order=active_order,
        mark_all_printing=mark_all_printing,
    )
    return {"success": True, "message": "已觸發緊急停止 (M112)！MCU 已緊急停機，後續需執行韌體重啟方能復歸。"}


async def execute_cancel_print(identity: str | None = None, reason: str = "") -> dict:
    """溫和終止機台目前列印任務（不觸發 M112 韌體重啟），並同步標記印中訂單為 cancelled。"""
    telemetry = await moonraker.get_telemetry()
    if not telemetry.is_connected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="無法連線到列印機，請確認機台連線狀態。",
        )
    if telemetry.state not in (PrinterState.PRINTING, PrinterState.PAUSED):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"機台目前為 '{telemetry.state.value}'，並非列印中或暫停狀態，無法執行終止列印。",
        )

    success = await moonraker.cancel_print()
    if not success:
        return {"success": False, "message": "終止列印指令發送失敗，請檢查 Moonraker 狀態。"}

    extra = {"cancelled_at": datetime.now(timezone.utc).isoformat()}
    if identity:
        extra["cancelled_by"] = identity
    if reason:
        extra["admin_note"] = reason
    cancelled_ids = await mark_active_printing_orders(
        "cancelled",
        mark_all_printing=True,
        extra_updates=extra,
        cleanup_gcode=True,
    )
    return {
        "success": True,
        "cancelled_orders": cancelled_ids,
        "message": "已發送 CANCEL_PRINT 溫和終止目前列印，韌體保持連線無須重啟。",
    }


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
    """
    觸發列印機緊急中斷停止 (M112)。
    權限嚴格控管：
    - 管理員憑證 (Authorization: Bearer <admin_token>)
    - 或當前正在列印之訂單的 access_token (X-Order-Token 標頭)
    杜絕未授權訪客或惡意跨站腳本任意停機。
    """
    if not req.confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="必須帶入 confirm: true 才能觸發緊急停止。",
        )

    # 權限驗證
    is_admin = verify_admin_auth(authorization)
    is_authorized = is_admin
    active_order = None
    if not is_authorized and x_order_token:
        active_order = order_store.get_by_token(x_order_token)
        if active_order:
            telemetry = await moonraker.get_telemetry()
            is_authorized = is_order_on_printer(active_order, telemetry)

    if not is_authorized:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="只有管理員或當前列印訂單之合法持有者可以觸發緊急停止。",
        )

    return await execute_emergency_stop(active_order=active_order, mark_all_printing=is_admin)


