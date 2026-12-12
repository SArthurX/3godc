"""
CloudPrint SaaS — Google Auth & Shop Onboarding API (/api/v1/auth/*)
--------------------------------------------------------------------
全面採用 Google Identity Services (OIDC ID Token) 驗證使用者身分：
- 零密碼儲存、零重設密碼／驗證信維護負擔
- 既有店家點「使用 Google 繼續」一鍵進入後台
- 新使用者點完 Google 後進入 1 步開店引導（店名 + 賣場代號 /s/:slug）
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.base import get_db
from app.db.models import Printer, RefreshToken, SlicerProfile, Tenant, TenantMembership, User
from app.services.billing.plans import DEFAULT_PRICING_DEFAULTS, PLAN_ENTITLEMENTS, get_plan_entitlements
from app.services.security.auth import (
    REFRESH_COOKIE_NAME,
    TenantContext,
    clear_auth_cookies,
    create_access_token,
    create_onboarding_token,
    decode_onboarding_token,
    enforce_cookie_csrf,
    get_tenant_context,
    set_auth_cookies,
)
from app.services.security.crypto import generate_opaque_token, hash_opaque_token
from app.services.security.google_oauth import (
    GoogleAuthConfigError,
    GoogleAuthError,
    verify_google_id_token,
)
from app.services.security.rate_limit import get_client_ip, login_limiter, register_limiter

router = APIRouter()

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,48}$")
_RESERVED_SLUGS = frozenset({
    "admin",
    "dashboard",
    "api",
    "auth",
    "login",
    "register",
    "signup",
    "guide",
    "contact",
    "order",
    "orders",
    "checkout",
    "pricing",
    "plans",
    "docs",
    "health",
    "static",
    "assets",
    "s",
    "shop",
    "shops",
    "app",
    "www",
})


class GoogleSignInRequest(BaseModel):
    credential: str = Field(..., min_length=20, max_length=4096)


class OnboardingRequest(BaseModel):
    onboarding_token: str = Field(..., min_length=20, max_length=2048)
    shop_name: str = Field(..., min_length=2, max_length=120)
    shop_slug: str = Field(..., min_length=3, max_length=48)
    region: str = Field(default="TW", max_length=16)
    currency: str = Field(default="TWD", max_length=8)


def _suggest_slug(email: str) -> str:
    local = (email.split("@")[0] if "@" in email else email).lower()
    cleaned = re.sub(r"[^a-z0-9]+", "-", local).strip("-")
    if len(cleaned) < 3:
        cleaned = f"studio-{cleaned or '3d'}"
    if cleaned in _RESERVED_SLUGS:
        cleaned = f"{cleaned}-3d"
    return cleaned[:40]


def _serialize_session(user: User, tenant: Tenant, role: str) -> dict:
    return {
        "user": {
            "id": user.id,
            "email": user.email,
            "display_name": user.display_name,
            "avatar_url": user.avatar_url or "",
            "is_superadmin": user.is_superadmin,
        },
        "tenant": {
            "id": tenant.id,
            "slug": tenant.slug,
            "name": tenant.name,
            "region": tenant.region,
            "locale": tenant.locale,
            "currency": tenant.currency,
            "plan": tenant.plan,
            "shop_url": f"/s/{tenant.slug}",
        },
        "role": role,
        "entitlements": get_plan_entitlements(tenant.plan),
    }


async def _issue_session_cookies(
    db: AsyncSession,
    response: Response,
    *,
    user: User,
    tenant: Tenant,
    role: str,
    request: Request | None = None,
) -> None:
    access_token = create_access_token(user_id=user.id, tenant_id=tenant.id, role=role)
    raw_refresh = generate_opaque_token(32)
    expires_at = datetime.now(timezone.utc) + timedelta(days=max(1, int(settings.refresh_token_ttl_days or 30)))
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_opaque_token(raw_refresh),
            expires_at=expires_at,
        )
    )
    await db.commit()
    set_auth_cookies(response, access_token=access_token, refresh_token=raw_refresh, request=request)


@router.get("/config", summary="取得前端登入所需之公開 OAuth 設定")
async def get_auth_config():
    client_id = (settings.google_client_id or "").strip()
    return {
        "google_enabled": bool(client_id),
        "google_client_id": client_id,
    }


@router.post("/google", summary="使用 Google ID Token 登入或進入首次開店引導")
async def google_sign_in(
    req: GoogleSignInRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    login_limiter.check(f"google:{get_client_ip(request)}", detail="登入嘗試次數過多，請稍後再試。")
    try:
        identity = await verify_google_id_token(req.credential)
    except GoogleAuthConfigError as e:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e)) from e
    except GoogleAuthError as e:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(e)) from e

    # 先以 Google 唯一識別碼 google_sub 查找，再以已驗證信箱對齊既有帳號
    user = (
        await db.execute(select(User).where(User.google_sub == identity.sub))
    ).scalar_one_or_none()
    if user is None:
        user = (
            await db.execute(select(User).where(User.email == identity.email))
        ).scalar_one_or_none()

    if user is None:
        user = User(
            google_sub=identity.sub,
            email=identity.email,
            password_hash=None,
            display_name=identity.name,
            avatar_url=identity.picture,
            is_email_verified=True,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
    else:
        changed = False
        if user.google_sub != identity.sub:
            user.google_sub = identity.sub
            changed = True
        if identity.name and not user.display_name:
            user.display_name = identity.name
            changed = True
        if identity.picture and user.avatar_url != identity.picture:
            user.avatar_url = identity.picture
            changed = True
        if not user.is_email_verified:
            user.is_email_verified = True
            changed = True
        if changed:
            await db.commit()

    membership = (
        await db.execute(select(TenantMembership).where(TenantMembership.user_id == user.id))
    ).scalars().first()
    if membership:
        tenant = await db.get(Tenant, membership.tenant_id)
        if not tenant or not tenant.is_active:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="所屬商店已停用。")
        await _issue_session_cookies(db, response, user=user, tenant=tenant, role=membership.role, request=request)
        return {
            "success": True,
            "needs_onboarding": False,
            **_serialize_session(user, tenant, membership.role),
        }

    # 首次登入：簽發 15 分鐘開場憑證，請前端填寫商店名稱與網址代號
    onboarding_token = create_onboarding_token(user_id=user.id, email=user.email)
    return {
        "success": True,
        "needs_onboarding": True,
        "onboarding_token": onboarding_token,
        "profile": {
            "email": user.email,
            "display_name": user.display_name,
            "avatar_url": user.avatar_url or "",
            "suggested_slug": _suggest_slug(user.email),
        },
    }


@router.post("/onboarding", status_code=status.HTTP_201_CREATED, summary="Google 首次登入後建立專屬 3D 代印賣場")
async def complete_onboarding(
    req: OnboardingRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    register_limiter.check(f"onboard:{get_client_ip(request)}", detail="建立商店嘗試過於頻繁，請稍後再試。")
    payload = decode_onboarding_token(req.onboarding_token)
    user = await db.get(User, str(payload["sub"]))
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="帳號不存在，請重新使用 Google 登入。")

    existing_membership = (
        await db.execute(select(TenantMembership).where(TenantMembership.user_id == user.id))
    ).scalars().first()
    if existing_membership:
        tenant = await db.get(Tenant, existing_membership.tenant_id)
        if tenant and tenant.is_active:
            await _issue_session_cookies(
                db, response, user=user, tenant=tenant, role=existing_membership.role, request=request
            )
            return {"success": True, **_serialize_session(user, tenant, existing_membership.role)}

    slug = req.shop_slug.strip().lower()
    if not _SLUG_RE.fullmatch(slug) or slug in _RESERVED_SLUGS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="商店網址代號須為 3~48 碼小寫英數字或連字號，且不可使用系統保留字。",
        )

    existing_slug = (await db.execute(select(Tenant).where(Tenant.slug == slug))).scalar_one_or_none()
    if existing_slug:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="此商店網址代號已被使用，請換一個。")

    region = "GLOBAL" if req.region.strip().upper() == "GLOBAL" else "TW"
    locale = "en" if region == "GLOBAL" else "zh-TW"
    currency = req.currency.strip().upper()
    if currency not in ("TWD", "USD", "EUR", "JPY"):
        currency = "TWD" if region == "TW" else "USD"

    default_shipping = (
        [{"code": "cvs", "label": "7-ELEVEN 店到店取貨", "enabled": True}]
        if region == "TW"
        else [{"code": "flat_address", "label": "Standard Shipping", "enabled": True}]
    )

    tenant = Tenant(
        slug=slug,
        name=req.shop_name.strip()[:120],
        region=region,
        locale=locale,
        currency=currency,
        plan="free",
        slice_quota_monthly=0,
        branding_json={
            "tagline": "上傳 3D 模型，即時透明報價",
            "announcement": "",
            "contact_email": user.email,
            "contact_phone": "",
            "contact_hours": "",
            "contact_location": "",
        },
        pricing_defaults_json=dict(DEFAULT_PRICING_DEFAULTS),
        commerce_config_json={
            "payment_provider": "none",
            "logistics_provider": "mock",
            "ecpay_test_mode": True,
            "ecpay_payment_methods": "Credit",
        },
        shipping_methods_json=default_shipping,
    )
    db.add(tenant)
    await db.flush()

    membership = TenantMembership(tenant_id=tenant.id, user_id=user.id, role="owner")
    starter_profile = SlicerProfile(
        tenant_id=tenant.id,
        slug="pla-standard",
        display_name="PLA 標準霧面",
        machine_name="Standard FDM Printer",
        process_name="0.20mm Standard",
        filament_type="PLA",
        filament_name="PLA 霧面",
        filament_color="#D4C5B3",
        layer_height=0.2,
        infill_density="15%",
        nozzle_diameter=0.4,
        nozzle_target=205.0,
        bed_target=60.0,
        build_volume_json={"x": 220.0, "y": 220.0, "z": 240.0},
        is_public=True,
        is_default=True,
        sort_order=0,
    )
    starter_printer = Printer(
        tenant_id=tenant.id,
        code="printer-1",
        name="主機台 #1",
        driver_type="manual",
        artifact_format="gcode",
        capabilities_json={
            "supports_remote_dispatch": False,
            "supports_telemetry": False,
            "supports_camera": False,
            "supports_manual_status": True,
        },
        enabled=True,
        is_default=True,
    )
    db.add_all([membership, starter_profile, starter_printer])
    await _issue_session_cookies(db, response, user=user, tenant=tenant, role="owner", request=request)
    return {"success": True, **_serialize_session(user, tenant, "owner")}


@router.post("/refresh", summary="使用 Refresh Cookie 換發新的 Access Token")
async def refresh_session(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    enforce_cookie_csrf(request)
    raw_refresh = (request.cookies.get(REFRESH_COOKIE_NAME) or "").strip()
    if not raw_refresh:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="缺少更新憑證，請重新登入。")

    token_hash = hash_opaque_token(raw_refresh)
    rec = (
        await db.execute(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
    ).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if not rec or rec.revoked_at is not None or rec.expires_at.replace(tzinfo=timezone.utc) < now:
        clear_auth_cookies(response)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登入已失效，請重新登入。")

    user = await db.get(User, rec.user_id)
    if not user:
        clear_auth_cookies(response)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="帳號不存在。")

    membership = (
        await db.execute(select(TenantMembership).where(TenantMembership.user_id == user.id))
    ).scalars().first()
    tenant = await db.get(Tenant, membership.tenant_id) if membership else None
    if not membership or not tenant or not tenant.is_active:
        clear_auth_cookies(response)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="所屬商店無效。")

    rec.revoked_at = now
    await _issue_session_cookies(db, response, user=user, tenant=tenant, role=membership.role, request=request)
    return {"success": True, **_serialize_session(user, tenant, membership.role)}


@router.post("/logout", summary="登出並撤銷當前 Refresh Token")
async def logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    enforce_cookie_csrf(request)
    raw_refresh = (request.cookies.get(REFRESH_COOKIE_NAME) or "").strip()
    if raw_refresh:
        token_hash = hash_opaque_token(raw_refresh)
        rec = (
            await db.execute(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
        ).scalar_one_or_none()
        if rec and rec.revoked_at is None:
            rec.revoked_at = datetime.now(timezone.utc)
            await db.commit()
    clear_auth_cookies(response)
    return {"success": True}


@router.get("/me", summary="取得當前登入帳號、所屬商店與方案權限")
async def get_me(ctx: TenantContext = Depends(get_tenant_context)):
    return {
        "success": True,
        **_serialize_session(ctx.user, ctx.tenant, ctx.role),
        "available_plans": list(PLAN_ENTITLEMENTS.values()),
    }
