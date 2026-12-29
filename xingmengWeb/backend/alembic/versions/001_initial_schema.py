"""001 initial schema for Xingmeng Web unified commercial backend.

Revision ID: 001_initial_schema
Revises:
Create Date: 2026-12-25
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

from app.db import models  # noqa: F401
from app.db.base import Base

revision: str = "001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        bind.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        bind.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
    Base.metadata.create_all(bind=bind)
    if bind.dialect.name == "postgresql":
        bind.execute(text("CREATE INDEX IF NOT EXISTS ix_cards_tags_gin ON cards USING gin (tags)"))
        bind.execute(
            text("CREATE INDEX IF NOT EXISTS ix_memory_facts_entities_gin ON memory_facts USING gin (entities)")
        )
        bind.execute(
            text("CREATE INDEX IF NOT EXISTS ix_memory_facts_knowers_gin ON memory_facts USING gin (knowers)")
        )


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
