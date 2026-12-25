"""Bounded public-place discovery. No player coordinates sent to these providers."""
import logging
import re
import requests
from .providers import AGENT, reserve, check_response

LOG = logging.getLogger(__name__)
PHOTON = 'https://photon.komoot.io/api/'
WIKI = 'https://en.wikipedia.org/w/api.php'


def locality(records):
    from collections import Counter
    values = Counter()
    for record in records:
        for address in record.get('addresses') or []:
            if address.get('locality'):
                values[', '.join(str(address[k]) for k in ('locality', 'region', 'country') if address.get(k))] += 1
    return values.most_common(1)[0][0] if values else ''


def get(url, params):
    reserve(url, interval=1)
    response = requests.get(url, params=params, headers={'User-Agent': AGENT}, timeout=(2, 5))
    check_response(url, response)
    data = response.json()
    if data.get('error'):
        raise ValueError('Provider API error')
    return data


def photon(query, area):
    rows = []
    for feature in get(PHOTON, {'q': query + ' ' + area, 'limit': 15}).get('features', []):
        p = feature.get('properties', {})
        key, value = p.get('osm_key'), p.get('osm_value')
        if key not in ('amenity', 'tourism', 'historic', 'leisure', 'shop', 'office') or not p.get('name') or not p.get('osm_id'):
            continue
        lon, lat = feature['geometry']['coordinates']
        ident = str(p.get('osm_type')) + str(p['osm_id'])
        rows.append(dict(name=p['name'], latitude=lat, longitude=lon, tags={key:value},
                         source='photon', public_id='photon/'+ident, description=str(value).replace('_',' '),
                         url='https://www.openstreetmap.org/'+{'N':'node','W':'way','R':'relation'}.get(p.get('osm_type'),'node')+'/'+str(p['osm_id']),
                         attribution='© OpenStreetMap contributors', license='ODbL-1.0'))
    return rows


def wiki_search(query, area, *, center=None, radius=1600):
    import math

    search = query + ' ' + area

    if center is not None:
        lat, lon = map(float, center)

        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("Invalid search coordinates")

        # Coarse geographic search center, not exact player GPS.
        lat, lon = round(lat, 2), round(lon, 2)

        # Allow for rounding; exact geographic validation happens later.
        km = max(1, math.ceil((radius + 1000) / 1000))
        search = f"{query} nearcoord:{km}km,{lat},{lon}"

    data = get(WIKI, {'action':'query','generator':'search','gsrsearch':search,
        'gsrlimit':15,'gsrnamespace':0,'prop':'coordinates|extracts|description',
        'exintro':1,'explaintext':1,'exlimit':'max','format':'json'})
    rows = []
    for p in data.get('query',{}).get('pages',{}).values():
        if not p.get('coordinates') or not p.get('extract') or not p.get('pageid'):
            continue
        c = p['coordinates'][0]
        rows.append(dict(name=p['title'],latitude=c['lat'],longitude=c['lon'],tags={},source='wikipedia',
            public_id='wikipedia/'+str(p['pageid']),summary=p['extract'][:4000],description=p.get('description',''),
            url='https://en.wikipedia.org/?curid='+str(p['pageid']), attribution='Wikipedia contributors',license='CC-BY-SA-4.0'))
    return rows




def merge_public_evidence(existing, incoming):
    """Merge public evidence without losing existing catalog data."""
    fields = (
        "kind", "source", "public_id", "url", "summary",
        "description", "overview", "website_evidence",
        "website_evidence_url", "attribution", "license"
    )

    merged = dict(incoming)
    merged.update(existing)
    evidence = []

    for record in (existing, incoming):
        entries = [record]
        entries.extend(record.get("evidence_sources") or [])

        for item in entries:
            if not isinstance(item, dict):
                continue

            entry = {
                k: item[k] for k in fields
                if isinstance(item.get(k), str) and item[k].strip()
            }

            if entry and entry not in evidence:
                evidence.append(entry)

    merged["evidence_sources"] = evidence
    return merged

