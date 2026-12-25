import json
import re
import time
import hashlib
import requests
from pathlib import Path
from app import create_app
from app.services import themes
from app.services import place_generator as pg

REPORT = Path.home() / "Desktop/games-afoot-historical-addresses.txt"
OUTPUT = Path.home() / "Desktop/games-afoot-resolved-places.jsonl"

# Documentary benchmark fixtures only.
# These are not hardcoded production destinations.
FIXTURES = {
    "928 W McNichols Rd": (
        "Detroit Eagle", "Detroit", "MI"
    ),
    "1501 Holden St": (
        "Former Detroit Eagle", "Detroit", "MI"
    ),
    "303 SW 12th Ave": (
        "Hotel Alma", "Portland", "OR"
    ),
    "2006 SE Ankeny St": (
        "Juniper House", "Portland", "OR"
    ),
    "208 NW 3rd Ave": (
        "Darcelle XV Showplace", "Portland", "OR"
    ),
    "610 SW Alder St": (
        "Selling Building", "Portland", "OR"
    ),
    "1728 NE 40 th Avenue": (
        "Former Portland Women's Theatre Company",
        "Portland", "OR"
    ),
}

def normalize(address):
    address = re.sub(
        r"(\d+)\s+(st|nd|rd|th)\b",
        r"\1\2", address, flags=re.I
    )
    return address.strip()

def geocode(address, city, state):
    response = requests.get(
        "https://geocoding.geo.census.gov/geocoder/locations/address",
        params={
            "street": normalize(address),
            "city": city,
            "state": state,
            "benchmark": "Public_AR_Current",
            "format": "json",
        },
        timeout=(3, 8),
    )
    response.raise_for_status()

    matches = response.json().get(
        "result", {}
    ).get("addressMatches", [])

    valid = []

    for match in matches:
        parts = match.get("addressComponents", {})

        if parts.get("city", "").casefold() != city.casefold():
            continue
        if parts.get("state", "").upper() != state:
            continue

        coordinates = match.get("coordinates", {})
        if "x" not in coordinates or "y" not in coordinates:
            continue

        valid.append(match)

    if len(valid) != 1:
        return None

    return valid[0]

rows = []

for line in REPORT.read_text().splitlines():
    if not line.startswith(("MATCH: ", "UNMATCHED: ")):
        continue

    row = json.loads(line.split(": ", 1)[1])

    if row["address"] in FIXTURES:
        rows.append(row)

started = time.monotonic()
resolved = []
ready = 0

with create_app().app_context():
    for row in rows:
        address = row["address"]
        name, city, state = FIXTURES[address]

        print("\n=== PLACE:", name, "===")

        try:
            match = geocode(address, city, state)

            if not match:
                print("UNRESOLVED:", address)
                continue

            coords = match["coordinates"]

            identity = hashlib.sha256(
                f"{normalize(address)}|{city}|{state}"
                .casefold().encode()
            ).hexdigest()[:24]

            place = {
                "public_id": "historical-address:" + identity,
                "name": name,
                "latitude": coords["y"],
                "longitude": coords["x"],
                "site_location": normalize(address),
                "kind": "building",
                "source": "historical-collection",
                "url": row["source_url"],
                "summary": row["documentary_context"],
                "documentary_evidence": row["documentary_context"],
                "tags": {},
                "aliases": [],
                "evidence_sources": [{
                    "source": "historical-collection",
                    "url": row["source_url"],
                    "documentary_evidence":
                        row["documentary_context"],
                }],
                "coordinate_candidate": {
                    "provider": "US Census Geocoder",
                    "matched_address": match["matchedAddress"],
                    "precision": "address-range estimate",
                },
            }

            print("GEOCODE:", json.dumps(match))
            print("THEME EVIDENCE:",
                  themes.evidence(place, "LGBTQI History"))

            clues = pg._source_clues(
                place, "LGBTQI History", set()
            )

            print("CLUES:", json.dumps(
                clues, ensure_ascii=False
            ))

            place["candidate_clues"] = clues
            resolved.append(place)

            if len(clues) == 3:
                ready += 1

            print("RECORD:", json.dumps(
                place, ensure_ascii=False
            ))

        except Exception:
            import traceback
            traceback.print_exc()

        time.sleep(1)

OUTPUT.write_text(
    "".join(
        json.dumps(p, ensure_ascii=False) + "\n"
        for p in resolved
    )
)

print("\n=== SUMMARY ===")
print("Documented properties:", len(rows))
print("Address coordinates recovered:", len(resolved))
print("Three-clue candidates:", ready)
print("Seconds:", round(time.monotonic()-started, 3))
print("AI requests: 0")
print("Database writes: 0")
print("Candidate dataset:", OUTPUT)
