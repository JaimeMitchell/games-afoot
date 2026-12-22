"""Build a portable public catalog or load it into a migrated local database."""
import argparse
import calendar
import csv
import gzip
import html
import json
import re
from collections import Counter
from pathlib import Path
from itertools import islice
from app.services import heritage, parks
from app.models.source import CatalogPlace, db

BORO = dict(M="Manhattan", B="Brooklyn", X="the Bronx", Q="Queens", R="Staten Island",
            MN="Manhattan", BK="Brooklyn", BX="the Bronx", QN="Queens", SI="Staten Island")
EXCLUDE = re.compile(r"\b(houses?|residences?|apartments?|homes?|private|restricted|cemetery|"
                     r"ruins|archeological|archaeological|wreck|demolished|destroyed|school|prison|"
                     r"hospital|military|farm|plantation|ranch|burial|cave|mine|offshore)\b", re.I)
PUBLIC = re.compile(r"\b(museums?|libraries|library|parks?|theat(?:er|re)s?|cinema|gallery|art|"
                    r"church|temple|cathedral|synagogue|mosque|monument|memorial|statue|fountain|"
                    r"hall|courthouse|plaza|post office|station|square|market|opera|tower|"
                    r"auditorium|capitol|garden|fort|chapel|civic center|hotel|bank)\b", re.I)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def text(value):
    return " ".join(html.unescape(re.sub("<[^>]*>", " ", value or "")).split())


def boundary(geometry):
    coords = geometry["coordinates"]
    if geometry["type"] == "Point":
        return coords[:2]
    ring = coords[0][0] if geometry["type"] == "MultiPolygon" else coords[0]
    x, y = [sum(a)/len(a) for a in list(zip(*ring))[:2]]
    return min(ring, key=lambda q: (q[0]-x)**2 + (q[1]-y)**2)[:2]


def landmark_point(item):
    """Small object footprints locate individual fixtures sharing a tax lot."""
    p = item["properties"]
    polygons = item["geometry"]["coordinates"]
    xs, ys = zip(*(point[:2] for poly in polygons for point in poly[0]))
    if max(xs)-min(xs) <= .00017 and max(ys)-min(ys) <= .00013:
        return (min(xs)+max(xs))/2, (min(ys)+max(ys))/2, "footprint"
    x, y = float(p.get("longitude") or 0), float(p.get("latitude") or 0)
    if not (40.4 < y < 41 and -74.4 < x < -73.6):
        return *boundary(item["geometry"]), "context"
    return x, y, "registry"


def inside(x, y, ring):
    return sum((a[1] > y) != (b[1] > y) and
               x < (b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]
               for a, b in zip(ring, ring[1:])) % 2


def districts(features):
    for feature in features:
        for poly in feature["geometry"]["coordinates"]:
            xs, ys = zip(*poly[0])
            yield min(xs), max(xs), min(ys), max(ys), poly, feature["properties"]["area_name"]


def district_at(x, y, areas):
    for west, east, south, north, poly, name in areas:
        if west <= x <= east and south <= y <= north and inside(x, y, poly[0]):
            if not any(inside(x, y, hole) for hole in poly[1:]):
                return name


def record(source, ref, name, x, y, kind, summary, playable=True, **extra):
    return source, str(ref), playable, dict(name=name, longitude=x, latitude=y, kind=kind,
                                            summary=summary, **extra)


CIVIC = re.compile(r"\b(?:courthouse|city hall|town hall|railroad depot|railway depot|"
                   r"opera house|synagogue|fire station|monument|bandstand|amphitheater|"
                   r"lighthouse|court house|public market|state capitol|municipal building)\b", re.I)


def national(folder, metadata=None):
    if metadata is None:
        from scripts.register_metadata import listed
        metadata = listed(folder.parent/"national.xlsx")
    files = sorted(folder.glob("*.json"), key=lambda p: int(p.stem))
    for i, path in enumerate(files):
        rows = read(path)
        if int(path.stem) != i*2000 or (i == len(files)-1 and rows.get("exceededTransferLimit")):
            raise ValueError("Incomplete National Register export")
        for item in rows["features"]:
            p, pt = item["attributes"], item.get("geometry")
            name, address = text(p["RESNAME"]), text(p["Address"])
            if not pt or p["STATUS"] != "Listed" or str(p["IS_EXTANT"]).lower() == "false" or EXCLUDE.search(address):
                continue
            city, state = text(p["City"]), text(p["State"]).title()
            kind, date = text(p["ResType"]), text(p["CertDate"])
            entry = metadata.get(p["NRIS_Refnum"], {})
            if entry and (entry.get("Restricted Address") != "0" or entry.get("Status") != "Listed"):
                continue
            if entry.get("State", "").casefold() != state.casefold():
                entry = {}
            match = CIVIC.search(name) or PUBLIC.search(name)
            eligible = bool(match and address and city and kind.lower() != "district" and not EXCLUDE.search(re.sub(r"opera house|court house", "", name, flags=re.I)))
            facts = [f"The National Register records this historic {kind} in {city}, {state}."]
            if date[:4].isdigit():
                facts.append(f"The listing for this {kind} dates to {date[:4]}.")
            if p["MultiName"]:
                facts.append(f"The related heritage survey carries the title {text(p['MultiName']).rstrip('.')}.")
            if match and len(name.split()) > 1:
                facts.append(f"The historic name in {city} includes “{match[0]}”.")
            if date[:4].isdigit() and date[5:7].isdigit() and 1 <= int(date[5:7]) <= 12:
                facts[1] = f"The listing for this {kind} dates to {calendar.month_name[int(date[5:7])]} {date[:4]}."
            areas = [part.strip().lower() for part in entry.get("Area of Significance", "").split(";")]
            areas = [a for a in areas if a and a not in ("other", "unknown", "not applicable")]
            topics = ["Black history" if a in ("black", "ethnic heritage-black") else a for a in areas]
            extra = {}
            if eligible and topics and re.fullmatch(r"\d{4}-\d{2}-.*", date) and 1 <= int(date[5:7]) <= 12:
                extra = dict(topics=topics, site_location=address, register=dict(
                    city=city, state=state, feature=match[0].lower(),
                    listed=f"{calendar.month_name[int(date[5:7])]} {date[:4]}"))
            yield record("nrhp", p["OBJECTID"], name, pt["x"], pt["y"], kind, " ".join(facts),
                         eligible, tags={"historic": kind}, url=p["NARA_URL"], reference=p["NRIS_Refnum"], **extra)


