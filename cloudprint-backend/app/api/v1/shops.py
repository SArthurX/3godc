"""
CloudPrint SaaS — Public Multi-Tenant Storefront API (/api/v1/shops/{slug}/*)
-----------------------------------------------------------------------------
- 依租戶方案自動分流報價引擎：
  * free   -> 純幾何演算法估算（0 Orca CPU、不提供 G-code 預覽）
  * pro    -> OrcaSlicer 雲端精準切片 ＋ 3D G-code 預覽（含月度額度檢查）
  * studio -> 同 Pro ＋ 支援雲端機台直連派工
- 支援多材質 .3mf 切換與個別單價覆寫、租戶隔離優惠碼、BYOG 綠界金流與訂單追蹤。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import logging
import math
from pathlib import Path
import re
import secrets
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.commerce.providers.ecpay import ECPayPaymentGateway, ECPayProviderSettings
from app.config import settings
from app.db.base import get_db
from app.db.models import Coupon, Order, Printer, SliceJob, SlicerProfile, Tenant
from app.services.billing.plans import (
    PLAN_ENTITLEMENTS,
    calculate_tenant_pricing,
    get_plan_entitlements,
    merge_pricing_defaults,
)
from app.services.security.crypto import decrypt_secret_dict, generate_opaque_token, hash_opaque_token
from app.services.security.rate_limit import get_client_ip, order_lookup_limiter, shop_quote_limiter
from app.services.slicing.geometric_estimator import estimate_mesh_geometry, format_duration_human
from app.services.slicing.profiles import parse_3mf_profile_bytes
from app.services.slicing.slicer import normalize_strength, slicer_service

logger = logging.getLogger(__name__)
router = APIRouter()

TENANT_STORAGE_ROOT = Path("data/tenants")
_MAX_UPLOAD_BYTES = 50 * 1024 * 1024
_GCODE_PREVIEW_TTL_HOURS = 24


def _safe_filename(raw: str | None, fallback: str = "model.stl") -> str:
    base = Path(str(raw or fallback)).name
    cleaned = re.sub(r"[\r\n\"'\\/]+", "_", base).strip()
    return cleaned[:120] or fallback


async def _resolve_active_tenant(slug: str, db: AsyncSession) -> Tenant:
    clean = slug.strip().lower()
    tenant = (
        await db.execute(select(Tenant).where(Tenant.slug == clean, Tenant.is_active.is_(True)))
    ).scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到指定的商店或商店已暫停營業。")
    return tenant


def _serialize_public_profile(p: SlicerProfile, pricing_defaults: dict[str, int]) -> dict[str, Any]:
    return {
        "id": p.id,
        "slug": p.slug,
        "display_name": p.display_name,
        "has_3mf_file": bool(p.storage_key),
        "machine_name": p.machine_name,
        "filament_type": p.filament_type,
        "filament_name": p.filament_name,
        "filament_color": p.filament_color,
        "layer_height": p.layer_height,
        "infill_density": p.infill_density,
        "nozzle_diameter": p.nozzle_diameter,
        "build_volume": p.build_volume_json,
        "effective_price_per_gram": p.price_per_gram_override if p.price_per_gram_override is not None else pricing_defaults["price_per_gram"],
        "effective_price_per_hour": p.price_per_hour_override if p.price_per_hour_override is not None else pricing_defaults["price_per_hour"],
        "effective_min_print_fee": p.min_print_fee_override if p.min_print_fee_override is not None else pricing_defaults["min_print_fee"],
        "is_default": p.is_default,
    }


def _mask_customer_for_public(customer: dict[str, Any]) -> dict[str, Any]:
    name = str(customer.get("name") or "")
    phone = str(customer.get("phone") or "")
    email = str(customer.get("email") or "")
    masked_name = (name[0] + "*" * max(1, len(name) - 1)) if len(name) >= 2 else name
    masked_phone = (phone[:4] + "****" + phone[-2:]) if len(phone) >= 8 else phone
    if "@" in email:
        local, dom = email.split("@", 1)
        masked_email = f"{local[:2]}***@{dom}"
    else:
        masked_email = email
    return {"name": masked_name, "phone": masked_phone, "email": masked_email}


@router.get("/plans", summary="取得平台三階 SaaS 方案與功能比較")
async def get_public_plans():
    return {"success": True, "plans": list(PLAN_ENTITLEMENTS.values())}


@router.get("/{slug}/config", summary="取得公開商店設定、多材質選項與方案報價模式")
async def get_shop_public_config(slug: str, db: AsyncSession = Depends(get_db)):
    tenant = await _resolve_active_tenant(slug, db)
    entitlements = get_plan_entitlements(tenant.plan)
    pricing_defaults = merge_pricing_defaults(tenant.pricing_defaults_json)

    profiles = (
        await db.execute(
            select(SlicerProfile)
            .where(SlicerProfile.tenant_id == tenant.id, SlicerProfile.is_public.is_(True))
            .order_by(SlicerProfile.is_default.desc(), SlicerProfile.sort_order.asc(), SlicerProfile.created_at.asc())
        )
    ).scalars().all()

    commerce_cfg = tenant.commerce_config_json or {}
    return {
        "success": True,
        "shop": {
            "slug": tenant.slug,
            "name": tenant.name,
            "region": tenant.region,
            "locale": tenant.locale,
            "currency": tenant.currency,
            "branding": tenant.branding_json or {},
            "pricing": pricing_defaults,
            "shipping_methods": tenant.shipping_methods_json or [],
            "commerce": {
                "payment_provider": commerce_cfg.get("payment_provider", "none"),
                "ecpay_test_mode": bool(commerce_cfg.get("ecpay_test_mode", True)),
            },
            "capabilities": {
                "plan": tenant.plan,
                "quote_engine": entitlements["quote_engine"],
                "gcode_preview": entitlements["gcode_preview"],
                "live_camera_timelapse": entitlements["live_camera_timelapse"],
            },
            "profiles": [_serialize_public_profile(p, pricing_defaults) for p in profiles],
        },
    }


@router.post("/{slug}/quote", summary="多租戶模型估價（免費版走純幾何算法；進階／專業版走 OrcaSlicer 精準切片）")
async def quote_shop_model(
    slug: str,
    request: Request,
    file: list[UploadFile] | None = File(None),
    files: list[UploadFile] | None = File(None),
    profile_id: str | None = Form(None),
    scale: float = Form(100.0),
    orientation: str = Form("original"),
    strength: str = Form("standard"),
    shipping_method: str = Form("cvs"),
    enable_support: bool = Form(True),
    db: AsyncSession = Depends(get_db),
):
    shop_quote_limiter.check(f"quote:{get_client_ip(request)}", detail="估價請求過於頻繁，請稍後再試。")
    tenant = await _resolve_active_tenant(slug, db)
    entitlements = get_plan_entitlements(tenant.plan)

    uploads = [u for u in ((file or []) + (files or [])) if u is not None]
    if not uploads:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="請至少上傳一個 STL 或 3MF 檔案。")
    if len(uploads) > 20:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="單次最多上傳 20 件模型。")
    if not math.isfinite(scale) or scale < 10.0 or scale > 300.0:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="縮放比例須介於 10% 至 300%。")

    # 解析租戶材質設定檔（若未指定則取預設公開設定檔）
    prof: SlicerProfile | None = None
    if profile_id:
        prof = (
            await db.execute(
                select(SlicerProfile).where(
                    SlicerProfile.tenant_id == tenant.id,
                    SlicerProfile.is_public.is_(True),
                    (SlicerProfile.id == profile_id) | (SlicerProfile.slug == profile_id),
                )
            )
        ).scalar_one_or_none()
        if not prof:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到指定的材質設定檔。")
    else:
        prof = (
            await db.execute(
                select(SlicerProfile)
                .where(SlicerProfile.tenant_id == tenant.id, SlicerProfile.is_public.is_(True))
                .order_by(SlicerProfile.is_default.desc(), SlicerProfile.sort_order.asc())
            )
        ).scalars().first()

    # 讀取上傳檔案（強制檢查 50MB 總容量上限）
    file_items: list[tuple[str, bytes]] = []
    total_bytes = 0
    hasher = hashlib.sha256()
    for idx, up in enumerate(uploads):
        fname = _safe_filename(up.filename, f"model_{idx}.stl")
        data = await up.read(_MAX_UPLOAD_BYTES - total_bytes + 1)
        total_bytes += len(data)
        if total_bytes > _MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="上傳模型總大小超過 50MB 上限。")
        if not data:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"檔案 '{fname}' 為空。")
        hasher.update(data)
        file_items.append((fname, data))

    norm_strength = normalize_strength(strength)
    norm_orient = orientation if orientation in ("original", "ground_largest", "algorithm_best") else "original"
    job_key = hashlib.sha256(
        f"{tenant.id}:{prof.id if prof else 'default'}:{hasher.hexdigest()}:{scale}:{norm_orient}:{norm_strength}".encode()
    ).hexdigest()[:16]

    # 保存原始模型供結帳後機主下載（租戶專屬隔離目錄）
    model_dir = TENANT_STORAGE_ROOT / tenant.id / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    primary_name = file_items[0][0]
    primary_ext = Path(primary_name).suffix.lower()
    if primary_ext not in (".stl", ".3mf"):
        primary_ext = ".stl"
    saved_model_path = model_dir / f"{job_key}{primary_ext}"
    saved_model_path.write_bytes(file_items[0][1])

    quote_mode = "geometric"
    gcode_available = False
    gcode_storage_key = ""
    weight_g = 0.0
    print_time_sec = 0
    print_time_human = ""
    dimensions_mm: dict[str, float] = {}
    warnings: list[str] = []

    use_orca = entitlements["quote_engine"] == "orca"
    if use_orca:
        # 檢查本月 Orca 切片額度
        now = datetime.now(timezone.utc)
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        used_orca = (
            await db.execute(
                select(func.count(SliceJob.id)).where(
                    SliceJob.tenant_id == tenant.id,
                    SliceJob.quote_mode == "orca",
                    SliceJob.created_at >= month_start,
                )
            )
        ).scalar_one()
        quota = int(entitlements["slice_quota_monthly"] or 0)
        if quota > 0 and used_orca >= quota:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"本商店本月精準切片額度 ({quota} 次) 已用完，請聯繫店家升級方案。",
            )

        # 若環境啟用模擬切片或已設定遠端切片，執行 OrcaSlicer 切片流程
        if settings.mock_slicer or settings.remote_slicer_url or settings.orca_slicer_path:
            try:
                if settings.mock_slicer:
                    res = slicer_service._mock_result(
                        job_id=job_key,
                        profile=None,
                        model_count=len(file_items),
                        strength=norm_strength,
                    )
                else:
                    tmp_paths: list[Path] = []
                    for idx, (fname, fbytes) in enumerate(file_items):
                        ext = Path(fname).suffix.lower()
                        if ext not in (".stl", ".3mf"):
                            ext = ".stl"
                        tp = model_dir / f"{job_key}_p{idx}{ext}"
                        tp.write_bytes(fbytes)
                        tmp_paths.append(tp)
                    try:
                        tenant_3mf = Path(prof.storage_key) if (prof and prof.storage_key) else None
                        if tenant_3mf and tenant_3mf.is_file():
                            remote_pid = f"t_{tenant.id[:8]}_{prof.slug}"
                            raw_3mf = tenant_3mf.read_bytes()
                            parsed_3mf = parse_3mf_profile_bytes(
                                raw_3mf,
                                profile_id=remote_pid,
                                filename=f"{remote_pid}.3mf",
                            )
                            if settings.remote_slicer_url:
                                import httpx

                                base_url = settings.remote_slicer_url.rstrip("/")
                                if base_url.endswith("/slice"):
                                    base_url = base_url[:-6]
                                sync_headers = (
                                    {"Authorization": f"Bearer {settings.orca_api_key}"}
                                    if settings.orca_api_key
                                    else {}
                                )
                                async with httpx.AsyncClient(timeout=15.0) as hclient:
                                    await hclient.post(
                                        f"{base_url}/profiles",
                                        headers=sync_headers,
                                        files={"file": (f"{remote_pid}.3mf", raw_3mf, "application/octet-stream")},
                                        data={"profile_id": remote_pid},
                                    )
                                res = await slicer_service._run_remote_slice(
                                    tmp_paths,
                                    profile=parsed_3mf,
                                    orientation=norm_orient,
                                    job_id=job_key,
                                    strength=norm_strength,
                                )
                            else:
                                res = await slicer_service._run_real_slice(
                                    tmp_paths,
                                    profile=parsed_3mf,
                                    orientation=norm_orient,
                                    job_id=job_key,
                                    strength=norm_strength,
                                )
                        else:
                            res = await slicer_service.estimate(
                                tmp_paths,
                                orientation=norm_orient,
                                job_id=job_key,
                                strength=norm_strength,
                            )
                    finally:
                        for tp in tmp_paths:
                            tp.unlink(missing_ok=True)

                quote_mode = "orca"
                weight_g = round(res.weight_g, 2)
                print_time_sec = int(res.print_time_sec)
                print_time_human = res.print_time_human or format_duration_human(print_time_sec)
                if res.gcode_path and res.gcode_path.is_file():
                    gcode_dir = TENANT_STORAGE_ROOT / tenant.id / "gcodes"
                    gcode_dir.mkdir(parents=True, exist_ok=True)
                    dest_gc = gcode_dir / f"{job_key}.gcode"
                    dest_gc.write_bytes(res.gcode_path.read_bytes())
                    gcode_storage_key = str(dest_gc)
                    gcode_available = bool(entitlements["gcode_preview"])
            except Exception as e:
                logger.warning(f"[{tenant.slug}] Orca 切片失敗，降級使用幾何估價: {e}")
                warnings.append("切片引擎暫時忙碌，已自動改以幾何算法快速估價。")
                use_orca = False
        else:
            use_orca = False

    if quote_mode != "orca":
        try:
            geo = estimate_mesh_geometry(
                file_items,
                scale=scale,
                strength=norm_strength,
                filament_type=prof.filament_type if prof else "PLA",
                layer_height=prof.layer_height if prof else 0.2,
                nozzle_diameter=prof.nozzle_diameter if prof else 0.4,
                enable_support=enable_support,
            )
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e))
        quote_mode = "geometric"
        gcode_available = False
        weight_g = geo.weight_g
        print_time_sec = geo.print_time_sec
        print_time_human = geo.print_time_human
        dimensions_mm = geo.dimensions_mm

    pricing_calc = calculate_tenant_pricing(
        weight_g=weight_g,
        print_time_sec=print_time_sec,
        pricing_defaults=tenant.pricing_defaults_json,
        shipping_method=shipping_method,
        price_per_gram_override=prof.price_per_gram_override if prof else None,
        price_per_hour_override=prof.price_per_hour_override if prof else None,
        min_print_fee_override=prof.min_print_fee_override if prof else None,
    )

    job = SliceJob(
        tenant_id=tenant.id,
        profile_id=prof.id if prof else None,
        job_key=job_key,
        quote_mode=quote_mode,
        status="completed",
        gcode_available=gcode_available,
        original_filename=primary_name[:255],
        scale=scale,
        orientation=norm_orient,
        strength=norm_strength,
        model_storage_key=str(saved_model_path),
        gcode_storage_key=gcode_storage_key,
        weight_g=weight_g,
        print_time_sec=print_time_sec,
        print_time_human=print_time_human,
        dimensions_json=dimensions_mm,
        currency=tenant.currency,
        material_cost=pricing_calc["material_cost"],
        shipping_cost=pricing_calc["shipping_cost"],
        total_price=pricing_calc["subtotal"],
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)

    return {
        "success": True,
        "job_id": job.id,
        "job_key": job.job_key,
        "quote_mode": quote_mode,
        "gcode_available": gcode_available,
        "gcode_url": f"/api/v1/shops/{tenant.slug}/jobs/{job.id}/gcode" if gcode_available else None,
        "model_weight_g": weight_g,
        "estimated_print_time_sec": print_time_sec,
        "estimated_print_time_human": print_time_human,
        "dimensions_mm": dimensions_mm,
        "currency": tenant.currency,
        "material_cost": pricing_calc["material_cost"],
        "shipping_cost": pricing_calc["shipping_cost"],
        "total_price": pricing_calc["subtotal"],
        "free_shipping_applied": pricing_calc["free_shipping_applied"],
        "strength": norm_strength,
        "orientation": norm_orient,
        "stl_filename": primary_name,
        "profile_id": prof.id if prof else None,
        "profile_name": prof.display_name if prof else "標準 PLA",
        "build_volume": prof.build_volume_json if prof else {"x": 220.0, "y": 220.0, "z": 240.0},
        "warnings": warnings,
    }


@router.get("/{slug}/jobs/{job_id}/gcode", summary="下載 Pro/Studio 租戶之切片 G-code 供前端預覽")
async def get_shop_job_gcode(slug: str, job_id: str, db: AsyncSession = Depends(get_db)):
    tenant = await _resolve_active_tenant(slug, db)
    entitlements = get_plan_entitlements(tenant.plan)
    if not entitlements["gcode_preview"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="此商店方案不提供 G-code 路徑預覽功能。",
        )

    job = (
        await db.execute(
            select(SliceJob).where(SliceJob.id == job_id, SliceJob.tenant_id == tenant.id)
        )
    ).scalar_one_or_none()
    if not job or not job.gcode_available or not job.gcode_storage_key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到此估價任務的 G-code 檔案。")

    if job.created_at:
        created = job.created_at if job.created_at.tzinfo else job.created_at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - created > timedelta(hours=_GCODE_PREVIEW_TTL_HOURS):
            raise HTTPException(status_code=status.HTTP_410_GONE, detail="G-code 預覽已超過 24 小時保存期限，請重新切片。")

    target = Path(job.gcode_storage_key).resolve()
    tenant_root = (TENANT_STORAGE_ROOT / tenant.id).resolve()
    if not target.is_relative_to(tenant_root) or not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="G-code 檔案已過期。")

    return FileResponse(
        target,
        filename=f"{job.job_key}.gcode",
        media_type="text/plain; charset=utf-8",
        headers={"X-Content-Type-Options": "nosniff"},
    )


# ── Coupon Validation & Checkout ────────────────────────────────────────


class ShopCouponRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=32)


class ShopCheckoutRequest(BaseModel):
    job_id: str = Field(..., min_length=1, max_length=64)
    shipping_method: str = Field(default="cvs", max_length=32)
    customer_name: str = Field(..., min_length=1, max_length=80)
    customer_phone: str = Field(..., min_length=6, max_length=32)
    customer_email: str = Field(..., min_length=5, max_length=255)
    shipping_store_name: str = Field(default="", max_length=120)
    shipping_store_id: str = Field(default="", max_length=32)
    shipping_store_address: str = Field(default="", max_length=255)
    shipping_address: str = Field(default="", max_length=300)
    notes: str = Field(default="", max_length=300)
    coupon_code: str | None = Field(default=None, max_length=32)


class ShopOrderLookupRequest(BaseModel):
    order_number: str = Field(..., min_length=3, max_length=48)
    phone: str | None = Field(default=None, max_length=32)
    token: str | None = Field(default=None, max_length=128)


@router.post("/{slug}/validate-coupon", summary="驗證指定商店之優惠碼")
async def validate_shop_coupon(slug: str, req: ShopCouponRequest, db: AsyncSession = Depends(get_db)):
    tenant = await _resolve_active_tenant(slug, db)
    code = req.code.strip().upper()
    c = (
        await db.execute(
            select(Coupon).where(
                Coupon.tenant_id == tenant.id,
                Coupon.code == code,
                Coupon.enabled.is_(True),
            )
        )
    ).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="無效或已停用的優惠碼。")
    if c.expires_at and c.expires_at.replace(tzinfo=timezone.utc) < now:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="此優惠碼已過期。")
    if c.max_uses is not None and c.used_count >= c.max_uses:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="此優惠碼已達使用次數上限。")
    return {
        "valid": True,
        "code": c.code,
        "discount": c.discount_amount,
        "description": c.description,
    }


def _build_tenant_ecpay_gateway(tenant: Tenant) -> ECPayPaymentGateway | None:
    cfg = tenant.commerce_config_json or {}
    if str(cfg.get("payment_provider", "none")).lower() != "ecpay":
        return None
    sec = decrypt_secret_dict(tenant.commerce_secrets_enc)
    test_mode = bool(cfg.get("ecpay_test_mode", True))
    mid = sec.get("ecpay_merchant_id", "")
    hk = sec.get("ecpay_hash_key", "")
    hiv = sec.get("ecpay_hash_iv", "")
    if not test_mode and not (mid and hk and hiv):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="此商店尚未完成綠界正式環境金鑰設定，暫時無法線上刷卡。",
        )
    ec_settings = ECPayProviderSettings(
        ecpay_merchant_id=mid,
        ecpay_hash_key=hk,
        ecpay_hash_iv=hiv,
        ecpay_test_mode=test_mode,
        ecpay_payment_methods=str(cfg.get("ecpay_payment_methods") or "Credit"),
    )
    return ECPayPaymentGateway(custom_settings=ec_settings)


@router.post("/{slug}/checkout", summary="多租戶結帳建立訂單（支援 BYOG 綠界或免付款排單）")
async def checkout_shop_order(
    slug: str,
    req: ShopCheckoutRequest,
    db: AsyncSession = Depends(get_db),
):
    tenant = await _resolve_active_tenant(slug, db)
    job = (
        await db.execute(
            select(SliceJob).where(SliceJob.id == req.job_id, SliceJob.tenant_id == tenant.id)
        )
    ).scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="找不到估價紀錄，請重新上傳模型估價。")

    prof = await db.get(SlicerProfile, job.profile_id) if job.profile_id else None
    pricing_calc = calculate_tenant_pricing(
        weight_g=job.weight_g,
        print_time_sec=job.print_time_sec,
        pricing_defaults=tenant.pricing_defaults_json,
        shipping_method=req.shipping_method,
        price_per_gram_override=prof.price_per_gram_override if prof else None,
        price_per_hour_override=prof.price_per_hour_override if prof else None,
        min_print_fee_override=prof.min_print_fee_override if prof else None,
    )

    discount_amount = 0
    applied_coupon_code: str | None = None
    if req.coupon_code:
        code = req.coupon_code.strip().upper()
        c = (
            await db.execute(
                select(Coupon).where(
                    Coupon.tenant_id == tenant.id,
                    Coupon.code == code,
                    Coupon.enabled.is_(True),
                )
            )
        ).scalar_one_or_none()
        now = datetime.now(timezone.utc)
        if not c or (c.expires_at and c.expires_at.replace(tzinfo=timezone.utc) < now):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="無效或已過期的優惠碼。")
        # 原子條件遞增 used_count，避免併發下單超用 max_uses
        res_upd = await db.execute(
            update(Coupon)
            .where(
                Coupon.id == c.id,
                or_(Coupon.max_uses.is_(None), Coupon.used_count < Coupon.max_uses),
            )
            .values(used_count=Coupon.used_count + 1)
        )
        if res_upd.rowcount == 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="優惠碼已達使用上限。")
        discount_amount = c.discount_amount
        applied_coupon_code = c.code

    final_total = max(pricing_calc["shipping_cost"], pricing_calc["subtotal"] - discount_amount)
    gateway = _build_tenant_ecpay_gateway(tenant)
    if gateway and final_total <= 0:
        gateway = None
    elif gateway and final_total < 5:
        final_total = 5

    default_printer = (
        await db.execute(
            select(Printer)
            .where(Printer.tenant_id == tenant.id, Printer.enabled.is_(True))
            .order_by(Printer.is_default.desc(), Printer.created_at.asc())
        )
    ).scalars().first()

    now = datetime.now(timezone.utc)
    order_number = f"CP{now.strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"
    raw_access_token = generate_opaque_token(24)

    order = Order(
        tenant_id=tenant.id,
        order_number=order_number,
        access_token_hash=hash_opaque_token(raw_access_token),
        printer_id=default_printer.id if default_printer else None,
        profile_id=prof.id if prof else None,
        slice_job_id=job.id,
        status="pending_payment" if gateway else "queued",
        payment_provider=gateway.provider_name if gateway else "none",
        payment_status="unpaid" if gateway else "paid",
        currency=tenant.currency,
        subtotal_minor=pricing_calc["material_cost"],
        shipping_minor=pricing_calc["shipping_cost"],
        discount_minor=discount_amount,
        total_minor=final_total,
        coupon_code=applied_coupon_code,
        customer_json={
            "name": req.customer_name.strip(),
            "phone": req.customer_phone.strip(),
            "email": req.customer_email.strip(),
        },
        shipping_json={
            "method": req.shipping_method,
            "storeName": req.shipping_store_name.strip(),
            "storeId": req.shipping_store_id.strip(),
            "storeAddress": req.shipping_store_address.strip(),
            "address": req.shipping_address.strip(),
            "notes": req.notes.strip(),
        },
        pricing_snapshot_json={
            "weight_g": job.weight_g,
            "print_time_sec": job.print_time_sec,
            "print_time_human": job.print_time_human,
            "quote_mode": job.quote_mode,
            "profile_name": prof.display_name if prof else "標準 PLA",
            "material_cost": pricing_calc["material_cost"],
            "shipping_cost": pricing_calc["shipping_cost"],
            "discount": discount_amount,
            "coupon_code": applied_coupon_code,
            "total_price": final_total,
            "currency": tenant.currency,
        },
    )
    db.add(order)
    await db.flush()

    tracking_url = f"/s/{tenant.slug}/order/{order_number}#token={raw_access_token}"
    if gateway:
        pub_fe = (settings.public_frontend_url or "").strip().rstrip("/")
        pub_be = (settings.public_backend_url or "").strip().rstrip("/")
        if not pub_fe or not pub_be:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="平台尚未設定 PUBLIC_FRONTEND_URL / PUBLIC_BACKEND_URL，無法建立線上付款。",
            )
        session = gateway.build_checkout_session(
            order_record={
                "id": order_number,
                "access_token": raw_access_token,
                "pricing": {"total_price": final_total},
            },
            item_name=f"{tenant.name} 3D列印代工 ({order_number})",
            return_url=f"{pub_be}/api/v1/shops/webhooks/ecpay/{tenant.id}",
            client_back_url=f"{pub_fe}{tracking_url}",
        )
        order.merchant_trade_no = session.merchant_trade_no
        await db.commit()
        return {
            "success": True,
            "action": session.action,
            "provider": session.provider,
            "order_id": order.id,
            "order_number": order_number,
            "access_token": raw_access_token,
            "tracking_url": tracking_url,
            "status": order.status,
            "checkout_url": session.checkout_url,
            "form_fields": session.form_fields,
            "pricing": order.pricing_snapshot_json,
        }

    await db.commit()
    return {
        "success": True,
        "action": "direct",
        "provider": "none",
        "order_id": order.id,
        "order_number": order_number,
        "access_token": raw_access_token,
        "tracking_url": tracking_url,
        "status": order.status,
        "pricing": order.pricing_snapshot_json,
    }


@router.post("/{slug}/orders/lookup", summary="顧客以訂單編號＋權杖或電話查詢本商店訂單")
async def lookup_shop_order(
    slug: str,
    req: ShopOrderLookupRequest,
    request: Request,
    x_order_token: str | None = Header(default=None, alias="X-Order-Token"),
    db: AsyncSession = Depends(get_db),
):
    order_lookup_limiter.check(f"lookup:{get_client_ip(request)}", detail="查詢過於頻繁，請稍後再試。")
    tenant = await _resolve_active_tenant(slug, db)
    order = (
        await db.execute(
            select(Order).where(
                Order.tenant_id == tenant.id,
                Order.order_number == req.order_number.strip(),
            )
        )
    ).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="查無此訂單編號。")

    tok = (req.token or x_order_token or "").strip()
    token_ok = bool(tok and secrets.compare_digest(hash_opaque_token(tok), order.access_token_hash))
    phone_in = re.sub(r"\D", "", req.phone or "")
    phone_db = re.sub(r"\D", "", str((order.customer_json or {}).get("phone") or ""))
    phone_ok = bool(len(phone_in) >= 6 and phone_db and secrets.compare_digest(phone_in, phone_db))
    if not (token_ok or phone_ok):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="查詢此訂單需提供正確的存取權杖或訂購電話。")

    return {
        "success": True,
        "order": {
            "order_number": order.order_number,
            "shop_slug": tenant.slug,
            "shop_name": tenant.name,
            "status": order.status,
            "payment_provider": order.payment_provider,
            "payment_status": order.payment_status,
            "currency": order.currency,
            "progress": order.progress,
            "customer": _mask_customer_for_public(order.customer_json or {}),
            "shipping": order.shipping_json or {},
            "pricing": order.pricing_snapshot_json or {},
            "created_at": order.created_at.isoformat() if order.created_at else None,
            "started_at": order.started_at.isoformat() if order.started_at else None,
            "finished_at": order.finished_at.isoformat() if order.finished_at else None,
        },
    }


@router.post("/webhooks/ecpay/{tenant_id}", response_class=PlainTextResponse, summary="多租戶 BYOG 綠界背景付款回呼")
async def tenant_ecpay_webhook(tenant_id: str, request: Request, db: AsyncSession = Depends(get_db)):
    tenant = await db.get(Tenant, tenant_id)
    if not tenant:
        return PlainTextResponse("0|TenantNotFound", status_code=404)
    try:
        gateway = _build_tenant_ecpay_gateway(tenant)
    except HTTPException:
        return PlainTextResponse("0|GatewayNotConfigured", status_code=400)
    if not gateway:
        return PlainTextResponse("0|GatewayDisabled", status_code=400)

    form = await request.form()
    payload = {k: str(v) for k, v in form.items()}
    result = gateway.verify_webhook(payload)
    if not result.is_valid:
        return PlainTextResponse("0|CheckMacValueError", status_code=400)

    order = (
        await db.execute(
            select(Order).where(
                Order.tenant_id == tenant.id,
                (Order.merchant_trade_no == result.merchant_trade_no) | (Order.order_number == result.order_id),
            )
        )
    ).scalar_one_or_none()
    if not order:
        return PlainTextResponse("0|OrderNotFound", status_code=404)

    if result.is_paid and result.paid_amount >= order.total_minor:
        if order.status in ("pending_payment", "payment_failed"):
            order.status = "queued"
        order.payment_status = "paid"
        order.external_trade_no = result.trade_no
        order.payment_error = None
    elif not result.is_pending:
        order.payment_status = "failed"
        order.status = "payment_failed"
        order.payment_error = result.error_message
    await db.commit()
    return PlainTextResponse(result.response_body)
