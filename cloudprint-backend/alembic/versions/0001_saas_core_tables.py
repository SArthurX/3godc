"""Initial SaaS multi-tenant core tables.

Revision ID: 0001_saas_core_tables
Revises:
Create Date: 2026-12-13
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_saas_core_tables"
down_revision = None
branch_labels = None
depends_on = None

PORTABLE_JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("display_name", sa.String(80), nullable=False, server_default=""),
        sa.Column("is_email_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_superadmin", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "tenants",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("custom_domain", sa.String(255), nullable=True),
        sa.Column("region", sa.String(16), nullable=False, server_default="TW"),
        sa.Column("locale", sa.String(16), nullable=False, server_default="zh-TW"),
        sa.Column("currency", sa.String(8), nullable=False, server_default="TWD"),
        sa.Column("plan", sa.String(24), nullable=False, server_default="free"),
        sa.Column("slice_quota_monthly", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("branding_json", PORTABLE_JSON, nullable=False),
        sa.Column("pricing_defaults_json", PORTABLE_JSON, nullable=False),
        sa.Column("commerce_config_json", PORTABLE_JSON, nullable=False),
        sa.Column("commerce_secrets_enc", sa.Text(), nullable=True),
        sa.Column("shipping_methods_json", PORTABLE_JSON, nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("custom_domain", name="uq_tenants_custom_domain"),
    )
    op.create_index("ix_tenants_slug", "tenants", ["slug"], unique=True)

    op.create_table(
        "tenant_memberships",
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("role", sa.String(24), nullable=False, server_default="owner"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "refresh_tokens",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(128), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_refresh_tokens_user_id", "refresh_tokens", ["user_id"])
    op.create_index("ix_refresh_tokens_token_hash", "refresh_tokens", ["token_hash"], unique=True)

    op.create_table(
        "slicer_profiles",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("storage_key", sa.String(512), nullable=False, server_default=""),
        sa.Column("config_hash", sa.String(32), nullable=False, server_default=""),
        sa.Column("machine_name", sa.String(120), nullable=False, server_default=""),
        sa.Column("process_name", sa.String(120), nullable=False, server_default=""),
        sa.Column("filament_type", sa.String(32), nullable=False, server_default="PLA"),
        sa.Column("filament_name", sa.String(120), nullable=False, server_default="PLA"),
        sa.Column("filament_color", sa.String(32), nullable=False, server_default="#D4C5B3"),
        sa.Column("layer_height", sa.Float(), nullable=False, server_default="0.2"),
        sa.Column("infill_density", sa.String(16), nullable=False, server_default="15%"),
        sa.Column("nozzle_diameter", sa.Float(), nullable=False, server_default="0.4"),
        sa.Column("nozzle_target", sa.Float(), nullable=False, server_default="205"),
        sa.Column("bed_target", sa.Float(), nullable=False, server_default="60"),
        sa.Column("build_volume_json", PORTABLE_JSON, nullable=False),
        sa.Column("price_per_gram_override", sa.Integer(), nullable=True),
        sa.Column("price_per_hour_override", sa.Integer(), nullable=True),
        sa.Column("min_print_fee_override", sa.Integer(), nullable=True),
        sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "slug", name="uq_slicer_profiles_tenant_slug"),
    )
    op.create_index("ix_slicer_profiles_tenant_id", "slicer_profiles", ["tenant_id"])
    op.create_index("ix_slicer_profiles_tenant_public", "slicer_profiles", ["tenant_id", "is_public"])

    op.create_table(
        "printers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("driver_type", sa.String(24), nullable=False, server_default="manual"),
        sa.Column("artifact_format", sa.String(16), nullable=False, server_default="gcode"),
        sa.Column("agent_token_hash", sa.String(128), nullable=True),
        sa.Column("is_online", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("capabilities_json", PORTABLE_JSON, nullable=False),
        sa.Column("telemetry_snapshot_json", PORTABLE_JSON, nullable=False),
        sa.Column("settings_json", PORTABLE_JSON, nullable=False),
        sa.Column("secrets_enc", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "code", name="uq_printers_tenant_code"),
        sa.UniqueConstraint("agent_token_hash", name="uq_printers_agent_token_hash"),
    )
    op.create_index("ix_printers_tenant_id", "printers", ["tenant_id"])

    op.create_table(
        "agent_pairings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("printer_id", sa.String(36), sa.ForeignKey("printers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("pairing_code", sa.String(16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_agent_pairings_tenant_id", "agent_pairings", ["tenant_id"])
    op.create_index("ix_agent_pairings_pairing_code", "agent_pairings", ["pairing_code"], unique=True)

    op.create_table(
        "slice_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("profile_id", sa.String(36), sa.ForeignKey("slicer_profiles.id", ondelete="SET NULL"), nullable=True),
        sa.Column("job_key", sa.String(64), nullable=False),
        sa.Column("quote_mode", sa.String(16), nullable=False, server_default="geometric"),
        sa.Column("status", sa.String(24), nullable=False, server_default="completed"),
        sa.Column("gcode_available", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("original_filename", sa.String(255), nullable=False, server_default="model.stl"),
        sa.Column("scale", sa.Float(), nullable=False, server_default="100"),
        sa.Column("orientation", sa.String(32), nullable=False, server_default="original"),
        sa.Column("strength", sa.String(24), nullable=False, server_default="standard"),
        sa.Column("model_storage_key", sa.String(512), nullable=False, server_default=""),
        sa.Column("gcode_storage_key", sa.String(512), nullable=False, server_default=""),
        sa.Column("weight_g", sa.Float(), nullable=False, server_default="0"),
        sa.Column("per_slot_weights_json", PORTABLE_JSON, nullable=False),
        sa.Column("print_time_sec", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("print_time_human", sa.String(64), nullable=False, server_default=""),
        sa.Column("dimensions_json", PORTABLE_JSON, nullable=False),
        sa.Column("currency", sa.String(8), nullable=False, server_default="TWD"),
        sa.Column("material_cost", sa.Integer(), nullable=False, default=0),
        sa.Column("shipping_cost", sa.Integer(), nullable=False, default=0),
        sa.Column("total_price", sa.Integer(), nullable=False, default=0),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_slice_jobs_tenant_id", "slice_jobs", ["tenant_id"])
    op.create_index("ix_slice_jobs_job_key", "slice_jobs", ["job_key"])
    op.create_index("ix_slice_jobs_tenant_created", "slice_jobs", ["tenant_id", "created_at"])

    op.create_table(
        "orders",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("order_number", sa.String(48), nullable=False),
        sa.Column("access_token_hash", sa.String(128), nullable=False),
        sa.Column("printer_id", sa.String(36), sa.ForeignKey("printers.id", ondelete="SET NULL"), nullable=True),
        sa.Column("profile_id", sa.String(36), sa.ForeignKey("slicer_profiles.id", ondelete="SET NULL"), nullable=True),
        sa.Column("slice_job_id", sa.String(36), sa.ForeignKey("slice_jobs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.String(24), nullable=False, server_default="queued"),
        sa.Column("payment_provider", sa.String(24), nullable=False, server_default="none"),
        sa.Column("payment_status", sa.String(24), nullable=False, server_default="paid"),
        sa.Column("merchant_trade_no", sa.String(64), nullable=True),
        sa.Column("external_trade_no", sa.String(128), nullable=True),
        sa.Column("payment_error", sa.Text(), nullable=True),
        sa.Column("currency", sa.String(8), nullable=False, server_default="TWD"),
        sa.Column("subtotal_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("shipping_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("discount_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("coupon_code", sa.String(32), nullable=True),
        sa.Column("customer_json", PORTABLE_JSON, nullable=False),
        sa.Column("shipping_json", PORTABLE_JSON, nullable=False),
        sa.Column("pricing_snapshot_json", PORTABLE_JSON, nullable=False),
        sa.Column("notifications_json", PORTABLE_JSON, nullable=False),
        sa.Column("timelapse_storage_key", sa.String(512), nullable=True),
        sa.Column("seen_on_printer", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("progress", sa.Float(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_orders_tenant_id", "orders", ["tenant_id"])
    op.create_index("ix_orders_order_number", "orders", ["order_number"], unique=True)
    op.create_index("ix_orders_access_token_hash", "orders", ["access_token_hash"])
    op.create_index("ix_orders_merchant_trade_no", "orders", ["merchant_trade_no"])
    op.create_index("ix_orders_tenant_status", "orders", ["tenant_id", "status"])
    op.create_index("ix_orders_tenant_created", "orders", ["tenant_id", "created_at"])

    op.create_table(
        "coupons",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("discount_amount", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("description", sa.String(120), nullable=False, server_default=""),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("max_uses", sa.Integer(), nullable=True),
        sa.Column("used_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "code", name="uq_coupons_tenant_code"),
    )
    op.create_index("ix_coupons_tenant_id", "coupons", ["tenant_id"])


def downgrade() -> None:
    op.drop_table("coupons")
    op.drop_table("orders")
    op.drop_table("slice_jobs")
    op.drop_table("agent_pairings")
    op.drop_table("printers")
    op.drop_table("slicer_profiles")
    op.drop_table("refresh_tokens")
    op.drop_table("tenant_memberships")
    op.drop_table("tenants")
    op.drop_table("users")
