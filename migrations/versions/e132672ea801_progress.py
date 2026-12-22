"""Provision progress on new installations and preserve existing active hunts."""
from alembic import op
import sqlalchemy as sa

revision = "e132672ea801"
down_revision = "d59bf3c17e12"


def upgrade():
    inspector = sa.inspect(op.get_bind())
    columns = [
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("hunt_id", sa.Integer, sa.ForeignKey("hunt.id", ondelete="CASCADE"),
                  unique=True, nullable=False),
        sa.Column("current_stop_index", sa.Integer, nullable=False),
        sa.Column("unlocked_clue_level", sa.Integer, nullable=False),
        sa.Column("score", sa.Integer, nullable=False),
        sa.Column("completed_stop_ids", sa.JSON, nullable=False),
        sa.Column("is_complete", sa.Boolean, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]
    if inspector.has_table("progress"):
        missing = {column.name for column in columns} - {
            column["name"] for column in inspector.get_columns("progress")
        }
        if missing:
            raise RuntimeError(f"Existing progress schema lacks {sorted(missing)}")
        return
    op.create_table("progress", *columns)


def downgrade():
    # Older deployments also use this table. Never discard active games.
    pass
