"""Join live NYC Parks boundaries and public historical signs by property ID."""
import html
import re
import requests
from difflib import SequenceMatcher
from .providers import AGENT, SEARCH, check_response, reserve, settled

PROPERTIES = "https://data.cityofnewyork.us/resource/enfh-gkve.json?$where=borough%3D%27M%27&$limit=2000"
SIGNS = "https://www.nycgovparks.org/bigapps/DPR_HistoricalSigns_001.json"


def _read(url):
    reserve(url)
    response = requests.get(url, headers={"User-Agent": AGENT}, timeout=(2, 12))
    check_response(url, response)
    return response.json()


def fetch_sites():
    # Reuse public exports only. Selection, route checks and clues run per hunt.
    exports = settled({("boundaries",): lambda: _read(PROPERTIES),
                       ("signs",): lambda: _read(SIGNS)}, 13, ttl=3600, pool=SEARCH)
    if len(exports) != 2:
        raise ValueError("Incomplete NYC Parks data")
    return list(build(exports[("boundaries",)], exports[("signs",)]))



def normalized(name):
    return re.sub("[^a-z]", "", html.unescape(name).lower().replace("saint", "st"))


def build(properties, signs):
    by_id = {}
    for sign in signs:
        by_id.setdefault(sign.get("propID"), []).append(sign)
    for park in properties:
        if park["retired"] is not False or float(park["acres"]) > 8:
            continue
        polygons = park["multipolygon"]["coordinates"]
        if not polygons:
            continue
        name = park["name311"]
        # A property may have separate signs about individual artworks.
        matches = by_id.get(park["gispropnum"], [])
        def similarity(s):
            return SequenceMatcher(None, normalized(name), normalized(s["name"])).ratio()
        sign = max(matches, key=similarity, default=None)
        if not sign or similarity(sign) < .6:
            continue
        content = re.sub(r'<p class="alert[^>]*>.*?</p>|<strong>.*?</strong>', ' ',
                         sign["content"], flags=re.S | re.I)
        story = " ".join(html.unescape(re.sub("<[^>]+>", " ", content)).split())
        if not re.search(r"\b[12]\d{3}\b", story):
            continue
        # Use a real boundary point near the middle of the property.
        ring = [point for polygon in polygons for point in polygon[0][:-1]]
        if not ring:
            continue
        x, y = [sum(axis)/len(axis) for axis in zip(*ring)]
        lon, lat = min(ring, key=lambda p: (.76*(p[0]-x))**2 + (p[1]-y)**2)
        yield dict(name=name, latitude=round(lat, 6), longitude=round(lon, 6),
                   tags={"leisure": "park"}, kind="Historic park", summary=story[:2000].rpartition(".")[0] + ".")
