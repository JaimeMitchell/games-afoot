from ..db import db


class SourceCache(db.Model):
    __tablename__ = "source_cache"
    key = db.Column(db.String(512), primary_key=True)
    data = db.Column(db.JSON, nullable=False)
    expires = db.Column(db.BigInteger, nullable=False, index=True)


class CatalogPlace(db.Model):
    __tablename__ = "catalog_place"
    id = db.Column(db.String(512), primary_key=True)
    source = db.Column(db.String(32), nullable=False, index=True)
    latitude = db.Column(db.Float, nullable=False, index=True)
    longitude = db.Column(db.Float, nullable=False, index=True)
    playable = db.Column(db.Boolean, nullable=False)
    data = db.Column(db.JSON, nullable=False)


class ProviderWindow(db.Model):
    __tablename__ = "provider_window"
    provider = db.Column(db.String(256), primary_key=True)
    resume_at = db.Column(db.DateTime(timezone=True), nullable=False)
