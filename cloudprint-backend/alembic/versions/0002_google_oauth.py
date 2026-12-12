"""Add Google OAuth fields to users table and make password_hash nullable.

Revision ID: 0002_google_oauth
Revises: 0001_saas_core
Create Date: 2026-12-13
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0002_google_oauth"
down_revision = "0001_saas_core"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("google_sub", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("avatar_url", sa.String(length=512), nullable=False, server_default=""))
        batch_op.alter_column("password_hash", existing_type=sa.String(length=255), nullable=True)
        batch_op.create_index("ix_users_google_sub", ["google_sub"], unique=True)


def downgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_index("ix_users_google_sub")
        batch_op.alter_column("password_hash", existing_type=sa.String(length=255), nullable=False)
        batch_op.drop_column("avatar_url")
        batch_op.drop_column("google_sub")
