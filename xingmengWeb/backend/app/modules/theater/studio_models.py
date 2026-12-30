"""Isolated SQLAlchemy models for Theater AI Creation Studio (in `xingmeng_theater_v3`).

Supports the author-first pre-production workflow:
  1. Multi-character outline & beat authoring (`TheaterWork`)
  2. Anchor-first dynamic shot list & multi-candidate asset review (`TheaterWorkAsset`)
  3. Non-blocking async batch & single-slot generation jobs (`TheaterWorkAssetJob`)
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


class TheaterWork(TheaterBase):
    """Author-editable multi-character Theater work with immutable published snapshot."""

    __tablename__ = "theater_works"

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    author_user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    subtitle: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    genre: Mapped[str] = mapped_column(String(48), default="悬疑", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    cover_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    # draft | production | published | archived
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    model_key: Mapped[str] = mapped_column(String(100), default="deepseek-v4.1-flash", nullable=False)

    # World & Epistemic Authoring Data
    world_public: Mapped[str] = mapped_column(Text, default="", nullable=False)
    author_secret: Mapped[str] = mapped_column(Text, default="", nullable=False)
    start_location: Mapped[str] = mapped_column(String(120), default="开场场景", nullable=False)

    # Multi-character roster: [{id, name, role_type, persona, visual_anchors, outfits, present_at_start}]
    actors_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType(), default=list, nullable=False)
    # Open-schema initial entities/props: [{name, aliases, visible, location, hidden, need_prop_art}]
    entities_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType(), default=list, nullable=False)
    # Author-refined beat graph: [{id, parent_id, title, beat_type, location, present_actors, objective, conflict, offrail_allowance}]
    outline_beats_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType(), default=list, nullable=False)
    # Runtime fallback policy when players go off-rail to an unprepared location/combination
    runtime_policy_json: Mapped[dict[str, Any]] = mapped_column(
        JSONType(),
        default=lambda: {
            "allow_realtime_fallback": True,
            "fallback_min_turns_in_place": 2,
            "max_realtime_imgs_per_session": 6,
            "prefer_pregenerated_assets": True,
        },
        nullable=False,
    )

    # Immutable snapshot frozen at publish time so ongoing draft edits never break live players
    published_snapshot_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType(), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class TheaterWorkAsset(TheaterBase):
    """Dynamic shot-list item derived from outline/cast, supporting anchor dependencies & multi-candidate review."""

    __tablename__ = "theater_work_assets"
    __table_args__ = (
        Index("ix_theater_wasset_work_key", "work_id", "asset_key", unique=True),
        Index("ix_theater_wasset_work_kind_status", "work_id", "asset_kind", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    work_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("theater_works.id", ondelete="CASCADE"), nullable=False, index=True
    )
    asset_key: Mapped[str] = mapped_column(String(80), nullable=False)
    # anchor | sprite | background | prop | cg_single | cg_multi
    asset_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)

    actor_ids_json: Mapped[list[str]] = mapped_column(JSONType(), default=list, nullable=False)
    beat_ids_json: Mapped[list[str]] = mapped_column(JSONType(), default=list, nullable=False)
    location_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    outfit_key: Mapped[str] = mapped_column(String(48), default="default", nullable=False)
    expression_key: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    mood_tone: Mapped[str] = mapped_column(String(32), default="calm", nullable=False)

    prompt_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    negative_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # References to anchor/background asset_keys — enforces anchor-first derivation (never chained drift!)
    reference_asset_keys_json: Mapped[list[str]] = mapped_column(JSONType(), default=list, nullable=False)

    # planned | queued | generating | review_pending | approved | rejected | failed
    status: Mapped[str] = mapped_column(String(24), default="planned", nullable=False)
    image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    thumb_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    # History of generated candidates so author can compare & pick the cleanest render
    candidates_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType(), default=list, nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class TheaterWorkAssetJob(TheaterBase):
    """Durable async generation job record for Studio pre-production & runtime fallback images."""

    __tablename__ = "theater_work_asset_jobs"
    __table_args__ = (
        Index("ix_theater_wjob_work_status", "work_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    work_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("theater_works.id", ondelete="CASCADE"), nullable=True, index=True
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("theater_work_assets.id", ondelete="SET NULL"), nullable=True, index=True
    )
    session_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    turn_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    author_user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)

    # studio_pregen | runtime_fallback
    job_scope: Mapped[str] = mapped_column(String(24), default="studio_pregen", nullable=False)
    provider_hint: Mapped[str] = mapped_column(String(32), default="auto", nullable=False)
    prompt_snapshot: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reference_urls_json: Mapped[list[str]] = mapped_column(JSONType(), default=list, nullable=False)

    # queued | running | succeeded | failed | cancelled
    status: Mapped[str] = mapped_column(String(24), default="queued", nullable=False, index=True)
    result_image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    thumb_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
