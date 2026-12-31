from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.config import get_settings
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utcnow
from app.db.types import GUID, JSONType, StringArray, VectorType

# ============================================================
# Domain A: Auth, Sessions & Admin RBAC
# ============================================================


class User(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "users"

    email: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), unique=True, nullable=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    nickname: Mapped[str] = mapped_column(String(64), nullable=False)
    avatar_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    role: Mapped[str] = mapped_column(String(32), default="user", nullable=False)
    pro_tier: Mapped[str] = mapped_column(String(32), default="free", nullable=False)
    pro_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    theme_pref: Mapped[str] = mapped_column(String(16), default="dark", nullable=False)
    bio: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reading_prefs_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)


class UserSession(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "user_sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    refresh_token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    device_type: Mapped[str] = mapped_column(String(32), default="web_desktop", nullable=False)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class AdminAuditLog(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "admin_audit_logs"

    admin_user_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[str] = mapped_column(String(128), nullable=False)
    before_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType(), nullable=True)
    after_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType(), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


# ============================================================
# Domain B: LLM Routing & Local Image Compute Providers
# ============================================================


class LlmProvider(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "llm_providers"

    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    provider_type: Mapped[str] = mapped_column(String(32), nullable=False)
    base_url: Mapped[str] = mapped_column(Text, nullable=False)
    api_key_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    max_concurrency: Mapped[int] = mapped_column(Integer, default=20, nullable=False)
    timeout_sec: Mapped[int] = mapped_column(Integer, default=120, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    extra_headers_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)


class LlmModel(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "llm_models"

    provider_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("llm_providers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    model_key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    upstream_model: Mapped[str] = mapped_column(String(128), nullable=False)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    purpose: Mapped[str] = mapped_column(String(32), default="chat", nullable=False)
    context_window: Mapped[int] = mapped_column(Integer, default=65536, nullable=False)
    supports_reasoning: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    supports_prefix_cache: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    price_input_per_1k: Mapped[Decimal] = mapped_column(Numeric(10, 4), default=Decimal("0.1000"), nullable=False)
    price_cached_input_per_1k: Mapped[Decimal] = mapped_column(Numeric(10, 4), default=Decimal("0.0250"), nullable=False)
    price_output_per_1k: Mapped[Decimal] = mapped_column(Numeric(10, 4), default=Decimal("0.3000"), nullable=False)
    is_pro_only: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class ImageProvider(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "image_providers"

    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    protocol: Mapped[str] = mapped_column(String(32), nullable=False)  # ai-stack-jobs-v1 | comfy-workflow-png | openai-compatible-png
    endpoint: Mapped[str] = mapped_column(Text, nullable=False)
    api_token_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=10, nullable=False, index=True)
    max_concurrency: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    timeout_sec: Mapped[int] = mapped_column(Integer, default=900, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    health_status: Mapped[str] = mapped_column(String(24), default="healthy", nullable=False)
    last_health_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ImageWorkflow(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "image_workflows"

    provider_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("image_providers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    workflow_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    upstream_model: Mapped[str] = mapped_column(String(128), nullable=False)
    operation: Mapped[str] = mapped_column(String(24), default="generate", nullable=False)
    reference_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    size: Mapped[str] = mapped_column(String(24), default="1024x1536", nullable=False)
    spec_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


# ============================================================
# Domain C: Cards, Zero-Sanitize Opening HTML, Assets & MODs
# ============================================================


class Card(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "cards"

    author_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False, index=True)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    subtitle: Mapped[str | None] = mapped_column(String(200), nullable=True)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    card_mode: Mapped[str] = mapped_column(String(24), default="classic_rp", nullable=False, index=True)
    card_genre: Mapped[str] = mapped_column(String(32), default="romance", nullable=False)
    cover_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    tags: Mapped[list[str]] = mapped_column(StringArray(), default=list, nullable=False)

    system_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    first_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Zero-Sanitize: stored verbatim, never HTML-stripped or mutated.
    opening_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    opening_schema_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType(), nullable=True)

    has_inline_cot: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    memory_policy: Mapped[str] = mapped_column(
        String(24), default="hybrid_augment", nullable=False
    )  # native_card_first | hybrid_augment | xingmeng_native
    default_preflight_mode: Mapped[str] = mapped_column(String(16), default="standard", nullable=False)
    default_cot_strategy: Mapped[str] = mapped_column(String(16), default="coexist", nullable=False)
    state_slots_schema_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)
    planted_threads_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType(), default=list, nullable=False)
    theater_manifest_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)

    visibility: Mapped[str] = mapped_column(String(24), default="draft", nullable=False, index=True)
    recommend_weight: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    stats_likes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    stats_plays: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    stats_rating_avg: Mapped[Decimal] = mapped_column(Numeric(4, 2), default=Decimal("0.00"), nullable=False)


class CardAsset(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "card_assets"

    card_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("cards.id", ondelete="CASCADE"), nullable=False, index=True
    )
    asset_type: Mapped[str] = mapped_column(String(24), nullable=False)  # anchor | sprite | background | cg | bgm
    asset_key: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    image_url: Mapped[str] = mapped_column(Text, nullable=False)
    thumb_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_job_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class StCardSource(Base):
    """Immutable private import. Never join this payload into card lists."""
    __tablename__ = "st_card_sources"

    card_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("cards.id", ondelete="CASCADE"), primary_key=True)
    original: Mapped[bytes] = mapped_column(LargeBinary)
    sha256: Mapped[str] = mapped_column(String(64))
    spec: Mapped[str] = mapped_column(String(64))


class WorldbookEntry(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    st_options: Mapped[dict[str, Any] | None] = mapped_column(JSONType(), nullable=True)
    __tablename__ = "worldbook_entries"

    card_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("cards.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    category: Mapped[str] = mapped_column(String(32), default="lore", nullable=False)
    keywords: Mapped[list[str]] = mapped_column(StringArray(), default=list, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    is_constant: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class CardMod(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "card_mods"

    card_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("cards.id", ondelete="CASCADE"), nullable=True, index=True
    )
    mod_type: Mapped[str] = mapped_column(String(24), nullable=False)  # preset | regex | preflight_check
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    author_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("users.id"), nullable=True)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)
    is_official: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_default_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


# ============================================================
# Domain D: Story Sessions, Star Map Branches & Turn Tree (L0)
# ============================================================


class StorySession(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "story_sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False, index=True)
    card_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("cards.id"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    active_branch_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    view_mode: Mapped[str] = mapped_column(String(16), default="reading", nullable=False)  # theater | reading
    model_key: Mapped[str] = mapped_column(String(100), default=lambda: get_settings().default_llm_model, nullable=False)
    preflight_level: Mapped[str] = mapped_column(String(16), default="standard", nullable=False)  # off | standard | strict
    cot_strategy: Mapped[str] = mapped_column(String(16), default="coexist", nullable=False)
    cache_strategy: Mapped[str] = mapped_column(String(16), default="cost_first", nullable=False)
    opening_payload_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)
    enabled_mod_ids: Mapped[list[str]] = mapped_column(StringArray(), default=list, nullable=False)
    disabled_worldbook_ids: Mapped[list[str]] = mapped_column(StringArray(), default=list, nullable=False)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    total_stardust_spent: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0.0000"), nullable=False)
    last_active_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class StoryBranch(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "story_branches"

    session_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("story_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    parent_branch_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("story_branches.id"), nullable=True
    )
    fork_from_turn_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    head_turn_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    turn_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class StoryTurn(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "story_turns"
    __table_args__ = (
        Index("ix_story_turns_branch_idx", "branch_id", "turn_index"),
        Index("ix_story_turns_session_parent", "session_id", "parent_turn_id"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("story_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("story_branches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_turn_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("story_turns.id"), nullable=True
    )
    turn_index: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(24), nullable=False)  # user | assistant | system_opening
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)

    # Display Track (Zero-Sanitize verbatim) vs Prompt Track (details stripped)
    raw_content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    narrative_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    state_block_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    reasoning_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    stage_state_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)
    preflight_memo_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType(), nullable=True)
    consistency_warnings_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType(), default=list, nullable=False)
    inspector_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType(), nullable=True)
    recalled_fact_ids: Mapped[list[str]] = mapped_column(StringArray(), default=list, nullable=False)

    is_bookmarked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


# ============================================================
# Domain E: Five-Layer Event-Sourced Memory System (L1 - L4)
# ============================================================


class MemoryStateSnapshot(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "memory_state_snapshots"

    session_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("story_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("story_branches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    turn_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("story_turns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    turn_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    character_name: Mapped[str] = mapped_column(String(80), nullable=False)
    slots_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)
    source: Mapped[str] = mapped_column(String(16), default="parsed", nullable=False)  # parsed | inferred | user_edit
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class MemoryFact(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "memory_facts"

    session_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("story_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("story_branches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_turn_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("story_turns.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_turn_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    fact_type: Mapped[str] = mapped_column(String(24), default="event", nullable=False)
    text: Mapped[str] = mapped_column(String(200), nullable=False)
    entities: Mapped[list[str]] = mapped_column(StringArray(), default=list, nullable=False)
    location: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    story_time: Mapped[str | None] = mapped_column(String(80), nullable=True)
    knowers: Mapped[list[str]] = mapped_column(StringArray(), default=list, nullable=False)
    quote_ref_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType(), nullable=True)
    importance: Mapped[int] = mapped_column(SmallInteger, default=3, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False, index=True)
    supersedes_fact_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("memory_facts.id"), nullable=True
    )
    last_injected_turn: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(24), default="extracted", nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(VectorType(1536), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class MemoryThread(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "memory_threads"

    session_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("story_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("story_branches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_turn_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("story_turns.id", ondelete="SET NULL"), nullable=True
    )
    source_turn_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    kind: Mapped[str] = mapped_column(String(24), default="mystery", nullable=False)
    one_liner: Mapped[str] = mapped_column(String(200), nullable=False)
    quote_ref_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType(), nullable=True)
    trigger_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)
    importance: Mapped[int] = mapped_column(SmallInteger, default=3, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False, index=True)
    planted_turn_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_touched_turn_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    player_visible: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(24), default="extracted", nullable=False)


class MemorySummary(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "memory_summaries"

    session_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("story_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("story_branches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    level: Mapped[str] = mapped_column(String(16), default="scene", nullable=False)  # scene | chapter | arc
    start_turn_index: Mapped[int] = mapped_column(Integer, nullable=False)
    end_turn_index: Mapped[int] = mapped_column(Integer, nullable=False)
    summary_text: Mapped[str] = mapped_column(Text, nullable=False)
    fact_refs: Mapped[list[str]] = mapped_column(StringArray(), default=list, nullable=False)
    thread_refs: Mapped[list[str]] = mapped_column(StringArray(), default=list, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class MemoryRelation(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "memory_relations"

    session_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("story_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("story_branches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_turn_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("story_turns.id", ondelete="SET NULL"), nullable=True
    )
    source_turn_revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    entity_a: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_b: Mapped[str] = mapped_column(String(80), nullable=False)
    stage: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    addressing: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    attitude_one_liner: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    fact_refs: Mapped[list[str]] = mapped_column(StringArray(), default=list, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


# ============================================================
# Domain F: AI 5-Step Card Studio & Durable Image Jobs
# ============================================================


class AiCardProject(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "ai_card_projects"

    author_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False, index=True)
    target_card_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("cards.id"), nullable=True)
    current_step: Mapped[int] = mapped_column(SmallInteger, default=1, nullable=False)
    draft_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)
    anchor_image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    pack_tier: Mapped[str] = mapped_column(String(24), default="standard_12", nullable=False)
    rebate_status: Mapped[str] = mapped_column(String(24), default="ineligible", nullable=False)


class ImageJob(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "image_jobs"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False, index=True)
    job_kind: Mapped[str] = mapped_column(String(24), nullable=False)  # studio_anchor | studio_batch_asset | stage_freeze_cg
    provider_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("image_providers.id"), nullable=True)
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("image_workflows.id"), nullable=True)
    upstream_job_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("story_sessions.id"), nullable=True)
    turn_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("story_turns.id"), nullable=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("ai_card_projects.id"), nullable=True)
    asset_slot: Mapped[str | None] = mapped_column(String(64), nullable=True)
    prompt_text: Mapped[str] = mapped_column(Text, nullable=False)
    negative_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reference_urls: Mapped[list[str]] = mapped_column(StringArray(), default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="queued", nullable=False, index=True)
    result_image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    thumb_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    hold_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    fallback_history_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType(), default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ============================================================
# Domain G: Stardust Dual-Track Ledger & Token Metering
# ============================================================


class Wallet(Base):
    __tablename__ = "wallets"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    available_stardust: Mapped[Decimal] = mapped_column(Numeric(14, 4), default=Decimal("0.0000"), nullable=False)
    frozen_stardust: Mapped[Decimal] = mapped_column(Numeric(14, 4), default=Decimal("0.0000"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class WalletHold(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "wallet_holds"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="held", nullable=False, index=True)  # held | captured | released
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class WalletLedger(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "wallet_ledger"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    entry_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    delta_stardust: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    balance_after: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    ref_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ref_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    meta_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class TurnUsageRecord(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "turn_usage_records"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False, index=True)
    session_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("story_sessions.id"), nullable=False, index=True)
    turn_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("story_turns.id"), nullable=False, index=True)
    model_key: Mapped[str] = mapped_column(String(100), nullable=False)
    provider_type: Mapped[str] = mapped_column(String(32), nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cached_input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reasoning_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    preflight_input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    preflight_output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    stardust_cost: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0.0000"), nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# ============================================================
# Domain H: Story Books, Community & Consumer Notification Center
# ============================================================


class StoryBook(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "story_books"

    author_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False, index=True)
    session_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("story_sessions.id"), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("story_branches.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    subtitle: Mapped[str | None] = mapped_column(String(200), nullable=True)
    theme_style: Mapped[str] = mapped_column(String(24), default="starlight", nullable=False)
    cover_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    chapters_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType(), default=list, nullable=False)
    visibility: Mapped[str] = mapped_column(String(16), default="private", nullable=False, index=True)
    stats_likes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    stats_views: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class CardComment(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "card_comments"

    card_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("cards.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False)
    parent_comment_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("card_comments.id"), nullable=True
    )
    rating: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    tag: Mapped[str] = mapped_column(String(32), default="全部", nullable=False)
    stats_likes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="visible", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Reaction(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "reactions"
    __table_args__ = (
        UniqueConstraint("user_id", "target_type", "target_id", "reaction", name="uq_reaction_user_target"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(24), nullable=False)  # card | book | comment
    target_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    reaction: Mapped[str] = mapped_column(String(16), nullable=False)  # like | favorite
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Notification(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_recipient_cat_read", "recipient_id", "category", "is_read", "created_at"),
    )

    recipient_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(24), nullable=False)  # like_fav | comment_reply | creator_system
    actor_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("users.id"), nullable=True)
    target_type: Mapped[str] = mapped_column(String(24), nullable=False)
    target_id: Mapped[str] = mapped_column(String(128), nullable=False)
    target_thumb_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    body_preview: Mapped[str] = mapped_column(String(280), default="", nullable=False)
    agg_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# ============================================================
# Domain I: App Releases (Full / Gray Rollout) & System Ops
# ============================================================


class SystemConfig(Base, TimestampMixin):
    __tablename__ = "system_configs"

    config_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value_json: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict, nullable=False)


class AppRelease(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "app_releases"

    platform: Mapped[str] = mapped_column(String(16), nullable=False, index=True)  # android | ios | web
    version_name: Mapped[str] = mapped_column(String(32), nullable=False)
    version_code: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    min_supported_version_code: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    rollout_mode: Mapped[str] = mapped_column(String(16), default="gray", nullable=False)  # full | gray | paused
    gray_percent: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    gray_whitelist: Mapped[list[str]] = mapped_column(StringArray(), default=list, nullable=False)
    download_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    sha256: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    release_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_force_update: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="published", nullable=False, index=True)  # draft | published | rolled_back


# ============================================================
# Domain J: Commercial Billing, Check-ins, Ops, Moderation, Community & BYOK
# ============================================================


class UserCheckin(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "user_checkins"
    __table_args__ = (UniqueConstraint("user_id", "checkin_date", name="uq_user_checkin_date"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    checkin_date: Mapped[str] = mapped_column(String(10), nullable=False)  # YYYY-MM-DD (UTC+8 or UTC)
    reward_stardust: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("120.0000"), nullable=False)
    streak_days: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class BillingPlan(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "billing_plans"

    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    plan_kind: Mapped[str] = mapped_column(String(24), default="stardust_pack", nullable=False)  # stardust_pack | pro_sub
    price_cny: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    stardust_amount: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0.0000"), nullable=False)
    pro_tier: Mapped[str | None] = mapped_column(String(32), nullable=True)  # pro | pro_max
    pro_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    iap_product_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    badge_text: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class PaymentOrder(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "payment_orders"

    order_no: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False, index=True)
    plan_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("billing_plans.id"), nullable=True)
    channel: Mapped[str] = mapped_column(String(32), default="sandbox", nullable=False)  # wechat | alipay | apple_iap | google_play | sandbox
    amount_cny: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    stardust_granted: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal("0.0000"), nullable=False)
    pro_tier_granted: Mapped[str | None] = mapped_column(String(32), nullable=True)
    pro_days_granted: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False, index=True)  # pending | paid | refunded | closed
    external_trade_no: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    refunded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OpsBanner(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "ops_banners"

    title: Mapped[str] = mapped_column(String(120), nullable=False)
    subtitle: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    badge_text: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    image_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    target_type: Mapped[str] = mapped_column(String(24), default="card", nullable=False)  # card | url | theater | studio
    target_value: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    platform: Mapped[str] = mapped_column(String(16), default="all", nullable=False, index=True)  # all | web | android | ios
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)


class CardTaxonomy(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "card_taxonomies"
    __table_args__ = (UniqueConstraint("kind", "name", name="uq_card_taxonomy_kind_name"),)

    kind: Mapped[str] = mapped_column(String(24), nullable=False, index=True)  # genre | tag | theater_mood
    name: Mapped[str] = mapped_column(String(48), nullable=False)
    slug: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_featured: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)


class SensitiveWord(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "sensitive_words"

    word: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    level: Mapped[str] = mapped_column(String(16), default="block", nullable=False)  # block | mask | review
    category: Mapped[str] = mapped_column(String(32), default="general", nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class ContentReport(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "content_reports"

    reporter_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(24), nullable=False, index=True)  # card | comment | book | post | mod
    target_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    reason_code: Mapped[str] = mapped_column(String(32), default="inappropriate", nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="open", nullable=False, index=True)  # open | resolved | dismissed
    resolution_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    handled_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("users.id"), nullable=True)


class CommunityPost(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "community_posts"

    author_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False, index=True)
    card_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("cards.id"), nullable=True, index=True)
    topic: Mapped[str] = mapped_column(String(40), default="剧情分享", nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    excerpt_quote: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="visible", nullable=False, index=True)  # visible | hidden
    stats_likes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    stats_comments: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class CommunityPostComment(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "community_post_comments"

    post_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("community_posts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="visible", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class UserFollow(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "user_follows"
    __table_args__ = (UniqueConstraint("follower_id", "followee_id", name="uq_user_follow_pair"),)

    follower_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    followee_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class UserByokConfig(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "user_byok_configs"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False, index=True
    )
    provider_type: Mapped[str] = mapped_column(String(32), default="openai_compat", nullable=False)
    base_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    api_key_encrypted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    model_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


# Independent theater saves. The public player's view is projected at the API boundary.
class TheaterVersion(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "theater_versions"
    __table_args__ = (UniqueConstraint("work", "digest"),)

    work: Mapped[str] = mapped_column(String(100))
    digest: Mapped[str] = mapped_column(String(64))
    manifest: Mapped[dict[str, Any]] = mapped_column(JSONType())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TheaterSession(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "theater_sessions"
    __table_args__ = (Index("ix_theater_resume", "user_id", "work", "mode", "updated_at"),)

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("users.id"))
    work: Mapped[str] = mapped_column(String(100))
    version_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("theater_versions.id"))
    mode: Mapped[str] = mapped_column(String(12))
    # Starting a free performance leaves the source original's cursor untouched.
    source_turn_id: Mapped[uuid.UUID | None] = mapped_column(GUID())
    cursor: Mapped[uuid.UUID] = mapped_column(GUID())
    generation: Mapped[int] = mapped_column(Integer, default=0)
    pending: Mapped[uuid.UUID | None] = mapped_column(GUID())
    pending_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TheaterBranch(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "theater_branches"

    session_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("theater_sessions.id"), index=True)
    fork_from: Mapped[uuid.UUID | None] = mapped_column(GUID())
    head: Mapped[uuid.UUID] = mapped_column(GUID())


class TheaterTurn(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "theater_turns"
    __table_args__ = (
        UniqueConstraint("session_id", "request_id"),
        Index("ix_theater_parent", "session_id", "parent_id"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("theater_sessions.id"))
    branch_id: Mapped[uuid.UUID] = mapped_column(GUID(), ForeignKey("theater_branches.id"))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), ForeignKey("theater_turns.id"))
    request_id: Mapped[uuid.UUID] = mapped_column(GUID())
    action: Mapped[dict[str, Any]] = mapped_column(JSONType())
    frame: Mapped[dict[str, Any]] = mapped_column(JSONType())
    usage: Mapped[dict[str, Any]] = mapped_column(JSONType(), default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
