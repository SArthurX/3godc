"""
CloudPrint Mailer — 可插拔發信驅動（Resend / SMTP / Mock）與指數重試
"""

from __future__ import annotations

import asyncio
from email.message import EmailMessage
from email.utils import formataddr
import logging
import smtplib
import ssl
from typing import Any
import uuid

import httpx

from .config import MailerConfig, mask_email, sanitize_header_text

logger = logging.getLogger("cloudprint-mailer")


class PermanentDeliveryError(RuntimeError):
    """設定錯誤或 4xx 不可重試錯誤。"""


async def _send_via_resend(
    cfg: MailerConfig,
    *,
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    reply_to: str | None = None,
) -> str:
    if not cfg.resend_api_key or not cfg.from_email:
        raise PermanentDeliveryError("Resend 驅動未設定 RESEND_API_KEY 或 MAILER_FROM_EMAIL")

    from_header = (
        formataddr((sanitize_header_text(cfg.from_name, 80), cfg.from_email))
        if cfg.from_name
        else cfg.from_email
    )
    body: dict[str, Any] = {
        "from": from_header,
        "to": [to_email],
        "subject": subject,
        "html": html_body,
        "text": text_body,
    }
    effective_reply_to = (sanitize_header_text(reply_to, 254) if reply_to else "") or cfg.reply_to
    if effective_reply_to:
        body["reply_to"] = effective_reply_to

    async with httpx.AsyncClient(timeout=12.0) as client:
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
    reply_to: str | None = None,
) -> str:
    if not cfg.smtp_host or not cfg.from_email:
        raise PermanentDeliveryError("SMTP 驅動未設定 SMTP_HOST 或 MAILER_FROM_EMAIL")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = (
        formataddr((sanitize_header_text(cfg.from_name, 80), cfg.from_email))
        if cfg.from_name
        else cfg.from_email
    )
    msg["To"] = to_email
    effective_reply_to = (sanitize_header_text(reply_to, 254) if reply_to else "") or cfg.reply_to
    if effective_reply_to:
        msg["Reply-To"] = effective_reply_to

    msg.set_content(text_body, subtype="plain", charset="utf-8")
    msg.add_alternative(html_body, subtype="html", charset="utf-8")

    tls_context = ssl.create_default_context()
    try:
        if cfg.smtp_use_ssl:
            with smtplib.SMTP_SSL(cfg.smtp_host, cfg.smtp_port, timeout=12, context=tls_context) as server:
                if cfg.smtp_user and cfg.smtp_password:
                    server.login(cfg.smtp_user, cfg.smtp_password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=12) as server:
                server.ehlo()
                if cfg.smtp_use_tls:
                    server.starttls(context=tls_context)
                    server.ehlo()
                if cfg.smtp_user and cfg.smtp_password:
                    server.login(cfg.smtp_user, cfg.smtp_password)
                server.send_message(msg)
    except smtplib.SMTPAuthenticationError as e:
        raise PermanentDeliveryError(f"SMTP 驗證失敗，請檢查帳號與密碼: {e}") from e
    except smtplib.SMTPSenderRefused as e:
        raise PermanentDeliveryError(f"寄件者地址被 SMTP 伺服器拒絕: {e}") from e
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
    reply_to: str | None = None,
) -> tuple[str, str]:
    """依目前 MAILER_PROVIDER 寄送郵件，並對暫時性錯誤自動重試最多 3 次。"""
    if cfg.provider == "mock":
        msg_id = f"mock-{uuid.uuid4().hex[:12]}"
        logger.info(f"📧 [MOCK] 寄信給 {mask_email(to_email)} | 主旨: {subject}")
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
                    reply_to=reply_to,
                )
            elif cfg.provider == "smtp":
                msg_id = await asyncio.to_thread(
                    _send_via_smtp_sync,
                    cfg,
                    to_email=to_email,
                    subject=subject,
                    html_body=html_body,
                    text_body=text_body,
                    reply_to=reply_to,
                )
            else:
                raise PermanentDeliveryError(f"不支援的發信驅動: {cfg.provider}")

            logger.info(f"✅ [{cfg.provider.upper()}] 已寄信給 {mask_email(to_email)} | 主旨: {subject} | id={msg_id}")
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
