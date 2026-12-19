"""
CloudPrint Backend — 獨立 Telegram Bot 即時推播模組

純以 httpx 呼叫 Telegram Bot API（無額外套件相依），提供工作室營運事件推播：
1. 新訂單付款確認（附直達 /admin 審單開印按鈕）
2. 列印完工提醒（可脫模包裝出貨）
3. 機台列印異常／顧客急停警示
4. 顧客聯絡留言、成品回饋與更正取件資訊提醒

安全性：
- Bot Token 僅存於 .env 或權限 0600 的 runtime_config.json，絕不寫入日誌或回傳明文給前端。
- 所有動態內容統一經 html.escape 消毒，防範 HTML 注入。
"""

from __future__ import annotations

import asyncio
import html
import logging
from typing import Any

import httpx

from app.config import settings
from app.services.core.runtime_config import runtime_config

logger = logging.getLogger(__name__)

_TELEGRAM_API_BASE = "https://api.telegram.org"
_background_tasks: set[asyncio.Task[Any]] = set()


def _resolve_credentials(
    bot_token: str | None = None,
    chat_id: str | None = None,
    *,
    require_enabled: bool = True,
) -> tuple[str, str]:
    cfg = runtime_config.get_notifications()
    if require_enabled and not cfg.get("telegram_enabled", True):
        return "", ""
    token = (bot_token if bot_token is not None else cfg.get("telegram_bot_token") or "").strip()
    target_chat = (chat_id if chat_id is not None else cfg.get("telegram_chat_id") or "").strip()
    return token, target_chat


def _admin_inline_keyboard() -> dict[str, Any] | None:
    frontend_base = (settings.public_frontend_url or "").strip().rstrip("/")
    if not frontend_base.startswith(("https://", "http://")):
        return None
    return {
        "inline_keyboard": [
            [{"text": "開啟管理後台 /admin", "url": f"{frontend_base}/admin"}]
        ]
    }


def _format_duration_short(seconds: Any) -> str:
    try:
        sec = int(float(seconds or 0))
    except (TypeError, ValueError):
        return ""
    if sec <= 0:
        return ""
    mins = max(1, round(sec / 60))
    if mins < 60:
        return f"約 {mins} 分鐘"
    hours, rem = divmod(mins, 60)
    return f"約 {hours} 小時 {rem} 分鐘" if rem else f"約 {hours} 小時"


def _esc(val: Any, max_len: int = 240) -> str:
    text = str(val or "").strip()
    if max_len > 0 and len(text) > max_len:
        text = text[: max_len - 1] + "…"
    return html.escape(text)


