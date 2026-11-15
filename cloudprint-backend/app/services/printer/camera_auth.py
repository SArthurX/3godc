"""
CloudPrint Backend — 攝影機存取授權與一次性 WebSocket 票券管理

職責：
1. 檢查某筆訂單是否正於機台上列印 (`is_order_on_printer`)
2. 雙軌管理員授權驗證 (`verify_admin_auth`：Bearer ADMIN_TOKEN 或 Cloudflare Zero Trust JWT)
3. 驗證攝影機快照／串流權限 (`verify_camera_access`：管理員，或印中／完工後 30 分鐘內之訂單持有者)
4. 核發與單次核銷 60 秒有效的 WebSocket 連線 Ticket，避免敏感憑證出現在 URL Query
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import secrets
import time

from app.services.core.admin_auth import verify_admin_access
from app.services.printer.moonraker import PrinterState, moonraker
from app.services.orders.store import order_store

CAMERA_TICKET_TTL_SEC = 60.0
_CAMERA_TICKET_TTL_SEC = CAMERA_TICKET_TTL_SEC
_camera_tickets: dict[str, float] = {}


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


def issue_camera_ticket() -> str:
    """核發 60 秒單次有效的 WebSocket 攝影機連線票券。"""
    now = time.monotonic()
    expired = [t for t, exp in _camera_tickets.items() if exp <= now]
    for t in expired:
        _camera_tickets.pop(t, None)
    ticket = secrets.token_urlsafe(24)
    _camera_tickets[ticket] = now + CAMERA_TICKET_TTL_SEC
    return ticket


def consume_camera_ticket(ticket: str | None) -> bool:
    """核銷單次有效的攝影機票券（一經使用立即失效）。"""
    if not ticket:
        return False
    now = time.monotonic()
    exp = _camera_tickets.pop(ticket, None)
    return exp is not None and exp > now


# 向下相容別名
_issue_camera_ticket = issue_camera_ticket
_consume_camera_ticket = consume_camera_ticket

