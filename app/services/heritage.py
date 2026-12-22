"""Read public historical site records on demand. Never send player coordinates."""
import html
import re
import requests

from .providers import AGENT, check_response, reserve

URL = "https://www.nyclgbtsites.org/wp-json/wp/v2/sites"


# Provider coverage only. All marker coordinates come from the response.
def covers(points):
    return any(40.4 < lat < 41 and -74.4 < lon < -73.6 for lat, lon in points)


def fetch_sites():
    reserve(URL)
    response = requests.get(
        URL + "?per_page=100&_fields=title,meta,link,class_list,site_type",
        headers={"User-Agent": AGENT, "Accept": "application/json"}, timeout=(2, 5),
    )
    check_response(URL, response)
    return parse_sites(response.json())


def parse_sites(rows):
    sites = []
    for row in rows:
        try:
            classes = row["class_list"]
            if "status-publish" not in classes or "type-sites" not in classes:
                continue
            name = html.unescape(row["title"]["rendered"]).strip()
            kind = html.unescape(row["site_type"]["name"])
            meta = row["meta"]
            lat, lon = float(meta["latitude"]), float(meta["longitude"])
            if not name or not covers([(lat, lon)]) or not row["link"].startswith("https://www.nyclgbtsites.org/site/"):
                continue
            if re.search(r"\b(residences?|apartments?|homes?|private)\b",
                         name + " " + kind, re.I):
                continue

            def terms(prefix):
                return [c[len(prefix):].replace("-", " ") for c in classes if c.startswith(prefix)]

            topics = terms("cultural_significance-") + terms("lgbt_category-")
            eras = terms("era-")
            if not topics or not eras:
                continue
            sites.append(dict(
                name=name, latitude=lat, longitude=lon, tags={}, heritage_url=row["link"],
                topics=topics, eras=eras, kind=kind,
                site_location=html.unescape(meta.get("site_location") or "").strip(),
                description=f"{kind} · {', '.join(eras)} · {', '.join(topics)}.",
            ))
        except (AttributeError, KeyError, ValueError, TypeError):
            continue
    return sites


def overview(url):
    """Read the introduction and history from one response, excluding gallery captions."""
    if not url.startswith("https://www.nyclgbtsites.org/site/"):
        return ""
    reserve(URL)
    response = requests.get(url, headers={"User-Agent": AGENT, "Accept": "text/html"},
                            allow_redirects=False, timeout=(1, 2))
    check_response(URL, response)
    paragraphs = []
    for block in ("overview-wrapper", "history-wrapper"):
        section = response.text.partition(block + '"')[2].partition("<div")[0]
        for paragraph in re.findall(r"<p\b[^>]*>(.*?)</p>", section, re.I | re.S):
            text = html.unescape(re.sub(r"<[^>]+>", "", paragraph))
            text = " ".join(text.split())
            if not re.search(r"^(?:note:|entry by |see .+ for more information)|compiled a list of", text, re.I):
                paragraphs.append(text)
    return " ".join(dict.fromkeys(paragraphs))[:4800]