async def send_telegram_message(
    text: str,
    *,
    reply_markup: dict[str, Any] | None = None,
    bot_token: str | None = None,
    chat_id: str | None = None,
    require_enabled: bool = True,
    raise_on_error: bool = False,
) -> bool:
    """呼叫 Telegram sendMessage API；預設背景容錯不中斷主流程。"""
    token, target_chat = _resolve_credentials(
        bot_token=bot_token,
        chat_id=chat_id,
        require_enabled=require_enabled,
    )
    if not token or not target_chat:
        if raise_on_error:
            raise RuntimeError("尚未完整設定 Telegram Bot Token 或 Chat ID。")
        return False

    payload: dict[str, Any] = {
        "chat_id": target_chat,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(f"{_TELEGRAM_API_BASE}/bot{token}/sendMessage", json=payload)
        data = resp.json() if resp.content else {}
        if resp.status_code >= 400 or not data.get("ok"):
            desc = str(data.get("description") or f"HTTP {resp.status_code}")[:200]
            logger.warning(f"⚠️ Telegram 推播失敗: {desc}")
            if raise_on_error:
                raise RuntimeError(f"Telegram API 回傳錯誤: {desc}")
            return False
        return True
    except RuntimeError:
        raise
    except Exception as e:
        # 避免 httpx 例外訊息偶然包含完整 URL 內的 Bot Token
        safe_err = type(e).__name__
        logger.warning(f"⚠️ Telegram 推播連線異常: {safe_err}")
        if raise_on_error:
            raise RuntimeError(f"Telegram 連線異常 ({safe_err})，請確認網路與 Token 是否正確。")
        return False


async def send_telegram_test_message(
    *,
    bot_token: str | None = None,
    chat_id: str | None = None,
) -> dict[str, Any]:
    """供管理後台發送 Telegram 測試推播，失敗時拋出明確錯誤。"""
    brand = _esc(settings.mailer_brand_name or "CloudPrint 3D", 80)
    text = (
        f"🔔 <b>{brand} Telegram 通知測試成功</b>\n\n"
        "之後新訂單付款成立、列印完工、機台異常、顧客留言與改單都會即時推播到這裡！"
    )
    await send_telegram_message(
        text,
        reply_markup=_admin_inline_keyboard(),
        bot_token=bot_token,
        chat_id=chat_id,
        require_enabled=False,
        raise_on_error=True,
    )
    return {"success": True, "message": "已成功發送 Telegram 測試推播！"}


async def detect_telegram_chat_id(*, bot_token: str | None = None) -> dict[str, Any]:
    """讀取 Bot 最近的 getUpdates，自動找出最近一次傳訊息給 Bot 的私訊／群組 Chat ID。"""
    token, _ = _resolve_credentials(bot_token=bot_token, chat_id="", require_enabled=False)
    if not token:
        raise RuntimeError("請先輸入或儲存 Telegram Bot Token。")

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                f"{_TELEGRAM_API_BASE}/bot{token}/getUpdates",
                params={"limit": 20, "timeout": 0},
            )
        data = resp.json() if resp.content else {}
    except Exception as e:
        raise RuntimeError(f"無法連線至 Telegram API ({type(e).__name__})")

    if resp.status_code >= 400 or not data.get("ok"):
        desc = str(data.get("description") or f"HTTP {resp.status_code}")[:200]
        raise RuntimeError(f"Telegram API 回傳錯誤: {desc}")

    updates = data.get("result") or []
    for item in reversed(updates):
        if not isinstance(item, dict):
            continue
        msg = item.get("message") or item.get("edited_message") or item.get("channel_post") or {}
        chat = msg.get("chat") if isinstance(msg, dict) else None
        if isinstance(chat, dict) and chat.get("id") is not None:
            chat_id = str(chat["id"])
            label = (
                chat.get("title")
                or " ".join(p for p in (chat.get("first_name"), chat.get("last_name")) if p)
                or chat.get("username")
                or chat_id
            )
            return {
                "success": True,
                "chat_id": chat_id,
                "chat_type": str(chat.get("type") or ""),
                "label": str(label),
            }

    raise RuntimeError(
        "尚未偵測到任何對話紀錄。請先在 Telegram 打開你的 Bot 並隨便傳送一則訊息（例如 /start），再點擊偵測。"
    )


def _schedule_coro(coro: Any) -> asyncio.Task[Any] | None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        coro.close()
        return None
    task = loop.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


def _has_active_telegram() -> bool:
    token, chat_id = _resolve_credentials(require_enabled=True)
    return bool(token and chat_id)


def schedule_telegram_order_confirmed(order: dict[str, Any] | None) -> asyncio.Task[Any] | None:
    """新訂單已付款／進入排隊佇列時推播通知。"""
    if not order or not _has_active_telegram():
        return None
    oid = _esc(order.get("external_order_id") or order.get("id") or order.get("orderId") or "", 64)
    if not oid:
        return None
    customer = order.get("customer") if isinstance(order.get("customer"), dict) else {}
    shipping = order.get("shipping") if isinstance(order.get("shipping"), dict) else {}
    pricing = order.get("pricing") if isinstance(order.get("pricing"), dict) else {}

    cust_name = _esc(customer.get("name") or order.get("customer_name") or "貴賓", 64)
    total = pricing.get("total_price", pricing.get("total"))
    weight_g = pricing.get("weight_g")
    est_time = _format_duration_short(pricing.get("print_time_sec") or order.get("print_time_sec"))
    material = _esc(
        order.get("filament_display_name") or order.get("filament_type") or "",
        64,
    )
    store_name = _esc(shipping.get("storeName") or "", 64)
    store_id = _esc(shipping.get("storeId") or "", 24)
    store_text = f"{store_name} ({store_id})" if (store_name and store_id) else (store_name or store_id or "—")
    combine_parent = _esc(order.get("combine_order_id") or shipping.get("combineOrderId") or "", 64)

    lines = [
        f"💰 <b>新訂單成立 #{oid}</b>",
        f"• 金額：<b>NT$ {int(total)}</b>" if total is not None else "• 金額：—",
        f"• 訂購人：{cust_name}",
    ]
    spec_parts = []
    if weight_g is not None:
        spec_parts.append(f"{weight_g} g")
    if est_time:
        spec_parts.append(est_time)
    if spec_parts:
        lines.append(f"• 規格：{' / '.join(spec_parts)}")
    if material:
        lines.append(f"• 線材：{material}")
    if combine_parent:
        lines.append(f"• 合併寄送：<b>併入 #{combine_parent}（免運）</b>")
    lines.append(f"• 取件門市：7-11 {store_text}")
    lines.append("")
    lines.append("請至後台檢視 3D 切片預覽後安排開印。")

    return _schedule_coro(
        send_telegram_message("\n".join(lines), reply_markup=_admin_inline_keyboard())
    )