def persist(rows):
    from flask import has_app_context
    from sqlalchemy.dialects.postgresql import insert
    from sqlalchemy.exc import SQLAlchemyError
    from ..models.source import CatalogPlace, db
    if not has_app_context():
        return
    # Explicit whitelist: never store route, distance, search or player data.
    fields = ('name','latitude','longitude','tags','source','public_id','summary','description','url','attribution','license','evidence_sources')
    records = [dict(id=p['public_id'],source=p['source'],latitude=p['latitude'],longitude=p['longitude'],
                    playable=True,data={k:p[k] for k in fields if k in p}) for p in rows if p.get('public_id')]
    if not records:
        return
    try:
        with db.engine.begin() as conn:
            if conn.dialect.name != 'postgresql':
                return
            from sqlalchemy import select, update

            table = CatalogPlace.__table__

            evidence_fields = (
                "source", "public_id", "url", "summary",
                "description", "attribution", "license"
            )

            for record in sorted(records, key=lambda r: r["id"]):
                insert_stmt = insert(table).values(record)
                conn.execute(insert_stmt.on_conflict_do_nothing(
                    index_elements=["id"]
                ))

                existing = conn.execute(
                    select(table.c.data)
                    .where(table.c.id == record["id"])
                    .with_for_update()
                ).scalar_one()

                incoming = record["data"]
                merged = merge_public_evidence(existing, incoming)

                conn.execute(
                    update(table)
                    .where(table.c.id == record["id"])
                    .values(data=merged)
                )
    except SQLAlchemyError as exc:
        LOG.warning('Public catalog persistence unavailable (%s)',type(exc).__name__)


def subject_queries(theme):
    key = theme.casefold()

    if any(x in key for x in (
        "lgbt", "queer", "lesbian", "gay",
        "transgender", "dyke"
    )):
        return [
            "LGBTQ history",
            "gay bars",
            "transgender history",
            "LGBTQ historic residences"
        ]

    if any(x in key for x in (
        "black", "african american", "african-american"
    )):
        return [
            "African American history",
            "Black-owned businesses",
            "Underground Railroad",
            "Black artists musicians cultural institutions"
        ]

    if any(x in key for x in (
        "women", "female", "feminist", "suffrage"
    )):
        return [
            "women suffrage",
            "women historic houses",
            "women organizations",
            "women education labor political history"
        ]

    return [
        theme,
        theme + " community organizations",
        theme + " cultural landmarks",
        theme + " local history"
    ]



def discover(theme, area):
    from concurrent.futures import ThreadPoolExecutor
    queries = subject_queries(theme)
    def search(job):
        provider, query = job
        try:
            return provider(query, area)
        except Exception as exc:
            LOG.warning('%s discovery unavailable (%s)', provider.__name__, type(exc).__name__)
            return []
    with ThreadPoolExecutor(max_workers=2) as executor:
        return list({p['public_id']: p for batch in executor.map(search, [(provider, query) for query in queries for provider in (photon, wiki_search)]) for p in batch}.values())


def verify_names(names, area, records):
    """Exact normalized name matches only; never promote model claims to evidence."""
    import unicodedata
    def norm(value):
        return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", value).casefold()))
    if not isinstance(names, list):
        return []
    wanted = list(dict.fromkeys(norm(n) for n in names[:12] if isinstance(n, str) and 2 <= len(n) <= 160))
    rows = [p for p in records if isinstance(p.get("name"), str) and norm(p["name"]) in wanted]
    matched = {norm(p["name"]) for p in rows}
    import time

    deadline = time.monotonic() + 8
    missing = [n for n in wanted if n not in matched]

    for index, name in enumerate(missing[:6]):
        if time.monotonic() >= deadline:
            break

        if index:
            time.sleep(1.05)

        if time.monotonic() >= deadline:
            break

        try:
            rows.extend(
                p for p in photon(name, area)
                if norm(p["name"]) == name
            )
        except requests.RequestException as exc:
            LOG.warning("Lead provider unavailable (%s)",
                        type(exc).__name__)
            break
        except (ValueError, KeyError, TypeError) as exc:
            LOG.warning("Invalid lead response (%s)",
                        type(exc).__name__)
            continue

    return rows


def ai_leads(theme, area, records, timeout=8):
    from . import hosted_ai
    if not hosted_ai.configured() or not area:
        return []
    import json
    names = [p['name'] for p in records if isinstance(p.get('name'), str)][:100]
    prompt = ("Identify promising real public-facing places for a walking hunt. "
              "For Local Favorites consider community centers, independent businesses, "
              "local arts and social venues, and Black, women's and LGBTQI heritage. "
              "For other themes prioritize genuine specific connections. "
              "Use existing mapped names where appropriate; suggest additional names "
              "only as unverified search leads, not factual claims. Return JSON "
              "with a names array of at most 12 exact venue names. No coordinates or clues. "
              + json.dumps(dict(theme=theme, locality=area, mapped_names=names)))
    result = hosted_ai.complete(prompt, timeout=timeout, response_key='names')
    return verify_names(result.get('names', []), area, records)


def research_priority(place, theme):
    from . import themes
    tags = place.get('tags') or {}
    text = ' '.join(str(place.get(k) or '') for k in ('name','description','summary','overview','topics','categories'))
    score = 4 * bool(themes.evidence(place, theme))
    score += 2 * bool(themes.discovery_terms(theme) & set(themes.tokens(text)))
    score += bool(place.get('heritage_url') or tags.get('wikipedia') or tags.get('wikidata'))
    score += bool(place.get('website') or tags.get('website'))
    return score


