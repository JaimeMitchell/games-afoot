"""Read a geographic slice of the release catalog, without a runtime import."""
from contextlib import closing
from copy import deepcopy
from functools import lru_cache
import json
import logging
import math
from pathlib import Path
import sqlite3
import zlib

from flask import current_app, has_app_context
from sqlalchemy import select, or_
from sqlalchemy.exc import SQLAlchemyError
from ..models.source import CatalogPlace as Place, db

BUNDLE = Path(__file__).resolve().parents[1] / "data/places.sqlite3"
LIMIT = 5000


@lru_cache(maxsize=1)
def _community_places():
    """Small, sourced additions distributed alongside the national registry."""
    path = BUNDLE.with_name("community_places.json")
    rows = json.loads(path.read_text(encoding="utf-8"))
    for row in rows:
        account = row["accounts"][0]
        row.update(source="community_archive", overview=account["summary"], account_url=account["url"])
    return rows


def _open():
    return sqlite3.connect(BUNDLE.as_uri() + "?mode=ro&immutable=1", uri=True)


def bundle_ready():
    try:
        with closing(_open()) as conn:
            return (conn.execute("PRAGMA user_version").fetchone() == (1,)
                    and conn.execute("SELECT 1 FROM places LIMIT 1").fetchone() == (1,))
    except sqlite3.Error:
        return False


def _bundled(low, high, ranges):
    sql = "SELECT body FROM places WHERE lat BETWEEN ? AND ?"
    params = [low, high]
    if ranges:
        sql += " AND (" + " OR ".join("lon BETWEEN ? AND ?" for _ in ranges) + ")"
        for left, right in ranges:
            params.extend([left, right])
    with closing(_open()) as conn:
        return [json.loads(zlib.decompress(body)) for body, in
                conn.execute(sql + " LIMIT ?", [*params, LIMIT])]


def nearby(origin, radius, route, limit, *, research=False):
    if not has_app_context():
        return []
    points = route or [origin]
    pad = (limit if route else radius) / 110000
    low, high = min(p[0] for p in points)-pad, max(p[0] for p in points)+pad
    dx = pad / max(.00001, math.cos(math.radians(max(abs(low), abs(high)))))
    offsets = [(p[1]-origin[1]+180) % 360-180 for p in points]
    left, right = origin[1]+min(offsets)-dx, origin[1]+max(offsets)+dx
    ranges = [] if right-left >= 360 else [(left+i, right+i) for i in (-360, 0, 360)]
    query = select(Place.data).where(Place.latitude.between(low, high))
    if not research:
        query = query.where(Place.playable)
    if ranges:
        query = query.where(or_(*(Place.longitude.between(a, b) for a, b in ranges)))
    try:
        with db.engine.connect() as conn:
            records = conn.scalars(query.limit(LIMIT)).all()
    except SQLAlchemyError as error:
        # Report the SQLSTATE without exposing credentials or query parameters.
        original = getattr(error, "orig", None)
        logging.getLogger(__name__).warning(
            "Database place catalog unavailable: %s SQLSTATE=%s",
            type(error).__name__, getattr(original, "pgcode", None) or getattr(original, "sqlstate", None) or "unknown")
        records = []
    if current_app.config["USE_BUNDLED_CATALOG"]:
        try:
            bundled = _bundled(low, high, ranges)
            def identity(row):
                return (row.get("name", "").casefold(), round(float(row["latitude"]), 5), round(float(row["longitude"]), 5))
            seen = {identity(row) for row in records}
            for row in bundled:
                key = identity(row)
                if key not in seen:
                    records.append(row)
                    seen.add(key)
        except (sqlite3.Error, zlib.error, ValueError):
            logging.getLogger(__name__).exception("Release catalog unavailable")
        # Keep independent accounts even when a registry has the same pin.
        # The generator selects a story for the theme before merging sites.
        try:
            records.extend(deepcopy(row) for row in _community_places()
                           if low <= row["latitude"] <= high
                           and (not ranges or any(a <= row["longitude"] <= b for a, b in ranges)))
        except (OSError, ValueError, KeyError, IndexError):
            logging.getLogger(__name__).exception("Community catalog unavailable")
    return records