def schedule_telegram_order_completed(order: dict[str, Any] | None) -> asyncio.Task[Any] | None:
    """訂單列印完工時推播通知。"""
    if not order or not _has_active_telegram():
        return None
    oid = _esc(order.get("external_order_id") or order.get("id") or order.get("orderId") or "", 64)
    if not oid:
        return None
    customer = order.get("customer") if isinstance(order.get("customer"), dict) else {}
    shipping = order.get("shipping") if isinstance(order.get("shipping"), dict) else {}
    cust_name = _esc(customer.get("name") or order.get("customer_name") or "貴賓", 64)
    printer_name = _esc(order.get("printer_name") or order.get("printer_id") or "印表機", 64)
    store_name = _esc(shipping.get("storeName") or "", 64)
    combine_parent = _esc(order.get("combine_order_id") or shipping.get("combineOrderId") or "", 64)

    lines = [
        f"✅ <b>列印完工 #{oid}</b>",
        f"• 機台：{printer_name}",
        f"• 訂購人：{cust_name}",
    ]
    if combine_parent:
        lines.append(f"• 合併寄送：<b>併入 #{combine_parent}（請一併打包）</b>")
    if store_name:
        lines.append(f"• 取件門市：7-11 {store_name}")
    lines.append("")
    lines.append("作品已印完，冷卻後可進行脫模檢查與包裝出貨。")

    return _schedule_coro(
        send_telegram_message("\n".join(lines), reply_markup=_admin_inline_keyboard())
    )


def schedule_telegram_order_alert(
    order_id: str,
    title: str,
    detail: str = "",
) -> asyncio.Task[Any] | None:
    """機台列印異常或顧客急停時推播警示。"""
    if not _has_active_telegram():
        return None
    lines = [
        f"⚠️ <b>{_esc(title, 80)}</b>",
        f"• 訂單編號：<code>{_esc(order_id or '—', 64)}</code>",
    ]
    if detail:
        lines.append(f"• 說明：{_esc(detail, 300)}")
    return _schedule_coro(
        send_telegram_message("\n".join(lines), reply_markup=_admin_inline_keyboard())
    )


def schedule_telegram_contact_inquiry(
    *,
    sender_name: str,
    sender_email: str,
    subject: str,
    message: str,
) -> asyncio.Task[Any] | None:
    """網站「聯絡我們」收到新留言時推播通知。"""
    if not _has_active_telegram():
        return None
    lines = [
        "💬 <b>網站收到新留言（聯絡我們）</b>",
        f"• 姓名：{_esc(sender_name, 64)}",
        f"• 信箱：{_esc(sender_email, 120)}",
    ]
    if subject.strip():
        lines.append(f"• 主旨：{_esc(subject, 120)}")
    lines.append(f"• 內容：{_esc(message, 400)}")
    return _schedule_coro(send_telegram_message("\n".join(lines)))


def schedule_telegram_order_feedback(
    *,
    order_id: str,
    customer_name: str,
    tags: list[str],
    comment: str,
) -> asyncio.Task[Any] | None:
    """顧客送出成品回饋時推播通知。"""
    if not _has_active_telegram():
        return None
    lines = [
        f"📝 <b>收到顧客成品回饋 #{_esc(order_id, 64)}</b>",
        f"• 訂購人：{_esc(customer_name or '貴賓', 64)}",
    ]
    clean_tags = [_esc(t, 24) for t in (tags or []) if str(t).strip()][:8]
    if clean_tags:
        lines.append(f"• 標籤：{'、'.join(clean_tags)}")
    if comment.strip():
        lines.append(f"• 留言：{_esc(comment, 400)}")
    return _schedule_coro(
        send_telegram_message("\n".join(lines), reply_markup=_admin_inline_keyboard())
    )


def schedule_telegram_shipping_updated(
    *,
    order_id: str,
    customer_name: str,
    shipping: dict[str, Any],
) -> asyncio.Task[Any] | None:
    """顧客線上更正取件門市或收件人資訊時推播通知。"""
    if not _has_active_telegram():
        return None
    store_name = _esc(shipping.get("storeName") or "", 64)
    store_id = _esc(shipping.get("storeId") or "", 24)
    store_text = f"{store_name} ({store_id})" if (store_name and store_id) else (store_name or store_id or "—")
    lines = [
        f"📦 <b>顧客更正收件資訊 #{_esc(order_id, 64)}</b>",
        f"• 收件人：{_esc(customer_name or '—', 64)}",
        f"• 新門市：7-11 {store_text}",
    ]
    return _schedule_coro(
        send_telegram_message("\n".join(lines), reply_markup=_admin_inline_keyboard())
    )
