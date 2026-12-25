import requests
import json
import time
from concurrent.futures import ThreadPoolExecutor

CASES = [
    ("Detroit", "Michigan", "LGBTQI History"),
    ("Syracuse", "New York", "LGBTQI History"),
    ("Santa Fe", "New Mexico", "Women's History"),
    ("Birmingham", "Alabama", "Black History"),
]

SUBJECTS = {
    "LGBTQI History": [
        "gay lesbian history",
        "queer community history",
        "gay bars leather sexual liberation",
        "LGBT archives",
    ],
    "Women's History": [
        "women suffrage history",
        "women organizations activism",
        "women reproductive rights",
        "women historical landmarks",
    ],
    "Black History": [
        "African American history",
        "Black community landmarks",
        "civil rights history",
        "Black businesses organizations",
    ],
}

HEADERS = {
    "User-Agent": "GamesAfoot/1.0 public historical research"
}

def fetch(url, params):
    r = requests.get(
        url, params=params,
        headers=HEADERS, timeout=(3, 8)
    )
    r.raise_for_status()
    return r.json()

def loc(query):
    data = fetch(
        "https://www.loc.gov/search/",
        {"q": query, "fo": "json", "c": 10}
    )
    return [
        {
            "title": x.get("title"),
            "description": x.get("description"),
            "subject": x.get("subject"),
            "location": x.get("location"),
            "url": x.get("url"),
        }
        for x in data.get("results", [])
    ]

def archive(query):
    data = fetch(
        "https://archive.org/advancedsearch.php",
        {
            "q": query,
            "fl[]": [
                "identifier", "title",
                "description", "subject"
            ],
            "rows": 10,
            "output": "json",
        }
    )
    return [
        {
            **x,
            "url": "https://archive.org/details/"
                   + x["identifier"]
        }
        for x in data.get("response", {}).get("docs", [])
    ]

def dpla(query):
    data = fetch(
        "https://api.dp.la/v2/items",
        {"q": query, "page_size": 10}
    )
    return [
        {
            "record": x.get("sourceResource"),
            "url": x.get("isShownAt"),
        }
        for x in data.get("docs", [])
    ]

def run(task):
    city, theme, query, provider, function = task
    started = time.monotonic()
    try:
        results = function(query)
        return {
            "city": city,
            "theme": theme,
            "provider": provider,
            "query": query,
            "count": len(results),
            "seconds": round(time.monotonic()-started, 3),
            "results": results,
        }
    except Exception as exc:
        return {
            "city": city,
            "provider": provider,
            "query": query,
            "error": str(exc),
        }

tasks = []
for city, state, theme in CASES:
    for subject in SUBJECTS[theme]:
        query = f'"{city}" "{state}" {subject}'
        for provider, function in (
            ("LOC", loc),
            ("Internet Archive", archive),
            ("DPLA", dpla),
        ):
            tasks.append(
                (city, theme, query, provider, function)
            )

started = time.monotonic()
with ThreadPoolExecutor(max_workers=4) as pool:
    for result in pool.map(run, tasks):
        print(json.dumps(result, ensure_ascii=False),
              flush=True)

print("TOTAL SECONDS:", round(time.monotonic()-started, 3))
