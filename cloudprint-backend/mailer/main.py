"""
CloudPrint Mailer Microservice — FastAPI 進入點與路由掛載

模組結構：
- config.py     : 環境設定、輸入消毒與 MAILER_API_KEY Bearer 認證
- schemas.py    : Pydantic 請求模型
- templates.py  : 四階段訂單通知與測試信 HTML / 純文字樣板
- providers.py  : Resend / SMTP / Mock 發信驅動與重試邏輯
- log_stream.py : 記憶體環形日誌緩衝與 SSE 即時串流
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager
import json
import logging
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.responses import StreamingResponse

from .config import (
    MailerConfig,
    get_config,
    sanitize_http_url,
    validate_email_address,
    verify_mailer_auth,
)
from .log_stream import (
    install_log_stream_handler,
    log_broadcaster,
    matches_log_filter,
    parse_level_floor,
)
from .providers import PermanentDeliveryError, dispatch_email
from .schemas import (
    ContactInquiryPayload,
    OrderEmailPayload,
    OrderFeedbackNotifyPayload,
    TestEmailRequest,
)
from .templates import (
    render_admin_new_order_email,
    render_contact_inquiry_email,
    render_order_completed_email,
    render_order_confirmed_email,
    render_order_feedback_email,
    render_order_printing_email,
    render_order_shipped_email,
    render_payment_info_email,
    render_test_email,
)

# 獨立執行時嘗試讀取同目錄 .env 與 .env.mailer（Docker 模式則由 env_file 注入）
_BASE_DIR = Path(__file__).resolve().parent
load_dotenv(_BASE_DIR / ".env", override=False)
load_dotenv(_BASE_DIR / ".env.mailer", override=False)

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s")
install_log_stream_handler()
logger = logging.getLogger("cloudprint-mailer")


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    install_log_stream_handler()
    logger.info("📧 CloudPrint Mailer Microservice 啟動就緒")
    yield


_ENABLE_DOCS = os.getenv("ENABLE_DOCS", "").lower() == "true"
app = FastAPI(
    title="CloudPrint Mailer Microservice",
    version="2.0.0",
    lifespan=_lifespan,
    docs_url="/docs" if _ENABLE_DOCS else None,
    redoc_url=None,
    openapi_url="/openapi.json" if _ENABLE_DOCS else None,
)


async def _send_order_event(
    payload: OrderEmailPayload,
    *,
    event: str,
    label: str,
    renderer: Callable[[OrderEmailPayload, MailerConfig], tuple[str, str, str]],
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = get_config()
    try:
        to_email = validate_email_address(payload.to_email)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))

    subject, html_body, text_body = renderer(payload, cfg)
    try:
        provider, message_id = await dispatch_email(
            cfg,
            to_email=to_email,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
        )
    except PermanentDeliveryError as e:
        logger.error(f"❌ {label}寄送設定錯誤 ({payload.order_id}): {e}")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))
    except Exception as e:
        logger.error(f"❌ {label}寄送失敗 ({payload.order_id}): {e}")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))

    result: dict[str, Any] = {
        "success": True,
        "event": event,
        "order_id": payload.order_id,
        "provider": provider,
        "message_id": message_id,
    }
    if extra:
        result.update(extra)
    return result


# ── Health & Root ─────────────────────────────────────────────────────


@app.get("/")
def root():
    return {"status": "ok", "service": "cloudprint-mailer", "health": "/health"}


@app.get("/health")
def health():
    cfg = get_config()
    return {
        "status": "ok",
        "service": "cloudprint-mailer",
        "provider": cfg.provider,
        "provider_configured": cfg.provider_configured,
        "api_key_configured": bool(cfg.api_key),
    }


# ── Lifecycle Email Endpoints ─────────────────────────────────────────


@app.post("/send/payment-info", dependencies=[Depends(verify_mailer_auth)])
async def send_payment_info(payload: OrderEmailPayload):
    return await _send_order_event(
        payload,
        event="payment_info_issued",
        label="繳費資訊通知信",
        renderer=render_payment_info_email,
    )


@app.post("/send/order-confirmed", dependencies=[Depends(verify_mailer_auth)])
async def send_order_confirmed(payload: OrderEmailPayload):
    return await _send_order_event(
        payload,
        event="order_confirmed",
        label="訂單確認信",
        renderer=render_order_confirmed_email,
    )


@app.post("/send/admin-new-order", dependencies=[Depends(verify_mailer_auth)])
async def send_admin_new_order(payload: OrderEmailPayload):
    return await _send_order_event(
        payload,
        event="admin_new_order",
        label="管理員新訂單通知信",
        renderer=render_admin_new_order_email,
    )


@app.post("/send/order-printing", dependencies=[Depends(verify_mailer_auth)])
async def send_order_printing(payload: OrderEmailPayload):
    return await _send_order_event(
        payload,
        event="order_printing",
        label="開印通知信",
        renderer=render_order_printing_email,
    )


@app.post("/send/order-completed", dependencies=[Depends(verify_mailer_auth)])
async def send_order_completed(payload: OrderEmailPayload):
    safe_tl_url = sanitize_http_url(payload.timelapse_url)
    return await _send_order_event(
        payload,
        event="order_completed",
        label="完工通知信",
        renderer=render_order_completed_email,
        extra={
            "has_timelapse": bool(safe_tl_url),
            "timelapse_url": safe_tl_url,
        },
    )


@app.post("/send/order-shipped", dependencies=[Depends(verify_mailer_auth)])
async def send_order_shipped(payload: OrderEmailPayload):
    return await _send_order_event(
        payload,
        event="order_shipped",
        label="出貨通知信",
        renderer=render_order_shipped_email,
    )


@app.post("/send/test", dependencies=[Depends(verify_mailer_auth)])
async def send_test_email(req: TestEmailRequest):
    cfg = get_config()
    try:
        to_email = validate_email_address(req.to_email)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))

    subject, html_body, text_body = render_test_email(req.brand_name, cfg)
    try:
        provider, message_id = await dispatch_email(
            cfg,
            to_email=to_email,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
        )
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))

    return {
        "success": True,
        "event": "test",
        "provider": provider,
        "message_id": message_id,
    }


@app.post("/send/contact-inquiry", dependencies=[Depends(verify_mailer_auth)])
async def send_contact_inquiry(payload: ContactInquiryPayload):
    cfg = get_config()
    try:
        to_email = validate_email_address(payload.to_email)
        sender_email = validate_email_address(payload.sender_email)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))

    subject, html_body, text_body = render_contact_inquiry_email(payload, cfg)
    try:
        provider, message_id = await dispatch_email(
            cfg,
            to_email=to_email,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            reply_to=sender_email,
        )
    except PermanentDeliveryError as e:
        logger.error(f"❌ 聯絡我們通知信寄送設定錯誤: {e}")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))
    except Exception as e:
        logger.error(f"❌ 聯絡我們通知信寄送失敗: {e}")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))

    return {
        "success": True,
        "event": "contact_inquiry",
        "provider": provider,
        "message_id": message_id,
    }


@app.post("/send/order-feedback", dependencies=[Depends(verify_mailer_auth)])
async def send_order_feedback(payload: OrderFeedbackNotifyPayload):
    cfg = get_config()
    try:
        to_email = validate_email_address(payload.to_email)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))

    subject, html_body, text_body = render_order_feedback_email(payload, cfg)
    try:
        provider, message_id = await dispatch_email(
            cfg,
            to_email=to_email,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
        )
    except PermanentDeliveryError as e:
        logger.error(f"❌ 成品回饋通知信寄送設定錯誤 ({payload.order_id}): {e}")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))
    except Exception as e:
        logger.error(f"❌ 成品回饋通知信寄送失敗 ({payload.order_id}): {e}")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))

    return {
        "success": True,
        "event": "order_feedback",
        "order_id": payload.order_id,
        "provider": provider,
        "message_id": message_id,
    }


# ── Live Log Stream ───────────────────────────────────────────────────


@app.get("/logs", dependencies=[Depends(verify_mailer_auth)])
def get_logs(
    limit: int = Query(default=200, ge=1, le=800),
    level: str = Query(default="ALL", max_length=16),
    q: str = Query(default="", max_length=120),
):
    return {
        "success": True,
        "service": "mailer",
        "entries": log_broadcaster.snapshot(limit=limit, level=level, query=q),
        **log_broadcaster.stats(),
    }


@app.get("/logs/stream", dependencies=[Depends(verify_mailer_auth)])
async def stream_logs(
    tail: int = Query(default=100, ge=0, le=800),
    level: str = Query(default="ALL", max_length=16),
    q: str = Query(default="", max_length=120),
):
    min_levelno = parse_level_floor(level)
    initial_entries = log_broadcaster.snapshot(limit=tail, level=level, query=q) if tail > 0 else []
    try:
        sub_id, queue = log_broadcaster.subscribe()
    except RuntimeError as e:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(e))

    async def event_generator():
        try:
            init_payload = {"service": "mailer", "entries": initial_entries, **log_broadcaster.stats()}
            yield f"event: init\ndata: {json.dumps(init_payload, ensure_ascii=False)}\n\n"
            last_id = initial_entries[-1]["id"] if initial_entries else 0
            while True:
                try:
                    entry = await asyncio.wait_for(queue.get(), timeout=20.0)
                    if entry["id"] <= last_id:
                        continue
                    last_id = entry["id"]
                    if matches_log_filter(entry, min_levelno=min_levelno, query=q):
                        yield f"event: log\ndata: {json.dumps(entry, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            log_broadcaster.unsubscribe(sub_id)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/logs/clear", dependencies=[Depends(verify_mailer_auth)])
def clear_logs():
    cleared = log_broadcaster.clear()
    logger.info(f"🧹 已清空 Mailer 即時日誌緩衝區（清除 {cleared} 筆）")
    return {"success": True, "service": "mailer", "cleared": cleared}
