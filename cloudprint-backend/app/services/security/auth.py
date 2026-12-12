"""
CloudPrint SaaS — Self-Contained JWT Cookie Authentication & Tenant RBAC
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import secrets
from typing import Any

from fastapi import Depends, HTTPException, Request, Response, status
import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.base import get_db
from app.db.models import Tenant, TenantMembership, User
from app.services.billing.plans import get_plan_entitlements

logger = logging.getLogger(__name__)

ACCESS_COOKIE_NAME = "cp_access"
REFRESH_COOKIE_NAME = "cp_refresh"
JWT_ALGORITHM = "HS256"

_DEV_FALLBACK_JWT_SECRET: str | None = None


def _get_jwt_secret() -> str:
    global _DEV_FALLBACK_JWT_SECRET
    raw = (settings.jwt_secret or "").strip()
    if raw:
        return raw
    if settings.is_production:
        raise RuntimeError("正式環境必須設定 JWT_SECRET，拒絕啟動不安全的認證服務。")
    if _DEV_FALLBACK_JWT_SECRET is None:
        logger.warning("⚠️ 未設定 JWT_SECRET，開發環境改用隨機臨時密鑰。")
        _DEV_FALLBACK_JWT_SECRET = secrets.token_urlsafe(48)
    return _DEV_FALLBACK_JWT_SECRET


def create_access_token(*, user_id: str, tenant_id: str, role: str) -> str:
    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=max(5, int(settings.access_token_ttl_minutes or 60)))
    payload = {
        "sub": user_id,
        "tid": tenant_id,
        "role": role,
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return jwt.encode(payload, _get_jwt_secret(), algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(token, _get_jwt_secret(), algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登入憑證已過期，請重新登入。",
        ) from e
    except jwt.InvalidTokenError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="無效的登入憑證。",
        ) from e
    if payload.get("type") != "access" or not payload.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登入憑證格式無效。",
        )
    return payload


def create_onboarding_token(*, user_id: str, email: str) -> str:
    """為首次透過 Google 登入、尚未建立商店的使用者簽發 15 分鐘一次性開場憑證。"""
    now = datetime.now(timezone.utc)
    exp = now + timedelta(minutes=15)
    payload = {
        "sub": user_id,
        "email": email,
        "type": "onboarding",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return jwt.encode(payload, _get_jwt_secret(), algorithm=JWT_ALGORITHM)


def decode_onboarding_token(token: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(token, _get_jwt_secret(), algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="開店驗證已逾時，請重新點擊 Google 登入。",
        ) from e
    except jwt.InvalidTokenError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="無效的開店驗證憑證，請重新登入。",
        ) from e
    if payload.get("type") != "onboarding" or not payload.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="開店驗證憑證格式無效。",
        )
    return payload


def set_auth_cookies(
    response: Response,
    *,
    access_token: str,
    refresh_token: str,
    request: Request | None = None,
) -> None:
    is_https = bool(
        request
        and (
            request.url.scheme == "https"
            or (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower() == "https"
        )
    )
    secure = settings.effective_cookie_secure or is_https
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=access_token,
        httponly=True,
        secure=secure,
        samesite="lax",
        max_age=max(300, int(settings.access_token_ttl_minutes or 60) * 60),
        path="/",
    )
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        secure=secure,
        samesite="lax",
        max_age=max(86400, int(settings.refresh_token_ttl_days or 30) * 86400),
        path="/api/v1/auth",
    )


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(key=ACCESS_COOKIE_NAME, path="/")
    response.delete_cookie(key=REFRESH_COOKIE_NAME, path="/api/v1/auth")


def enforce_cookie_csrf(request: Request) -> None:
    """Cookie 認證之狀態變更請求必須帶自訂防跨站標頭 (X-CloudPrint-Client: 1)，搭配 SameSite=Lax 雙重防禦 CSRF。"""
    if request.method.upper() in ("GET", "HEAD", "OPTIONS"):
        return
    auth_header = (request.headers.get("Authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        return
    if (request.headers.get("X-CloudPrint-Client") or "").strip() != "1":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="缺少安全請求標頭 (X-CloudPrint-Client)，已拒絕跨站請求。",
        )


def _extract_raw_access_token(request: Request) -> str:
    cookie_tok = (request.cookies.get(ACCESS_COOKIE_NAME) or "").strip()
    if cookie_tok:
        return cookie_tok
    auth_header = (request.headers.get("Authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return ""


@dataclass
class TenantContext:
    user: User
    tenant: Tenant
    membership: TenantMembership
    entitlements: dict[str, Any]

    @property
    def tenant_id(self) -> str:
        return self.tenant.id

    @property
    def role(self) -> str:
        return self.membership.role


async def get_tenant_context(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> TenantContext:
    raw_token = _extract_raw_access_token(request)
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="請先登入管理帳號。",
        )
    enforce_cookie_csrf(request)

    payload = decode_access_token(raw_token)
    user_id = str(payload["sub"])
    token_tid = str(payload.get("tid") or "")

    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="帳號不存在或已被停用。",
        )

    stmt = select(TenantMembership).where(TenantMembership.user_id == user.id)
    if token_tid:
        stmt = stmt.where(TenantMembership.tenant_id == token_tid)
    membership = (await db.execute(stmt)).scalars().first()
    if not membership:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="您沒有此商店的操作權限。",
        )

    tenant = await db.get(Tenant, membership.tenant_id)
    if not tenant or not tenant.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="此商店不存在或已停用。",
        )

    return TenantContext(
        user=user,
        tenant=tenant,
        membership=membership,
        entitlements=get_plan_entitlements(tenant.plan),
    )


def require_tenant_role(*allowed_roles: str):
    allowed = set(allowed_roles)

    async def _dep(ctx: TenantContext = Depends(get_tenant_context)) -> TenantContext:
        if ctx.user.is_superadmin:
            return ctx
        if allowed and ctx.role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"此操作需要 {', '.join(sorted(allowed))} 權限。",
            )
        return ctx

    return _dep
