"""Coordinate geocoding across serverless workers."""
from alembic import op
import sqlalchemy as sa

revision = "fa1bb27f0440"
down_revision = "f917f226a110"


def upgrade():
    if not sa.inspect(op.get_bind()).has_table("provider_window"):
        op.create_table("provider_window",
                        sa.Column("provider", sa.String(256), primary_key=True),
                        sa.Column("resume_at", sa.DateTime(timezone=True), nullable=False))


def downgrade():
    op.drop_table("provider_window")
