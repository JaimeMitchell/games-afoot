import csv
import io
import json
import math
import re
from pathlib import Path
from collections import Counter
import requests

source = Path(
    "data/historical_collections/portland/"
    "portland-historical-documented-90.jsonl"
)

rows = [json.loads(line) for line in source.read_text().splitlines()]
buffer = io.StringIO()
writer = csv.writer(buffer)

def normalize(address):
    address = address.upper().strip()
    address = re.sub(r"^FORMERLY\s+", "", address)
    address = re.sub(r"^(\d+)\s*[-–]\s*\d+", r"\1", address)
    address = re.sub(r"(\d+)TH\b", r"\1TH", address)
    address = address.replace("122TH", "122ND")
    address = address.replace("CAPITAL HWY", "CAPITOL HWY")
    return address

for row in rows:
    if not row["address_review_required"]:
        continue

    for label, address in (
        ("survey", row["site_location"]),
        ("report", row["survey_report"]["address"])
    ):
        address = normalize(address)

        if re.match(r"^\d+\s", address):
            writer.writerow([
                row["public_id"] + ":" + label,
                address, row["city"], row["state"], ""
            ])

response = requests.post(
    "https://geocoding.geo.census.gov/geocoder/locations/addressbatch",
    files={
        "addressFile": (
            "reconciliation.csv",
            buffer.getvalue(),
            "text/csv"
        )
    },
    data={"benchmark": "Public_AR_Current"},
    timeout=(10, 120)
)
response.raise_for_status()

matches = {}

for item in csv.reader(io.StringIO(response.text)):
    if len(item) >= 6 and item[2] == "Match":
        lon, lat = map(float, item[5].split(","))
        matches[item[0]] = {
            "latitude": lat,
            "longitude": lon,
            "matched_address": item[4],
            "match_type": item[3]
        }

def distance(a, b):
    lat1, lat2 = map(math.radians, (
        a["latitude"], b["latitude"]
    ))
    dlat = lat2 - lat1
    dlon = math.radians(b["longitude"] - a["longitude"])

    h = (
        math.sin(dlat / 2)**2
        + math.cos(lat1) * math.cos(lat2)
        * math.sin(dlon / 2)**2
    )
    return 6371000 * 2 * math.asin(min(1, math.sqrt(h)))

for row in rows:
    if not row["address_review_required"]:
        row["reconciliation_status"] = "no_document_conflict"
        continue

    identity = row["public_id"]
    a = matches.get(identity + ":survey")
    b = matches.get(identity + ":report")

    row["address_reconciliation"] = {
        "survey_candidate": a,
        "report_candidate": b
    }

    if a and b:
        meters = round(distance(a, b), 2)
        row["address_reconciliation"]["separation_m"] = meters

        status = (
            "same_vicinity_candidate"
            if meters <= 30
            else "conflicting_coordinates"
        )
    elif a or b:
        status = "single_address_match"
    else:
        status = "alternative_spatial_source_required"

    row["reconciliation_status"] = status

    print(row["name"])
    print(json.dumps(row["address_reconciliation"]))
    print("STATUS:", status, "\n")

output = source.with_name("portland-historical-reconciled-90.jsonl")
output.write_text("".join(
    json.dumps(r, ensure_ascii=False) + "\n" for r in rows
))

assert len(rows) == 90
assert len({r["public_id"] for r in rows}) == 90

print("RESULTS:", Counter(
    r["reconciliation_status"] for r in rows
))
print("Records retained: 90")
print("AI requests: 0")
print("Neon writes: 0")