def world(features):
    for item in features:
        p = item["properties"]
        parts = json.loads(p["components_list"] or "[]")
        for i, part in enumerate(parts):
            parent = text(p["name_en"])
            name = text(part.get("name")) or parent
            story = text(p["short_description_en"] or p.get("description_en"))
            if len(parts) > 1:
                story = f"This component belongs to the World Heritage property {parent}. " + story
            story += f" The World Heritage inscription dates to {p['date_inscribed']}."
            eligible = (p["category"] == "Cultural" and PUBLIC.search(name) and not EXCLUDE.search(name))
            yield record("unesco", f"{p['id_no']}/{i}", name, part.get("longitude"), part.get("latitude"),
                         "World Heritage", story, bool(eligible), url=f"https://whc.unesco.org/en/list/{p['id_no']}/",
                         tags={"heritage": "World Heritage"}, parent=parent)


def wiki_records(folder, excluded):
    from urllib.parse import quote
    for path in sorted(folder.glob("*.json")):
        for site in read(path):
            name, detail = site["name"], site["description"]
            if name in excluded:
                continue
            label = name + " " + detail
            if EXCLUDE.search(label) or re.search(r"\b(demolished|former building|defunct|event|index|proposed|planned|unbuilt)\b", label, re.I):
                continue
            if not (PUBLIC.search(label) or re.search(r"\b(buildings?|sculpture|basilica|palace|bust|monument|plaza|cat[eé]dral)\b", label, re.I)):
                continue
            if re.search(r"\b(?:radio station|hall of fame|television station|former|defunct|destroyed|demolished|torn down|razed|dismantled|burned down|permanently closed)\b", label, re.I):
                continue
            story = site["summary"]
            if re.search(r"\b(?:demolished|razed|torn down|burned down|permanently closed|ceased operations)\b", story, re.I):
                continue
            if re.search(r"^[^.]{1,150}\bwas (?:a|an|the)\b", story, re.I):
                continue
            if not site["summary"]:
                continue
            if re.search(r"\b(1[0-9]{3}|20[0-2][0-9])\b", site["summary"]):
                site["tags"]["historic"] = "historical record"
            site.pop("distance", None)
            site["url"] = "https://en.wikipedia.org/wiki/" + quote(name.replace(" ", "_"))
            yield "wikipedia", name, True, site


def gardens(downloads):
    with (downloads/"GreenThumb_Site_Visits_20261221.csv").open(encoding="utf-8-sig") as stream:
        visits = {r["ParksID"]: r for r in csv.DictReader(stream)}
    for item in read(downloads/"GreenThumb_Garden_Info_20261221.geojson")["features"]:
        p = item["properties"]
        if p["status"] != "Active":
            continue
        visit = visits.get(p["parksid"], {})
        facts = [f"GreenThumb lists this community garden in {BORO.get(p.get('borough'), 'New York City')}.",
                 f"The city tracks this garden under the identifier {p['parksid']}.",
                 f"The garden sits in postal zone {p['zipcode']}." if p.get("zipcode") else ""]
        for key, feature in dict(Food="food crops", NonFoodPlants="non-food plants",
                                 OpenLawnOrCommunalArea="an open lawn or communal area",
                                 PavedArea="a paved area", StructureForSeasonExtension="a structure for extending the growing season",
                                 Murals="murals", SolarPanels="solar panels", RainHarvesting="rainwater harvesting",
                                 FruitTrees="fruit trees", Pond="a pond", CompostSystem="a compost system",
                                 Greenhouse="a greenhouse", TreesInGarden="trees", FarmersMarket="a farmers market",
                                 Chickens="chickens", FishInPond="fish in the pond", Turtles="turtles",
                                 Aquaponics="aquaponics", CSApickup="a CSA pickup point").items():
            if visit.get(key) == "true":
                facts.append(f"A garden inspection here recorded {feature}.")
        yield record("greenthumb", p["parksid"], p["gardenname"], *boundary(item["geometry"]),
                     "Community garden", " ".join(facts), bool(p["address"]), tags={"leisure":"garden"})


