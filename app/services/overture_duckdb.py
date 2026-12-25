"""Bounded Overture place queries using DuckDB."""

import math
import struct
import tempfile
import time
from functools import lru_cache
from pathlib import Path

import requests


@lru_cache(maxsize=1)
def release_for_hour(hour):
    response = requests.get(
        "https://stac.overturemaps.org/catalog.json",
        timeout=(2, 3),
    )
    response.raise_for_status()
    return response.json()["latest"]


def decode_point(value):
    data = bytes(value)
    if len(data) != 21 or data[0] not in (0, 1):
        raise ValueError("Invalid WKB point")

    endian = "<" if data[0] == 1 else ">"
    kind, x, y = struct.unpack(endian + "Idd", data[1:])

    if kind != 1 or not all(map(math.isfinite, (x, y))):
        raise ValueError("Invalid point coordinates")

    return y, x


def read_places(bbox, deadline):
    import duckdb

    if time.monotonic() >= deadline:
        return

    release = release_for_hour(int(time.time() // 3600))
    west, south, east, north = bbox
    bounds = [east, west, north, south]

    where = """
        bbox.xmin < ? AND bbox.xmax > ?
        AND bbox.ymin < ? AND bbox.ymax > ?
    """

    fields = [
        "id", "geometry", "names", "websites",
        "addresses", "confidence", "taxonomy",
        "basic_category", "operating_status", "sources",
    ]

    extension_dir = Path(tempfile.gettempdir()) / "ga-duckdb"
    extension_dir.mkdir(exist_ok=True)

    with duckdb.connect() as db:
        db.execute(
            "SET extension_directory = ?",
            [str(extension_dir)]
        )
        db.execute("INSTALL httpfs")
        db.execute("LOAD httpfs")
        db.execute("SET s3_region='us-west-2'")
        db.execute("SET http_timeout=5")
        db.execute("SET http_retries=0")
        db.execute("SET threads=2")
        db.execute("SET memory_limit='256MB'")
        db.execute("SET enable_geoparquet_conversion=false")

        if time.monotonic() >= deadline:
            return

        paths = [
            row[0] for row in db.execute(
                "SELECT assets.aws.alternate.s3.href "
                "FROM read_parquet(?) "
                "WHERE collection='place' "
                "AND type='Feature' AND " + where,
                [
                    f"https://stac.overturemaps.org/"
                    f"{release}/collections.parquet"
                ] + bounds,
            ).fetchall()
        ]

        if not paths or time.monotonic() >= deadline:
            return

        cursor = db.execute(
            "SELECT " + ", ".join(fields)
            + " FROM read_parquet(?) WHERE " + where,
            [paths] + bounds,
        )

        while time.monotonic() < deadline:
            rows = cursor.fetchmany(512)
            if not rows:
                break

            for row in rows:
                yield dict(zip(fields, row))
