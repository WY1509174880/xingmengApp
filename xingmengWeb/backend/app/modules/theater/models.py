"""Isolated SQLAlchemy models for Epistemic Stage V3 (stored in `xingmeng_theater_v3`).

Zero foreign keys into `xingmeng_web` — completely self-contained schema supporting:
  - Copy-on-read tree branching & O(1) rollback (`TheaterBranch` + `TheaterTurn.parent_turn_id`)
  - Point-in-time world & scene snapshots (`TheaterWorldSnapshot`)
  - Physically partitioned per-actor immutable inboxes (`TheaterActorEvent`)
  - Actor-local belief sheets with WAL watermark & immutable first_record (`TheaterActorBelief`)
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import utcnow
from app.db.types import GUID, JSONType
from app.modules.theater.db import TheaterBase


class TheaterSession(TheaterBase):
    __tablename__ = "theater_sessions"

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    source_card_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    world_public: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Strictly server-side / director-only secret. NEVER returned to standard player endpoints.
    author_secret: Mapped[str] = mapped_column(Text, default="", nullable=False)
    canon_beats_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)
    active_branch_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    model_key: Mapped[str] = mapped_column(String(100), default="deepseek-v4.1-flash", nullable=False)
    batch_every: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class TheaterBranch(TheaterBase):
    __tablename__ = "theater_branches"

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("theater_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    parent_branch_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("theater_branches.id", ondelete="SET NULL"), nullable=True
    )
    fork_from_turn_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    head_turn_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    turn_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class TheaterTurn(TheaterBase):
    __tablename__ = "theater_turns"
    __table_args__ = (
        Index("ix_theater_turns_branch_idx", "branch_id", "turn_index"),
        Index("ix_theater_turns_session_parent", "session_id", "parent_turn_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("theater_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("theater_branches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_turn_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("theater_turns.id", ondelete="SET NULL"), nullable=True
    )
    turn_index: Mapped[int] = mapped_column(Integer, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)

    player_input: Mapped[str] = mapped_column(Text, default="", nullable=False)
    explicit_action_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType(), nullable=True)
    mode_used: Mapped[str] = mapped_column(String(24), default="isolated_multi", nullable=False)
    location_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)

    stage_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)
    speeches_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType(), default=list, nullable=False)
    splitter_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)
    audit_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class TheaterWorldSnapshot(TheaterBase):
    """Point-in-time world ledger & scene snapshot bound to a specific turn + revision."""

    __tablename__ = "theater_world_snapshots"
    __table_args__ = (
        Index("ix_theater_wsnap_branch_turn", "branch_id", "turn_index"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("theater_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("theater_branches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    turn_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("theater_turns.id", ondelete="CASCADE"), nullable=True, index=True
    )
    turn_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    turn_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    location_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    actors_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)
    on_call_json: Mapped[list[str]] = mapped_column(JSONType(), default=list, nullable=False)
    last_actor_id: Mapped[str | None] = mapped_column(String(48), nullable=True)

    world_watermark_turn: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    world_entities_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType(), default=list, nullable=False)
    beat_chain_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType(), default=list, nullable=False)
    public_beats_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType(), default=list, nullable=False)
    pending_world_log_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType(), default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class TheaterActorEvent(TheaterBase):
    """Immutable per-actor sensory inbox (`inbox[p]`), physically scoped by actor_id & turn."""

    __tablename__ = "theater_actor_events"
    __table_args__ = (
        Index("ix_theater_aev_session_actor_turn", "session_id", "actor_id", "turn_index"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("theater_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("theater_branches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    turn_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("theater_turns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    turn_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    turn_index: Mapped[int] = mapped_column(Integer, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    actor_id: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)  # sensory_in | item_reveal | self_say | heard_other
    channel: Mapped[str] = mapped_column(String(32), default="当面", nullable=False)
    source: Mapped[str] = mapped_column(String(48), default="player", nullable=False)
    location_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class TheaterActorBelief(TheaterBase):
    """Actor-local consolidated belief sheet (`belief_sheet[p]`) with WAL watermark."""

    __tablename__ = "theater_actor_beliefs"
    __table_args__ = (
        Index("ix_theater_abelief_session_actor_turn", "session_id", "actor_id", "turn_index"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("theater_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("theater_branches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    turn_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("theater_turns.id", ondelete="CASCADE"), nullable=True, index=True
    )
    turn_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    turn_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    actor_id: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    watermark_turn: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pinned_anchors_json: Mapped[list[str]] = mapped_column(JSONType(), default=list, nullable=False)
    entity_beliefs_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType(), default=list, nullable=False)
    archived_beliefs_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType(), default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
