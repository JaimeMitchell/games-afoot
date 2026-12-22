"""Bind new hunts to the creating browser without exposing legacy records."""
from alembic import op
import sqlalchemy as sa

revision = "f917f226a110"
down_revision = "e132672ea801"


def upgrade():
    if "owner_digest" not in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("hunt")}:
        op.add_column("hunt", sa.Column("owner_digest", sa.String(64), nullable=True))


def downgrade():
    op.drop_column("hunt", "owner_digest")
