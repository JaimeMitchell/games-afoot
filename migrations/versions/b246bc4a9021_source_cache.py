"""Cache only public source material."""
from alembic import op
import sqlalchemy as sa

revision = "b246bc4a9021"
down_revision = "c3d8d86c58dd"


def upgrade():
    if sa.inspect(op.get_bind()).has_table("source_cache"):
        return
    op.create_table("source_cache", sa.Column("key", sa.String(512), primary_key=True),
                    sa.Column("data", sa.JSON(), nullable=False),
                    sa.Column("expires", sa.BigInteger(), nullable=False))
    op.create_index("ix_source_cache_expires", "source_cache", ["expires"])


def downgrade():
    op.drop_table("source_cache")
