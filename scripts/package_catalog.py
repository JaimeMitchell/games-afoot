"""Package public stop records only. No database credentials or network access."""
import argparse
from collections import Counter
from contextlib import closing
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
import zlib

OUTPUT = Path(__file__).resolve().parents[1] / "app/data/places.sqlite3"
FIELDS = set("name latitude longitude summary description overview source tags kind url heritage_url "
             "site_location topics eras district point_source reference parent accounts register".split())


def package(snapshot, dest=OUTPUT):
    tmp = dest.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    counts = Counter()
    profiles = 0
    with closing(sqlite3.connect(tmp)) as conn, gzip.open(snapshot, "rt") as rows:
        conn.execute("CREATE TABLE places (lat REAL, lon REAL, body BLOB NOT NULL)")
        for line in rows:
            row = json.loads(line)
            if row["playable"] is not True:
                continue
            data = {k: v for k, v in row["data"].items() if k in FIELDS}
            lat, lon = data["latitude"], data["longitude"]
            if not (-90 <= lat <= 90 and -180 <= lon <= 180 and data["name"]):
                raise ValueError("Invalid place coordinates or name")
            counts[data["source"]] += 1
            if data.get("heritage_url") and data.get("overview"):
                profiles += 1
            body = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            conn.execute("INSERT INTO places VALUES (?, ?, ?)", (lat, lon, zlib.compress(body.encode())))
        if not profiles or not counts["parks"] or not counts["nrhp"]:
            raise ValueError("Missing narrative profiles or national and park records")
        conn.execute("CREATE INDEX bounds ON places(lat, lon)")
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
        if conn.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("Invalid catalog")
    tmp.replace(dest)
    manifest = dict(sources=counts, profiles=profiles, sha256=hashlib.sha256(dest.read_bytes()).hexdigest())
    dest.with_suffix(".json").write_text(json.dumps(manifest, sort_keys=True, indent=2)+"\n")
    print(f"Packaged {sum(counts.values())} locations with {profiles} archive accounts")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot", type=Path)
    package(parser.parse_args().snapshot)
