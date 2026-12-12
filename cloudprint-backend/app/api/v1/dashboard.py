"""
CloudPrint SaaS — Multi-Tenant Owner Dashboard API (/api/v1/dashboard/*)
------------------------------------------------------------------------
所有操作嚴格鎖定於 ctx.tenant_id，確保租戶 A 絕無法存取或竄改租戶 B 的任何資源。
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from pathlib import Path
import re
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.base import get_db
from app.db.models import Coupon, Order, Printer, SliceJob, SlicerProfile
from app.services.billing.plans import (
    PLAN_ENTITLEMENTS,
    get_plan_entitlements,
    merge_pricing_defaults,
    normalize_plan,
)
from app.services.security.auth import TenantContext, get_tenant_context, require_tenant_role
from app.services.security.crypto import decrypt_secret_dict, encrypt_secret_dict, mask_secret_value
from app.services.slicing.profiles import MAX_PROFILE_UPLOAD_BYTES, SlicerProfileError, parse_3mf_profile_bytes

logger = logging.getLogger(__name__)
router = APIRouter()

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,62}$")
_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
_COUPON_RE = re.compile(r"^[A-Z0-9_-]{2,32}$")
TENANT_STORAGE_ROOT = Path("data/tenants")


def _tenant_profile_dir(tenant_id: str) -> Path:
    p = TENANT_STORAGE_ROOT / tenant_id / "profiles"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _serialize_profile(p: SlicerProfile) -> dict[str, Any]:
    return {
        "id": p.id,
        "slug": p.slug,
        "display_name": p.display_name,
        "has_3mf_file": bool(p.storage_key),
        "config_hash": p.config_hash,
        "machine_name": p.machine_name,
        "process_name": p.process_name,
        "filament_type": p.filament_type,
        "filament_name": p.filament_name,
        "filament_color": p.filament_color,
        "layer_height": p.layer_height,
        "infill_density": p.infill_density,
        "nozzle_diameter": p.nozzle_diameter,
        "nozzle_target": p.nozzle_target,
        "bed_target": p.bed_target,
        "build_volume": p.build_volume_json,
        "price_per_gram_override": p.price_per_gram_override,
        "price_per_hour_override": p.price_per_hour_override,
        "min_print_fee_override": p.min_print_fee_override,
        "is_public": p.is_public,
        "is_default": p.is_default,
        "sort_order": p.sort_order,
    }


def _serialize_printer(pr: Printer) -> dict[str, Any]:
    return {
        "id": pr.id,
        "code": pr.code,
        "name": pr.name,
        "driver_type": pr.driver_type,
        "artifact_format": pr.artifact_format,
        "is_online": pr.is_online,
        "last_seen_at": pr.last_seen_at.isoformat() if pr.last_seen_at else None,
        "capabilities": pr.capabilities_json,
        "telemetry": pr.telemetry_snapshot_json,
        "enabled": pr.enabled,
        "is_default": pr.is_default,
    }


def _serialize_order(o: Order) -> dict[str, Any]:
    return {
        "id": o.id,
        "order_number": o.order_number,
        "status": o.status,
        "payment_provider": o.payment_provider,
        "payment_status": o.payment_status,
        "merchant_trade_no": o.merchant_trade_no,
        "external_trade_no": o.external_trade_no,
        "payment_error": o.payment_error,
        "currency": o.currency,
        "subtotal": o.subtotal_minor,
        "shipping_cost": o.shipping_minor,
        "discount": o.discount_minor,
        "total_price": o.total_minor,
        "coupon_code": o.coupon_code,
        "customer": o.customer_json,
        "shipping": o.shipping_json,
        "pricing": o.pricing_snapshot_json,
        "printer_id": o.printer_id,
        "profile_id": o.profile_id,
        "slice_job_id": o.slice_job_id,
        "progress": o.progress,
        "started_at": o.started_at.isoformat() if o.started_at else None,
        "finished_at": o.finished_at.isoformat() if o.finished_at else None,
        "created_at": o.created_at.isoformat() if o.created_at else None,
    }


# ── Tenant Settings & Plan ──────────────────────────────────────────────


class TenantUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    region: str | None = Field(default=None, max_length=16)
    locale: str | None = Field(default=None, max_length=16)
    currency: str | None = Field(default=None, max_length=8)
    branding: dict[str, Any] | None = None
    pricing_defaults: dict[str, Any] | None = None
    commerce_config: dict[str, Any] | None = None
    commerce_secrets: dict[str, str] | None = None
    shipping_methods: list[dict[str, Any]] | None = None


class PlanSwitchRequest(BaseModel):
    plan: str = Field(..., description="free | pro | studio")


@router.get("/tenant", summary="取得當前商店設定、加密憑證狀態與方案配額")
async def get_dashboard_tenant(
    ctx: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    t = ctx.tenant
    secrets_map = decrypt_secret_dict(t.commerce_secrets_enc)

    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    used_orca_slices = (
        await db.execute(
            select(func.count(SliceJob.id)).where(
                SliceJob.tenant_id == t.id,
                SliceJob.quote_mode == "orca",
                SliceJob.created_at >= month_start,
            )
        )
    ).scalar_one()

    return {
        "success": True,
        "tenant": {
            "id": t.id,
            "slug": t.slug,
            "name": t.name,
            "custom_domain": t.custom_domain,
            "region": t.region,
            "locale": t.locale,
            "currency": t.currency,
            "plan": t.plan,
            "shop_url": f"/s/{t.slug}",
            "branding": t.branding_json,
            "pricing_defaults": merge_pricing_defaults(t.pricing_defaults_json),
            "commerce_config": t.commerce_config_json,
            "shipping_methods": t.shipping_methods_json,
            "secrets_status": {
                "ecpay_merchant_id": mask_secret_value(secrets_map.get("ecpay_merchant_id")),
                "ecpay_configured": bool(
                    secrets_map.get("ecpay_merchant_id")
                    and secrets_map.get("ecpay_hash_key")
                    and secrets_map.get("ecpay_hash_iv")
                ),
                "stripe_configured": bool(secrets_map.get("stripe_secret_key")),
            },
        },
        "entitlements": ctx.entitlements,
        "usage": {
            "orca_slices_this_month": int(used_orca_slices or 0),
            "slice_quota_monthly": ctx.entitlements["slice_quota_monthly"],
        },
        "available_plans": list(PLAN_ENTITLEMENTS.values()),
    }


@router.put("/tenant", summary="更新商店品牌、計價公式、配送與 BYOG 金流憑證")
async def update_dashboard_tenant(
    req: TenantUpdateRequest,
    ctx: TenantContext = Depends(require_tenant_role("owner")),
    db: AsyncSession = Depends(get_db),
):
    t = ctx.tenant
    if req.name is not None:
        t.name = req.name.strip()[:120]
    if req.region is not None and req.region.strip().upper() in ("TW", "GLOBAL"):
        t.region = req.region.strip().upper()
    if req.locale is not None and req.locale.strip() in ("zh-TW", "en"):
        t.locale = req.locale.strip()
    if req.currency is not None and req.currency.strip().upper() in ("TWD", "USD", "EUR", "JPY"):
        t.currency = req.currency.strip().upper()
    if req.branding is not None:
        merged_brand = dict(t.branding_json or {})
        for key in ("tagline", "announcement", "contact_email", "contact_phone", "contact_hours", "contact_location"):
            if key in req.branding:
                merged_brand[key] = str(req.branding[key] or "").strip()[:300]
        t.branding_json = merged_brand
    if req.pricing_defaults is not None:
        t.pricing_defaults_json = merge_pricing_defaults(req.pricing_defaults)
    if req.commerce_config is not None:
        cur_c = dict(t.commerce_config_json or {})
        prov = str(req.commerce_config.get("payment_provider", cur_c.get("payment_provider", "none"))).strip().lower()
        if prov not in ("none", "ecpay", "stripe"):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"不支援的金流商: {prov}")
        cur_c["payment_provider"] = prov
        if "ecpay_test_mode" in req.commerce_config:
            cur_c["ecpay_test_mode"] = bool(req.commerce_config["ecpay_test_mode"])
        if "ecpay_payment_methods" in req.commerce_config:
            cur_c["ecpay_payment_methods"] = str(req.commerce_config["ecpay_payment_methods"] or "Credit").strip()[:64]
        t.commerce_config_json = cur_c
    if req.commerce_secrets is not None:
        existing_secrets = decrypt_secret_dict(t.commerce_secrets_enc)
        allowed_secret_keys = (
            "ecpay_merchant_id",
            "ecpay_hash_key",
            "ecpay_hash_iv",
            "stripe_secret_key",
            "stripe_webhook_secret",
        )
        for k in allowed_secret_keys:
            if k in req.commerce_secrets:
                val = str(req.commerce_secrets[k] or "").strip()
                if val:
                    existing_secrets[k] = val
                else:
                    existing_secrets.pop(k, None)
        t.commerce_secrets_enc = encrypt_secret_dict(existing_secrets) if existing_secrets else None
    if req.shipping_methods is not None:
        t.shipping_methods_json = req.shipping_methods[:6]

    await db.commit()
    await db.refresh(t)
    return await get_dashboard_tenant(ctx=ctx, db=db)


@router.post("/plan", summary="切換租戶方案（開發測試或超管使用；正式版改由訂閱 Webhook 觸發）")
async def switch_tenant_plan(
    req: PlanSwitchRequest,
    ctx: TenantContext = Depends(require_tenant_role("owner")),
    db: AsyncSession = Depends(get_db),
):
    if settings.is_production and not ctx.user.is_superadmin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="正式環境請透過訂閱結帳流程升級方案。",
        )
    target_plan = normalize_plan(req.plan)
    ent = get_plan_entitlements(target_plan)
    ctx.tenant.plan = target_plan
    ctx.tenant.slice_quota_monthly = ent["slice_quota_monthly"]
    await db.commit()
    return {"success": True, "plan": target_plan, "entitlements": ent}


# ── Multi-Material Slicer Profiles ──────────────────────────────────────


class ManualProfileCreateRequest(BaseModel):
    slug: str = Field(..., min_length=2, max_length=62)
    display_name: str = Field(..., min_length=1, max_length=120)
    machine_name: str = Field(default="Standard FDM Printer", max_length=120)
    filament_type: str = Field(default="PLA", max_length=32)
    filament_name: str = Field(default="PLA 霧面", max_length=120)
    filament_color: str = Field(default="#D4C5B3", max_length=32)
    layer_height: float = Field(default=0.2, ge=0.06, le=0.6)
    infill_density: str = Field(default="15%", max_length=16)
    nozzle_diameter: float = Field(default=0.4, ge=0.2, le=1.2)
    build_volume: dict[str, float] = Field(default_factory=lambda: {"x": 220.0, "y": 220.0, "z": 240.0})
    price_per_gram_override: int | None = Field(default=None, ge=1, le=500)
    price_per_hour_override: int | None = Field(default=None, ge=0, le=500)
    min_print_fee_override: int | None = Field(default=None, ge=0, le=5000)
    is_public: bool = True
    is_default: bool = False


class ProfilePatchRequest(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    filament_color: str | None = Field(default=None, max_length=32)
    price_per_gram_override: int | None = Field(default=None, ge=1, le=500)
    price_per_hour_override: int | None = Field(default=None, ge=0, le=500)
    min_print_fee_override: int | None = Field(default=None, ge=0, le=5000)
    clear_price_overrides: bool = False
    is_public: bool | None = None
    is_default: bool | None = None
    sort_order: int | None = None


@router.get("/profiles", summary="列出商店所有材質與切片設定檔")
async def list_dashboard_profiles(
    ctx: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(SlicerProfile)
            .where(SlicerProfile.tenant_id == ctx.tenant_id)
            .order_by(SlicerProfile.is_default.desc(), SlicerProfile.sort_order.asc(), SlicerProfile.created_at.asc())
        )
    ).scalars().all()
    return {
        "success": True,
        "profiles": [_serialize_profile(p) for p in rows],
        "max_profiles": ctx.entitlements["max_profiles"],
    }


@router.post("/profiles/manual", status_code=status.HTTP_201_CREATED, summary="手動建立材質規格（免費版幾何估價適用）")
async def create_manual_profile(
    req: ManualProfileCreateRequest,
    ctx: TenantContext = Depends(require_tenant_role("owner", "operator")),
    db: AsyncSession = Depends(get_db),
):
    slug = req.slug.strip().lower()
    if not _SLUG_RE.fullmatch(slug):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="材質代號格式不合法。")

    count = (
        await db.execute(select(func.count(SlicerProfile.id)).where(SlicerProfile.tenant_id == ctx.tenant_id))
    ).scalar_one()
    if count >= ctx.entitlements["max_profiles"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"目前方案最多可建立 {ctx.entitlements['max_profiles']} 組材質設定檔，請升級方案。",
        )

    dup = (
        await db.execute(
            select(SlicerProfile).where(SlicerProfile.tenant_id == ctx.tenant_id, SlicerProfile.slug == slug)
        )
    ).scalar_one_or_none()
    if dup:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"材質代號 '{slug}' 已存在。")

    if req.is_default:
        existing = (
            await db.execute(select(SlicerProfile).where(SlicerProfile.tenant_id == ctx.tenant_id))
        ).scalars().all()
        for item in existing:
            item.is_default = False

    prof = SlicerProfile(
        tenant_id=ctx.tenant_id,
        slug=slug,
        display_name=req.display_name.strip(),
        machine_name=req.machine_name.strip(),
        filament_type=req.filament_type.strip().upper(),
        filament_name=req.filament_name.strip(),
        filament_color=req.filament_color.strip(),
        layer_height=req.layer_height,
        infill_density=req.infill_density.strip(),
        nozzle_diameter=req.nozzle_diameter,
        build_volume_json=req.build_volume,
        price_per_gram_override=req.price_per_gram_override,
        price_per_hour_override=req.price_per_hour_override,
        min_print_fee_override=req.min_print_fee_override,
        is_public=req.is_public,
        is_default=req.is_default or count == 0,
    )
    db.add(prof)
    await db.commit()
    await db.refresh(prof)
    return {"success": True, "profile": _serialize_profile(prof)}


@router.post("/profiles/upload-3mf", status_code=status.HTTP_201_CREATED, summary="上傳 .3mf 自動解析並建立或更新切片設定檔")
async def upload_3mf_profile(
    file: UploadFile = File(...),
    slug: str = Form(...),
    display_name: str = Form(""),
    is_public: bool = Form(True),
    is_default: bool = Form(False),
    price_per_gram_override: int | None = Form(None),
    price_per_hour_override: int | None = Form(None),
    ctx: TenantContext = Depends(require_tenant_role("owner", "operator")),
    db: AsyncSession = Depends(get_db),
):
    clean_slug = slug.strip().lower()
    if not _SLUG_RE.fullmatch(clean_slug):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="設定檔代號格式不合法。")

    raw_bytes = await file.read(MAX_PROFILE_UPLOAD_BYTES + 1)
    if len(raw_bytes) > MAX_PROFILE_UPLOAD_BYTES:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="3MF 檔案超過 25MB 上限。")

    try:
        parsed = parse_3mf_profile_bytes(
            raw_bytes,
            profile_id=clean_slug,
            filename=f"{clean_slug}.3mf",
            source="uploaded",
            deletable=True,
        )
    except SlicerProfileError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))

    existing = (
        await db.execute(
            select(SlicerProfile).where(SlicerProfile.tenant_id == ctx.tenant_id, SlicerProfile.slug == clean_slug)
        )
    ).scalar_one_or_none()
    if not existing:
        count = (
            await db.execute(select(func.count(SlicerProfile.id)).where(SlicerProfile.tenant_id == ctx.tenant_id))
        ).scalar_one()
        if count >= ctx.entitlements["max_profiles"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"目前方案最多可建立 {ctx.entitlements['max_profiles']} 組設定檔，請升級方案。",
            )

    dest = _tenant_profile_dir(ctx.tenant_id) / f"{clean_slug}.3mf"
    dest.write_bytes(raw_bytes)
    storage_key = str(dest)

    if is_default:
        others = (
            await db.execute(select(SlicerProfile).where(SlicerProfile.tenant_id == ctx.tenant_id))
        ).scalars().all()
        for item in others:
            item.is_default = False

    bv = {"x": parsed.build_volume[0], "y": parsed.build_volume[1], "z": parsed.build_volume[2]}
    label = display_name.strip() or f"{parsed.filament_type} · {parsed.filament_name}"

    if existing:
        prof = existing
        prof.display_name = label
        prof.storage_key = storage_key
        prof.config_hash = parsed.config_hash
        prof.machine_name = parsed.machine_name
        prof.process_name = parsed.process_name
        prof.filament_type = parsed.filament_type
        prof.filament_name = parsed.filament_name
        prof.filament_color = parsed.filament_color or prof.filament_color
        prof.layer_height = parsed.layer_height
        prof.infill_density = parsed.infill_density
        prof.nozzle_diameter = parsed.nozzle_diameter
        prof.nozzle_target = parsed.nozzle_target
        prof.bed_target = parsed.bed_target
        prof.build_volume_json = bv
        prof.is_public = is_public
        if is_default:
            prof.is_default = True
        if price_per_gram_override is not None:
            prof.price_per_gram_override = price_per_gram_override
        if price_per_hour_override is not None:
            prof.price_per_hour_override = price_per_hour_override
    else:
        prof = SlicerProfile(
            tenant_id=ctx.tenant_id,
            slug=clean_slug,
            display_name=label,
            storage_key=storage_key,
            config_hash=parsed.config_hash,
            machine_name=parsed.machine_name,
            process_name=parsed.process_name,
            filament_type=parsed.filament_type,
            filament_name=parsed.filament_name,
            filament_color=parsed.filament_color or "#D4C5B3",
            layer_height=parsed.layer_height,
            infill_density=parsed.infill_density,
            nozzle_diameter=parsed.nozzle_diameter,
            nozzle_target=parsed.nozzle_target,
            bed_target=parsed.bed_target,
            build_volume_json=bv,
            price_per_gram_override=price_per_gram_override,
            price_per_hour_override=price_per_hour_override,
            is_public=is_public,
            is_default=is_default,
        )
        db.add(prof)

    await db.commit()
    await db.refresh(prof)
    return {"success": True, "profile": _serialize_profile(prof)}


@router.patch("/profiles/{profile_id}", summary="更新設定檔公開狀態、預設或個別計價覆寫")
async def patch_dashboard_profile(
    profile_id: str,
    req: ProfilePatchRequest,
    ctx: TenantContext = Depends(require_tenant_role("owner", "operator")),
    db: AsyncSession = Depends(get_db),
):
    prof = (
        await db.execute(
            select(SlicerProfile).where(
                SlicerProfile.id == profile_id,
                SlicerProfile.tenant_id == ctx.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if not prof:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到指定的設定檔。")

    if req.display_name is not None:
        prof.display_name = req.display_name.strip()
    if req.filament_color is not None:
        prof.filament_color = req.filament_color.strip()
    if req.clear_price_overrides:
        prof.price_per_gram_override = None
        prof.price_per_hour_override = None
        prof.min_print_fee_override = None
    else:
        if req.price_per_gram_override is not None:
            prof.price_per_gram_override = req.price_per_gram_override
        if req.price_per_hour_override is not None:
            prof.price_per_hour_override = req.price_per_hour_override
        if req.min_print_fee_override is not None:
            prof.min_print_fee_override = req.min_print_fee_override
    if req.is_public is not None:
        prof.is_public = req.is_public
    if req.sort_order is not None:
        prof.sort_order = req.sort_order
    if req.is_default:
        others = (
            await db.execute(select(SlicerProfile).where(SlicerProfile.tenant_id == ctx.tenant_id))
        ).scalars().all()
        for item in others:
            item.is_default = item.id == prof.id

    await db.commit()
    await db.refresh(prof)
    return {"success": True, "profile": _serialize_profile(prof)}


@router.delete("/profiles/{profile_id}", summary="刪除設定檔")
async def delete_dashboard_profile(
    profile_id: str,
    ctx: TenantContext = Depends(require_tenant_role("owner", "operator")),
    db: AsyncSession = Depends(get_db),
):
    prof = (
        await db.execute(
            select(SlicerProfile).where(
                SlicerProfile.id == profile_id,
                SlicerProfile.tenant_id == ctx.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if not prof:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到指定的設定檔。")

    if prof.storage_key:
        try:
            Path(prof.storage_key).unlink(missing_ok=True)
        except OSError:
            pass
    await db.delete(prof)
    await db.commit()
    return {"success": True, "deleted_id": profile_id}


# ── Printers CRUD (Plan-gated agent_ws) ─────────────────────────────────


class PrinterCreateRequest(BaseModel):
    code: str = Field(..., min_length=2, max_length=32)
    name: str = Field(..., min_length=1, max_length=80)
    driver_type: str = Field(default="manual", description="manual | agent_ws")
    artifact_format: str = Field(default="gcode", description="gcode | 3mf")
    is_default: bool = False


@router.get("/printers", summary="列出商店註冊的印表機")
async def list_dashboard_printers(
    ctx: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(Printer)
            .where(Printer.tenant_id == ctx.tenant_id)
            .order_by(Printer.is_default.desc(), Printer.created_at.asc())
        )
    ).scalars().all()
    return {
        "success": True,
        "printers": [_serialize_printer(p) for p in rows],
        "max_printers": ctx.entitlements["max_printers"],
        "agent_allowed": ctx.entitlements["printer_agent"],
    }


@router.post("/printers", status_code=status.HTTP_201_CREATED, summary="新增印表機")
async def create_dashboard_printer(
    req: PrinterCreateRequest,
    ctx: TenantContext = Depends(require_tenant_role("owner", "operator")),
    db: AsyncSession = Depends(get_db),
):
    code = req.code.strip().lower()
    if not _CODE_RE.fullmatch(code):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="機台代號格式不合法。")

    driver = req.driver_type.strip().lower()
    if driver not in ("manual", "agent_ws"):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="不支援的驅動類型。")
    if driver == "agent_ws" and not ctx.entitlements["printer_agent"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="雲端 Edge Agent 直連機台功能需要升級至「專業連線版 (Studio)」方案。",
        )

    count = (
        await db.execute(select(func.count(Printer.id)).where(Printer.tenant_id == ctx.tenant_id))
    ).scalar_one()
    if count >= ctx.entitlements["max_printers"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"目前方案最多可註冊 {ctx.entitlements['max_printers']} 台印表機，請升級方案。",
        )

    dup = (
        await db.execute(select(Printer).where(Printer.tenant_id == ctx.tenant_id, Printer.code == code))
    ).scalar_one_or_none()
    if dup:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"機台代號 '{code}' 已存在。")

    if req.is_default:
        others = (
            await db.execute(select(Printer).where(Printer.tenant_id == ctx.tenant_id))
        ).scalars().all()
        for item in others:
            item.is_default = False

    caps = (
        {
            "supports_remote_dispatch": True,
            "supports_telemetry": True,
            "supports_camera": True,
            "supports_manual_status": False,
        }
        if driver == "agent_ws"
        else {
            "supports_remote_dispatch": False,
            "supports_telemetry": False,
            "supports_camera": False,
            "supports_manual_status": True,
        }
    )
    pr = Printer(
        tenant_id=ctx.tenant_id,
        code=code,
        name=req.name.strip(),
        driver_type=driver,
        artifact_format="3mf" if req.artifact_format == "3mf" else "gcode",
        capabilities_json=caps,
        enabled=True,
        is_default=req.is_default or count == 0,
    )
    db.add(pr)
    await db.commit()
    await db.refresh(pr)
    return {"success": True, "printer": _serialize_printer(pr)}


@router.delete("/printers/{printer_id}", summary="移除印表機")
async def delete_dashboard_printer(
    printer_id: str,
    ctx: TenantContext = Depends(require_tenant_role("owner", "operator")),
    db: AsyncSession = Depends(get_db),
):
    pr = (
        await db.execute(
            select(Printer).where(Printer.id == printer_id, Printer.tenant_id == ctx.tenant_id)
        )
    ).scalar_one_or_none()
    if not pr:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到指定的印表機。")
    await db.delete(pr)
    await db.commit()
    return {"success": True, "deleted_id": printer_id}


# ── Coupons CRUD ────────────────────────────────────────────────────────


class CouponCreateRequest(BaseModel):
    code: str = Field(..., min_length=2, max_length=32)
    discount_amount: int = Field(..., ge=1, le=50000)
    description: str = Field(default="", max_length=120)
    max_uses: int | None = Field(default=None, ge=1, le=100000)
    enabled: bool = True


@router.get("/coupons", summary="列出商店優惠碼")
async def list_dashboard_coupons(
    ctx: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(Coupon).where(Coupon.tenant_id == ctx.tenant_id).order_by(Coupon.created_at.desc())
        )
    ).scalars().all()
    return {
        "success": True,
        "coupons": [
            {
                "id": c.id,
                "code": c.code,
                "discount_amount": c.discount_amount,
                "description": c.description,
                "enabled": c.enabled,
                "max_uses": c.max_uses,
                "used_count": c.used_count,
            }
            for c in rows
        ],
    }


@router.post("/coupons", status_code=status.HTTP_201_CREATED, summary="建立商店優惠碼")
async def create_dashboard_coupon(
    req: CouponCreateRequest,
    ctx: TenantContext = Depends(require_tenant_role("owner", "operator")),
    db: AsyncSession = Depends(get_db),
):
    code = req.code.strip().upper()
    if not _COUPON_RE.fullmatch(code):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="優惠碼僅允許 2~32 碼大寫英數字、底線與連字號。")
    dup = (
        await db.execute(select(Coupon).where(Coupon.tenant_id == ctx.tenant_id, Coupon.code == code))
    ).scalar_one_or_none()
    if dup:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"優惠碼 '{code}' 已存在。")
    c = Coupon(
        tenant_id=ctx.tenant_id,
        code=code,
        discount_amount=req.discount_amount,
        description=req.description.strip() or f"折抵 {req.discount_amount}",
        max_uses=req.max_uses,
        enabled=req.enabled,
    )
    db.add(c)
    await db.commit()
    await db.refresh(c)
    return {"success": True, "coupon": {"id": c.id, "code": c.code, "discount_amount": c.discount_amount}}


@router.delete("/coupons/{coupon_id}", summary="刪除商店優惠碼")
async def delete_dashboard_coupon(
    coupon_id: str,
    ctx: TenantContext = Depends(require_tenant_role("owner", "operator")),
    db: AsyncSession = Depends(get_db),
):
    c = (
        await db.execute(select(Coupon).where(Coupon.id == coupon_id, Coupon.tenant_id == ctx.tenant_id))
    ).scalar_one_or_none()
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到指定的優惠碼。")
    await db.delete(c)
    await db.commit()
    return {"success": True, "deleted_id": coupon_id}


# ── Tenant Orders Management ────────────────────────────────────────────


class OrderStatusUpdateRequest(BaseModel):
    status: str = Field(..., description="queued | printing | completed | shipped | cancelled")


@router.get("/orders", summary="查詢本商店訂單清單")
async def list_dashboard_orders(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
    ctx: TenantContext = Depends(get_tenant_context),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(Order)
        .where(Order.tenant_id == ctx.tenant_id)
        .order_by(Order.created_at.desc())
        .limit(limit)
    )
    if status_filter and status_filter != "all":
        stmt = stmt.where(Order.status == status_filter)
    rows = (await db.execute(stmt)).scalars().all()

    all_statuses = (
        await db.execute(
            select(Order.status, func.count(Order.id))
            .where(Order.tenant_id == ctx.tenant_id)
            .group_by(Order.status)
        )
    ).all()
    counts = {st: int(cnt) for st, cnt in all_statuses}
    counts["all"] = sum(counts.values())

    return {
        "success": True,
        "orders": [_serialize_order(o) for o in rows],
        "counts": counts,
    }


@router.post("/orders/{order_id}/status", summary="更新本商店訂單狀態")
async def update_dashboard_order_status(
    order_id: str,
    req: OrderStatusUpdateRequest,
    ctx: TenantContext = Depends(require_tenant_role("owner", "operator")),
    db: AsyncSession = Depends(get_db),
):
    target_status = req.status.strip().lower()
    if target_status not in ("queued", "printing", "completed", "shipped", "cancelled"):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="不支援的訂單狀態。")

    order = (
        await db.execute(select(Order).where(Order.id == order_id, Order.tenant_id == ctx.tenant_id))
    ).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到此訂單。")

    now = datetime.now(timezone.utc)
    order.status = target_status
    if target_status == "printing" and not order.started_at:
        order.started_at = now
        order.progress = 5.0
    elif target_status in ("completed", "shipped"):
        order.finished_at = order.finished_at or now
        order.progress = 100.0
    await db.commit()
    await db.refresh(order)
    return {"success": True, "order": _serialize_order(order)}


@router.get("/orders/{order_id}/model", summary="下載本商店該筆訂單的客戶原始 3D 模型（供手動切片列印）")
async def download_order_model(
    order_id: str,
    ctx: TenantContext = Depends(require_tenant_role("owner", "operator")),
    db: AsyncSession = Depends(get_db),
):
    order = (
        await db.execute(select(Order).where(Order.id == order_id, Order.tenant_id == ctx.tenant_id))
    ).scalar_one_or_none()
    if not order or not order.slice_job_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到此訂單或對應模型。")

    job = await db.get(SliceJob, order.slice_job_id)
    if not job or job.tenant_id != ctx.tenant_id or not job.model_storage_key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到模型檔案。")

    target = Path(job.model_storage_key).resolve()
    tenant_root = (TENANT_STORAGE_ROOT / ctx.tenant_id).resolve()
    if not target.is_relative_to(tenant_root) or not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="模型檔案不存在或已過期。")

    safe_dl_name = re.sub(r"[\r\n\"'\\/]+", "_", Path(job.original_filename or target.name).name).strip()[:120] or "model.stl"
    return FileResponse(
        target,
        filename=safe_dl_name,
        media_type="application/octet-stream",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.delete("/orders/{order_id}", summary="刪除本商店非列印中訂單")
async def delete_dashboard_order(
    order_id: str,
    ctx: TenantContext = Depends(require_tenant_role("owner", "operator")),
    db: AsyncSession = Depends(get_db),
):
    order = (
        await db.execute(select(Order).where(Order.id == order_id, Order.tenant_id == ctx.tenant_id))
    ).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到此訂單。")
    if order.status == "printing":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="列印中的訂單不可刪除。")
    await db.delete(order)
    await db.commit()
    return {"success": True, "deleted_id": order_id}
