import json
import re
import time
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse, urldefrag
from concurrent.futures import ThreadPoolExecutor

from app.services import website_research as wr

report = Path.home() / "Desktop/games-afoot-independent-search.txt"

class CollectionParser(HTMLParser):
    def __init__(self, url):
        super().__init__()
        self.url = url
        self.links = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        href = dict(attrs).get("href", "")
        url = urldefrag(urljoin(self.url, href))[0]
        parsed = urlparse(url)

        if parsed.scheme not in ("http", "https"):
            return
        if parsed.username or parsed.password:
            return
        if url == self.url:
            return

        self.current = {"url": url, "title": ""}

    def handle_data(self, data):
        if self.current is not None:
            self.current["title"] += data

    def handle_endtag(self, tag):
        if tag == "a" and self.current is not None:
            self.current["title"] = " ".join(
                self.current["title"].split()
            )
            if self.current["title"]:
                self.links.append(self.current)
            self.current = None

def priority(row):
    text = (
        row.get("title", "") + " " +
        row.get("url", "")
    ).casefold()

    return sum(
        term in text for term in (
            "history", "historic", "heritage",
            "archive", "collection", "preservation",
            "landmark", "walking tour", "activism",
            "remember", "library", "oral history"
        )
    )

def recover(row):
    started = time.monotonic()
    result = dict(row)

    try:
        html = wr.fetch(row["url"], raw=True)

        if not html:
            raise RuntimeError("No HTML returned")

        parser = CollectionParser(row["url"])
        parser.feed(html)

        text_parser = wr.Text()
        text_parser.feed(html)

        links = {}
        for link in parser.links:
            links.setdefault(link["url"], link)

        ranked = sorted(
            links.values(),
            key=priority,
            reverse=True
        )

        result.update({
            "text": " ".join(
                " ".join(text_parser.parts).split()
            )[:30000],
            "links": ranked[:60],
            "total_links": len(links),
        })

    except Exception as exc:
        result["error"] = repr(exc)

    result["seconds"] = round(
        time.monotonic() - started, 3
    )

    return result

rows = []

for line in report.read_text().splitlines():
    try:
        entry = json.loads(line)
    except json.JSONDecodeError:
        continue

    for row in entry.get("results", []):
        rows.append({
            **row,
            "city": entry["city"],
            "query": entry.get("query"),
        })

# Research priority only; no historical subjects excluded.
rows.sort(key=priority, reverse=True)

started = time.monotonic()
recovered = []

with ThreadPoolExecutor(max_workers=4) as pool:
    for result in pool.map(recover, rows):
        recovered.append(result)
        print(
            "COLLECTION:",
            json.dumps(result, ensure_ascii=False),
            flush=True
        )

children = {}

for record in recovered:
    if record.get("error"):
        continue

    host = urlparse(record["url"]).hostname

    for link in record.get("links", []):
        if urlparse(link["url"]).hostname != host:
            continue

        if priority(link) < 1:
            continue

        children.setdefault(link["url"], {
            **link,
            "city": record["city"],
            "parent_source": record["url"],
        })

children = sorted(
    children.values(),
    key=priority,
    reverse=True
)[:24]

with ThreadPoolExecutor(max_workers=4) as pool:
    for result in pool.map(recover, children):
        recovered.append(result)
        print(
            "DOCUMENT:",
            json.dumps(result, ensure_ascii=False),
            flush=True
        )

print("\n=== SUMMARY ===")
print("Original search results:", len(rows))
print("Linked documents attempted:", len(children))
print("Documents recovered:", sum(
    bool(r.get("text")) for r in recovered
))
print("Errors:", sum(
    bool(r.get("error")) for r in recovered
))
print("Total seconds:", round(
    time.monotonic() - started, 3
))
print("AI requests: 0")
print("Database writes: 0")