def search_queries(provider, queries, area):
    import time
    rows = {}
    for index, query in enumerate(queries[:3]):
        if index:
            time.sleep(1.05)
        try:
            for p in provider(query, area):
                rows[p['public_id']] = p
        except requests.RequestException as exc:
            LOG.warning('Independent search unavailable (%s)', type(exc).__name__)
            break
        except (ValueError, KeyError, TypeError) as exc:
            LOG.warning('Invalid independent response (%s)',
                        type(exc).__name__)
            continue
    return list(rows.values())


def geographic_wikipedia(origin, radius):
    """Discover documented places independently of catalog coverage."""
    lat, lon = map(float, origin)
    radius = max(10, min(10000, int(radius)))
    data = get(WIKI, {
        "action": "query",
        "generator": "geosearch",
        "ggscoord": f"{lat:.4f}|{lon:.4f}",
        "ggsradius": radius,
        "ggslimit": 50,
        "ggsnamespace": 0,
        "prop": "coordinates|extracts|description",
        "exintro": 1,
        "explaintext": 1,
        "exlimit": "max",
        "format": "json",
    })
    rows = []
    for page in data.get("query", {}).get("pages", {}).values():
        if not all(page.get(k) for k in
                   ("coordinates", "extract", "pageid", "title")):
            continue
        c = page["coordinates"][0]
        rows.append(dict(
            name=page["title"],
            latitude=c["lat"],
            longitude=c["lon"],
            tags={},
            source="wikipedia",
            public_id="wikipedia/" + str(page["pageid"]),
            summary=page["extract"][:4000],
            description=page.get("description", ""),
            url="https://en.wikipedia.org/?curid=" + str(page["pageid"]),
            attribution="Wikipedia contributors",
            license="CC-BY-SA-4.0",
        ))
    return rows


def article_evidence(page_id):
    """Retrieve contextual evidence for a verified Wikipedia page."""
    page_id = int(page_id)
    if page_id <= 0:
        raise ValueError("Invalid Wikipedia page ID")

    payload = get(WIKI, {
        "action": "query",
        "pageids": str(page_id),
        "prop": "extracts",
        "explaintext": 1,
        "format": "json"
    })

    page = payload.get("query", {}).get("pages", {}).get(
        str(page_id), {}
    )

    return {
        "title": page.get("title", ""),
        "text": page.get("extract", ""),
        "url": f"https://en.wikipedia.org/?curid={page_id}",
        "attribution": "Wikipedia contributors",
        "license": "CC-BY-SA-4.0"
    }


def enrich_article_records(records, *, budget=6, max_pages=6):
    """Retain contextual evidence without discarding candidates."""
    import time
    import re
    from concurrent.futures import ThreadPoolExecutor, wait

    deadline = time.monotonic() + budget
    targets = {}

    for record in records:
        identifier = str(record.get("public_id") or "")
        url = str(record.get("url") or "")

        match = (
            re.fullmatch(r"wikipedia/(\d+)", identifier)
            or re.search(r"en\.wikipedia\.org/\?curid=(\d+)", url)
        )

        if not match:
            continue

        if any(
            e.get("kind") == "full_article"
            for e in record.get("evidence_sources", [])
            if isinstance(e, dict)
        ):
            continue

        targets.setdefault(match.group(1), []).append(record)

    if not targets:
        return records

    executor = ThreadPoolExecutor(max_workers=2)

    def research(page_id):
        if time.monotonic() >= deadline:
            return None
        return article_evidence(page_id)

    futures = {
        executor.submit(research, page_id): page_id
        for page_id in list(targets)[:max_pages]
    }

    try:
        done, pending = wait(
            futures,
            timeout=max(0, deadline-time.monotonic())
        )

        for future in done:
            try:
                evidence = future.result()
            except Exception:
                continue

            if not evidence or not evidence.get("text"):
                continue

            text = re.split(
                r"(?im)^==\s*(References|External links|See also|Further reading)\s*==",
                evidence["text"],
                maxsplit=1
            )[0].strip()

            if not text:
                continue

            entry = {
                "kind": "full_article",
                "source": "wikipedia",
                "public_id": "wikipedia/" + futures[future],
                "url": evidence["url"],
                "summary": text,
                "attribution": evidence["attribution"],
                "license": evidence["license"]
            }

            for record in targets[futures[future]]:
                retained = list(record.get("evidence_sources") or [])
                if entry not in retained:
                    retained.append(entry)
                record["evidence_sources"] = retained

        for future in pending:
            future.cancel()

    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    return records
