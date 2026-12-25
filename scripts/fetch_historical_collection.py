"""Retrieve public historical collections without AI expenditure."""

import argparse
import hashlib
import json
from pathlib import Path
from urllib.parse import urljoin, urlparse
from html.parser import HTMLParser
import requests

class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)

def retrieve(url, folder, label):
    response = requests.get(
        url,
        timeout=(5, 30),
        headers={
            "User-Agent": "GamesAfoot historical collection research"
        }
    )
    response.raise_for_status()

    content = response.content
    content_type = response.headers.get("Content-Type", "")
    suffix = ".pdf" if content.startswith(b"%PDF") else ".html"

    target = folder / (label + suffix)
    target.write_bytes(content)

    metadata = {
        "source_url": url,
        "resolved_url": response.url,
        "content_type": content_type,
        "filename": target.name,
        "bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest()
    }

    print(json.dumps(metadata, ensure_ascii=False))

    links = []

    if suffix == ".html":
        parser = Links()
        parser.feed(response.text)

        links = list(dict.fromkeys(
            urljoin(response.url, link)
            for link in parser.links
        ))

        for link in links:
            if any(term in link.lower() for term in (
                ".pdf", "download", "arcgis", "storymap",
                "17055070", "17055071", "historic-sites"
            )):
                print("COLLECTION LINK:", link)

    return metadata, links

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("urls", nargs="+")
    args = parser.parse_args()

    folder = Path(args.output)
    folder.mkdir(parents=True, exist_ok=True)

    manifest = []

    for i, url in enumerate(args.urls):
        try:
            metadata, links = retrieve(
                url, folder, f"source-{i+1}"
            )
            manifest.append(metadata)

            downloads = [
                link for link in links
                if urlparse(link).scheme == "https"
                and urlparse(link).path.lower().endswith(".pdf")
            ]

            for j, link in enumerate(downloads[:5]):
                try:
                    metadata, _ = retrieve(
                        link, folder, f"source-{i+1}-document-{j+1}"
                    )
                    manifest.append(metadata)
                except requests.RequestException as exc:
                    print("DOWNLOAD ERROR:", type(exc).__name__)

        except requests.RequestException as exc:
            print("SOURCE ERROR:", url, type(exc).__name__)

    (folder / "manifest.json").write_text(
        json.dumps(manifest, indent=2)
    )

    print("Retrieved documents:", len(manifest))
    print("PDF documents:", sum(
        r["filename"].endswith(".pdf") for r in manifest
    ))
    print("AI requests: 0")
    print("Database writes: 0")

if __name__ == "__main__":
    main()
