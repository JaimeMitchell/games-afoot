import argparse
import csv
import io
import json
import re
from pathlib import Path
from collections import Counter
import requests

parser = argparse.ArgumentParser()
parser.add_argument("source")
args = parser.parse_args()

source = Path(args.source)
rows = [
    json.loads(line)
    for line in source.read_text().splitlines()
    if line.strip()
]

assert len(rows) == len({r["public_id"] for r in rows})

buffer = io.StringIO()
writer = csv.writer(buffer)
submitted = set()

for row in rows:
    address = row["site_location"]
    address = re.sub(r"^Formerly\s+", "", address, flags=re.I)
    address = re.sub(r"^(\d+)\s*[-–]\s*\d+\b", r"\1", address)
    address = re.sub(r"\b([NSEW])\.([NSEW])\.", r"\1\2", address)

    if not re.match(r"^\d+\s", address):
        row["coordinate_status"] = "requires_spatial_research"
        continue

    writer.writerow([
        row["public_id"],
        address,
        row["city"],
        row["state"],
        ""
    ])

    submitted.add(row["public_id"])

response = requests.post(
    "https://geocoding.geo.census.gov/geocoder/locations/addressbatch",
    files={
        "addressFile": (
            "historical-addresses.csv",
            buffer.getvalue(),
            "text/csv"
        )
    },
    data={"benchmark": "Public_AR_Current"},
    timeout=(10, 120)
)

response.raise_for_status()

matches = {
    item[0]: item
    for item in csv.reader(io.StringIO(response.text))
    if len(item) >= 3
}

for row in rows:
    identity = row["public_id"]

    if identity not in submitted:
        continue

    result = matches.get(identity, [])

    if len(result) >= 6 and result[2] == "Match":
        try:
            lon, lat = map(float, result[5].split(","))

            if not (-180 <= lon <= 180 and -90 <= lat <= 90):
                raise ValueError("Invalid coordinates")

            row["latitude"] = lat
            row["longitude"] = lon
            row["coordinate_status"] = "address_range_candidate"
            row["coordinate_candidate"] = {
                "source": "US Census Geocoder",
                "matched_address": result[4],
                "match_type": result[3],
                "latitude": lat,
                "longitude": lon
            }

        except (ValueError, IndexError):
            row["coordinate_status"] = "requires_spatial_research"
    else:
        row["coordinate_status"] = "requires_spatial_research"

output = source.with_name(source.stem + "-geocoded.jsonl")

output.write_text(
    "".join(
        json.dumps(row, ensure_ascii=False) + "\n"
        for row in rows
    )
)

print("Total records:", len(rows))
print("Addresses submitted:", len(submitted))
print("Coordinate results:", Counter(
    r.get("coordinate_status") for r in rows
))
print("Records discarded: 0")
print("AI requests: 0")
print("Neon writes: 0")
print("Output:", output)

assert len(rows) == len({r["public_id"] for r in rows})
