"""
CloudPrint Backend — 訂單郵件通知與 Moonraker 縮時攝影 R2 雲端連結服務

職責（完整四階段生命週期通知，皆附專屬訂單追蹤連結）：
1. ATM / 超商取號成功 (`payment_info_issued`)：寄出虛擬帳號／繳費代碼、期限與訂單連結
2. 訂單付款確認 (`order_confirmed`)：寄出已付款確認、排隊順位與訂單連結
3. 上機開始列印 (`order_printing`)：寄出開印通知與即時監控訂單連結
4. 列印完工 (`order_completed`)：背景抓取縮時 .mp4 上傳 Cloudflare R2，寄出含縮時影片連結與訂單連結之完工信
5. 透過訂單記錄的 notifications 欄位與記憶體 inflight 集合保證同事件不重複寄送（冪等）
6. 未設定 MAILER_URL 時完全靜默略過，不影響無郵件環境之既有運作
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from pathlib import Path
import tempfile
import time
from typing import Any

import httpx

from app.config import settings
from app.services.core.r2_storage import is_r2_upload_configured, upload_timelapse_mp4
from app.services.core.runtime_config import runtime_config
from app.services.notifications.telegram import (
    schedule_telegram_order_completed,
    schedule_telegram_order_confirmed,
)
from app.services.orders.store import order_store
from app.services.printer.base import PrinterDriver
from app.services.printer.registry import printer_registry

logger = logging.getLogger(__name__)

_background_tasks: set[asyncio.Task[Any]] = set()
_inflight: set[tuple[str, str]] = set()


def _mailer_base_url() -> str:
    return (settings.mailer_url or "").strip().rstrip("/")


def _mailer_headers() -> dict[str, str]:
    api_key = (settings.mailer_api_key or "").strip()
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


def _parse_iso_ts(raw: Any) -> float | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def _extract_customer_email(order: dict[str, Any]) -> str:
    customer = order.get("customer") if isinstance(order.get("customer"), dict) else {}
    email = str(customer.get("email") or order.get("customer_email") or "").strip()
    return email if ("@" in email and "\r" not in email and "\n" not in email) else ""


def _resolve_service_email() -> str:
    """解析工作室客服收件信箱：優先使用後台網站設定，其次使用 CF_ACCESS_ALLOWED_EMAILS 第一筆有效信箱。"""
    site_cfg = runtime_config.get_site()
    candidates = [site_cfg.get("contact_email"), site_cfg.get("email")]
    allowed_raw = str(settings.cf_access_allowed_emails or "")
    candidates.extend(part.strip() for part in allowed_raw.split(",") if part.strip())

    for cand in candidates:
        email = str(cand or "").strip()
        if "@" in email and "\r" not in email and "\n" not in email and " " not in email:
            return email
    return ""


def _format_payment_label(order: dict[str, Any]) -> str:
    payment_provider = str(order.get("payment_provider") or "none").strip().lower()
    payment_type = str(order.get("payment_type") or "").strip().lower()
    if "applepay" in payment_type:
        return "Apple Pay 已付款"
    if payment_type.startswith("atm"):
        return "ATM 虛擬帳號轉帳已付款"
    if payment_type.startswith("cvs"):
        return "超商代碼繳費已付款"
    if payment_type.startswith("credit"):
        return "信用卡線上已付款"
    if payment_provider == "ecpay":
        return "綠界線上付款已入帳"
    return "訂單已確認"


def _format_print_time_human(seconds: Any) -> str:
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


def _build_order_payload(order: dict[str, Any]) -> dict[str, Any]:
    order_id = str(order.get("id") or order.get("orderId") or "")
    access_token = str(order.get("access_token") or "")
    custom_tracking = str(order.get("tracking_url") or "").strip()
    if custom_tracking.startswith(("https://", "http://")):
        tracking_url = custom_tracking
    else:
        frontend_base = (settings.public_frontend_url or "").strip().rstrip("/")
        tracking_url = ""
        if frontend_base and order_id:
            suffix = f"#token={access_token}" if access_token else ""
            tracking_url = f"{frontend_base}/order/{order_id}{suffix}"

    customer = order.get("customer") if isinstance(order.get("customer"), dict) else {}
    shipping = order.get("shipping") if isinstance(order.get("shipping"), dict) else {}
    pricing = order.get("pricing") if isinstance(order.get("pricing"), dict) else {}
    payment_info = order.get("payment_info") if isinstance(order.get("payment_info"), dict) else {}
    site_cfg = runtime_config.get_site()

    payment_label = _format_payment_label(order)

    total_val = pricing.get("total_price")
    if total_val is None:
        total_val = pricing.get("total")
    if total_val is None and payment_info.get("amount"):
        total_val = payment_info.get("amount")

    driver = printer_registry.resolve_for_order(order)
    printer_name = str(driver.name if driver else (order.get("printer_name") or "")).strip()
    estimated_time = _format_print_time_human(pricing.get("print_time_sec") or order.get("print_time_sec"))

    brand_name = str(order.get("brand_name") or settings.mailer_brand_name or "CloudPrint 3D").strip()

    frontend_base = (settings.public_frontend_url or "").strip().rstrip("/")
    admin_url = f"{frontend_base}/admin" if frontend_base else ""
    material_label = str(
        order.get("filament_display_name") or order.get("filament_type") or ""
    ).strip()

    return {
        "order_id": str(order.get("external_order_id") or order_id),
        "to_email": _extract_customer_email(order),
        "customer_name": str(customer.get("name") or order.get("customer_name") or "貴賓"),
        "brand_name": brand_name,
        "contact_email": str(site_cfg.get("contact_email") or site_cfg.get("email") or "").strip(),
        "tracking_url": tracking_url,
        "admin_url": admin_url,
        "material_label": material_label,
        "combine_order_id": str(order.get("combine_order_id") or shipping.get("combineOrderId") or "").strip(),
        "timelapse_url": str(order.get("timelapse_url") or "").strip(),
        "timelapse_retention_days": max(1, int(settings.timelapse_retention_days or 30)),
        "queue_position": order.get("queue_position"),
        "weight_g": pricing.get("weight_g"),
        "material_cost": pricing.get("material_cost"),
        "shipping_cost": pricing.get("shipping_cost"),
        "discount": int(pricing.get("discount") or 0),
        "total_price": int(total_val) if total_val is not None else None,
        "shipping_method": str(shipping.get("method") or "7-ELEVEN 店到店門市取貨"),
        "store_name": str(shipping.get("storeName") or ""),
        "store_id": str(shipping.get("storeId") or ""),
        "store_address": str(shipping.get("storeAddress") or ""),
        "payment_label": payment_label,
        "payment_kind": str(payment_info.get("kind") or "").strip().lower(),
        "bank_code": str(payment_info.get("bank_code") or "").strip(),
        "v_account": str(payment_info.get("v_account") or "").strip(),
        "payment_no": str(payment_info.get("payment_no") or "").strip(),
        "expire_date": str(payment_info.get("expire_date") or "").strip(),
        "printer_name": printer_name,
        "estimated_print_time_human": estimated_time,
        "tracking_number": str(order.get("tracking_number") or "").strip(),
        "shipped_at": str(order.get("shipped_at") or "").strip(),
        "finished_at": str(order.get("finished_at") or ""),
    }


def _record_notification_state(order_id: str, event: str, state: dict[str, Any]) -> None:
    current = order_store.get(order_id)
    if not current:
        return
    notifications = dict(current.get("notifications") or {})
    notifications[event] = state
    order_store.update(order_id, {"notifications": notifications})


_TIMELAPSE_VIDEO_EXTS = (".mp4", ".avi")


def _select_matching_timelapse(
    files: list[dict[str, Any]],
    *,
    gcode_stem: str,
    started_ts: float | None,
    finished_ts: float | None,
    baseline_files: set[str] | None = None,
) -> dict[str, Any] | None:
    """
    從機台縮時目錄清單挑選最符合此筆訂單的縮時影片（支援 .mp4 與 Bambu A1/A1 Mini 的 .avi）：
    1. 優先比對檔名包含訂單專屬 gcode_stem（12 碼 job_id，適用於 Moonraker/Klipper）
    2. 次選（開印前有紀錄基線快照）：挑選開印後「新出現」且不在 baseline_files 內的檔案
       （完全不受 Bambu LAN-Only 模式離線時鐘偏移或 FTP LIST 缺秒數影響）
    3. 保底：修改時間落於完工時間前後（>= finished_ts - 120s）之最新影片檔
    """
    videos: list[dict[str, Any]] = []
    for item in files:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or item.get("filename") or "").strip()
        if not path.lower().endswith(_TIMELAPSE_VIDEO_EXTS):
            continue
        size = int(item.get("size") or 0)
        if size <= 0:
            continue
        modified = float(item.get("modified") or 0.0)
        videos.append({"path": path, "size": size, "modified": modified})

    if not videos:
        return None

    min_ts = (started_ts - 60.0) if started_ts else ((finished_ts - 3600.0) if finished_ts else 0.0)
    clean_stem = (gcode_stem or "").strip().lower()
    if clean_stem:
        # gcode_stem 為每筆切片任務專屬之 12 碼隨機 job_id，不受系統時鐘偏差影響
        stem_matches = [f for f in videos if clean_stem in f["path"].lower()]
        if stem_matches:
            stem_matches.sort(key=lambda x: x["modified"], reverse=True)
            return stem_matches[0]

    if baseline_files is not None:
        baseline_norm = {Path(name).name.lower() for name in baseline_files if name}
        new_files = [f for f in videos if Path(f["path"]).name.lower() not in baseline_norm]
        if new_files:
            new_files.sort(key=lambda x: (x["modified"], Path(x["path"]).name), reverse=True)
            return new_files[0]

    fallback_min_ts = (finished_ts - 120.0) if finished_ts else min_ts
    recent = [f for f in videos if f["modified"] >= fallback_min_ts]
    if recent:
        recent.sort(key=lambda x: x["modified"], reverse=True)
        return recent[0]

    return None


async def _ensure_browser_mp4(local_path: Path, dest_dir: Path) -> Path | None:
    """若下載之縮時為 .mp4 直接回傳；若為 Bambu A1/A1 Mini 的 .avi 則透過 ffmpeg 轉成瀏覽器相容 H.264 .mp4。"""
    if local_path.suffix.lower() == ".mp4":
        return local_path

    out_mp4 = dest_dir / f"{local_path.stem}.mp4"
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(local_path),
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-an",
        str(out_mp4),
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=120.0)
        if proc.returncode != 0 or not out_mp4.is_file() or out_mp4.stat().st_size <= 0:
            err_msg = stderr.decode("utf-8", errors="replace").strip()[:300]
            logger.warning(f"⚠️ ffmpeg 轉檔縮時失敗 ({local_path.name}, rc={proc.returncode}): {err_msg}")
            return None
        logger.info(
            f"🎞️ 已透過 ffmpeg 將 {local_path.name} 轉為瀏覽器相容 H.264 MP4 "
            f"({out_mp4.stat().st_size / 1024 / 1024:.2f} MB)"
        )
        return out_mp4
    except FileNotFoundError:
        logger.warning("⚠️ 系統未安裝 ffmpeg，無法將 Bambu .avi 縮時轉為 .mp4，略過縮時上傳。")
        return None
    except asyncio.TimeoutError:
        logger.warning(f"⚠️ ffmpeg 轉檔縮時逾時 (120s): {local_path.name}")
        return None
    except Exception as exc:
        logger.warning(f"⚠️ ffmpeg 轉檔縮時異常 ({local_path.name}): {exc}")
        return None


async def _wait_and_download_timelapse(
    driver: PrinterDriver,
    order: dict[str, Any],
    dest_dir: Path,
) -> tuple[Path | None, str]:
    """
    向該訂單對應的列印機驅動輪詢等待縮時影片轉檔完成並下載至暫存目錄。
    回傳 (local_mp4_path_or_none, remote_timelapse_path)
    """
    if not settings.timelapse_enabled or not driver.capabilities.supports_timelapse:
        return None, ""

    gcode_name = str(order.get("gcode_filename") or order.get("filename") or "")
    gcode_stem = Path(gcode_name).stem
    started_ts = _parse_iso_ts(order.get("started_at")) or _parse_iso_ts(order.get("created_at"))
    finished_ts = _parse_iso_ts(order.get("finished_at")) or time.time()

    raw_baseline = order.get("timelapse_baseline_files")
    baseline_files: set[str] | None = (
        {str(x).strip() for x in raw_baseline if str(x).strip()}
        if isinstance(raw_baseline, list)
        else None
    )

    timeout_sec = max(0.0, float(settings.timelapse_wait_timeout_sec))
    poll_interval = max(0.01, float(settings.timelapse_poll_interval_sec))
    deadline = time.monotonic() + timeout_sec

    last_path = ""
    last_size = -1

    while True:
        files = await driver.list_timelapse_files()
        if files is None:
            # 該機台未啟用或不支援縮時目錄，不浪費時間輪詢
            return None, ""

        match = _select_matching_timelapse(
            files,
            gcode_stem=gcode_stem,
            started_ts=started_ts,
            finished_ts=finished_ts,
            baseline_files=baseline_files,
        )
        now_mono = time.monotonic()
        if match:
            cur_path = match["path"]
            cur_size = match["size"]
            is_stable = (cur_path == last_path and cur_size == last_size and cur_size > 0)
            if is_stable or now_mono >= deadline:
                dest_file = dest_dir / Path(cur_path).name
                ok = await driver.download_timelapse(cur_path, dest_file)
                if ok and dest_file.is_file():
                    return dest_file, cur_path
                return None, ""
            last_path = cur_path
            last_size = cur_size

        remaining = deadline - now_mono
        if remaining <= 0:
            break
        await asyncio.sleep(min(poll_interval, remaining))

    logger.info(f"ℹ️ 訂單 {order.get('id') or order.get('orderId')} 等待縮時影片逾時 ({timeout_sec:g}s)，將僅寄送純文字/HTML 完工通知。")
    return None, ""


def _log_skip(order_id: str, label: str, reason: str) -> dict[str, Any]:
    if reason not in ("already_sent", "in_flight"):
        logger.info(f"ℹ️ 略過寄送{label} ({order_id}): {reason}")
    return {"skipped": True, "reason": reason}


async def send_payment_info_email(order_id: str, *, force: bool = False) -> dict[str, Any]:
    """呼叫 mailer 微服務寄送「ATM 虛擬帳號／超商代碼取號成功」繳費通知信（附訂單連結）。"""
    base_url = _mailer_base_url()
    if not base_url:
        return _log_skip(order_id, "繳費取號通知信", "MAILER_URL not configured")

    order = order_store.get(order_id)
    if not order:
        return _log_skip(order_id, "繳費取號通知信", "order_not_found")

    payment_info = order.get("payment_info") if isinstance(order.get("payment_info"), dict) else {}
    cur_v_account = str(payment_info.get("v_account") or "").strip()
    cur_payment_no = str(payment_info.get("payment_no") or "").strip()
    if not cur_v_account and not cur_payment_no:
        return _log_skip(order_id, "繳費取號通知信", "missing_payment_info")

    cur_mtn = str(payment_info.get("merchant_trade_no") or order.get("merchant_trade_no") or "").strip()
    cur_sig = f"{cur_mtn}:{cur_v_account or cur_payment_no}"

    existing_notif = (order.get("notifications") or {}).get("payment_info_issued") or {}
    if not force and existing_notif.get("sent"):
        prev_sig = str(existing_notif.get("payment_sig") or "")
        if prev_sig == cur_sig or not cur_sig:
            return _log_skip(order_id, "繳費取號通知信", "already_sent")

    to_email = _extract_customer_email(order)
    if not to_email:
        return _log_skip(order_id, "繳費取號通知信", "missing_customer_email")

    key = (order_id, "payment_info_issued")
    if key in _inflight:
        return _log_skip(order_id, "繳費取號通知信", "in_flight")

    _inflight.add(key)
    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        payload = _build_order_payload(order)
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f"{base_url}/send/payment-info",
                headers=_mailer_headers(),
                json=payload,
            )
        if resp.status_code >= 400:
            err = f"HTTP {resp.status_code}: {resp.text[:200]}"
            _record_notification_state(
                order_id,
                "payment_info_issued",
                {"sent": False, "last_attempt_at": now_iso, "error": err, "payment_sig": cur_sig},
            )
            logger.warning(f"⚠️ 訂單 {order_id} 繳費資訊通知信寄送失敗: {err}")
            return {"success": False, "error": err}

        data = resp.json()
        _record_notification_state(
            order_id,
            "payment_info_issued",
            {
                "sent": True,
                "sent_at": now_iso,
                "provider": data.get("provider", ""),
                "message_id": data.get("message_id", ""),
                "payment_sig": cur_sig,
            },
        )
        logger.info(f"📧 已寄出繳費取號通知信: {order_id} (provider={data.get('provider')})")
        return {"success": True, **data}
    except Exception as e:
        err = str(e)[:200]
        _record_notification_state(
            order_id,
            "payment_info_issued",
            {"sent": False, "last_attempt_at": now_iso, "error": err, "payment_sig": cur_sig},
        )
        logger.warning(f"⚠️ 訂單 {order_id} 繳費資訊通知信連線異常: {e}")
        return {"success": False, "error": err}
    finally:
        _inflight.discard(key)


async def send_order_confirmed_email(order_id: str, *, force: bool = False) -> dict[str, Any]:
    """呼叫 mailer 微服務寄送「訂單已確認排入佇列」通知信。"""
    base_url = _mailer_base_url()
    if not base_url:
        return _log_skip(order_id, "訂單確認信", "MAILER_URL not configured")

    order = order_store.get(order_id)
    if not order:
        return _log_skip(order_id, "訂單確認信", "order_not_found")

    existing_notif = (order.get("notifications") or {}).get("order_confirmed") or {}
    if not force and existing_notif.get("sent"):
        return _log_skip(order_id, "訂單確認信", "already_sent")

    to_email = _extract_customer_email(order)
    if not to_email:
        return _log_skip(order_id, "訂單確認信", "missing_customer_email")

    key = (order_id, "order_confirmed")
    if key in _inflight:
        return _log_skip(order_id, "訂單確認信", "in_flight")

    _inflight.add(key)
    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        payload = _build_order_payload(order)
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f"{base_url}/send/order-confirmed",
                headers=_mailer_headers(),
                json=payload,
            )
        if resp.status_code >= 400:
            err = f"HTTP {resp.status_code}: {resp.text[:200]}"
            _record_notification_state(order_id, "order_confirmed", {"sent": False, "last_attempt_at": now_iso, "error": err})
            logger.warning(f"⚠️ 訂單 {order_id} 確認信寄送失敗: {err}")
            return {"success": False, "error": err}

        data = resp.json()
        _record_notification_state(
            order_id,
            "order_confirmed",
            {
                "sent": True,
                "sent_at": now_iso,
                "provider": data.get("provider", ""),
                "message_id": data.get("message_id", ""),
            },
        )
        logger.info(f"📧 已寄出訂單確認信: {order_id} (provider={data.get('provider')})")
        return {"success": True, **data}
    except Exception as e:
        err = str(e)[:200]
        _record_notification_state(order_id, "order_confirmed", {"sent": False, "last_attempt_at": now_iso, "error": err})
        logger.warning(f"⚠️ 訂單 {order_id} 確認信連線異常: {e}")
        return {"success": False, "error": err}
    finally:
        _inflight.discard(key)


async def send_order_printing_email(order_id: str, *, force: bool = False) -> dict[str, Any]:
    """呼叫 mailer 微服務寄送「已開始列印」通知信（附即時監控訂單連結）。"""
    base_url = _mailer_base_url()
    if not base_url:
        return _log_skip(order_id, "開印通知信", "MAILER_URL not configured")

    order = order_store.get(order_id)
    if not order:
        return _log_skip(order_id, "開印通知信", "order_not_found")

    existing_notif = (order.get("notifications") or {}).get("order_printing") or {}
    if not force and existing_notif.get("sent"):
        return _log_skip(order_id, "開印通知信", "already_sent")

    to_email = _extract_customer_email(order)
    if not to_email:
        return _log_skip(order_id, "開印通知信", "missing_customer_email")

    key = (order_id, "order_printing")
    if key in _inflight:
        return _log_skip(order_id, "開印通知信", "in_flight")

    _inflight.add(key)
    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        payload = _build_order_payload(order)
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f"{base_url}/send/order-printing",
                headers=_mailer_headers(),
                json=payload,
            )
        if resp.status_code >= 400:
            err = f"HTTP {resp.status_code}: {resp.text[:200]}"
            _record_notification_state(order_id, "order_printing", {"sent": False, "last_attempt_at": now_iso, "error": err})
            logger.warning(f"⚠️ 訂單 {order_id} 開印通知信寄送失敗: {err}")
            return {"success": False, "error": err}

        data = resp.json()
        _record_notification_state(
            order_id,
            "order_printing",
            {
                "sent": True,
                "sent_at": now_iso,
                "provider": data.get("provider", ""),
                "message_id": data.get("message_id", ""),
            },
        )
        logger.info(f"📧 已寄出開印通知信: {order_id} (provider={data.get('provider')})")
        return {"success": True, **data}
    except Exception as e:
        err = str(e)[:200]
        _record_notification_state(order_id, "order_printing", {"sent": False, "last_attempt_at": now_iso, "error": err})
        logger.warning(f"⚠️ 訂單 {order_id} 開印通知信連線異常: {e}")
        return {"success": False, "error": err}
    finally:
        _inflight.discard(key)


async def send_order_completed_email(order_id: str, *, force: bool = False) -> dict[str, Any]:
    """向支援縮時之機台抓取 .mp4、上傳至 Cloudflare R2 並以純 JSON 呼叫 mailer 微服務寄出含觀看連結的完工信。"""
    base_url = _mailer_base_url()
    if not base_url:
        return _log_skip(order_id, "完工通知信", "MAILER_URL not configured")

    order = order_store.get(order_id)
    if not order:
        return _log_skip(order_id, "完工通知信", "order_not_found")

    existing_notif = (order.get("notifications") or {}).get("order_completed") or {}
    if not force and existing_notif.get("sent"):
        return _log_skip(order_id, "完工通知信", "already_sent")

    to_email = _extract_customer_email(order)
    if not to_email:
        return _log_skip(order_id, "完工通知信", "missing_customer_email")

    key = (order_id, "order_completed")
    if key in _inflight:
        return _log_skip(order_id, "完工通知信", "in_flight")

    _inflight.add(key)
    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        timelapse_url = str(order.get("timelapse_url") or "").strip()
        timelapse_key = str(order.get("timelapse_key") or "").strip()
        remote_path = ""
        driver = printer_registry.resolve_for_order(order)

        if not timelapse_url and driver and driver.capabilities.supports_timelapse and settings.timelapse_enabled:
            if is_r2_upload_configured():
                with tempfile.TemporaryDirectory(prefix="cloudprint_tl_") as tmp_dir_str:
                    tmp_dir = Path(tmp_dir_str)
                    local_video, remote_path = await _wait_and_download_timelapse(driver, order, tmp_dir)
                    if local_video and local_video.is_file():
                        local_mp4 = await _ensure_browser_mp4(local_video, tmp_dir)
                        if local_mp4 and local_mp4.is_file():
                            try:
                                timelapse_url, timelapse_key = await upload_timelapse_mp4(local_mp4, order_id)
                                order_store.update(
                                    order_id,
                                    {
                                        "timelapse_url": timelapse_url,
                                        "timelapse_key": timelapse_key,
                                    },
                                )
                                order = order_store.get(order_id) or order
                            except Exception as upload_err:
                                logger.warning(f"⚠️ 訂單 {order_id} 縮時影片上傳 R2 失敗，將降級寄送純文字完工信: {upload_err}")
            else:
                logger.info(
                    f"ℹ️ 訂單 {order_id} 尚未設定 R2 上傳憑證 (R2_ACCOUNT_ID / R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY / R2_BUCKET_NAME)，略過縮時上傳。"
                )
        elif not timelapse_url:
            if not settings.timelapse_enabled:
                logger.info(f"ℹ️ 訂單 {order_id} 全域 TIMELAPSE_ENABLED=false，略過縮時抓取。")
            elif not driver or not driver.capabilities.supports_timelapse:
                logger.info(f"ℹ️ 訂單 {order_id} 對應機台未啟用或不支援縮時攝影，略過縮時抓取。")

        payload = _build_order_payload(order)
        if timelapse_url:
            payload["timelapse_url"] = timelapse_url

        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f"{base_url}/send/order-completed",
                headers=_mailer_headers(),
                json=payload,
            )

        if resp.status_code >= 400:
            err = f"HTTP {resp.status_code}: {resp.text[:200]}"
            _record_notification_state(order_id, "order_completed", {"sent": False, "last_attempt_at": now_iso, "error": err})
            logger.warning(f"⚠️ 訂單 {order_id} 完工通知信寄送失敗: {err}")
            return {"success": False, "error": err}

        data = resp.json()
        _record_notification_state(
            order_id,
            "order_completed",
            {
                "sent": True,
                "sent_at": now_iso,
                "provider": data.get("provider", ""),
                "message_id": data.get("message_id", ""),
                "has_timelapse": bool(timelapse_url),
                "timelapse_url": timelapse_url,
                "timelapse_key": timelapse_key,
                "timelapse_remote_path": remote_path or "",
            },
        )
        if driver and remote_path and timelapse_url and settings.timelapse_delete_after_send:
            await driver.delete_timelapse(remote_path)

        logger.info(
            f"📧 已寄出完工通知信: {order_id} (provider={data.get('provider')}, has_timelapse={bool(timelapse_url)})"
        )
        return {"success": True, **data}
    except Exception as e:
        err = str(e)[:200]
        _record_notification_state(order_id, "order_completed", {"sent": False, "last_attempt_at": now_iso, "error": err})
        logger.warning(f"⚠️ 訂單 {order_id} 完工通知信連線異常: {e}")
        return {"success": False, "error": err}
    finally:
        _inflight.discard(key)


async def send_order_shipped_email(order_id: str, *, force: bool = False) -> dict[str, Any]:
    """呼叫 mailer 微服務寄送「作品已出貨」通知信（含物流單號與專屬訂單連結）。"""
    base_url = _mailer_base_url()
    if not base_url:
        return _log_skip(order_id, "出貨通知信", "MAILER_URL not configured")

    order = order_store.get(order_id)
    if not order:
        return _log_skip(order_id, "出貨通知信", "order_not_found")

    existing_notif = (order.get("notifications") or {}).get("order_shipped") or {}
    if not force and existing_notif.get("sent"):
        return _log_skip(order_id, "出貨通知信", "already_sent")

    to_email = _extract_customer_email(order)
    if not to_email:
        return _log_skip(order_id, "出貨通知信", "missing_customer_email")

    key = (order_id, "order_shipped")
    if key in _inflight:
        return _log_skip(order_id, "出貨通知信", "in_flight")

    _inflight.add(key)
    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        payload = _build_order_payload(order)
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f"{base_url}/send/order-shipped",
                headers=_mailer_headers(),
                json=payload,
            )
        if resp.status_code >= 400:
            err = f"HTTP {resp.status_code}: {resp.text[:200]}"
            _record_notification_state(order_id, "order_shipped", {"sent": False, "last_attempt_at": now_iso, "error": err})
            logger.warning(f"⚠️ 訂單 {order_id} 出貨通知信寄送失敗: {err}")
            return {"success": False, "error": err}

        data = resp.json()
        _record_notification_state(
            order_id,
            "order_shipped",
            {
                "sent": True,
                "sent_at": now_iso,
                "provider": data.get("provider", ""),
                "message_id": data.get("message_id", ""),
                "tracking_number": str(order.get("tracking_number") or "").strip(),
            },
        )
        logger.info(f"📧 已寄出出貨通知信: {order_id} (provider={data.get('provider')})")
        return {"success": True, **data}
    except Exception as e:
        err = str(e)[:200]
        _record_notification_state(order_id, "order_shipped", {"sent": False, "last_attempt_at": now_iso, "error": err})
        logger.warning(f"⚠️ 訂單 {order_id} 出貨通知信連線異常: {e}")
        return {"success": False, "error": err}
    finally:
        _inflight.discard(key)


async def send_test_email(to_email: str) -> dict[str, Any]:
    """供管理後台發送測試信，驗證 mailer 微服務連線與發信驅動設定。"""
    base_url = _mailer_base_url()
    if not base_url:
        raise RuntimeError("尚未設定 MAILER_URL，請先啟用 Email 微服務。")
    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(
            f"{base_url}/send/test",
            headers=_mailer_headers(),
            json={
                "to_email": to_email.strip(),
                "brand_name": (settings.mailer_brand_name or "CloudPrint 3D").strip(),
            },
        )
    if resp.status_code >= 400:
        detail = resp.text[:250]
        try:
            detail = str(resp.json().get("detail") or detail)
        except Exception:
            pass
        raise RuntimeError(f"Email 微服務回傳錯誤 (HTTP {resp.status_code}): {detail}")
    return resp.json()


async def send_contact_inquiry_email(
    *,
    sender_name: str,
    sender_email: str,
    subject: str,
    message: str,
) -> tuple[bool, str]:
    """將「聯絡我們」表單內容轉發至 mailer 微服務寄送給工作室客服信箱。"""
    base_url = _mailer_base_url()
    if not base_url:
        return False, "尚未設定 MAILER_URL"
    to_email = _resolve_service_email()
    if not to_email:
        return False, "尚未設定客服收件信箱"

    brand_name = (settings.mailer_brand_name or "CloudPrint 3D").strip()
    payload = {
        "to_email": to_email,
        "sender_name": sender_name.strip(),
        "sender_email": sender_email.strip(),
        "subject": subject.strip(),
        "message": message.strip(),
        "brand_name": brand_name,
    }
    try:
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f"{base_url}/send/contact-inquiry",
                headers=_mailer_headers(),
                json=payload,
            )
        if resp.status_code >= 400:
            detail = resp.text[:200]
            try:
                detail = str(resp.json().get("detail") or detail)
            except Exception:
                pass
            err = f"Email 微服務回傳錯誤 (HTTP {resp.status_code}): {detail}"
            logger.warning(f"⚠️ 聯絡我們通知信寄送失敗: {err}")
            return False, err
        logger.info("📧 已寄出聯絡我們表單通知信")
        return True, ""
    except Exception as e:
        err = str(e)[:200]
        logger.warning(f"⚠️ 聯絡我們通知信連線異常: {e}")
        return False, err


async def send_order_feedback_email(order_id: str, feedback: dict[str, Any]) -> dict[str, Any]:
    """呼叫 mailer 微服務寄送「顧客成品回饋通知」給工作室客服信箱。"""
    base_url = _mailer_base_url()
    if not base_url:
        return _log_skip(order_id, "成品回饋通知信", "MAILER_URL not configured")
    to_email = _resolve_service_email()
    if not to_email:
        return _log_skip(order_id, "成品回饋通知信", "service_email not configured")

    order = order_store.get(order_id) or {}
    customer = order.get("customer") if isinstance(order.get("customer"), dict) else {}
    frontend_base = (settings.public_frontend_url or "").strip().rstrip("/")
    admin_url = f"{frontend_base}/admin" if frontend_base else ""

    payload = {
        "to_email": to_email,
        "order_id": str(order.get("external_order_id") or order_id),
        "customer_name": str(customer.get("name") or order.get("customer_name") or "貴賓"),
        "comment": str(feedback.get("comment") or ""),
        "tags": list(feedback.get("tags") or []),
        "brand_name": str(order.get("brand_name") or settings.mailer_brand_name or "CloudPrint 3D").strip(),
        "admin_url": admin_url,
    }
    try:
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f"{base_url}/send/order-feedback",
                headers=_mailer_headers(),
                json=payload,
            )
        if resp.status_code >= 400:
            err = f"HTTP {resp.status_code}: {resp.text[:200]}"
            logger.warning(f"⚠️ 訂單 {order_id} 成品回饋通知信寄送失敗: {err}")
            return {"success": False, "error": err}
        data = resp.json()
        logger.info(f"📧 已寄出成品回饋通知信: {order_id} (provider={data.get('provider')})")
        return {"success": True, **data}
    except Exception as e:
        err = str(e)[:200]
        logger.warning(f"⚠️ 訂單 {order_id} 成品回饋通知信連線異常: {e}")
        return {"success": False, "error": err}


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


def _schedule_email(order_id: str, label: str, coro_fn: Any) -> asyncio.Task[Any] | None:
    if not order_id:
        return None
    if not _mailer_base_url():
        logger.info(f"ℹ️ 未設定 MAILER_URL，略過排程{label} ({order_id})")
        return None
    return _schedule_coro(coro_fn(order_id))


def schedule_payment_info_email(order_id: str) -> asyncio.Task[Any] | None:
    """於背景排程寄送 ATM 虛擬帳號／超商代碼取號通知信（不阻塞綠界回呼回應）。"""
    return _schedule_email(order_id, "繳費取號通知信", send_payment_info_email)


async def send_admin_new_order_email(order_id: str, *, force: bool = False) -> dict[str, Any]:
    """寄送「新訂單已付款通知」給工作室客服信箱（獨立冪等紀錄 notifications.admin_new_order）。"""
    base_url = _mailer_base_url()
    if not base_url:
        return _log_skip(order_id, "管理員新訂單通知信", "MAILER_URL not configured")
    notif_cfg = runtime_config.get_notifications()
    if not force and not notif_cfg.get("admin_order_email_enabled", True):
        return _log_skip(order_id, "管理員新訂單通知信", "admin_order_email disabled")
    to_email = _resolve_service_email()
    if not to_email:
        return _log_skip(order_id, "管理員新訂單通知信", "service_email not configured")

    order = order_store.get(order_id)
    if not order:
        return _log_skip(order_id, "管理員新訂單通知信", "order not found")
    existing = (order.get("notifications") or {}).get("admin_new_order") or {}
    if existing.get("sent") and not force:
        return {"skipped": True, "reason": "already_sent"}

    key = (order_id, "admin_new_order")
    if key in _inflight:
        return {"skipped": True, "reason": "inflight"}

    payload = _build_order_payload(order)
    payload["to_email"] = to_email
    now_iso = datetime.now(timezone.utc).isoformat()
    _inflight.add(key)
    try:
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f"{base_url}/send/admin-new-order",
                headers=_mailer_headers(),
                json=payload,
            )
        if resp.status_code >= 400:
            err = f"HTTP {resp.status_code}: {resp.text[:200]}"
            _record_notification_state(order_id, "admin_new_order", {"sent": False, "last_attempt_at": now_iso, "error": err})
            logger.warning(f"⚠️ 訂單 {order_id} 管理員新訂單通知信寄送失敗: {err}")
            return {"success": False, "error": err}
        data = resp.json()
        _record_notification_state(
            order_id,
            "admin_new_order",
            {
                "sent": True,
                "sent_at": now_iso,
                "provider": data.get("provider", ""),
                "message_id": data.get("message_id", ""),
            },
        )
        logger.info(f"📧 已寄出管理員新訂單通知信: {order_id} (provider={data.get('provider')})")
        return {"success": True, **data}
    except Exception as e:
        err = str(e)[:200]
        _record_notification_state(order_id, "admin_new_order", {"sent": False, "last_attempt_at": now_iso, "error": err})
        logger.warning(f"⚠️ 訂單 {order_id} 管理員新訂單通知信連線異常: {e}")
        return {"success": False, "error": err}
    finally:
        _inflight.discard(key)


def schedule_order_confirmed_email(order_id: str) -> asyncio.Task[Any] | None:
    """於背景排程寄送顧客訂單確認信，並同步觸發管理員新訂單 Email 與 Telegram Bot 即時推播。"""
    order = order_store.get(order_id) if order_id else None
    if order:
        schedule_telegram_order_confirmed(order)
        if _mailer_base_url() and _resolve_service_email():
            _schedule_coro(send_admin_new_order_email(order_id))
    return _schedule_email(order_id, "訂單確認信", send_order_confirmed_email)


def schedule_order_printing_email(order_id: str) -> asyncio.Task[Any] | None:
    """於背景排程寄送開印通知信（不阻塞派工或手動標記回應）。"""
    return _schedule_email(order_id, "開印通知信", send_order_printing_email)


def schedule_order_completed_email(order_id: str) -> asyncio.Task[Any] | None:
    """於背景排程抓取縮時影片並寄送完工通知信，同時推播 Telegram 完工提醒。"""
    order = order_store.get(order_id) if order_id else None
    if order:
        schedule_telegram_order_completed(order)
    return _schedule_email(order_id, "完工通知信", send_order_completed_email)


def schedule_order_shipped_email(order_id: str) -> asyncio.Task[Any] | None:
    """於背景排程寄送已出貨通知信（含物流單號與訂單連結）。"""
    return _schedule_email(order_id, "出貨通知信", send_order_shipped_email)


def schedule_order_feedback_email(order_id: str, feedback: dict[str, Any]) -> asyncio.Task[Any] | None:
    """於背景排程寄送顧客成品回饋通知信（若未設定 MAILER_URL 或客服信箱則靜默略過）。"""
    if not order_id or not _mailer_base_url() or not _resolve_service_email():
        return None
    return _schedule_coro(send_order_feedback_email(order_id, feedback))
