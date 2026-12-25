
"""Batch retrieval of public Wikidata evidence."""

import re
import requests

from .providers import reserve, check_response

API = "https://www.wikidata.org/w/api.php"

def fetch_entities(ids):
    ids = list(dict.fromkeys(
        q for q in ids
        if isinstance(q, str) and re.fullmatch(r"Q[1-9][0-9]*", q)
    ))
    result = {}

    for offset in range(0, len(ids), 50):
        batch = ids[offset:offset + 50]
        try:
            reserve(API, interval=1)
            response = requests.get(
                API,
                params={
                    "action": "wbgetentities",
                    "ids": "|".join(batch),
                    "props": "labels|descriptions|aliases|claims|sitelinks",
                    "languages": "en",
                    "sitefilter": "enwiki",
                    "format": "json",
                },
                headers={
                    "User-Agent": (
                        "GamesAfoot/1.0 "
                        "(https://games-afoot.vercel.app)"
                    )
                },
                timeout=(2, 5),
            )
            check_response(API, response)
            response.raise_for_status()
            payload = response.json()
            if "error" in payload:
                break

            for qid, entity in payload.get("entities", {}).items():
                if qid not in batch or "missing" in entity:
                    continue
                result[qid] = normalize(qid, entity)

        except (requests.RequestException, ValueError):
            break

    return result


def normalize(qid, entity):
    claims = entity.get("claims", {})
    references = set()
    websites = []

    for statements in claims.values():
        for statement in statements:
            for reference in statement.get("references", []):
                for snak in reference.get("snaks", {}).get("P854", []):
                    url = snak.get("datavalue", {}).get("value")
                    if isinstance(url, str) and url.startswith("https://"):
                        references.add(url)

    for statement in claims.get("P856", []):
        if statement.get("rank") == "deprecated":
            continue
        url = statement.get("mainsnak", {}).get(
            "datavalue", {}
        ).get("value")
        if isinstance(url, str) and url.startswith("https://"):
            websites.append(url)

    return {
        "wikidata_id": qid,
        "name": entity.get("labels", {}).get("en", {}).get("value", ""),
        "description": entity.get("descriptions", {}).get(
            "en", {}
        ).get("value", ""),
        "aliases": [
            a["value"] for a in entity.get("aliases", {}).get("en", [])
            if "value" in a
        ],
        "website": websites[0] if websites else "",
        "reference_urls": sorted(references),
        "wikipedia_title": entity.get("sitelinks", {}).get(
            "enwiki", {}
        ).get("title", ""),
        "claims": claims,
        "url": "https://www.wikidata.org/wiki/" + qid,
        "source": "wikidata",
        "attribution": "Wikidata contributors",
        "license": "CC0-1.0",
    }


SPARQL = "https://query.wikidata.org/sparql"


def geographic_discovery(lat, lon, radius=1600, limit=250):
    import math

    lat, lon = float(lat), float(lon)
    radius = float(radius)
    limit = int(limit)

    if not (
        math.isfinite(lat) and math.isfinite(lon)
        and -90 <= lat <= 90
        and -180 <= lon <= 180
        and 0 < radius <= 20000
        and 1 <= limit <= 500
    ):
        raise ValueError("Invalid geographic search parameters")

    # Search around a coarse public geographic cell,
    # rather than transmitting precise player coordinates.
    center_lat = round(lat, 2)
    center_lon = round(lon, 2)
    search_km = (radius + 1000) / 1000

    query = """
    SELECT DISTINCT ?item ?itemLabel ?itemDescription
                    ?location ?distance WHERE {
      SERVICE wikibase:around {
        ?item wdt:P625 ?location.
        bd:serviceParam wikibase:center
          "Point(%s %s)"^^geo:wktLiteral.
        bd:serviceParam wikibase:radius "%s".
        bd:serviceParam wikibase:distance ?distance.
      }
      SERVICE wikibase:label {
        bd:serviceParam wikibase:language "en".
      }
    }
    ORDER BY ?distance
    LIMIT %s
    """ % (center_lon, center_lat, search_km, limit)

    try:
        reserve(SPARQL, interval=1)
        response = requests.get(
            SPARQL,
            params={"query": query, "format": "json"},
            headers={
                "User-Agent": (
                    "GamesAfoot/1.0 "
                    "(https://games-afoot.vercel.app)"
                ),
                "Accept": "application/sparql-results+json",
            },
            timeout=(2, 8),
        )
        check_response(SPARQL, response)
        response.raise_for_status()
        rows = response.json()["results"]["bindings"]
    except (requests.RequestException, ValueError, KeyError):
        return []

    return normalize_geographic(rows, lat, lon, radius)


