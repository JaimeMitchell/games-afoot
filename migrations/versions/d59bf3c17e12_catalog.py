"""Permanent place records independent of player sessions."""
from alembic import op
import sqlalchemy as sa

revision = "d59bf3c17e12"
down_revision = "b246bc4a9021"


def upgrade():
    if sa.inspect(op.get_bind()).has_table("catalog_place"):
        return
    op.create_table("catalog_place",
                    sa.Column("id", sa.String(512), primary_key=True),
                    sa.Column("source", sa.String(32), nullable=False, index=True),
                    sa.Column("latitude", sa.Float, nullable=False, index=True),
                    sa.Column("longitude", sa.Float, nullable=False, index=True),
                    sa.Column("playable", sa.Boolean, nullable=False),
                    sa.Column("data", sa.JSON, nullable=False))


def downgrade():
    op.drop_table("catalog_place")
