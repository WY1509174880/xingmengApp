"""003 add system_configs and app_releases tables for APP full/gray rollout and maintenance switch.

Revision ID: 003_app_releases_and_ops
Revises: 002_memory_policy_lenses
Create Date: 2026-12-25
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.types import GUID, JSONType, StringArray

revision: str = "003_app_releases_and_ops"
down_revision: str | None = "002_memory_policy_lenses"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "system_configs",
        sa.Column("config_key", sa.String(length=64), primary_key=True),
        sa.Column("value_json", JSONType(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "app_releases",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("platform", sa.String(length=16), nullable=False),
        sa.Column("version_name", sa.String(length=32), nullable=False),
        sa.Column("version_code", sa.Integer(), nullable=False),
        sa.Column("min_supported_version_code", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("rollout_mode", sa.String(length=16), nullable=False, server_default="gray"),
        sa.Column("gray_percent", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("gray_whitelist", StringArray(), nullable=False, server_default="{}"),
        sa.Column("download_url", sa.Text(), nullable=False, server_default=""),
        sa.Column("sha256", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("release_notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("is_force_update", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="published"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_app_releases_platform", "app_releases", ["platform"])
    op.create_index("ix_app_releases_version_code", "app_releases", ["version_code"])
    op.create_index("ix_app_releases_status", "app_releases", ["status"])


def downgrade() -> None:
    op.drop_table("app_releases")
    op.drop_table("system_configs")
