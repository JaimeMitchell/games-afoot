import json
import re
import time
from pathlib import Path
from app import create_app
from app.services import catalog, themes
from app.services import place_generator as pg

REPORT = Path.home() / "Desktop/games-afoot-recovered-collections.txt"

REGIONS = {
    "Detroit": (42.3314, -83.0458),
    "Syracuse": (43.0481, -76.1474),
    "Portland": (45.5152, -122.6784),
}

ADDRESS = re.compile(
    r"\b\d{1,5}\s+"
    r"(?:(?:NE|NW|SE|SW|N|S|E|W)\.?\s+)?"
    r"(?:[\w.'’-]+\s+){1,6}"
    r"(?:Street|St|Avenue|Ave|Road|Rd|"
    r"Boulevard|Blvd|Drive|Dr|Lane|Ln|"
    r"Place|Pl|Court|Ct)\b",
    re.I
)

def normalize(value):
    value = str(value or "").casefold()
    value = re.sub(r"[^\w\s]", " ", value)
    for long, short in (
        ("street", "st"), ("avenue", "ave"),
        ("road", "rd"), ("boulevard", "blvd"),
        ("drive", "dr"), ("lane", "ln"),
        ("place", "pl"), ("court", "ct")
    ):
        value = re.sub(r"\b" + long + r"\b", short, value)
    return " ".join(value.split())

def addresses(record):
    tags = record.get("tags") or {}
    values = [
        record.get("address"),
        record.get("site_location"),
        " ".join(str(tags.get(k) or "") for k in (
            "addr:housenumber", "addr:street"
        ))
    ]
    for nested in record.get("evidence_sources") or []:
        if isinstance(nested, dict):
            values.extend([
                nested.get("address"),
                nested.get("site_location")
            ])
    return {
        normalize(m.group())
        for value in values
        for m in ADDRESS.finditer(str(value or ""))
    }

documents = []

for line in REPORT.read_text().splitlines():
    if not line.startswith(("COLLECTION: ", "DOCUMENT: ")):
        continue
    row = json.loads(line.split(": ", 1)[1])
    if row.get("text"):
        documents.append(row)

started = time.monotonic()
matched = 0
unmatched = 0

with create_app().app_context():
    for city, origin in REGIONS.items():
        print("\n=== CITY:", city, "===")

        records = catalog.nearby(
            origin, 20000, None, 20000,
            research=True
        )

        index = {}
        for record in records:
            for address in addresses(record):
                index.setdefault(address, []).append(record)

        print("CATALOG RECORDS:", len(records))
        print("INDEXED ADDRESSES:", len(index))

        seen = set()

        for document in documents:
            if document["city"] != city:
                continue

            text = document["text"]

            for match in ADDRESS.finditer(text):
                address = normalize(match.group())
                key = (document["url"], address)

                if key in seen:
                    continue
                seen.add(key)

                context = text[
                    max(0, match.start()-350):
                    min(len(text), match.end()+900)
                ]

                candidates = index.get(address, [])

                result = {
                    "address": match.group(),
                    "source_url": document["url"],
                    "source_title": document["title"],
                    "documentary_context": context,
                    "catalog_matches": candidates,
                }

                if candidates:
                    matched += 1
                    print("MATCH:", json.dumps(
                        result, ensure_ascii=False, default=str
                    ))
                else:
                    unmatched += 1
                    print("UNMATCHED:", json.dumps(
                        result, ensure_ascii=False, default=str
                    ))

print("\n=== SUMMARY ===")
print("Documents:", len(documents))
print("Address matches:", matched)
print("Unmatched address leads:", unmatched)
print("Seconds:", round(time.monotonic()-started, 3))
print("AI requests: 0")
print("Database writes: 0")
