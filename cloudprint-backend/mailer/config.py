"""
CloudPrint Mailer — 環境設定、輸入消毒與內網 Bearer 認證
"""

from __future__ import annotations

from dataclasses import dataclass
import os
import re
import secrets

from fastapi import Header, HTTPException, status

_EMAIL_RE = re.compile(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[^@\s<>\"']+$")


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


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


def sanitize_http_url(raw: str) -> str:
    clean = (raw or "").strip()
    if clean.startswith("https://") or clean.startswith("http://"):
        return clean
    return ""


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