def normalize_geographic(rows, lat, lon, radius):
    import math

    result = {}

    for row in rows:
        try:
            qid = row["item"]["value"].rsplit("/", 1)[-1]
            name = row["itemLabel"]["value"]
            point = row["location"]["value"]

            if not re.fullmatch(r"Q[1-9][0-9]*", qid):
                continue

            if not name or name == qid:
                continue

            match = re.fullmatch(r"Point[(]([^ ]+) ([^ ]+)[)]", point)
            if not match:
                continue

            x, y = map(float, match.groups())

            if not (-180 <= x <= 180 and -90 <= y <= 90):
                continue

            a = (
                math.sin(math.radians(y-lat)/2)**2
                + math.cos(math.radians(lat))
                * math.cos(math.radians(y))
                * math.sin(math.radians(x-lon)/2)**2
            )
            distance = 6371000 * 2 * math.asin(
                math.sqrt(min(1, max(0, a)))
            )

            if distance > radius:
                continue

            record = {
                "name": name,
                "lat": y,
                "lon": x,
                "latitude": y,
                "longitude": x,
                "distance": distance,
                "description": row.get(
                    "itemDescription", {}
                ).get("value", ""),
                "source": "wikidata",
                "public_id": "wikidata/" + qid,
                "wikidata_id": qid,
                "url": "https://www.wikidata.org/wiki/" + qid,
                "attribution": "Wikidata contributors",
                "license": "CC0-1.0",
            }

            if qid not in result or distance < result[qid]["distance"]:
                result[qid] = record

        except (KeyError, TypeError, ValueError):
            continue

    return sorted(result.values(), key=lambda r: r["distance"])


def enrich_records(records, *, max_entities=50):
    """Preserve geographic records and attach sourced entity evidence."""
    records = [dict(record) for record in records]

    ids = [
        r["wikidata_id"] for r in records
        if r.get("wikidata_id")
    ][:max_entities]

    evidence = fetch_entities(ids)

    for record in records:
        entity = evidence.get(record.get("wikidata_id"))
        if not entity:
            continue

        if entity.get("website") and not record.get("website"):
            record["website"] = entity["website"]

        if not record.get("description"):
            record["description"] = entity.get("description", "")

        entry = {
            "kind": "structured_entity",
            "source": "wikidata",
            "public_id": record["public_id"],
            "url": entity["url"],
            "description": entity["description"],
            "aliases": entity["aliases"],
            "claims": entity["claims"],
            "reference_urls": entity["reference_urls"],
            "wikipedia_title": entity["wikipedia_title"],
            "website": entity["website"],
            "attribution": entity["attribution"],
            "license": entity["license"],
        }

        existing = list(record.get("evidence_sources") or [])

        if entry not in existing:
            existing.append(entry)

        record["evidence_sources"] = existing

    return records


def resolve_article_ids(records):
    """Resolve documented Wikipedia references in one batch."""
    from .discovery_fallback import get, WIKI

    records = [dict(r) for r in records]
    titles = {}

    for record in records:
        for entry in record.get("evidence_sources", []):
            title = entry.get("wikipedia_title")
            if title:
                titles.setdefault(title, []).append(record)

    for offset in range(0, len(titles), 50):
        batch = list(titles)[offset:offset + 50]

        try:
            payload = get(WIKI, {
                "action": "query",
                "titles": "|".join(batch),
                "redirects": 1,
                "format": "json",
            })
        except (requests.RequestException, ValueError):
            break

        query = payload.get("query", {})
        aliases = {
            entry["from"]: entry["to"]
            for key in ("normalized", "redirects")
            for entry in query.get(key, [])
        }

        pages = {
            page["title"]: page["pageid"]
            for page in query.get("pages", {}).values()
            if page.get("pageid", 0) > 0
        }

        for title in batch:
            resolved = title
            visited = set()

            while resolved in aliases and resolved not in visited:
                visited.add(resolved)
                resolved = aliases[resolved]

            page_id = pages.get(resolved)
            if not page_id:
                continue

            for record in titles[title]:
                record["wikipedia_page_id"] = page_id

    return records
