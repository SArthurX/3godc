"""
CloudPrint Backend — 攝影機存取授權與一次性 WebSocket 票券管理

職責：
1. 檢查某筆訂單是否正於其對應機台上列印 (`is_order_on_printer`)
2. 雙軌管理員授權驗證 (`verify_admin_auth`：Bearer ADMIN_TOKEN 或 Cloudflare Zero Trust JWT)
3. 驗證攝影機快照／串流權限並回傳目標機台 ID 與訂單 ID (`resolve_camera_access_with_order`)
4. 完工後保留 60 秒（1 分鐘）觀看窗口，逾時或同機台開印新單時立即失效並主動切斷顧客串流
5. 核發與單次核銷 60 秒有效的 WebSocket 連線 Ticket（綁定 printer_id 與 order_id）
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
COMPLETED_CAMERA_GRACE_SEC = 60.0  # 完工後 1 分鐘內可觀看成品，逾時自動關閉
_camera_tickets: dict[str, tuple[float, str | None, str | None]] = {}


def _normalize_stem(filename: str) -> str:
    name = Path(filename or "").name.strip().lower()
    for suffix in (".gcode.3mf", ".3mf", ".gcode"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def is_order_on_printer(order: dict, telemetry) -> bool:
    """訂單必須是 printing，且機台當下正在印這張訂單的 G-code。"""
    if order.get("status") != "printing":
        return False
    if telemetry.state not in (PrinterState.PRINTING, PrinterState.PAUSED):
        return False
    expected_name = order.get("gcode_filename") or order.get("filename")
    if not expected_name:
        return False
    cur = Path(telemetry.filename or "").name.strip().lower()
    exp = Path(expected_name).name.strip().lower()
    if cur == exp:
        return True
    stem_exp = _normalize_stem(exp)
    if cur and stem_exp and _normalize_stem(cur) == stem_exp:
        return True
    # Bambu LAN 模式若回報通用 plate_1.gcode 且訂單已確認上機 (seen_on_printer)，仍視為本單列印中
    if order.get("seen_on_printer") and (not cur or cur.startswith("plate_")):
        return True
    return False


def has_other_printing_order_on_printer(
    printer_id: str | None,
    *,
    exclude_order_id: str | None = None,
) -> bool:
    """檢查同台機台是否已有其他正在列印中的訂單（避免前一位顧客看到下一筆作品）。"""
    clean_pid = (printer_id or "").strip().lower()
    for other in order_store.list_all(limit=None):
        if other.get("status") != "printing":
            continue
        oid = str(other.get("id") or other.get("orderId") or "")
        if exclude_order_id and oid == exclude_order_id:
            continue
        if not clean_pid:
            return True
        other_drv = printer_registry.resolve_for_order(other)
        other_pid = (other_drv.printer_id if other_drv else str(other.get("printer_id") or "")).strip().lower()
        if other_pid == clean_pid:
            return True
    return False


def is_order_camera_window_open(
    order: dict | None,
    *,
    printer_id: str | None = None,
) -> bool:
    """判斷顧客訂單目前是否仍位於合法觀看時間窗內（列印中，或完工 1 分鐘內且無他單開印）。"""
    if not isinstance(order, dict):
        return False

    order_id = str(order.get("id") or order.get("orderId") or "")
    order_status = str(order.get("status") or "")
    if order_status == "printing":
        return True

    if order_status == "completed":
        eff_pid = printer_id
        if not eff_pid:
            drv = printer_registry.resolve_for_order(order)
            eff_pid = drv.printer_id if drv else str(order.get("printer_id") or "")
        if has_other_printing_order_on_printer(eff_pid, exclude_order_id=order_id):
            return False
        finished_at_str = order.get("finished_at")
        if not finished_at_str:
            return False
        try:
            dt = datetime.fromisoformat(str(finished_at_str).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            elapsed = (datetime.now(timezone.utc) - dt).total_seconds()
            return 0 <= elapsed < COMPLETED_CAMERA_GRACE_SEC
        except Exception:
            return False

    return False


def verify_admin_auth(
    authorization: str | None,
    cf_access_jwt: str | None = None,
) -> bool:
    """檢查管理員憑證（支援 Bearer ADMIN_TOKEN 或 Cloudflare Zero Trust JWT）。"""
    return bool(verify_admin_access(authorization, cf_access_jwt))


async def resolve_camera_access_with_order(
    token: str | None,
    authorization: str | None = None,
    cf_access_jwt: str | None = None,
    *,
    requested_printer_id: str | None = None,
) -> tuple[bool, str | None, str | None]:
    """
    驗證攝影機快照與即時串流之存取權限，並回傳 (allowed, resolved_printer_id, order_id)。
    放行條件：
    1. 管理員持有合法憑證（order_id=None，不限時間）
    2. 客戶持有目前正在對應機台上列印中的有效訂單 access_token，或該訂單完工後 1 分鐘內（且同機台未開印下一筆訂單）
    """
    if verify_admin_auth(authorization, cf_access_jwt):
        drv = printer_registry.get(requested_printer_id)
        return True, (drv.printer_id if drv else requested_printer_id), None

    if token:
        order = order_store.get_by_token(token)
        if order:
            drv = printer_registry.resolve_for_order(order)
            if not drv or not drv.capabilities.supports_camera:
                return False, None, None
            oid = str(order.get("id") or order.get("orderId") or "") or None
            order_status = order.get("status")
            if order_status == "printing":
                if not drv.capabilities.supports_telemetry:
                    return True, drv.printer_id, oid
                telemetry = await drv.get_telemetry()
                if is_order_on_printer(order, telemetry):
                    return True, drv.printer_id, oid
                return False, None, None
            if order_status == "completed":
                if is_order_camera_window_open(order, printer_id=drv.printer_id):
                    return True, drv.printer_id, oid

    return False, None, None


async def resolve_camera_access(
    token: str | None,
    authorization: str | None = None,
    cf_access_jwt: str | None = None,
    *,
    requested_printer_id: str | None = None,
) -> tuple[bool, str | None]:
    """驗證攝影機權限並回傳 (allowed, resolved_printer_id)。"""
    allowed, resolved_pid, _ = await resolve_camera_access_with_order(
        token,
        authorization,
        cf_access_jwt,
        requested_printer_id=requested_printer_id,
    )
    return allowed, resolved_pid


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


def issue_camera_ticket(
    printer_id: str | None = None,
    *,
    order_id: str | None = None,
) -> str:
    """核發 60 秒單次有效的 WebSocket 攝影機連線票券（綁定 printer_id 與選填顧客 order_id）。"""
    now = time.monotonic()
    expired = [t for t, (exp, _, _) in _camera_tickets.items() if exp <= now]
    for t in expired:
        _camera_tickets.pop(t, None)
    ticket = secrets.token_urlsafe(24)
    clean_pid = str(printer_id).strip().lower() if printer_id else None
    clean_oid = str(order_id).strip() if order_id else None
    _camera_tickets[ticket] = (now + CAMERA_TICKET_TTL_SEC, clean_pid, clean_oid)
    return ticket


def consume_camera_ticket_details(ticket: str | None) -> tuple[bool, str | None, str | None]:
    """核銷單次有效的攝影機票券，並回傳 (valid, printer_id, order_id)。"""
    if not ticket:
        return False, None, None
    now = time.monotonic()
    entry = _camera_tickets.pop(ticket, None)
    if entry is None:
        return False, None, None
    exp, pid, oid = entry
    if exp <= now:
        return False, None, None
    return True, pid, oid


def consume_camera_ticket_with_printer(ticket: str | None) -> tuple[bool, str | None]:
    """核銷單次有效的攝影機票券（一經使用立即失效），並回傳 (valid, printer_id)。"""
    ok, pid, _ = consume_camera_ticket_details(ticket)
    return ok, pid


def consume_camera_ticket(ticket: str | None) -> bool:
    """核銷單次有效的攝影機票券（布林介面）。"""
    ok, _, _ = consume_camera_ticket_details(ticket)
    return ok
