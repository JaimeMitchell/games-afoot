import os
import sys
import time
import subprocess
from pathlib import Path
from copy import deepcopy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
load_dotenv(dotenv_path=ROOT / ".env")

from flask import Flask
from sqlalchemy import select
from app.models.source import CatalogPlace, db
from app.services import discovery_fallback as d
from app.services import catalog, themes

app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ["DATABASE_URL"]
app.config["USE_BUNDLED_CATALOG"] = False
db.init_app(app)

cases = [
    (55683664, "Harvey Milk Plaza", ["lgbt history"]),
    (25045186, "Amelia Bloomer House", ["women's history"]),
    (66283504, "A.M.E. Zion Church", ["black history", "women's history"]),
    (15403245, "Hamilton White House", ["black history"]),
]

report = []
failures = []

def log(message):
    print(message, flush=True)
    report.append(message)

with app.app_context():
    table = CatalogPlace.__table__

    def read_record(identifier):
        with db.engine.connect() as conn:
            row = conn.execute(
                select(table).where(table.c.id == identifier)
            ).mappings().first()
            return deepcopy(dict(row)) if row else None

    for page_id, name, expected_themes in cases:
        log(f"\n=== {name} ===")
        identifier = f"wikipedia/{page_id}"

        try:
            before = read_record(identifier)

            if not before:
                payload = d.get(d.WIKI, {
                    "action": "query",
                    "pageids": str(page_id),
                    "prop": "coordinates|extracts",
                    "exintro": 1,
                    "explaintext": 1,
                    "format": "json"
                })

                page = payload["query"]["pages"][str(page_id)]
                coords = page["coordinates"][0]

                row = {
                    "name": page["title"],
                    "latitude": coords["lat"],
                    "longitude": coords["lon"],
                    "source": "wikipedia",
                    "public_id": identifier,
                    "summary": page["extract"],
                    "url": f"https://en.wikipedia.org/?curid={page_id}",
                    "attribution": "Wikipedia contributors",
                    "license": "CC-BY-SA-4.0"
                }

                d.persist([row])
                before = read_record(identifier)
                assert before, "Initial persistence failed"
                time.sleep(2)

            row = deepcopy(before["data"])
            d.enrich_article_records(
                [row], budget=12, max_pages=1
            )

            assert any(
                e.get("kind") == "full_article"
                for e in row.get("evidence_sources", [])
            ), "Contextual research missing"

            d.persist([row])
            after = read_record(identifier)
            assert after, "Record missing"

            for key in ("latitude", "longitude", "playable"):
                assert before[key] == after[key], f"Changed {key}"

            assert any(
                e.get("kind") == "full_article"
                for e in after["data"].get("evidence_sources", [])
            ), "Evidence lost in database"

            d.persist([row])
            repeated = read_record(identifier)
            assert repeated["data"] == after["data"], "Duplicate evidence"

            nearby = catalog.nearby(
                (after["latitude"], after["longitude"]),
                500, None, 500,
                research=True
            )

            recovered = next(
                (p for p in nearby
                 if p.get("public_id") == identifier),
                None
            )

            assert recovered, "Catalog retrieval failed"

            for theme in expected_themes:
                recognized = bool(themes.evidence(recovered, theme))
                log(f"{theme}: {'PASS' if recognized else 'FAIL'}")
                assert recognized, f"Recognition failed: {theme}"

            log("PASS: persistence, retrieval, preservation and idempotency")

        except Exception as exc:
            failures.append(name)
            log(f"FAIL: {type(exc).__name__}: {exc}")

        time.sleep(2)

log(f"\nPassed: {len(cases)-len(failures)}/{len(cases)}")
log(f"Failed: {failures}")

out = Path.home() / "Desktop/games-afoot-neon-context-validation.txt"
out.write_text("\n".join(report))
subprocess.run(["open", "-R", str(out)])

raise SystemExit(bool(failures))
