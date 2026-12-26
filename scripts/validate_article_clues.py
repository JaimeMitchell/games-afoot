"""Small, read-only local live check. No trace dumps or hunt/player persistence."""
import json
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv
load_dotenv()
os.environ["CATALOG_ONLY"]="0"
os.environ["GAMES_AFOOT_ARTICLE_CLUES"]="1"
from app import create_app
from app.db import db
from app.services import discovery_fallback, hosted_ai, place_generator, source_cache

CASES=[
    ("Boston",42.3601,-71.0589,"Hidden History"),
    ("Boston",42.3601,-71.0589,"Architecture & Design"),
    ("Boston",42.3601,-71.0589,"Women's History"),
    ("Boston",42.3601,-71.0589,"Black History"),
    ("Boston",42.3601,-71.0589,"LGBTQI History"),
    ("Kingston",41.927405,-73.996772,"Local Favorites"),
    ("Kingston",41.927405,-73.996772,"LGBTQI History"),
]

def main():
    if not hosted_ai.providers():
        raise SystemExit("No configured hosted AI provider. Stop: this test requires article composition.")
    config=None if os.getenv("DATABASE_URL") else {
        "SQLALCHEMY_DATABASE_URI":"sqlite:///:memory:",
        "SQLALCHEMY_ENGINE_OPTIONS":{}}
    app=create_app(config)
    original_exchange=source_cache.exchange
    def read_only(keys=(),updates=None,deadline=None):
        if updates:
            return {}
        return original_exchange(keys,deadline=deadline)
    report=[]
    output=Path.home()/"Desktop/games-afoot-article-clue-check.json"
    with app.app_context(), patch.object(discovery_fallback,"persist",return_value=None), \
         patch.object(source_cache,"exchange",side_effect=read_only):
        if config is not None:
            db.create_all()
        for city,lat,lon,theme in CASES:
            start=time.monotonic()
            row={"city":city,"theme":theme,"requested":6,"stops":[]}
            try:
                row["stops"]=place_generator.generate_places(lat,lon,1,6,theme)
            except place_generator.PlaceServiceError as exc:
                row["error"]=str(exc)
            row["seconds"]=round(time.monotonic()-start,3)
            row["count"]=len(row["stops"])
            report.append(row)
            output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
            print(f"{city} | {theme}: {row['count']}/6, {row['seconds']}s",flush=True)
    print(f"Report: {output}",flush=True)

if __name__=="__main__":
    main()
