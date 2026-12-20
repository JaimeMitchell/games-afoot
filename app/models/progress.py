from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from ..db import db


class Progress(db.Model):
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    hunt_id: Mapped[int] = mapped_column(
        ForeignKey("hunt.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    current_stop_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unlocked_clue_level: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completed_stop_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    is_complete: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    hunt: Mapped["Hunt"] = relationship(back_populates="progress")

    def to_dict(self):
        return {
            "id": self.id,
            "hunt_id": self.hunt_id,
            "current_stop_index": self.current_stop_index,
            "unlocked_clue_level": self.unlocked_clue_level,
            "score": self.score,
            "completed_stop_ids": list(self.completed_stop_ids or []),
            "is_complete": self.is_complete,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
