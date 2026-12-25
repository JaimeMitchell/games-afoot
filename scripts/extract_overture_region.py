"""Extract regional public place records from Overture Parquet."""
import argparse
import json
import math
from pathlib import Path

import duckdb

parser = argparse.ArgumentParser()
parser.add_argument("source")
parser.add_argument("--lat", type=float, required=True)
parser.add_argument("--lon", type=float, required=True)
parser.add_argument("--radius", type=float, default=1609.344)
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()

assert -90 < args.lat < 90
assert -180 <= args.lon <= 180
assert 0 < args.radius <= 20000

dy = args.radius / 110574
dx = args.radius / (
    111320 * math.cos(math.radians(args.lat))
)

con = duckdb.connect()
con.execute("SET threads=4")
con.execute("INSTALL spatial")
con.execute("LOAD spatial")


if args.source.startswith(("s3://", "https://")):
    con.execute("INSTALL httpfs")
    con.execute("LOAD httpfs")

query = """
SELECT
    id,
    names.primary AS name,
    ST_Y(geometry) AS latitude,
    ST_X(geometry) AS longitude,
    websites,
    addresses,
    confidence,
    operating_status,
    basic_category,
    taxonomy,
    sources
FROM read_parquet(?)
WHERE bbox.xmax >= ?
  AND bbox.xmin <= ?
  AND bbox.ymax >= ?
  AND bbox.ymin <= ?
  AND ST_GeometryType(geometry) = 'POINT'
  AND names.primary IS NOT NULL
"""

result = con.execute(query, [
    args.source,
    args.lon-dx, args.lon+dx,
    args.lat-dy, args.lat+dy
])

columns = [c[0] for c in result.description]
records = result.fetchall()

def distance(lat, lon):
    a = math.radians(lat-args.lat)
    b = math.radians(lon-args.lon)
    h = (
        math.sin(a/2)**2
        + math.cos(math.radians(args.lat))
        * math.cos(math.radians(lat))
        * math.sin(b/2)**2
    )
    return 12742000 * math.asin(math.sqrt(min(1, h)))

unique = {}

for row in records:
    p = dict(zip(columns, row))

    if distance(p["latitude"], p["longitude"]) > args.radius:
        continue

    if not p["id"] or not p["name"].strip():
        continue

    if not p["sources"]:
        continue

    if not all(s.get("license") for s in p["sources"]):
        continue

    unique[p["id"]] = p

args.output.parent.mkdir(parents=True, exist_ok=True)

with args.output.open("w") as f:
    for p in unique.values():
        f.write(json.dumps(p, default=str) + "\n")

print("Bounding-box records:", len(records))
print("Unique regional records:", len(unique))
print("Records with websites:", sum(
    bool(p["websites"]) for p in unique.values()
))
print("Output:", args.output)
