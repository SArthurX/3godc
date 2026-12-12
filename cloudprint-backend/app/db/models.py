"""
CloudPrint SaaS — Multi-Tenant PostgreSQL ORM Models
----------------------------------------------------
所有業務資料表強制掛載 tenant_id 與適當唯一鍵／索引，確保多租戶完全隔離。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, PortableJSON, new_uuid


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    google_sub: Mapped[str | None] = mapped_column(String(64), unique=True, index=True, nullable=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    avatar_url: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    is_email_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_superadmin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    memberships: Mapped[list[TenantMembership]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    custom_domain: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)

    # 國際化與區域設定（台灣預設 TW / zh-TW / TWD；國際版可設 GLOBAL / en / USD）
    region: Mapped[str] = mapped_column(String(16), nullable=False, default="TW")
    locale: Mapped[str] = mapped_column(String(16), nullable=False, default="zh-TW")
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="TWD")

    # 三階方案：free (幾何算法報價) | pro (Orca 精準切片 + G-code) | studio (直連機台驅動)
    plan: Mapped[str] = mapped_column(String(24), nullable=False, default="free")
    slice_quota_monthly: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # 店家品牌、計價預設、金流非機密設定、加密金鑰、物流設定
    branding_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    pricing_defaults_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    commerce_config_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    commerce_secrets_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    shipping_methods_json: Mapped[list[dict[str, Any]]] = mapped_column(PortableJSON, nullable=False, default=list)

    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    memberships: Mapped[list[TenantMembership]] = relationship(
        back_populates="tenant", cascade="all, delete-orphan"
    )
    profiles: Mapped[list[SlicerProfile]] = relationship(
        back_populates="tenant", cascade="all, delete-orphan"
    )
    printers: Mapped[list[Printer]] = relationship(
        back_populates="tenant", cascade="all, delete-orphan"
    )


class TenantMembership(Base):
    __tablename__ = "tenant_memberships"

    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # owner | operator | viewer
    role: Mapped[str] = mapped_column(String(24), nullable=False, default="owner")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    tenant: Mapped[Tenant] = relationship(back_populates="memberships")
    user: Mapped[User] = relationship(back_populates="memberships")


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class SlicerProfile(Base):
    __tablename__ = "slicer_profiles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "slug", name="uq_slicer_profiles_tenant_slug"),
        Index("ix_slicer_profiles_tenant_public", "tenant_id", "is_public"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    config_hash: Mapped[str] = mapped_column(String(32), nullable=False, default="")

    # 解析自 .3mf 或由免費版機主自填之規格
    machine_name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    process_name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    filament_type: Mapped[str] = mapped_column(String(32), nullable=False, default="PLA")
    filament_name: Mapped[str] = mapped_column(String(120), nullable=False, default="PLA")
    filament_color: Mapped[str] = mapped_column(String(32), nullable=False, default="#D4C5B3")
    layer_height: Mapped[float] = mapped_column(Float, nullable=False, default=0.2)
    infill_density: Mapped[str] = mapped_column(String(16), nullable=False, default="15%")
    nozzle_diameter: Mapped[float] = mapped_column(Float, nullable=False, default=0.4)
    nozzle_target: Mapped[float] = mapped_column(Float, nullable=False, default=205.0)
    bed_target: Mapped[float] = mapped_column(Float, nullable=False, default=60.0)
    build_volume_json: Mapped[dict[str, float]] = mapped_column(
        PortableJSON, nullable=False, default=lambda: {"x": 220.0, "y": 220.0, "z": 240.0}
    )

    # 個別材質單價覆寫（None 表示沿用租戶預設計價）
    price_per_gram_override: Mapped[int | None] = mapped_column(Integer, nullable=True)
    price_per_hour_override: Mapped[int | None] = mapped_column(Integer, nullable=True)
    min_print_fee_override: Mapped[int | None] = mapped_column(Integer, nullable=True)

    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    tenant: Mapped[Tenant] = relationship(back_populates="profiles")


class Printer(Base):
    __tablename__ = "printers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_printers_tenant_code"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    # manual | agent_ws
    driver_type: Mapped[str] = mapped_column(String(24), nullable=False, default="manual")
    artifact_format: Mapped[str] = mapped_column(String(16), nullable=False, default="gcode")
    agent_token_hash: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    is_online: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    capabilities_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    telemetry_snapshot_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    settings_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    secrets_enc: Mapped[str | None] = mapped_column(Text, nullable=True)

    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    tenant: Mapped[Tenant] = relationship(back_populates="printers")


class AgentPairing(Base):
    __tablename__ = "agent_pairings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    printer_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("printers.id", ondelete="CASCADE"), nullable=False
    )
    pairing_code: Mapped[str] = mapped_column(String(16), unique=True, index=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class SliceJob(Base):
    __tablename__ = "slice_jobs"
    __table_args__ = (
        Index("ix_slice_jobs_tenant_created", "tenant_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    profile_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("slicer_profiles.id", ondelete="SET NULL"), nullable=True
    )
    job_key: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    # geometric (免費版演算法估價) | orca (Pro/Studio 真實切片)
    quote_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="geometric")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="completed")
    gcode_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    original_filename: Mapped[str] = mapped_column(String(255), nullable=False, default="model.stl")
    scale: Mapped[float] = mapped_column(Float, nullable=False, default=100.0)
    orientation: Mapped[str] = mapped_column(String(32), nullable=False, default="original")
    strength: Mapped[str] = mapped_column(String(24), nullable=False, default="standard")

    model_storage_key: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    gcode_storage_key: Mapped[str] = mapped_column(String(512), nullable=False, default="")

    weight_g: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    per_slot_weights_json: Mapped[list[float]] = mapped_column(PortableJSON, nullable=False, default=list)
    print_time_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    print_time_human: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    dimensions_json: Mapped[dict[str, float]] = mapped_column(PortableJSON, nullable=False, default=dict)

    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="TWD")
    material_cost: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    shipping_cost: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_price: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        Index("ix_orders_tenant_status", "tenant_id", "status"),
        Index("ix_orders_tenant_created", "tenant_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    order_number: Mapped[str] = mapped_column(String(48), unique=True, index=True, nullable=False)
    access_token_hash: Mapped[str] = mapped_column(String(128), index=True, nullable=False)

    printer_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("printers.id", ondelete="SET NULL"), nullable=True
    )
    profile_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("slicer_profiles.id", ondelete="SET NULL"), nullable=True
    )
    slice_job_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("slice_jobs.id", ondelete="SET NULL"), nullable=True
    )

    # pending_payment | queued | printing | completed | shipped | payment_failed | failed | cancelled | stopped
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued")
    payment_provider: Mapped[str] = mapped_column(String(24), nullable=False, default="none")
    payment_status: Mapped[str] = mapped_column(String(24), nullable=False, default="paid")
    merchant_trade_no: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    external_trade_no: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payment_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="TWD")
    subtotal_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    shipping_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    discount_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    coupon_code: Mapped[str | None] = mapped_column(String(32), nullable=True)

    customer_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    shipping_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    pricing_snapshot_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    notifications_json: Mapped[dict[str, Any]] = mapped_column(PortableJSON, nullable=False, default=dict)
    timelapse_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)

    seen_on_printer: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class Coupon(Base):
    __tablename__ = "coupons"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_coupons_tenant_code"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    tenant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    discount_amount: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    description: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    max_uses: Mapped[int | None] = mapped_column(Integer, nullable=True)
    used_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
