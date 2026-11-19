"""
CloudPrint Backend — 攝影機存取授權與一次性 WebSocket 票券管理

職責：
1. 檢查某筆訂單是否正於其對應機台上列印 (`is_order_on_printer`)
2. 雙軌管理員授權驗證 (`verify_admin_auth`：Bearer ADMIN_TOKEN 或 Cloudflare Zero Trust JWT)
3. 驗證攝影機快照／串流權限並回傳目標機台 ID (`resolve_camera_access` / `verify_camera_access`)
4. 核發與單次核銷 60 秒有效的 WebSocket 連線 Ticket（綁定 printer_id，避免憑證出現在 URL Query）
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import secrets
import time

from app.services.core.admin_auth import verify_admin_access
from app.services.orders.store import order_store
from app.services.printer.moonraker import PrinterState
from app.services.printer.registry import printer_registry

CAMERA_TICKET_TTL_SEC = 60.0
_CAMERA_TICKET_TTL_SEC = CAMERA_TICKET_TTL_SEC
_camera_tickets: dict[str, tuple[float, str | None]] = {}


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


async def resolve_camera_access(
    token: str | None,
    authorization: str | None = None,
    cf_access_jwt: str | None = None,
    *,
    requested_printer_id: str | None = None,
) -> tuple[bool, str | None]:
    """
    驗證攝影機快照與即時串流之存取權限，並回傳 (allowed, resolved_printer_id)。
    放行條件：
    1. 管理員持有合法憑證（可查看任一指定機台或預設機台）
    2. 客戶持有目前正在對應機台上列印中的有效訂單 access_token，或該訂單完工後 30 分鐘內
    """
    if verify_admin_auth(authorization, cf_access_jwt):
        drv = printer_registry.get(requested_printer_id)
        return True, (drv.printer_id if drv else requested_printer_id)

    if token:
        order = order_store.get_by_token(token)
        if order:
            drv = printer_registry.resolve_for_order(order)
            if not drv or not drv.capabilities.supports_camera:
                return False, None
            order_status = order.get("status")
            if order_status == "printing":
                if not drv.capabilities.supports_telemetry:
                    return True, drv.printer_id
                telemetry = await drv.get_telemetry()
                if is_order_on_printer(order, telemetry):
                    return True, drv.printer_id
                return False, None
            if order_status == "completed":
                finished_at_str = order.get("finished_at")
                if finished_at_str:
                    try:
                        dt = datetime.fromisoformat(finished_at_str.replace("Z", "+00:00"))
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        now = datetime.now(timezone.utc)
                        if 0 <= (now - dt).total_seconds() < 1800:
                            return True, drv.printer_id
                    except Exception:
                        pass

    return False, None


async def verify_camera_access(
    token: str | None,
    authorization: str | None = None,
    cf_access_jwt: str | None = None,
    *,
    requested_printer_id: str | None = None,
) -> bool:
    """相容舊介面之布林攝影機權限檢查。"""
    allowed, _ = await resolve_camera_access(
        token,
        authorization,
        cf_access_jwt,
        requested_printer_id=requested_printer_id,
    )
    return allowed


def issue_camera_ticket(printer_id: str | None = None) -> str:
    """核發 60 秒單次有效的 WebSocket 攝影機連線票券（可綁定指定 printer_id）。"""
    now = time.monotonic()
    expired = [t for t, (exp, _) in _camera_tickets.items() if exp <= now]
    for t in expired:
        _camera_tickets.pop(t, None)
    ticket = secrets.token_urlsafe(24)
    clean_pid = str(printer_id).strip().lower() if printer_id else None
    _camera_tickets[ticket] = (now + CAMERA_TICKET_TTL_SEC, clean_pid)
    return ticket


def consume_camera_ticket_with_printer(ticket: str | None) -> tuple[bool, str | None]:
    """核銷單次有效的攝影機票券（一經使用立即失效），並回傳 (valid, printer_id)。"""
    if not ticket:
        return False, None
    now = time.monotonic()
    entry = _camera_tickets.pop(ticket, None)
    if entry is None:
        return False, None
    exp, pid = entry
    if exp <= now:
        return False, None
    return True, pid


def consume_camera_ticket(ticket: str | None) -> bool:
    """核銷單次有效的攝影機票券（布林相容介面）。"""
    ok, _ = consume_camera_ticket_with_printer(ticket)
    return ok


# 向下相容別名
_issue_camera_ticket = issue_camera_ticket
_consume_camera_ticket = consume_camera_ticket
