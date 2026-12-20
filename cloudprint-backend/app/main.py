"""
CloudPrint Backend — FastAPI 應用程式入口

啟動指令：
    uvicorn app.main:app --reload --port 8000

API 文件：
    http://localhost:8000/docs   (Swagger UI)
    http://localhost:8000/redoc  (ReDoc)
"""

import asyncio
import logging
import time
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from app.config import settings
from app.api.v1.router import router as v1_router
from app.services.core.log_stream import install_log_stream_handler

# ── Logging 設定 ──────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
# 抑制 httpx 每 5 秒一次的遙測輪詢 INFO 雜訊，避免洗掉管理後台日誌緩衝區
logging.getLogger("httpx").setLevel(logging.WARNING)
install_log_stream_handler()
logger = logging.getLogger(__name__)


def _parse_iso_dt(value: object) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _normalize_print_stem(filename: str) -> str:
    name = Path(filename or "").name.strip().lower()
    for suffix in (".gcode.3mf", ".3mf", ".gcode"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def _print_filenames_match(order_file: str, current_file: str) -> bool:
    a = Path(order_file or "").name.strip().lower()
    b = Path(current_file or "").name.strip().lower()
    if not a or not b:
        return False
    if a == b:
        return True
    stem_a = _normalize_print_stem(a)
    stem_b = _normalize_print_stem(b)
    return bool(stem_a and stem_a == stem_b)


def _decide_printing_order_action(
    order: dict,
    telemetry,
    *,
    now_dt: datetime,
    startup_grace_sec: float = 30.0,
    never_started_timeout_sec: float = 120.0,
) -> str:
    """
    判定 printing 訂單在本次背景遙測輪詢應採取的狀態動作：
    - "keep"               維持 printing 不動
    - "mark_seen"          首次確認機台實際進入本單列印／預熱，寫入 seen_on_printer=True
    - "complete"           確認曾經印過且機台已完工，轉 completed 並排程完工信
    - "fail"               機台回報 error / cancelled，轉 failed
    - "fail_never_started" 開印後逾時始終未偵測到機台開印，轉 failed（不誤發完工信）
    """
    from app.services.printer.moonraker import PrinterState

    current = Path(telemetry.filename or "").name
    order_file = Path(order.get("gcode_filename") or order.get("filename") or "").name
    mine = _print_filenames_match(order_file, current)
    is_generic_plate = (not current) or current.lower().startswith("plate_")
    seen_on_printer = bool(order.get("seen_on_printer"))
    started_dt = _parse_iso_dt(order.get("started_at")) or _parse_iso_dt(order.get("created_at"))
    elapsed_sec = max(0.0, (now_dt - started_dt).total_seconds()) if started_dt else never_started_timeout_sec

    if telemetry.state in (PrinterState.PRINTING, PrinterState.PAUSED):
        if mine or (not seen_on_printer and is_generic_plate and elapsed_sec < never_started_timeout_sec):
            return "keep" if seen_on_printer else "mark_seen"
        if seen_on_printer:
            return "complete"
        if elapsed_sec >= never_started_timeout_sec:
            return "fail_never_started"
        return "keep"

    if not telemetry.is_connected:
        return "keep"

    # 尚未親眼見過機台進入本單 PRINTING/PAUSED 前，絕不可因上一筆殘留的 FINISH/COMPLETE 誤判完工
    if not seen_on_printer:
        if elapsed_sec < startup_grace_sec:
            return "keep"
        if telemetry.state in (PrinterState.ERROR, PrinterState.CANCELLED):
            return "fail"
        if elapsed_sec >= never_started_timeout_sec and telemetry.state in (
            PrinterState.STANDBY,
            PrinterState.COMPLETE,
        ):
            return "fail_never_started"
        return "keep"

    # 已確認上機列印過（seen_on_printer=True）
    if telemetry.state == PrinterState.COMPLETE:
        return "complete"
    if telemetry.state in (PrinterState.ERROR, PrinterState.CANCELLED):
        return "fail"
    if telemetry.state == PrinterState.STANDBY and not mine:
        return "complete"
    return "keep"


OFFLINE_IDLE_POLL_INTERVAL_SEC = 60.0


def _should_poll_printer_now(
    *,
    latest_telemetry,
    has_printing_order: bool,
    has_sse_subscribers: bool,
    now_mono: float,
    next_poll_mono: float,
) -> bool:
    """
    背景遙測輪詢節流判斷：
    - 尚未探測、目前在線、有列印中訂單、或有前端 SSE 觀看者時，維持每 5 秒輪詢。
    - 機台關機／離線且閒置（無列印中訂單、無 SSE 觀眾）時，降頻至每 60 秒輕量探測一次，
      不影響前台切片、下單排隊與管理員隨時開機後恢復連線。
    """
    if latest_telemetry is None or latest_telemetry.is_connected:
        return True
    if has_printing_order or has_sse_subscribers:
        return True
    return now_mono >= next_poll_mono


async def _order_status_sync():
    """多機台背景排程：依機台在線／忙碌狀態巡迴支援遙測之列印機，廣播 SSE 並同步 printing 訂單。"""
    from app.commerce.router import schedule_partner_status_callback
    from app.services.notifications.mailer import schedule_order_completed_email
    from app.services.notifications.telegram import schedule_telegram_order_alert
    from app.services.orders.store import order_store
    from app.services.printer.registry import printer_registry

    startup_grace_sec = 30.0
    never_started_timeout_sec = 120.0
    next_offline_poll_at: dict[str, float] = {}

    while True:
        try:
            drivers = [
                drv
                for drv in printer_registry.list_printers()
                if drv.capabilities.supports_telemetry
            ]
            if drivers:
                all_orders = order_store.list_all(limit=None)
                printing_printer_ids: set[str] = set()
                for o in all_orders:
                    if o.get("status") != "printing":
                        continue
                    assigned = printer_registry.resolve_for_order(o)
                    if assigned:
                        printing_printer_ids.add(assigned.printer_id)

                active_ids = {drv.printer_id for drv in drivers}
                for stale_pid in list(next_offline_poll_at.keys()):
                    if stale_pid not in active_ids:
                        next_offline_poll_at.pop(stale_pid, None)

                now_dt = datetime.now(timezone.utc)
                now_iso = now_dt.isoformat()
                now_mono = time.monotonic()
                for drv in drivers:
                    broadcaster = printer_registry.get_broadcaster(drv.printer_id)
                    if not _should_poll_printer_now(
                        latest_telemetry=broadcaster.latest_telemetry,
                        has_printing_order=drv.printer_id in printing_printer_ids,
                        has_sse_subscribers=bool(broadcaster.subscribers),
                        now_mono=now_mono,
                        next_poll_mono=next_offline_poll_at.get(drv.printer_id, 0.0),
                    ):
                        continue
                    try:
                        t = await drv.get_telemetry()
                        broadcaster.publish(t)
                        if t.is_connected:
                            next_offline_poll_at.pop(drv.printer_id, None)
                        else:
                            next_offline_poll_at[drv.printer_id] = now_mono + OFFLINE_IDLE_POLL_INTERVAL_SEC
                    except Exception as e:
                        logger.warning(f"背景查詢機台遙測失敗 ({drv.printer_id}): {e}")
                        next_offline_poll_at[drv.printer_id] = now_mono + OFFLINE_IDLE_POLL_INTERVAL_SEC
                        continue

                    current = Path(t.filename or "").name
                    for o in all_orders:
                        if o.get("status") != "printing":
                            continue
                        assigned = printer_registry.resolve_for_order(o)
                        if not assigned or assigned.printer_id != drv.printer_id:
                            continue
                        oid = o.get("id") or o.get("orderId")
                        if not oid:
                            continue
                        order_file = Path(o.get("gcode_filename") or o.get("filename") or "").name
                        action = _decide_printing_order_action(
                            o,
                            t,
                            now_dt=now_dt,
                            startup_grace_sec=startup_grace_sec,
                            never_started_timeout_sec=never_started_timeout_sec,
                        )
                        if action == "keep":
                            continue
                        if action == "mark_seen":
                            order_store.update(oid, {"seen_on_printer": True})
                            o["seen_on_printer"] = True
                            logger.info(
                                f"🖨️ 訂單 {oid} 已於機台 {drv.printer_id} 確認進入列印 "
                                f"(狀態: {t.state.value}, 檔案: {current or order_file})"
                            )
                            continue

                        transitioned_event = ""
                        updated_order = None
                        if action == "complete":
                            logger.info(
                                f"🏁 訂單 {oid} 列印完成 (機台: {drv.printer_id}, "
                                f"狀態: {t.state.value}, 檔案: {current or order_file})"
                            )
                            updated_order = order_store.update(oid, {"status": "completed", "finished_at": now_iso})
                            schedule_order_completed_email(oid)
                            transitioned_event = "completed"
                        elif action == "fail":
                            logger.warning(
                                f"❌ 訂單 {oid} 列印異常或取消 (機台: {drv.printer_id}, "
                                f"狀態: {t.state.value}, 檔案: {current or order_file})"
                            )
                            updated_order = order_store.update(oid, {"status": "failed", "finished_at": now_iso})
                            schedule_telegram_order_alert(
                                oid,
                                "機台列印異常／中止",
                                f"機台 {drv.name} ({drv.printer_id}) 回報狀態 {t.state.value}，請確認作品與熱床狀況。",
                            )
                            transitioned_event = "failed"
                        elif action == "fail_never_started":
                            logger.warning(
                                f"⚠️ 訂單 {oid} 開印後超過 {int(never_started_timeout_sec)} 秒仍未在機台 "
                                f"{drv.printer_id} 偵測到列印狀態（目前狀態: {t.state.value}），標記為 failed（不誤發完工信）"
                            )
                            updated_order = order_store.update(oid, {"status": "failed", "finished_at": now_iso})
                            schedule_telegram_order_alert(
                                oid,
                                "開印逾時未啟動",
                                f"機台 {drv.name} ({drv.printer_id}) 超過 {int(never_started_timeout_sec)} 秒未進入列印（目前狀態: {t.state.value}）。",
                            )
                            transitioned_event = "failed"

                        if transitioned_event and updated_order:
                            schedule_partner_status_callback(updated_order, transitioned_event)

                        if transitioned_event and order_file:
                            still_needed = any(
                                (other.get("id") or other.get("orderId")) != oid
                                and other.get("status") in ("queued", "printing")
                                and Path(other.get("gcode_filename") or other.get("filename") or "").name == order_file
                                for other in all_orders
                            )
                            if not still_needed:
                                await drv.delete_remote_artifact(order_file)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning(f"背景同步訂單狀態失敗: {e}")
        await asyncio.sleep(5)


async def _storage_cleanup_loop():
    """每小時定期清理超過 24 小時的未活躍暫存檔，並將逾時未付款（超過 4 天，涵蓋 ATM/超商 3 天繳費期）的 pending_payment 訂單自動標記過期取消。"""
    from app.services.orders.store import cleanup_fulfillment_artifact, order_store

    max_age_sec = 86400.0  # 24 hours for unreferenced temp files
    unpaid_expire_sec = 4 * 86400.0  # 4 days for unpaid pending_payment orders (covers 3-day ATM/CVS window)
    while True:
        try:
            now_dt = datetime.now(timezone.utc)
            now_ts = time.time()
            all_orders = order_store.list_all(limit=None)
            for o in all_orders:
                if o.get("status") != "pending_payment":
                    continue
                created_str = o.get("created_at")
                oid = o.get("id") or o.get("orderId")
                if not created_str or not oid:
                    continue
                try:
                    dt = datetime.fromisoformat(str(created_str).replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    if (now_dt - dt).total_seconds() > unpaid_expire_sec:
                        order_store.update(
                            oid,
                            {
                                "status": "cancelled",
                                "payment_status": "expired",
                                "payment_error": "超過付款期限未完成付款，系統已自動取消。",
                            },
                        )
                        cleanup_fulfillment_artifact(oid)
                        logger.info(f"🕒 訂單 {oid} 超過 4 天未付款，已自動取消。")
                except Exception:
                    pass

            active_files = {
                Path(o.get("gcode_filename") or o.get("filename") or "").name
                for o in order_store.list_all(limit=None)
                if o.get("status") in ("queued", "printing")
            }
            for folder in (settings.upload_path, settings.gcode_path):
                if not folder.exists():
                    continue
                for fpath in folder.iterdir():
                    if not fpath.is_file() or fpath.name.startswith("."):
                        continue
                    if fpath.name in active_files:
                        continue
                    try:
                        if now_ts - fpath.stat().st_mtime > max_age_sec:
                            fpath.unlink(missing_ok=True)
                            logger.info(f"🧹 已自動清理過期暫存檔: {fpath.name}")
                    except OSError:
                        pass
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning(f"定期清理暫存檔失敗: {e}")
        await asyncio.sleep(3600)


# ── Lifespan（啟動/關閉事件）─────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    """應用程式生命週期管理。"""
    from app.services.printer.registry import printer_registry

    # Startup
    install_log_stream_handler()
    settings.upload_path.mkdir(parents=True, exist_ok=True)
    settings.gcode_path.mkdir(parents=True, exist_ok=True)

    fleet = printer_registry.list_printers(include_disabled=True)
    logger.info("🚀 CloudPrint Backend 啟動")
    logger.info(f"   📂 上傳目錄: {settings.upload_path.resolve()}")
    logger.info(f"   📂 Gcode 目錄: {settings.gcode_path.resolve()}")
    logger.info(f"   🔧 Mock Slicer: {settings.mock_slicer}")
    if not settings.mock_slicer:
        logger.info(f"   🔧 OrcaSlicer: {settings.orca_slicer_path}")
    logger.info(
        f"   💰 計價: {settings.price_per_gram}元/g, "
        f"工時{settings.price_per_hour}元/時, "
        f"最低{settings.min_print_fee}元, "
        f"運費{settings.shipping_fee}元"
    )
    logger.info(
        f"   🖨️  已註冊列印機群組 ({len(fleet)} 台): "
        + (", ".join(f"{d.printer_id}[{d.driver_type}]" for d in fleet) or "尚未新增（請由 /admin 設定）")
    )

    sync_task = asyncio.create_task(_order_status_sync())
    cleanup_task = asyncio.create_task(_storage_cleanup_loop())
    try:
        yield
    finally:
        sync_task.cancel()
        cleanup_task.cancel()
        with suppress(asyncio.CancelledError):
            await sync_task
            await cleanup_task
        # Shutdown
        await printer_registry.close_all()
        logger.info("👋 CloudPrint Backend 關閉")



import secrets

# ── FastAPI App ───────────────────────────────────
_is_dev = settings.environment == "development" or settings.enable_docs

app = FastAPI(
    title="CloudPrint 3D 列印自動化平台",
    description=(
        "無人化 3D 列印服務平台 API。"
        "上傳 STL 模型檔，自動切片、計價、排程列印。"
    ),
    version="0.1.0-mvp",
    lifespan=lifespan,
    docs_url="/docs" if _is_dev else None,
    redoc_url=None,
    openapi_url="/openapi.json" if _is_dev else None,
)

# ── CORS 白名單 ──────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-CloudPrint-Client", "X-Order-Token"],
)

# ── 安全防禦：自訂標頭與認證驗證（防範跨站簡單請求直接攻擊）───────
@app.middleware("http")
async def verify_custom_header(request: Request, call_next):
    """
    對所有修改狀態的 HTTP 方法 (POST/PUT/DELETE/PATCH) 要求自訂標頭或合法管理員 Authorization。
    瀏覽器發送自訂標頭時強制發起 OPTIONS Preflight，被 CORS 攔截後請求根本無法送達後端。
    """
    if request.method in ("POST", "PUT", "DELETE", "PATCH"):
        path = request.url.path
        # 豁免外部金流/物流供應商背景回呼與內網專屬 Bearer 端點（各由獨立簽章或專屬 Bearer Key 驗證）
        if path.startswith("/api/") and not (
            path.startswith("/api/v1/commerce/webhook/")
            or path.startswith("/api/v1/commerce/payment-info/")
            or path == "/api/v1/commerce/logistics/map/callback"
            or path.startswith("/api/v1/internal/")
        ):
            client_header = request.headers.get("x-cloudprint-client")
            auth_header = request.headers.get("authorization")

            is_valid_admin = False
            if auth_header and settings.admin_token:
                parts = auth_header.strip().split()
                if len(parts) == 2 and parts[0].lower() == "bearer":
                    is_valid_admin = secrets.compare_digest(
                        parts[1].encode("utf-8"), settings.admin_token.encode("utf-8")
                    )

            if client_header != "1" and not is_valid_admin:
                return Response(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content='{"error":"FORBIDDEN","detail":"缺少有效的客戶端安全標頭 (X-CloudPrint-Client) 或授權憑證。"}',
                    media_type="application/json",
                )
    return await call_next(request)

# ── 壓縮（G-code 預覽檔較大）
app.add_middleware(GZipMiddleware, minimum_size=1024)

# ── 掛載路由 ──────────────────────────────────────
app.include_router(v1_router)


# ── 健康檢查 ──────────────────────────────────────
@app.get("/health", tags=["系統"])
async def health_check():
    """伺服器健康檢查。"""
    return {
        "status": "ok",
        "service": "cloudprint-backend",
        "mock_slicer": settings.mock_slicer,
    }
