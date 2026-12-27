"""Keep a verified story URL and its original hunt theme together."""
from alembic import op
import sqlalchemy as sa

revision = "b89c4016f312"
down_revision = "fa1bb27f0440"


def upgrade():
    if not any(c["name"] == "story_source" for c in sa.inspect(op.get_bind()).get_columns("location")):
        op.add_column("location", sa.Column("story_source", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("location", "story_source")
