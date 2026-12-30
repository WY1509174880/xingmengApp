"""Story Core V3 ORM models — strictly bound to `TheaterBase` (`xingmeng_theater_v3`).

Zero tables are added to `Base` (`xingmeng_web`), guaranteeing complete physical isolation
from GPT's active branch (`ai-core-lite`) and the main application database.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import utcnow
from app.modules.theater.db import TheaterBase


class StoryV3MemoryRow(TheaterBase):
    """Hot / Warm / Cold archiver for ST Short-Term & Long-Term memory tables.

    Preserves folded short-term rows losslessly via `folded_into_row_id` so players
    can drill down into any compressed long-term row, and JIT recall can retrieve
    exact details even at turn 500 without bloating the prompt window.
    """

    __tablename__ = "story_v3_memory_rows"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    branch_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    source_turn_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    source_turn_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    source_turn_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # 'short' | 'long'
    tier: Mapped[str] = mapped_column(String(16), nullable=False, default="short")
    seq_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    table_name: Mapped[str] = mapped_column(String(64), nullable=False, default="短期记忆")
    turn_range: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    summary_text: Mapped[str] = mapped_column(Text, nullable=False)
    raw_row_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    entities_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)

    # ["public"] or explicit character names e.g. ["player", "林晚"]
    visibility_scope_json: Mapped[list[str]] = mapped_column(JSON, default=lambda: ["public"], nullable=False)

    # Non-null when a short-term row was compressed into a parent long-term row (lossless drill-down!)
    folded_into_row_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    # True when a long-term row aged out of the Hot tail (still searchable via Cold JIT recall)
    is_archived_cold: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # True when player manually edited/pinned this row — never overwritten by AI sync
    user_edited: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    __table_args__ = (
        Index("ix_story_v3_mem_sess_branch_tier", "session_id", "branch_id", "tier", "seq_no"),
    )


class StoryV3EraIndex(TheaterBase):
    """Warm Tier ultra-compact Era Index grouping every 5-10 cold Long-Term rows into 1 line."""

    __tablename__ = "story_v3_era_indices"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    branch_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    start_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    end_seq: Mapped[int] = mapped_column(Integer, nullable=False)
    era_title: Mapped[str] = mapped_column(String(80), nullable=False)
    index_text: Mapped[str] = mapped_column(Text, nullable=False)
    row_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    visibility_scope_json: Mapped[list[str]] = mapped_column(JSON, default=lambda: ["public"], nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class StoryV3TurnEpistemic(TheaterBase):
    """Per-turn semantic cast & visibility metadata (zero regex guessing for private scenes)."""

    __tablename__ = "story_v3_turn_epistemics"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    branch_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    turn_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    turn_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    turn_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    location_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    present_cast_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    visibility_scope_json: Mapped[list[str]] = mapped_column(JSON, default=lambda: ["public"], nullable=False)
    private_placeholder: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class StoryV3WorldLedger(TheaterBase):
    """Incremental World & Immutable Anchors Ledger (port of Theater V3's delta-upsert World Sheet)."""

    __tablename__ = "story_v3_world_ledger"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    branch_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    entity_key: Mapped[str] = mapped_column(String(120), nullable=False)
    entity_name: Mapped[str] = mapped_column(String(120), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(32), default="object", nullable=False)
    location: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    public_facts_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    hidden_facts_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    # Immutable earliest facts (codes, numbers, promises, item transfers) never overwritten by summaries
    immutable_anchors_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    source_turn_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    source_turn_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    __table_args__ = (
        Index("ix_story_v3_world_sess_branch_key", "session_id", "branch_id", "entity_key"),
    )


class StoryV3ActorBelief(TheaterBase):
    """Per-character epistemic ledger with immutable `first_record` and active commitments."""

    __tablename__ = "story_v3_actor_beliefs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    branch_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    actor_name: Mapped[str] = mapped_column(String(80), nullable=False)
    current_location: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    known_facts_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    first_record_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    pending_commitments_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    source_turn_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    source_turn_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    __table_args__ = (
        Index("ix_story_v3_belief_sess_branch_actor", "session_id", "branch_id", "actor_name"),
    )


class StoryV3EpochSummary(TheaterBase):
    """Sliding-window epoch archive ONLY covering turns scrolled out of Layer 3 history window."""

    __tablename__ = "story_v3_epoch_summaries"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    branch_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    start_turn_index: Mapped[int] = mapped_column(Integer, nullable=False)
    end_turn_index: Mapped[int] = mapped_column(Integer, nullable=False)
    summary_text: Mapped[str] = mapped_column(Text, nullable=False)
    anchor_refs_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    visibility_scope_json: Mapped[list[str]] = mapped_column(JSON, default=lambda: ["public"], nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
