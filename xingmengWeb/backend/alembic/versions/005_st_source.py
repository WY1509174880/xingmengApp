"""Keep imported ST source private, retain per-entry settings on new cards only."""
from alembic import op
import sqlalchemy as sa
from app.db.types import GUID, JSONType

revision = "005_st_source"
down_revision = "004_m4_m5_m6_commercial"
branch_labels = depends_on = None


def upgrade():
    # 001 bootstraps from current Base for new installations.
    db = sa.inspect(op.get_bind())
    if "st_card_sources" not in db.get_table_names():
        op.create_table(
            "st_card_sources",
            sa.Column("card_id", GUID(), sa.ForeignKey("cards.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("original", sa.LargeBinary(), nullable=False),
            sa.Column("sha256", sa.String(64), nullable=False),
            sa.Column("spec", sa.String(64), nullable=False),
        )
    if "st_options" not in {c["name"] for c in db.get_columns("worldbook_entries")}:
        op.add_column("worldbook_entries", sa.Column("st_options", JSONType(), nullable=True))


def downgrade():
    op.drop_column("worldbook_entries", "st_options")
    op.drop_table("st_card_sources")
