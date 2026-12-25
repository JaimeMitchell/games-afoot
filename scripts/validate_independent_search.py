import os
import re
import json
import time
import requests
from html.parser import HTMLParser
from urllib.parse import urlparse, parse_qs

CASES = [
    ("Detroit", "Michigan", "LGBTQ historic sites gay bars leather history"),
    ("Syracuse", "New York", "LGBTQ historical landmarks community archives"),
    ("Portland", "Oregon", "queer historical sites sexual liberation"),
    ("Santa Fe", "New Mexico", "women historical sites organizations"),
    ("Seneca Falls", "New York", "women suffrage historical landmarks"),
    ("Birmingham", "Alabama", "Black history civil rights historic sites"),
    ("Savannah", "Georgia", "African American historical landmarks"),
    ("Juneau", "Alaska", "local historical walking tour"),
    ("Honolulu", "Hawaii", "local historical walking tour"),
]

class Results(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and "result__a" in attrs.get("class", "").split():
            url = attrs.get("href", "")
            if url.startswith("//"):
                url = "https:" + url
            parsed = urlparse(url)
            url = parse_qs(parsed.query).get("uddg", [url])[0]
            self.current = {"url": url, "title": ""}

    def handle_data(self, data):
        if self.current is not None:
            self.current["title"] += data

    def handle_endtag(self, tag):
        if tag == "a" and self.current is not None:
            self.rows.append(self.current)
            self.current = None

def duckduckgo(query):
    r = requests.get(
        "https://html.duckduckgo.com/html/",
        params={"q": query},
        headers={"User-Agent": "GamesAfoot historical research"},
        timeout=(3, 8)
    )
    if r.status_code in (202, 403, 429):
        raise PermissionError(f"Provider unavailable: {r.status_code}")
    r.raise_for_status()

    parser = Results()
    parser.feed(r.text)

    if not parser.rows:
        raise RuntimeError("No parseable results; possible challenge")

    return parser.rows[:10]

def brave(query):
    r = requests.get(
        "https://api.search.brave.com/res/v1/web/search",
        params={"q": query, "count": 10},
        headers={
            "Accept": "application/json",
            "X-Subscription-Token": os.environ["BRAVE_SEARCH_API_KEY"]
        },
        timeout=(3, 8)
    )
    if r.status_code in (401, 402, 403, 429):
        raise PermissionError(f"Provider unavailable: {r.status_code}")
    r.raise_for_status()
    return [
        {
            "title": x.get("title"),
            "url": x.get("url"),
            "description": x.get("description")
        }
        for x in r.json().get("web", {}).get("results", [])
    ]

providers = {"DuckDuckGo": duckduckgo}

# Brave is explicitly opt-in to prevent unintended charges.
if (
    os.getenv("BRAVE_SEARCH_API_KEY")
    and os.getenv("ALLOW_BRAVE_SEARCH") == "1"
):
    providers["Brave"] = brave

disabled = set()
started = time.monotonic()

for city, state, subject in CASES:
    query = f'"{city}" "{state}" {subject}'

    for provider, search in providers.items():
        if provider in disabled:
            continue

        t = time.monotonic()
        try:
            rows = search(query)
            print(json.dumps({
                "city": city,
                "provider": provider,
                "query": query,
                "count": len(rows),
                "results": rows,
                "seconds": round(time.monotonic()-t, 3)
            }, ensure_ascii=False), flush=True)

        except Exception as exc:
            print(json.dumps({
                "city": city,
                "provider": provider,
                "error": str(exc)
            }), flush=True)

            if isinstance(exc, (PermissionError, RuntimeError)):
                disabled.add(provider)

        time.sleep(2)

print("TOTAL SECONDS:", round(time.monotonic()-started, 3))
print("DISABLED PROVIDERS:", sorted(disabled))
