import requests
import json
import time
from concurrent.futures import ThreadPoolExecutor

API = "https://en.wikipedia.org/w/api.php"

CASES = [
    ("Detroit", "Michigan", "LGBTQI"),
    ("Syracuse", "New York", "LGBTQI"),
    ("Portland", "Oregon", "LGBTQI"),
    ("Santa Fe", "New Mexico", "women"),
    ("Seneca Falls", "New York", "women"),
    ("Birmingham", "Alabama", "Black"),
    ("Savannah", "Georgia", "Black"),
    ("Juneau", "Alaska", "hidden"),
    ("Honolulu", "Hawaii", "hidden"),
]

TERMS = {
    "LGBTQI": [
        "LGBT history",
        "gay lesbian landmarks",
        "gay bars leather culture",
        "queer community history",
        "sexual liberation history",
    ],
    "women": [
        "women history landmarks",
        "women suffrage",
        "women organizations history",
        "women activism",
    ],
    "Black": [
        "African American history",
        "Black historic landmarks",
        "civil rights sites",
        "Black businesses history",
    ],
    "hidden": [
        "historic buildings",
        "local history landmarks",
        "historic districts",
    ],
}

def get(**params):
    r = requests.get(
        API,
        params={"format": "json", **params},
        headers={
            "User-Agent":
            "GamesAfoot/1.0 public historical research"
        },
        timeout=(3, 6),
    )
    r.raise_for_status()
    data = r.json()
    if "error" in data:
        raise RuntimeError(data["error"])
    return data

def discover(case):
    city, state, theme = case
    started = time.monotonic()
    pages = {}
    errors = []

    for term in TERMS[theme]:
        try:
            data = get(
                action="query",
                list="search",
                srsearch=f'"{city}" {state} {term}',
                srlimit=8,
            )
            for row in data.get("query", {}).get("search", []):
                pages[row["pageid"]] = row["title"]
        except Exception as exc:
            errors.append(str(exc))

    collections = []
    linked_titles = set()

    if pages:
        try:
            data = get(
                action="query",
                pageids="|".join(map(str, pages)),
                prop="extracts|links|coordinates",
                explaintext=1,
                exintro=1,
                exlimit="max",
                plnamespace=0,
                pllimit=500,
                colimit=50,
            )

            for page in data.get("query", {}).get("pages", {}).values():
                collections.append({
                    "title": page.get("title"),
                    "pageid": page.get("pageid"),
                    "summary": page.get("extract"),
                    "coordinates": page.get("coordinates", []),
                    "links": page.get("links", []),
                })
                linked_titles.update(
                    link["title"]
                    for link in page.get("links", [])
                    if "title" in link
                )
        except Exception as exc:
            errors.append(str(exc))

    locations = []
    titles = sorted(linked_titles)

    for i in range(0, len(titles), 50):
        try:
            data = get(
                action="query",
                titles="|".join(titles[i:i+50]),
                prop="coordinates|description",
                redirects=1,
                colimit=50,
            )

            for page in data.get("query", {}).get("pages", {}).values():
                if page.get("coordinates"):
                    locations.append({
                        "name": page.get("title"),
                        "pageid": page.get("pageid"),
                        "description": page.get("description"),
                        "coordinates": page["coordinates"],
                        "url": "https://en.wikipedia.org/?curid="
                               + str(page["pageid"]),
                    })
        except Exception as exc:
            errors.append(str(exc))

    return {
        "city": city,
        "theme": theme,
        "seconds": round(time.monotonic()-started, 3),
        "collections": collections,
        "linked_locations": locations,
        "collection_count": len(collections),
        "coordinate_count": len(locations),
        "errors": errors,
    }

with ThreadPoolExecutor(max_workers=2) as pool:
    for result in pool.map(discover, CASES):
        print(json.dumps(result, ensure_ascii=False), flush=True)
