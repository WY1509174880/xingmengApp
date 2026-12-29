"""004 M4-M6 commercial schema: checkins, billing plans/orders, banners, taxonomies, moderation, community, BYOK.

Revision ID: 004_m4_m5_m6_commercial
Revises: 003_app_releases_and_ops
Create Date: 2026-12-25 21:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from app.db.types import GUID, JSONType, StringArray

revision = "004_m4_m5_m6_commercial"
down_revision = "003_app_releases_and_ops"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing table extensions
    op.add_column("users", sa.Column("bio", sa.Text(), nullable=False, server_default=""))
    op.add_column("users", sa.Column("reading_prefs_json", JSONType(), nullable=False, server_default="{}"))

    op.add_column(
        "story_sessions",
        sa.Column("disabled_worldbook_ids", StringArray(), nullable=False, server_default="{}"),
    )
    op.add_column(
        "story_sessions",
        sa.Column("is_archived", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "story_sessions",
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_index("ix_story_sessions_is_archived", "story_sessions", ["is_archived"])
    op.create_index("ix_story_sessions_is_deleted", "story_sessions", ["is_deleted"])

    op.add_column("card_comments", sa.Column("tag", sa.String(32), nullable=False, server_default="全部"))
    op.add_column("card_comments", sa.Column("stats_likes", sa.Integer(), nullable=False, server_default="0"))

    # New commercial / ops / community / BYOK tables
    op.create_table(
        "user_checkins",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("user_id", GUID(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("checkin_date", sa.String(10), nullable=False),
        sa.Column("reward_stardust", sa.Numeric(12, 4), nullable=False, server_default="120.0000"),
        sa.Column("streak_days", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "checkin_date", name="uq_user_checkin_date"),
    )
    op.create_index("ix_user_checkins_user_id", "user_checkins", ["user_id"])

    op.create_table(
        "billing_plans",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("plan_kind", sa.String(24), nullable=False, server_default="stardust_pack"),
        sa.Column("price_cny", sa.Numeric(10, 2), nullable=False),
        sa.Column("stardust_amount", sa.Numeric(12, 4), nullable=False, server_default="0.0000"),
        sa.Column("pro_tier", sa.String(32), nullable=True),
        sa.Column("pro_days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("iap_product_id", sa.String(128), nullable=False, server_default=""),
        sa.Column("badge_text", sa.String(40), nullable=False, server_default=""),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "payment_orders",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("order_no", sa.String(64), nullable=False, unique=True),
        sa.Column("user_id", GUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("plan_id", GUID(), sa.ForeignKey("billing_plans.id"), nullable=True),
        sa.Column("channel", sa.String(32), nullable=False, server_default="sandbox"),
        sa.Column("amount_cny", sa.Numeric(10, 2), nullable=False),
        sa.Column("stardust_granted", sa.Numeric(12, 4), nullable=False, server_default="0.0000"),
        sa.Column("pro_tier_granted", sa.String(32), nullable=True),
        sa.Column("pro_days_granted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("external_trade_no", sa.String(128), nullable=False, server_default=""),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("refunded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_payment_orders_order_no", "payment_orders", ["order_no"])
    op.create_index("ix_payment_orders_user_id", "payment_orders", ["user_id"])
    op.create_index("ix_payment_orders_status", "payment_orders", ["status"])

    op.create_table(
        "ops_banners",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("subtitle", sa.String(240), nullable=False, server_default=""),
        sa.Column("badge_text", sa.String(40), nullable=False, server_default=""),
        sa.Column("image_url", sa.Text(), nullable=False, server_default=""),
        sa.Column("target_type", sa.String(24), nullable=False, server_default="card"),
        sa.Column("target_value", sa.String(255), nullable=False, server_default=""),
        sa.Column("platform", sa.String(16), nullable=False, server_default="all"),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_ops_banners_platform", "ops_banners", ["platform"])
    op.create_index("ix_ops_banners_is_enabled", "ops_banners", ["is_enabled"])

    op.create_table(
        "card_taxonomies",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("name", sa.String(48), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False, server_default=""),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_featured", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("kind", "name", name="uq_card_taxonomy_kind_name"),
    )
    op.create_index("ix_card_taxonomies_kind", "card_taxonomies", ["kind"])
    op.create_index("ix_card_taxonomies_is_enabled", "card_taxonomies", ["is_enabled"])

    op.create_table(
        "sensitive_words",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("word", sa.String(80), nullable=False, unique=True),
        sa.Column("level", sa.String(16), nullable=False, server_default="block"),
        sa.Column("category", sa.String(32), nullable=False, server_default="general"),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sensitive_words_word", "sensitive_words", ["word"])

    op.create_table(
        "content_reports",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("reporter_id", GUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("target_type", sa.String(24), nullable=False),
        sa.Column("target_id", sa.String(128), nullable=False),
        sa.Column("reason_code", sa.String(32), nullable=False, server_default="inappropriate"),
        sa.Column("detail", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(24), nullable=False, server_default="open"),
        sa.Column("resolution_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("handled_by", GUID(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_content_reports_reporter_id", "content_reports", ["reporter_id"])
    op.create_index("ix_content_reports_target_type", "content_reports", ["target_type"])
    op.create_index("ix_content_reports_status", "content_reports", ["status"])

    op.create_table(
        "community_posts",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("author_id", GUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("card_id", GUID(), sa.ForeignKey("cards.id"), nullable=True),
        sa.Column("topic", sa.String(40), nullable=False, server_default="剧情分享"),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("excerpt_quote", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default="visible"),
        sa.Column("stats_likes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("stats_comments", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_community_posts_author_id", "community_posts", ["author_id"])
    op.create_index("ix_community_posts_topic", "community_posts", ["topic"])
    op.create_index("ix_community_posts_status", "community_posts", ["status"])

    op.create_table(
        "community_post_comments",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("post_id", GUID(), sa.ForeignKey("community_posts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", GUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="visible"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_community_post_comments_post_id", "community_post_comments", ["post_id"])

    op.create_table(
        "user_follows",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("follower_id", GUID(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("followee_id", GUID(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("follower_id", "followee_id", name="uq_user_follow_pair"),
    )
    op.create_index("ix_user_follows_follower_id", "user_follows", ["follower_id"])
    op.create_index("ix_user_follows_followee_id", "user_follows", ["followee_id"])

    op.create_table(
        "user_byok_configs",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("user_id", GUID(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("provider_type", sa.String(32), nullable=False, server_default="openai_compat"),
        sa.Column("base_url", sa.Text(), nullable=False, server_default=""),
        sa.Column("api_key_encrypted", sa.Text(), nullable=False, server_default=""),
        sa.Column("model_name", sa.String(120), nullable=False, server_default=""),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_user_byok_configs_user_id", "user_byok_configs", ["user_id"])


def downgrade() -> None:
    op.drop_table("user_byok_configs")
    op.drop_table("user_follows")
    op.drop_table("community_post_comments")
    op.drop_table("community_posts")
    op.drop_table("content_reports")
    op.drop_table("sensitive_words")
    op.drop_table("card_taxonomies")
    op.drop_table("ops_banners")
    op.drop_table("payment_orders")
    op.drop_table("billing_plans")
    op.drop_table("user_checkins")
    op.drop_column("card_comments", "stats_likes")
    op.drop_column("card_comments", "tag")
    op.drop_index("ix_story_sessions_is_deleted", table_name="story_sessions")
    op.drop_index("ix_story_sessions_is_archived", table_name="story_sessions")
    op.drop_column("story_sessions", "is_deleted")
    op.drop_column("story_sessions", "is_archived")
    op.drop_column("story_sessions", "disabled_worldbook_ids")
    op.drop_column("users", "reading_prefs_json")
    op.drop_column("users", "bio")
