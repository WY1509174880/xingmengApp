"""002 add memory_policy, L1 tri-state/inspector, player_visible anti-spoiler, and soft-delete turn support.

Revision ID: 002_memory_policy_lenses
Revises: 001_initial_schema
Create Date: 2026-12-25
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.types import JSONType, StringArray

revision: str = "002_memory_policy_lenses"
down_revision: str | None = "001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "cards",
        sa.Column("memory_policy", sa.String(length=24), nullable=False, server_default="hybrid_augment"),
    )
    op.add_column(
        "story_turns",
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_story_turns_is_deleted", "story_turns", ["is_deleted"])
    op.add_column(
        "story_turns",
        sa.Column("inspector_json", JSONType(), nullable=True),
    )
    op.add_column(
        "story_turns",
        sa.Column("recalled_fact_ids", StringArray(), nullable=False, server_default="{}"),
    )
    op.add_column(
        "memory_threads",
        sa.Column("player_visible", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.create_index("ix_memory_threads_player_visible", "memory_threads", ["player_visible"])


def downgrade() -> None:
    op.drop_index("ix_memory_threads_player_visible", table_name="memory_threads")
    op.drop_column("memory_threads", "player_visible")
    op.drop_column("story_turns", "recalled_fact_ids")
    op.drop_column("story_turns", "inspector_json")
    op.drop_index("ix_story_turns_is_deleted", table_name="story_turns")
    op.drop_column("story_turns", "is_deleted")
    op.drop_column("cards", "memory_policy")
