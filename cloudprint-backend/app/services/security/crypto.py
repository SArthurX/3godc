"""
CloudPrint SaaS — Cryptography & Password Hashing Utilities
-----------------------------------------------------------
- 密碼雜湊：Argon2id (argon2-cffi)
- 租戶金流／機台金鑰加密落盤：Fernet (AES-128-CBC + HMAC-SHA256)
- 不透明權杖（Refresh Token / Order Token / Agent Token）：SHA-256 雜湊入庫
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from app.config import settings

logger = logging.getLogger(__name__)

_password_hasher = PasswordHasher(
    time_cost=2,
    memory_cost=65536,
    parallelism=2,
)

_DEV_FALLBACK_ENC_KEY: bytes | None = None


def hash_password(plain: str) -> str:
    if not plain or len(plain) < 8:
        raise ValueError("密碼長度至少需 8 個字元")
    return _password_hasher.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    if not plain or not hashed:
        return False
    try:
        return _password_hasher.verify(hashed, plain)
    except (VerifyMismatchError, InvalidHashError, Exception):
        return False


def hash_opaque_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_opaque_token(num_bytes: int = 32) -> str:
    return secrets.token_urlsafe(num_bytes)


def _resolve_fernet() -> Fernet:
    global _DEV_FALLBACK_ENC_KEY
    raw_key = (settings.secret_encryption_key or "").strip()
    if raw_key:
        digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))

    if settings.is_production:
        raise RuntimeError(
            "正式環境必須設定 SECRET_ENCRYPTION_KEY，才能安全加解密租戶金流與機台憑證。"
        )

    if _DEV_FALLBACK_ENC_KEY is None:
        logger.warning("⚠️ 未設定 SECRET_ENCRYPTION_KEY，開發環境改用行程臨時密鑰（重啟後舊加密資料無法還原）。")
        _DEV_FALLBACK_ENC_KEY = Fernet.generate_key()
    return Fernet(_DEV_FALLBACK_ENC_KEY)


def encrypt_secret_dict(data: dict[str, Any]) -> str:
    f = _resolve_fernet()
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return f.encrypt(raw).decode("ascii")


def decrypt_secret_dict(token_text: str | None) -> dict[str, Any]:
    if not token_text:
        return {}
    f = _resolve_fernet()
    try:
        raw = f.decrypt(token_text.encode("ascii"))
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except (InvalidToken, ValueError, TypeError) as e:
        logger.warning(f"⚠️ 解密租戶加密憑證失敗（可能金鑰已更換）: {e}")
        return {}


def mask_secret_value(val: str | None) -> str:
    clean = str(val or "").strip()
    if not clean:
        return ""
    if len(clean) <= 4:
        return "••••"
    return f"••••{clean[-4:]}"
