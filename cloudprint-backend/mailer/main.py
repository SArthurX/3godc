"""
CloudPrint Mailer Microservice
------------------------------
獨立的郵件通知與縮時攝影壓縮微服務：
1. 支援三種可插拔發信驅動：
   - resend : Resend HTTPS API（推薦，避免雲端主機封鎖 SMTP Port 25/587）
   - smtp   : 通用 SMTP（支援 Gmail 應用程式密碼、企業信箱、自架郵件伺服器）
   - mock   : 開發測試模式（僅記錄 log，不實際發信）
2. 支援列印完工縮時影片 (.mp4) 自動壓縮：
   - 超過附件容量上限（預設 8MB）時自動以 ffmpeg 計算位元率並轉檔為相容性最高的 H.264 MP4
   - 寄送完成後於 finally 立即清除暫存影片，不額外佔用磁碟或雲端儲存空間
3. 採用與 OrcaSlicer 微服務一致之 Bearer Token (`MAILER_API_KEY`) 內網認證機制，
   正式機與測試站可透過 cloudprint-edge 共用同一容器。
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr
import html
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import smtplib
from typing import Any
import uuid

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile, status
import httpx
from pydantic import BaseModel, Field, ValidationError

# 獨立執行時嘗試讀取同目錄 .env 與 .env.mailer（Docker 模式則由 env_file 注入）
_BASE_DIR = Path(__file__).resolve().parent
load_dotenv(_BASE_DIR / ".env", override=False)
load_dotenv(_BASE_DIR / ".env.mailer", override=False)

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s")
logger = logging.getLogger("cloudprint-mailer")

_ENABLE_DOCS = os.getenv("ENABLE_DOCS", "").lower() == "true"
app = FastAPI(
    title="CloudPrint Mailer Microservice",
    version="1.0.0",
    docs_url="/docs" if _ENABLE_DOCS else None,
    redoc_url=None,
    openapi_url="/openapi.json" if _ENABLE_DOCS else None,
)

JOBS_DIR = Path(os.getenv("MAILER_JOBS_DIR", "/tmp/mailer_jobs"))
JOBS_DIR.mkdir(parents=True, exist_ok=True)

_EMAIL_RE = re.compile(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[^@\s<>\"']+$")
_SAFE_FILENAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_encode_semaphore = asyncio.Semaphore(max(1, int(os.getenv("MAX_CONCURRENT_ENCODES", "2"))))


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_float(name: str, default: float, lo: float, hi: float) -> float:
    try:
        val = float(os.getenv(name, str(default)).strip())
        return max(lo, min(hi, val))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        val = int(os.getenv(name, str(default)).strip())
        return max(lo, min(hi, val))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class MailerConfig:
    api_key: str
    provider: str
    from_name: str
    from_email: str
    reply_to: str
    resend_api_key: str
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    smtp_use_tls: bool
    smtp_use_ssl: bool
    max_attachment_mb: float
    max_upload_mb: float
    encode_timeout_sec: float

    @property
    def max_attachment_bytes(self) -> int:
        return int(self.max_attachment_mb * 1024 * 1024)

    @property
    def max_upload_bytes(self) -> int:
        return int(self.max_upload_mb * 1024 * 1024)

    @property
    def provider_configured(self) -> bool:
        if self.provider == "mock":
            return True
        if self.provider == "resend":
            return bool(self.resend_api_key and self.from_email)
        if self.provider == "smtp":
            return bool(self.smtp_host and self.from_email)
        return False


def get_config() -> MailerConfig:
    provider = (os.getenv("MAILER_PROVIDER", "mock") or "mock").strip().lower()
    if provider not in ("resend", "smtp", "mock"):
        provider = "mock"
    smtp_port = _env_int("SMTP_PORT", 587, 1, 65535)
    return MailerConfig(
        api_key=os.getenv("MAILER_API_KEY", "").strip(),
        provider=provider,
        from_name=(os.getenv("MAILER_FROM_NAME", "CloudPrint 3D") or "CloudPrint 3D").strip(),
        from_email=os.getenv("MAILER_FROM_EMAIL", "").strip(),
        reply_to=os.getenv("MAILER_REPLY_TO", "").strip(),
        resend_api_key=os.getenv("RESEND_API_KEY", "").strip(),
        smtp_host=os.getenv("SMTP_HOST", "").strip(),
        smtp_port=smtp_port,
        smtp_user=os.getenv("SMTP_USER", "").strip(),
        smtp_password=os.getenv("SMTP_PASSWORD", "").strip(),
        smtp_use_tls=_env_bool("SMTP_USE_TLS", default=(smtp_port != 465)),
        smtp_use_ssl=_env_bool("SMTP_USE_SSL", default=(smtp_port == 465)),
        max_attachment_mb=_env_float("MAILER_MAX_ATTACHMENT_MB", 8.0, 1.0, 24.0),
        max_upload_mb=_env_float("MAILER_MAX_UPLOAD_MB", 100.0, 5.0, 250.0),
        encode_timeout_sec=_env_float("MAILER_ENCODE_TIMEOUT_SEC", 120.0, 15.0, 600.0),
    )


def mask_email(email: str) -> str:
    if "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    if len(local) <= 2:
        return f"{local[0]}*@{domain}" if local else f"*@{domain}"
    return f"{local[0]}***{local[-1]}@{domain}"


def validate_email_address(raw: str) -> str:
    clean = (raw or "").strip()
    if not clean or "\r" in clean or "\n" in clean or len(clean) > 254:
        raise ValueError("無效的電子郵件地址")
    if not _EMAIL_RE.fullmatch(clean):
        raise ValueError("電子郵件格式不正確")
    return clean


def sanitize_header_text(raw: str, max_len: int = 160) -> str:
    return re.sub(r"[\r\n]+", " ", (raw or "").strip())[:max_len]


def sanitize_tracking_url(raw: str) -> str:
    clean = (raw or "").strip()
    if clean.startswith("https://") or clean.startswith("http://"):
        return clean
    return ""


def sanitize_attachment_filename(raw: str | None, fallback_order_id: str) -> str:
    base = Path(raw or "").name
    clean = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    if not clean:
        safe_oid = _SAFE_FILENAME_RE.sub("_", fallback_order_id or "print").strip("._") or "print"
        clean = f"timelapse_{safe_oid}.mp4"
    if not clean.lower().endswith(".mp4"):
        clean = f"{clean}.mp4"
    return clean[:120]


def verify_mailer_auth(authorization: str | None = Header(None)) -> None:
    """強制要求設定並驗證 MAILER_API_KEY Bearer Token，防止未授權濫發郵件。"""
    cfg = get_config()
    if not cfg.api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="服務尚未設定 MAILER_API_KEY，拒絕未保護存取",
        )
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="缺少授權憑證 (Authorization: Bearer <key>)",
        )
    parts = authorization.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="授權格式錯誤，必須為 Bearer <token>",
        )
    if not secrets.compare_digest(parts[1].encode("utf-8"), cfg.api_key.encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="無效的 MAILER_API_KEY",
        )


# ── Request / Response Models ─────────────────────────────────────────


class OrderEmailPayload(BaseModel):
    order_id: str = Field(..., min_length=1, max_length=64)
    to_email: str = Field(..., min_length=3, max_length=254)
    customer_name: str = Field(default="貴賓", max_length=64)
    brand_name: str = Field(default="", max_length=80)
    contact_email: str = Field(default="", max_length=128)
    tracking_url: str = Field(default="", max_length=512)
    queue_position: int | None = Field(default=None, ge=0, le=99999)
    weight_g: float | None = Field(default=None, ge=0)
    material_cost: int | None = Field(default=None, ge=0)
    shipping_cost: int | None = Field(default=None, ge=0)
    discount: int = Field(default=0, ge=0)
    total_price: int | None = Field(default=None, ge=0)
    shipping_method: str = Field(default="7-ELEVEN 店到店門市取貨", max_length=128)
    store_name: str = Field(default="", max_length=128)
    store_id: str = Field(default="", max_length=32)
    store_address: str = Field(default="", max_length=256)
    payment_label: str = Field(default="已確認付款", max_length=64)
    finished_at: str = Field(default="", max_length=64)


class TestEmailRequest(BaseModel):
    to_email: str = Field(..., min_length=3, max_length=254)
    brand_name: str = Field(default="", max_length=80)


@dataclass
class EmailAttachment:
    filename: str
    content: bytes
    content_type: str = "video/mp4"


# ── Email Template Renderer ───────────────────────────────────────────


def _render_shell(
    *,
    brand_name: str,
    eyebrow: str,
    title: str,
    intro: str,
    body_html: str,
    cta_url: str,
    cta_label: str,
    contact_email: str,
) -> str:
    safe_brand = html.escape(brand_name)
    safe_eyebrow = html.escape(eyebrow)
    safe_title = html.escape(title)
    safe_intro = html.escape(intro)
    safe_contact = html.escape(contact_email)
    cta_block = ""
    if cta_url:
        safe_url = html.escape(cta_url, quote=True)
        safe_cta = html.escape(cta_label)
        cta_block = f"""
        <div style="margin:28px 0 8px 0;text-align:center;">
          <a href="{safe_url}" target="_blank" rel="noopener noreferrer"
             style="display:inline-block;background:#C4714A;color:#FAF7F2;text-decoration:none;
                    padding:12px 28px;border-radius:6px;font-size:14px;font-weight:600;
                    letter-spacing:0.06em;">{safe_cta}</a>
        </div>
        <p style="margin:10px 0 0 0;font-size:12px;color:#8A7E74;text-align:center;word-break:break-all;">
          若按鈕無法點擊，請複製連結開啟：<br/>
          <a href="{safe_url}" style="color:#A65D3B;">{safe_url}</a>
        </p>
        """
    footer_contact = (
        f'如有任何疑問，請聯絡客服信箱：<a href="mailto:{safe_contact}" style="color:#A65D3B;">{safe_contact}</a>'
        if safe_contact
        else "此信件由系統自動發送，請勿直接回覆。"
    )
    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title}</title>
</head>
<body style="margin:0;padding:0;background-color:#FAF7F2;color:#2C2623;font-family:-apple-system,BlinkMacSystemFont,'Noto Sans TC','PingFang TC','Microsoft JhengHei',sans-serif;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#FAF7F2;padding:28px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:580px;background:#FFFFFF;border:1px solid #E5DDD2;border-radius:10px;overflow:hidden;">
          <tr>
            <td style="background:#F3EDE2;padding:22px 28px;border-bottom:1px solid #E5DDD2;">
              <div style="font-size:11px;letter-spacing:0.18em;text-transform:uppercase;color:#A65D3B;font-weight:600;">{safe_eyebrow}</div>
              <div style="font-size:20px;font-weight:700;color:#2C2623;margin-top:6px;">{safe_brand}</div>
            </td>
          </tr>
          <tr>
            <td style="padding:28px;">
              <h1 style="margin:0 0 12px 0;font-size:20px;line-height:1.4;color:#2C2623;">{safe_title}</h1>
              <p style="margin:0 0 20px 0;font-size:14px;line-height:1.75;color:#524943;">{safe_intro}</p>
              {body_html}
              {cta_block}
            </td>
          </tr>
          <tr>
            <td style="background:#FAF7F2;padding:18px 28px;border-top:1px solid #E5DDD2;font-size:12px;line-height:1.6;color:#8A7E74;text-align:center;">
              {footer_contact}<br/>
              &copy; {safe_brand}
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def _info_row(label: str, value: str) -> str:
    return (
        '<tr>'
        f'<td style="padding:8px 0;font-size:13px;color:#7A6F67;width:116px;vertical-align:top;">{html.escape(label)}</td>'
        f'<td style="padding:8px 0;font-size:13px;color:#2C2623;font-weight:500;">{html.escape(value)}</td>'
        '</tr>'
    )


def render_order_confirmed_email(payload: OrderEmailPayload, cfg: MailerConfig) -> tuple[str, str, str]:
    brand = sanitize_header_text(payload.brand_name or cfg.from_name or "CloudPrint 3D", 80)
    oid = sanitize_header_text(payload.order_id, 64)
    customer_name = (payload.customer_name or "貴賓").strip()
    tracking_url = sanitize_tracking_url(payload.tracking_url)
    contact = (payload.contact_email or cfg.reply_to or "").strip()

    rows = [_info_row("訂單編號", oid), _info_row("訂單狀態", "已確認，排入列印佇列")]
    if payload.queue_position is not None and payload.queue_position > 0:
        rows.append(_info_row("目前排隊順位", f"第 {payload.queue_position} 位"))
    if payload.weight_g is not None and payload.weight_g > 0:
        rows.append(_info_row("預估耗材克重", f"{round(payload.weight_g, 1)} g"))
    if payload.total_price is not None:
        price_note = f"NT$ {payload.total_price:,}"
        if payload.discount > 0:
            price_note += f"（已折抵 NT$ {payload.discount:,}）"
        rows.append(_info_row("訂單金額", price_note))

    store_display = payload.store_name.strip()
    if payload.store_id.strip():
        store_display = f"{store_display}（店號 {payload.store_id.strip()}）" if store_display else f"店號 {payload.store_id.strip()}"
    if store_display:
        rows.append(_info_row("取件門市", store_display))
    if payload.store_address.strip():
        rows.append(_info_row("門市地址", payload.store_address.strip()))

    body_html = (
        '<div style="background:#FAF7F2;border:1px solid #E5DDD2;border-radius:8px;padding:14px 18px;">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0">'
        + "".join(rows)
        + "</table></div>"
    )

    subject = sanitize_header_text(f"【{brand}】訂單已確認並排入列印佇列 — #{oid}")
    html_body = _render_shell(
        brand_name=brand,
        eyebrow="ORDER CONFIRMED",
        title=f"{customer_name} 您好，我們已收到您的列印訂單",
        intro="您的訂單已完成確認並正式排入 3D 列印佇列。開印後您可透過專屬追蹤連結即時掌握進度與觀看機台畫面，列印完成時我們也會再次寄信通知您。",
        body_html=body_html,
        cta_url=tracking_url,
        cta_label="查看訂單進度與即時監控",
        contact_email=contact,
    )

    text_lines = [
        f"【{brand}】訂單已確認並排入列印佇列",
        "",
        f"{customer_name} 您好，我們已收到您的 3D 列印訂單並排入佇列：",
        f"- 訂單編號：{oid}",
        f"- 訂單狀態：已確認（{payload.payment_label}）",
    ]
    if payload.queue_position:
        text_lines.append(f"- 排隊順位：第 {payload.queue_position} 位")
    if payload.total_price is not None:
        text_lines.append(f"- 訂單金額：NT$ {payload.total_price:,}")
    if store_display:
        text_lines.append(f"- 取件門市：{store_display}")
    if tracking_url:
        text_lines.extend(["", f"專屬訂單追蹤連結：{tracking_url}"])
    if contact:
        text_lines.extend(["", f"客服信箱：{contact}"])
    return subject, html_body, "\n".join(text_lines)


def render_order_completed_email(
    payload: OrderEmailPayload,
    cfg: MailerConfig,
    *,
    timelapse_attached: bool,
    timelapse_note: str = "",
) -> tuple[str, str, str]:
    brand = sanitize_header_text(payload.brand_name or cfg.from_name or "CloudPrint 3D", 80)
    oid = sanitize_header_text(payload.order_id, 64)
    customer_name = (payload.customer_name or "貴賓").strip()
    tracking_url = sanitize_tracking_url(payload.tracking_url)
    contact = (payload.contact_email or cfg.reply_to or "").strip()

    rows = [_info_row("訂單編號", oid), _info_row("列印狀態", "列印完成，準備品檢與出貨")]
    store_display = payload.store_name.strip()
    if payload.store_id.strip():
        store_display = f"{store_display}（店號 {payload.store_id.strip()}）" if store_display else f"店號 {payload.store_id.strip()}"
    if store_display:
        rows.append(_info_row("取件門市", store_display))
    if payload.total_price is not None:
        rows.append(_info_row("訂單金額", f"NT$ {payload.total_price:,}"))

    notice_html = ""
    if timelapse_attached:
        notice_html = (
            '<div style="margin-top:16px;padding:14px 16px;background:#F3EDE2;border-left:3px solid #C4714A;border-radius:4px;font-size:13px;line-height:1.7;color:#3D3530;">'
            '<strong>🎬 專屬縮時攝影已隨信附上</strong><br/>'
            '我們已將本次作品的 3D 列印縮時影片 (.mp4) 壓縮附於本信件附件中，歡迎下載保存與分享！'
            "</div>"
        )
    elif timelapse_note:
        notice_html = (
            '<div style="margin-top:16px;padding:12px 16px;background:#FAF7F2;border:1px solid #E5DDD2;border-radius:6px;font-size:12px;line-height:1.6;color:#7A6F67;">'
            f"{html.escape(timelapse_note)}"
            "</div>"
        )

    body_html = (
        '<div style="background:#FAF7F2;border:1px solid #E5DDD2;border-radius:8px;padding:14px 18px;">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0">'
        + "".join(rows)
        + "</table></div>"
        + notice_html
    )

    subject = sanitize_header_text(f"【{brand}】您的 3D 列印作品已完成！— #{oid}")
    html_body = _render_shell(
        brand_name=brand,
        eyebrow="PRINT COMPLETED",
        title=f"{customer_name} 您好，您的 3D 列印作品已完成！",
        intro="您的模型已順利完成列印並冷卻脫模中。我們將盡快進行外觀品檢與妥善包裝，寄出至您指定的取件門市。",
        body_html=body_html,
        cta_url=tracking_url,
        cta_label="查看訂單詳情",
        contact_email=contact,
    )

    text_lines = [
        f"【{brand}】您的 3D 列印作品已完成！",
        "",
        f"{customer_name} 您好，訂單 #{oid} 的 3D 列印已完成，我們將盡快完成品檢包裝並寄出。",
    ]
    if store_display:
        text_lines.append(f"- 取件門市：{store_display}")
    if timelapse_attached:
        text_lines.append("- 縮時攝影：已隨信附上 .mp4 影片附件，歡迎下載收藏！")
    if tracking_url:
        text_lines.extend(["", f"訂單追蹤連結：{tracking_url}"])
    if contact:
        text_lines.extend(["", f"客服信箱：{contact}"])
    return subject, html_body, "\n".join(text_lines)


def render_test_email(brand_name: str, cfg: MailerConfig) -> tuple[str, str, str]:
    brand = sanitize_header_text(brand_name or cfg.from_name or "CloudPrint 3D", 80)
    subject = sanitize_header_text(f"【{brand}】Email 微服務測試通知")
    body_html = (
        '<div style="background:#FAF7F2;border:1px solid #E5DDD2;border-radius:8px;padding:14px 18px;font-size:13px;line-height:1.7;color:#3D3530;">'
        f"發信驅動：<strong>{html.escape(cfg.provider)}</strong><br/>"
        f"縮時附件上限：<strong>{cfg.max_attachment_mb:g} MB</strong><br/>"
        f"ffmpeg 壓縮支援：<strong>{'已就緒' if shutil.which('ffmpeg') else '未安裝'}</strong>"
        "</div>"
    )
    html_body = _render_shell(
        brand_name=brand,
        eyebrow="MAILER TEST",
        title="郵件微服務連線測試成功",
        intro="這是一封由管理後台觸發的測試信件。如果您看到這封信，代表發信驅動與寄件設定已可正常運作。",
        body_html=body_html,
        cta_url="",
        cta_label="",
        contact_email=cfg.reply_to,
    )
    text_body = f"【{brand}】Email 微服務測試成功（provider={cfg.provider}, max_attachment_mb={cfg.max_attachment_mb:g}）。"
    return subject, html_body, text_body


# ── FFmpeg Timelapse Compression ──────────────────────────────────────


async def _probe_duration_sec(video_path: Path) -> float:
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return 15.0
    try:
        proc = await asyncio.create_subprocess_exec(
            ffprobe_bin,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(video_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15.0)
        if proc.returncode == 0:
            dur = float(stdout.decode("utf-8", errors="ignore").strip())
            if dur > 0.5:
                return dur
    except Exception as e:
        logger.warning(f"ffprobe 讀取影片長度失敗，將使用預設估算: {e}")
    return 15.0


async def _run_ffmpeg_pass(
    ffmpeg_bin: str,
    input_path: Path,
    output_path: Path,
    *,
    max_width: int,
    target_kbps: int,
    crf: int,
    timeout_sec: float,
) -> bool:
    cmd = [
        ffmpeg_bin,
        "-y",
        "-i",
        str(input_path),
        "-an",
        "-vf",
        f"scale='min({max_width},iw)':-2",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        str(crf),
        "-maxrate",
        f"{target_kbps}k",
        "-bufsize",
        f"{max(target_kbps * 2, 300)}k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        logger.warning(f"ffmpeg 壓縮逾時 ({timeout_sec}s)")
        return False
    if proc.returncode != 0:
        err_tail = stderr.decode("utf-8", errors="ignore").strip()[-300:]
        logger.warning(f"ffmpeg 壓縮失敗 (code {proc.returncode}): {err_tail}")
        return False
    return output_path.is_file() and output_path.stat().st_size > 0


async def prepare_timelapse_attachment(
    input_path: Path,
    work_dir: Path,
    filename: str,
    cfg: MailerConfig,
) -> tuple[EmailAttachment | None, bool, str]:
    """
    檢查縮時影片大小，若超過 max_attachment_bytes 則自動以 ffmpeg 壓縮。
    回傳: (attachment_or_none, was_compressed, skip_reason)
    """
    orig_size = input_path.stat().st_size
    max_bytes = cfg.max_attachment_bytes
    if orig_size <= 0:
        return None, False, "縮時檔案內容為空"

    if orig_size <= max_bytes:
        return EmailAttachment(filename=filename, content=input_path.read_bytes()), False, ""

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return (
            None,
            False,
            f"縮時影片 ({orig_size / 1024 / 1024:.1f} MB) 超過郵件附件上限 {cfg.max_attachment_mb:g} MB，且系統未安裝 ffmpeg 無法自動壓縮。",
        )

    duration_sec = await _probe_duration_sec(input_path)
    # 預留 14% 封裝與 Base64/安全緩衝，確保壓縮後穩穩落於 max_bytes 以下
    pass1_kbps = max(180, min(4000, int((max_bytes * 0.86 * 8) / duration_sec / 1000)))
    out1 = work_dir / "compressed_p1.mp4"

    async with _encode_semaphore:
        ok1 = await _run_ffmpeg_pass(
            ffmpeg_bin,
            input_path,
            out1,
            max_width=1280,
            target_kbps=pass1_kbps,
            crf=26,
            timeout_sec=cfg.encode_timeout_sec,
        )
        if ok1 and out1.stat().st_size <= max_bytes:
            logger.info(
                f"🎬 縮時壓縮成功 (Pass 1): {orig_size / 1024 / 1024:.2f} MB -> {out1.stat().st_size / 1024 / 1024:.2f} MB"
            )
            return EmailAttachment(filename=filename, content=out1.read_bytes()), True, ""

        # Pass 2：降解析度至 854p 與更低碼率再壓一次
        pass2_kbps = max(120, min(1500, int(pass1_kbps * 0.65)))
        out2 = work_dir / "compressed_p2.mp4"
        ok2 = await _run_ffmpeg_pass(
            ffmpeg_bin,
            input_path,
            out2,
            max_width=854,
            target_kbps=pass2_kbps,
            crf=32,
            timeout_sec=cfg.encode_timeout_sec,
        )
        if ok2 and out2.stat().st_size <= max_bytes:
            logger.info(
                f"🎬 縮時壓縮成功 (Pass 2): {orig_size / 1024 / 1024:.2f} MB -> {out2.stat().st_size / 1024 / 1024:.2f} MB"
            )
            return EmailAttachment(filename=filename, content=out2.read_bytes()), True, ""

    return (
        None,
        True,
        f"縮時影片檔案過大，壓縮後仍超過郵件附件上限 ({cfg.max_attachment_mb:g} MB)，因此本次僅寄送文字完工通知。",
    )


# ── Email Providers (Resend / SMTP / Mock) ────────────────────────────


class PermanentDeliveryError(RuntimeError):
    """設定錯誤或 4xx 不可重試錯誤。"""


async def _send_via_resend(
    cfg: MailerConfig,
    *,
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    attachment: EmailAttachment | None = None,
) -> str:
    if not cfg.resend_api_key or not cfg.from_email:
        raise PermanentDeliveryError("Resend 驅動未設定 RESEND_API_KEY 或 MAILER_FROM_EMAIL")

    from_header = f"{sanitize_header_text(cfg.from_name, 80)} <{cfg.from_email}>" if cfg.from_name else cfg.from_email
    body: dict[str, Any] = {
        "from": from_header,
        "to": [to_email],
        "subject": subject,
        "html": html_body,
        "text": text_body,
    }
    if cfg.reply_to:
        body["reply_to"] = cfg.reply_to
    if attachment:
        body["attachments"] = [
            {
                "filename": attachment.filename,
                "content": base64.b64encode(attachment.content).decode("ascii"),
            }
        ]

    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {cfg.resend_api_key}",
                "Content-Type": "application/json",
            },
            json=body,
        )
    if 400 <= resp.status_code < 500 and resp.status_code != 429:
        raise PermanentDeliveryError(f"Resend 拒絕寄信 (HTTP {resp.status_code}): {resp.text[:250]}")
    if resp.status_code >= 400:
        raise RuntimeError(f"Resend 暫時性錯誤 (HTTP {resp.status_code}): {resp.text[:250]}")
    try:
        return str(resp.json().get("id") or "")
    except Exception:
        return ""


def _send_via_smtp_sync(
    cfg: MailerConfig,
    *,
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    attachment: EmailAttachment | None = None,
) -> str:
    if not cfg.smtp_host or not cfg.from_email:
        raise PermanentDeliveryError("SMTP 驅動未設定 SMTP_HOST 或 MAILER_FROM_EMAIL")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((sanitize_header_text(cfg.from_name, 80), cfg.from_email)) if cfg.from_name else cfg.from_email
    msg["To"] = to_email
    if cfg.reply_to:
        msg["Reply-To"] = cfg.reply_to

    msg.set_content(text_body, subtype="plain", charset="utf-8")
    msg.add_alternative(html_body, subtype="html", charset="utf-8")

    if attachment:
        maintype, subtype = (attachment.content_type.split("/", 1) + ["octet-stream"])[:2]
        msg.add_attachment(
            attachment.content,
            maintype=maintype,
            subtype=subtype,
            filename=attachment.filename,
        )

    try:
        if cfg.smtp_use_ssl:
            with smtplib.SMTP_SSL(cfg.smtp_host, cfg.smtp_port, timeout=30) as server:
                if cfg.smtp_user and cfg.smtp_password:
                    server.login(cfg.smtp_user, cfg.smtp_password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=30) as server:
                server.ehlo()
                if cfg.smtp_use_tls:
                    server.starttls()
                    server.ehlo()
                if cfg.smtp_user and cfg.smtp_password:
                    server.login(cfg.smtp_user, cfg.smtp_password)
                server.send_message(msg)
    except smtplib.SMTPAuthenticationError as e:
        raise PermanentDeliveryError(f"SMTP 驗證失敗，請檢查帳號與應用程式密碼: {e}") from e
    except smtplib.SMTPRecipientsRefused as e:
        raise PermanentDeliveryError(f"收件者地址被拒絕: {e}") from e

    return f"smtp-{uuid.uuid4().hex[:12]}"


async def dispatch_email(
    cfg: MailerConfig,
    *,
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    attachment: EmailAttachment | None = None,
) -> tuple[str, str]:
    """依目前 MAILER_PROVIDER 寄送郵件，並對暫時性錯誤自動重試最多 3 次。"""
    if cfg.provider == "mock":
        msg_id = f"mock-{uuid.uuid4().hex[:12]}"
        att_info = f", attachment={attachment.filename} ({len(attachment.content)} bytes)" if attachment else ""
        logger.info(f"📧 [MOCK] 寄信給 {mask_email(to_email)} | 主旨: {subject}{att_info}")
        return "mock", msg_id

    delays = (1.0, 3.0)
    last_err: Exception | None = None
    for attempt in range(len(delays) + 1):
        try:
            if cfg.provider == "resend":
                msg_id = await _send_via_resend(
                    cfg,
                    to_email=to_email,
                    subject=subject,
                    html_body=html_body,
                    text_body=text_body,
                    attachment=attachment,
                )
            elif cfg.provider == "smtp":
                msg_id = await asyncio.to_thread(
                    _send_via_smtp_sync,
                    cfg,
                    to_email=to_email,
                    subject=subject,
                    html_body=html_body,
                    text_body=text_body,
                    attachment=attachment,
                )
            else:
                raise PermanentDeliveryError(f"不支援的發信驅動: {cfg.provider}")

            att_info = f", attachment={attachment.filename} ({len(attachment.content)} bytes)" if attachment else ""
            logger.info(
                f"✅ [{cfg.provider.upper()}] 已寄信給 {mask_email(to_email)} | 主旨: {subject}{att_info} | id={msg_id}"
            )
            return cfg.provider, msg_id
        except PermanentDeliveryError:
            raise
        except Exception as e:
            last_err = e
            if attempt < len(delays):
                logger.warning(f"⚠️ [{cfg.provider}] 寄信失敗 (第 {attempt + 1} 次)，{delays[attempt]}s 後重試: {e}")
                await asyncio.sleep(delays[attempt])
            else:
                break

    raise RuntimeError(f"寄信重試多次仍失敗: {last_err}")


# ── FastAPI Routes ────────────────────────────────────────────────────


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
        "ffmpeg_available": bool(shutil.which("ffmpeg")),
        "max_attachment_mb": cfg.max_attachment_mb,
    }


@app.post("/send/order-confirmed", dependencies=[Depends(verify_mailer_auth)])
async def send_order_confirmed(payload: OrderEmailPayload):
    cfg = get_config()
    try:
        to_email = validate_email_address(payload.to_email)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))

    subject, html_body, text_body = render_order_confirmed_email(payload, cfg)
    try:
        provider, message_id = await dispatch_email(
            cfg,
            to_email=to_email,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
        )
    except PermanentDeliveryError as e:
        logger.error(f"❌ 訂單確認信寄送設定錯誤 ({payload.order_id}): {e}")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))
    except Exception as e:
        logger.error(f"❌ 訂單確認信寄送失敗 ({payload.order_id}): {e}")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))

    return {
        "success": True,
        "event": "order_confirmed",
        "order_id": payload.order_id,
        "provider": provider,
        "message_id": message_id,
    }


@app.post("/send/order-completed", dependencies=[Depends(verify_mailer_auth)])
async def send_order_completed(
    payload: str = Form(..., description="OrderEmailPayload JSON 字串"),
    timelapse: UploadFile | None = File(None, description="可選：列印縮時影片 (.mp4)，寄完立即刪除暫存檔"),
):
    cfg = get_config()
    try:
        raw_obj = json.loads(payload)
        parsed = OrderEmailPayload.model_validate(raw_obj)
        to_email = validate_email_address(parsed.to_email)
    except (json.JSONDecodeError, ValidationError, ValueError) as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"無效的郵件請求參數: {e}")

    work_dir = JOBS_DIR / uuid.uuid4().hex[:12]
    attachment: EmailAttachment | None = None
    was_compressed = False
    skip_reason = ""

    try:
        if timelapse is not None:
            work_dir.mkdir(parents=True, exist_ok=True)
            input_path = work_dir / "input.mp4"
            total_bytes = 0
            with open(input_path, "wb") as fp:
                while True:
                    chunk = await timelapse.read(1024 * 1024)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > cfg.max_upload_bytes:
                        raise HTTPException(
                            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                            detail=f"縮時影片超過接收上限 ({cfg.max_upload_mb:g} MB)",
                        )
                    fp.write(chunk)

            if total_bytes > 0:
                safe_name = sanitize_attachment_filename(timelapse.filename, parsed.order_id)
                attachment, was_compressed, skip_reason = await prepare_timelapse_attachment(
                    input_path, work_dir, safe_name, cfg
                )
                if skip_reason:
                    logger.warning(f"⚠️ 訂單 {parsed.order_id} 縮時附件略過: {skip_reason}")

        subject, html_body, text_body = render_order_completed_email(
            parsed,
            cfg,
            timelapse_attached=attachment is not None,
            timelapse_note=skip_reason,
        )
        try:
            provider, message_id = await dispatch_email(
                cfg,
                to_email=to_email,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
                attachment=attachment,
            )
        except PermanentDeliveryError as e:
            logger.error(f"❌ 完工通知信寄送設定錯誤 ({parsed.order_id}): {e}")
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))
        except Exception as e:
            logger.error(f"❌ 完工通知信寄送失敗 ({parsed.order_id}): {e}")
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(e))

        return {
            "success": True,
            "event": "order_completed",
            "order_id": parsed.order_id,
            "provider": provider,
            "message_id": message_id,
            "timelapse_attached": attachment is not None,
            "timelapse_compressed": was_compressed,
            "attachment_bytes": len(attachment.content) if attachment else 0,
            "attachment_skipped_reason": skip_reason or None,
        }
    finally:
        # 寄完立刻清除暫存影片與轉檔產物，絕不殘留佔用空間
        if work_dir.exists():
            shutil.rmtree(work_dir, ignore_errors=True)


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

