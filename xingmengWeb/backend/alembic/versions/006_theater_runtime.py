"""Separate versions, sessions, branches and immutable theater snapshots."""

from alembic import op
import sqlalchemy as sa
from app.db.types import GUID, JSONType

revision = "006_theater_runtime"
down_revision = "005_st_source"
branch_labels = depends_on = None


def upgrade():
    # Migration 001 uses current metadata on empty databases.
    names = set(sa.inspect(op.get_bind()).get_table_names())
    col = sa.Column
    timestamp = sa.DateTime(timezone=True)
    if "theater_versions" not in names:
        op.create_table(
            "theater_versions",
            col("id", GUID(), primary_key=True),
            col("work", sa.String(100), nullable=False),
            col("digest", sa.String(64), nullable=False),
            col("manifest", JSONType(), nullable=False),
            col("created_at", timestamp, nullable=False),
            sa.UniqueConstraint("work", "digest"),
        )
    if "theater_sessions" not in names:
        op.create_table(
            "theater_sessions",
            col("id", GUID(), primary_key=True),
            col("user_id", GUID(), sa.ForeignKey("users.id"), nullable=False),
            col("work", sa.String(100), nullable=False),
            col("version_id", GUID(), sa.ForeignKey("theater_versions.id"), nullable=False),
            col("mode", sa.String(12), nullable=False),
            col("source_turn_id", GUID()),
            col("cursor", GUID(), nullable=False),
            col("generation", sa.Integer, nullable=False),
            col("pending", GUID()),
            col("pending_until", timestamp),
            col("created_at", timestamp, nullable=False),
            col("updated_at", timestamp, nullable=False),
        )
        op.create_index("ix_theater_resume", "theater_sessions", ["user_id", "work", "mode", "updated_at"])
    if "theater_branches" not in names:
        op.create_table(
            "theater_branches",
            col("id", GUID(), primary_key=True),
            col("session_id", GUID(), sa.ForeignKey("theater_sessions.id"), nullable=False),
            col("fork_from", GUID()),
            col("head", GUID(), nullable=False),
        )
        op.create_index("ix_theater_branches_session_id", "theater_branches", ["session_id"])
    if "theater_turns" not in names:
        op.create_table(
            "theater_turns",
            col("id", GUID(), primary_key=True),
            col("session_id", GUID(), sa.ForeignKey("theater_sessions.id"), nullable=False),
            col("branch_id", GUID(), sa.ForeignKey("theater_branches.id"), nullable=False),
            col("parent_id", GUID(), sa.ForeignKey("theater_turns.id")),
            col("request_id", GUID(), nullable=False),
            col("action", JSONType(), nullable=False),
            col("frame", JSONType(), nullable=False),
            col("usage", JSONType(), nullable=False),
            col("created_at", timestamp, nullable=False),
            sa.UniqueConstraint("session_id", "request_id"),
        )
        op.create_index("ix_theater_parent", "theater_turns", ["session_id", "parent_id"])


def downgrade():
    for name in ("theater_turns", "theater_branches", "theater_sessions", "theater_versions"):
        op.drop_table(name)
