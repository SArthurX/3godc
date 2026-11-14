"""
CloudPrint Backend — 管理員雙軌驗證服務

支援兩種授權模式（任一通過即視為合法管理員）：
1. Authorization: Bearer <ADMIN_TOKEN>（常數時間比對，適用本地與 CLI / API 調用）
2. Cloudflare Zero Trust Access JWT（驗證 Cf-Access-Jwt-Assertion 簽章與 Audience，適用瀏覽器 /admin 單一登入）
"""

import logging
import secrets
from typing import Any

from fastapi import Header, HTTPException, status

from app.config import settings

logger = logging.getLogger(__name__)

_jwk_clients: dict[str, Any] = {}


def _normalize_team_domain(raw: str) -> str:
    domain = raw.strip().removeprefix("https://").removeprefix("http://").rstrip("/")
    if domain and "." not in domain:
        domain = f"{domain}.cloudflareaccess.com"
    return domain


def verify_admin_bearer(authorization: str | None) -> bool:
    """常數時間驗證 Authorization: Bearer <admin_token>。"""
    if not authorization or not settings.admin_token:
        return False
    parts = authorization.strip().split()
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return secrets.compare_digest(
            parts[1].encode("utf-8"), settings.admin_token.encode("utf-8")
        )
    return False


def verify_cf_access_jwt(token: str | None) -> dict[str, Any] | None:
    """
    驗證 Cloudflare Zero Trust Access 傳入之 Cf-Access-Jwt-Assertion。
    僅於明確設定 CF_ACCESS_TEAM_DOMAIN 與 CF_ACCESS_AUD 時啟用，並嚴格驗證 RS256 簽章與 AUD。
    """
    team_domain = _normalize_team_domain(settings.cf_access_team_domain)
    aud = settings.cf_access_aud.strip()
    if not token or not team_domain or not aud:
        return None

    try:
        import jwt
    except ImportError:
        logger.warning("⚠️ 未安裝 PyJWT，無法驗證 Cloudflare Zero Trust Access JWT，請改用 ADMIN_TOKEN。")
        return None

    certs_url = f"https://{team_domain}/cdn-cgi/access/certs"
    issuer = f"https://{team_domain}"
    try:
        client = _jwk_clients.get(certs_url)
        if client is None:
            client = jwt.PyJWKClient(certs_url, cache_jwk_set=True, lifespan=300)
            _jwk_clients[certs_url] = client

        signing_key = client.get_signing_key_from_jwt(token)
        decoded = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256", "ES256"],
            audience=aud,
            issuer=issuer,
        )
    except Exception as e:
        logger.warning(f"🚨 Cloudflare Access JWT 驗證失敗: {e}")
        return None

    allowed_raw = settings.cf_access_allowed_emails.strip()
    if allowed_raw:
        allowed = {e.strip().lower() for e in allowed_raw.split(",") if e.strip()}
        email = str(decoded.get("email") or "").strip().lower()
        if not email or email not in allowed:
            logger.warning(f"🚨 Cloudflare Access Email '{email}' 不在允許白名單內")
            return None

    return decoded


def verify_admin_access(
    authorization: str | None = None,
    cf_access_jwt: str | None = None,
) -> str | None:
    """驗證管理員請求，成功回傳身分標識字串，失敗回傳 None。"""
    if verify_admin_bearer(authorization):
        return "bearer:admin"

    claims = verify_cf_access_jwt(cf_access_jwt)
    if claims is not None:
        ident = claims.get("email") or claims.get("common_name") or claims.get("sub") or "cf-access"
        return f"cf_access:{ident}"

    return None


async def require_admin(
    authorization: str | None = Header(None, description="管理員 Bearer 憑證"),
    cf_access_jwt_assertion: str | None = Header(
        None,
        alias="Cf-Access-Jwt-Assertion",
        description="Cloudflare Zero Trust Access 簽章 JWT",
    ),
) -> str:
    """FastAPI 依賴注入：保護 /api/v1/admin/* 端點。"""
    identity = verify_admin_access(authorization, cf_access_jwt_assertion)
    if not identity:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="需要有效管理員憑證 (ADMIN_TOKEN) 或 Cloudflare Zero Trust Access 驗證。",
        )
    return identity

