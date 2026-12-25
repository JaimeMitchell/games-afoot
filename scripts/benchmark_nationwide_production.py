import json
import time
from pathlib import Path
from unittest.mock import patch
from app import create_app
from app.services import place_generator as pg
from app.services import hosted_ai, discovery_fallback as df

cases = [
    ("Detroit", 42.3314, -83.0458, "LGBTQI History"),
    ("Birmingham", 33.5207, -86.8025, "Black History"),
    ("Santa Fe", 35.6870, -105.9378, "Women's History"),
    ("Juneau", 58.3019, -134.4197, "Hidden History"),
    ("Honolulu", 21.3069, -157.8583, "Hidden History"),
    ("Syracuse", 43.0481, -76.1474, "LGBTQI History"),
    ("Savannah", 32.0809, -81.0912, "Black History"),
    ("Seneca Falls", 42.9106, -76.7966, "Women's History"),
    ("Portland", 45.5152, -122.6784, "LGBTQI History"),
]

app = create_app()
results = []

with app.app_context(), \
     patch.object(hosted_ai, "configured", return_value=False), \
     patch.object(hosted_ai, "complete", return_value={}), \
     patch.object(pg, "_groq_write_clues", return_value={}), \
     patch.object(df, "regional_ai_leads", return_value=[]):

    for city, lat, lon, theme in cases:
        start = time.monotonic()

        result = {"city": city, "theme": theme}

        try:
            places = pg.generate_places(lat, lon, 1, 6, theme)
            result["places"] = places
            result["count"] = len(places)
        except Exception as exc:
            result["error"] = repr(exc)
            result["count"] = 0

        result["seconds"] = round(time.monotonic() - start, 3)
        results.append(result)

        print(json.dumps(result, ensure_ascii=False, default=str), flush=True)

output = Path.home() / "Desktop/games-afoot-nationwide-production.json"

output.write_text(json.dumps(
    results, ensure_ascii=False, indent=2, default=str
))

print("\n=== NATIONWIDE RESULTS ===")
print("Stops:", sum(r["count"] for r in results), "/ 54")
print("Complete games:", sum(r["count"] == 6 for r in results), "/ 9")
print("Under 15 seconds:", sum(r["seconds"] <= 15 for r in results), "/ 9")
print("Errors:", sum("error" in r for r in results))
print("Average seconds:", round(sum(r["seconds"] for r in results)/9, 3))
print("Hosted AI disabled")
