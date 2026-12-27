from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import ForeignKey
from sqlalchemy import String
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.types import JSON
from ..db import db


class Location(db.Model):
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str]
    latitude: Mapped[str]
    longitude: Mapped[str]
    description: Mapped[str]
    story_source: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    clues: Mapped[list[str]] = mapped_column(
        JSON().with_variant(ARRAY(String), "postgresql"), default=list
    )

    hunt_id: Mapped[int] = mapped_column(ForeignKey("hunt.id"))
    hunt: Mapped["Hunt"] = relationship(back_populates="locations")

    def story_url_for(self, theme):
        # Older hunts only have prose, sometimes with generated search URLs.
        if isinstance(self.story_source, dict) and self.story_source.get("theme") == theme:
            return self.story_source.get("url")
        return None

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "description": self.description,
            "clues": self.clues
        }

    @classmethod
    def from_dict(cls, data):
        new_location = cls(
            name=data.get("name"),
            latitude=data.get("latitude"),
            longitude=data.get("longitude"),
            description=data.get("description"),
            clues=data.get("clues")
        )
        return new_location