def venues():
    for site in read(Path(__file__).with_name("venues.json")):
        yield "venue", site["url"], True, site


def build(downloads, exports, wiki):
    yield from venues()
    if wiki:
        review = exports/"wiki-review.json"
        yield from wiki_records(wiki, read(review) if review.exists() else {})
    yield from national(exports / "nps")
    yield from world(read(downloads/"whc001.geojson")["features"])
    for item in read(downloads/"hotosm_umi_cultural_places_osm_geojson/cultural_places.geojson")["features"]:
        p = item["properties"]
        name = p.get("name_en") or p.get("name")
        if name:
            yield record("osm", p["id"], name, *boundary(item["geometry"]), p["historic"] or p["amenity"] or "Cultural",
                         text(p["description"]), False, url="https://www.openstreetmap.org/"+p["id"])
    district_rows = read(downloads/"Historic_Districts_20261221.geojson")["features"]
    areas = list(districts(district_rows))
    for item in district_rows:
        p = item["properties"]
        yield record("district", p["lp_number"], p["area_name"], *boundary(item["geometry"]),
                     "Historic district", str(p["desdate"]), False, geometry=item["geometry"])
    for item in read(exports/"lpc.json")["features"]:
        p = item["properties"]
        if p["lpc_sitest"] != "Designated":
            continue
        x, y, method = landmark_point(item)
        name, address = text(p["lpc_name"]), text(p.get("address"))
        district = district_at(x, y, areas)
        facts = [f"New York City designated this landmark in {p['desdate'][:4]}.",
                 f"The preservation commission places this site in {BORO.get(p.get('borough'), 'New York City')}.",
                 f"The city assigned this landmark the designation number {p['lpc_lpnumb']}."]
        if district:
            facts.append(f"The site falls within the boundaries of {district}.")
        if p.get("lpc_altern"):
            facts.append(f"The landmark file also records this wording — {text(p['lpc_altern']).rstrip('.')}.")
        yield record("lpc", p.get(":id") or f"{p['lpc_lpnumb']}-{name}", name, x, y, "Individual landmark",
                     " ".join(facts), bool(method != "context" and address and not EXCLUDE.search(name)),
                     point_source=method, url=p.get("url_report"),
                     tags={"historic":"landmark"}, district=district)
    yield from gardens(downloads)
    profiles = exports/"stories.json"
    stories = read(profiles) if profiles.exists() else {}
    for site in heritage.parse_sites(read(exports/"lgbt.json")):
        site["overview"] = stories.get(site["heritage_url"], "")
        yield "lgbt", site["heritage_url"], not bool(EXCLUDE.search(site["name"])), site
    signs = read(exports/"signs.json")
    properties = [p for p in read(exports/"parks.json") if p.get("multipolygon") and p.get("acres") and p.get("name311")]
    for site in parks.build(properties, signs):
        yield "parks", f"{site['latitude']},{site['longitude']}", True, site


def snapshot(rows, path):
    accounts = read(Path(__file__).with_name("accounts.json"))
    seen, counts = set(), Counter()
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wt") as output:
        for source, ref, playable, data in rows:
            uid = source+"/"+ref
            try:
                x, y = float(data["longitude"]), float(data["latitude"])
            except (TypeError, ValueError):
                continue
            if uid in seen or not data["name"] or not (-180 <= x <= 180 and -90 <= y <= 90) or x == y == 0:
                continue
            seen.add(uid)
            if uid in accounts:
                data["accounts"] = accounts[uid]
            counts[source, playable] += 1
            data.update(latitude=y, longitude=x, source=source)
            output.write(json.dumps(dict(id=uid, source=source, latitude=y, longitude=x,
                                         playable=playable, data=data), allow_nan=False)+"\n")
    print(counts)
    tmp.replace(path)


def load(path):
    with gzip.open(path, "rt") as stream, db.engine.begin() as conn:
        table = CatalogPlace.__table__
        replaced = set()
        while batch := list(islice(map(json.loads, stream), 500)):
            sources = {row["source"] for row in batch} - replaced
            if sources:
                conn.execute(table.delete().where(table.c.source.in_(sources)))
                replaced.update(sources)
            conn.execute(table.insert(), batch)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--downloads", type=Path, default=Path.home()/"Downloads")
    parser.add_argument("--wiki", type=Path)
    parser.add_argument("--exports", type=Path)
    parser.add_argument("--load-local", action="store_true")
    args = parser.parse_args()
    if args.exports:
        snapshot(build(args.downloads, args.exports, args.wiki), args.snapshot)
    if args.load_local:
        from app import create_app
        with create_app().app_context():
            if db.engine.url.host not in (None, "localhost", "127.0.0.1") or not str(db.engine.url.query.get("host", "/")).startswith("/"):
                raise ValueError("Use a local database")
            load(args.snapshot)
