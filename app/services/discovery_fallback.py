"""Bounded public-place discovery. No player coordinates sent to these providers."""
import logging
import re
import requests
from .providers import AGENT, reserve, check_response, ProviderCoolingDown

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


def resolve_locality(records, center):
    """Resolve a public locality from a coarse geographic center."""
    known = locality(records)
    if known:
        return known
    try:
        lat, lon = map(float, center)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return ''
        result = get('https://photon.komoot.io/reverse', {
            'lat': round(lat, 2), 'lon': round(lon, 2), 'limit': 1})
        for feature in result.get('features', []):
            p = feature.get('properties', {})
            city = p.get('city') or p.get('town') or p.get('village') or p.get('municipality')
            if city:
                return ', '.join(str(v) for v in (city, p.get('state'), p.get('country')) if v)
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError):
        pass
    return ''


def regional_ai_leads(theme, records, center, timeout=8):
    from . import hosted_ai
    if not hosted_ai.configured():
        return []
    area = resolve_locality(records, center)
    return ai_leads(theme, area, records, timeout=timeout) if area else []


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
        "description", "overview", "website_evidence", "documentary_evidence",
        "website_evidence_url", "attribution", "license"
    )

    merged = dict(incoming)
    merged.update(existing)

    # Missing metadata must not overwrite recovered public evidence.
    for key in ("website", "website_evidence",
                "website_evidence_url", "documentary_evidence", "summary",
                "description", "overview"):
        if not merged.get(key) and incoming.get(key):
            merged[key] = incoming[key]

    evidence = []

    for record in (existing, incoming):
        entries = list(record.get("evidence_sources") or [])
        if not entries:
            entries = [record]
        else:
            for group in (
                ("source", "public_id", "url", "summary",
                 "description", "overview", "attribution", "license"),
                ("website_evidence", "website_evidence_url", "documentary_evidence"),
            ):
                entry = {
                    k: record[k] for k in group
                    if isinstance(record.get(k), str) and record[k].strip()
                }
                if entry and not any(
                    isinstance(e, dict)
                    and all(e.get(k) == v for k, v in entry.items())
                    for e in entries
                ):
                    entries.append(entry)

        for item in entries:
            if not isinstance(item, dict):
                continue

            entry = {
                k: item[k] for k in fields
                if isinstance(item.get(k), str) and item[k].strip()
            }

            # Preserve structured public Wikidata evidence.
            if (
                item.get("kind") == "structured_entity"
                and item.get("source") == "wikidata"
            ):
                for key in ("aliases", "reference_urls"):
                    value = item.get(key)
                    if isinstance(value, list):
                        entry[key] = [
                            v for v in value if isinstance(v, str)
                        ]

                if isinstance(item.get("claims"), dict):
                    entry["claims"] = item["claims"]

                for key in ("wikipedia_title", "website"):
                    if isinstance(item.get(key), str):
                        entry[key] = item[key]

            if entry and entry not in evidence:
                evidence.append(entry)

    from .historical_records import merge_records

    merged["historical_evidence"] = merge_records(
        existing.get("historical_evidence"),
        incoming.get("historical_evidence")
    )

    merged["aliases"] = list(dict.fromkeys(
        alias
        for record in (existing, incoming)
        for alias in (record.get("aliases") or [])
        if isinstance(alias, str) and alias.strip()
    ))

    if not merged.get("site_location"):
        merged["site_location"] = incoming.get("site_location")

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
    fields = ('name','latitude','longitude','tags','source','public_id','summary','description','url','attribution','license','evidence_sources','website','website_evidence','website_evidence_url','documentary_evidence','aliases','site_location','historical_evidence')
    records = [dict(id=p['public_id'],source=p['source'],latitude=p['latitude'],longitude=p['longitude'],
                    playable=True,data={k:p[k] for k in fields if k in p}) for p in rows if p.get('public_id')]
    if not records:
        return
    for record in records:
        record["data"] = merge_public_evidence({}, record["data"])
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

            from sqlalchemy import bindparam

            # Consolidate duplicate identities before writing.
            unique = {}
            for record in records:
                identifier = record["id"]
                if identifier in unique:
                    unique[identifier]["data"] = merge_public_evidence(
                        unique[identifier]["data"], record["data"]
                    )
                else:
                    unique[identifier] = record

            ordered = [unique[k] for k in sorted(unique)]

            for offset in range(0, len(ordered), 100):
                batch = ordered[offset:offset + 100]
                identifiers = [r["id"] for r in batch]

                conn.execute(
                    insert(table).values(batch)
                    .on_conflict_do_nothing(index_elements=["id"])
                )

                existing = dict(conn.execute(
                    select(table.c.id, table.c.data)
                    .where(table.c.id.in_(identifiers))
                    .order_by(table.c.id)
                    .with_for_update()
                ).all())

                updates = []
                for record in batch:
                    identifier = record["id"]
                    merged = merge_public_evidence(
                        existing[identifier], record["data"]
                    )
                    if merged != existing[identifier]:
                        updates.append({
                            "record_identifier": identifier,
                            "merged_data": merged,
                        })

                if updates:
                    conn.execute(
                        update(table)
                        .where(table.c.id == bindparam("record_identifier"))
                        .values(data=bindparam("merged_data")),
                        updates
                    )
    except SQLAlchemyError as exc:
        LOG.warning('Public catalog persistence unavailable (%s)',type(exc).__name__)



def _query_families(theme):
    from itertools import zip_longest
    from . import themes
    subjects = themes.community_subjects(theme)
    if len(subjects) == 1:
        return list(themes.COMMUNITY_QUERY_GROUPS[subjects[0]])
    if subjects:
        families = [(theme,)]
        for round_ in zip_longest(*(themes.COMMUNITY_QUERY_GROUPS[s] for s in subjects)):
            families.extend(f for f in round_ if f)
        return families
    return [(theme,), (theme + " community organizations",),
            (theme + " cultural landmarks",), (theme + " local history",)]


def subject_queries(theme):
    """Plain-text searches for providers that do not support Boolean syntax."""
    return list(dict.fromkeys(family[0] for family in _query_families(theme)))


def wiki_subject_queries(theme):
    """Search all vocabulary families within the existing bounded request budget."""
    def render(family):
        if len(family) == 1:
            return family[0]
        return "(" + " OR ".join('"' + phrase + '"' for phrase in family) + ")"
    return list(dict.fromkeys(render(family) for family in _query_families(theme)))


def discover(theme, area):
    from concurrent.futures import ThreadPoolExecutor
    queries = [(photon, q) for q in subject_queries(theme)] + [(wiki_search, q) for q in wiki_subject_queries(theme)]
    def search(job):
        provider, query = job
        try:
            return provider(query, area)
        except Exception as exc:
            LOG.warning('%s discovery unavailable (%s)', provider.__name__, type(exc).__name__)
            return []
    with ThreadPoolExecutor(max_workers=2) as executor:
        return list({p['public_id']: p for batch in executor.map(search, queries) for p in batch}.values())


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
              "History includes recent events and present-day community culture; no minimum age. "
              "For other themes prioritize genuine specific connections. "
              "Include documented LGBTQI sexuality, sexual liberation, "
              "leather culture, kink, BDSM, bathhouses, cruising sites, "
              "sex clubs, sex worker history and advocacy, nightlife and community organizations. "
              "Include Black and women's histories of resistance, "
              "sexuality, reproductive rights, labor, discrimination, "
              "political activism and liberation, contemporary cultural organizations, "
              "Black-owned businesses, Black arts, all waves of feminism, "
              "lesbian culture, intersectional feminism and sex worker advocacy. "
              "A documented place may belong to multiple communities. "
              "Include intersectional histories, former venues and "
              "historically significant private residences. "
              "Do not suppress documented history based on perceived "
              "appropriateness, controversy or moral judgment. "
              "Apply equal factual standards to every community. "
              "Use existing mapped names where appropriate; suggest additional names "
              "only as unverified search leads, not factual claims. Return JSON "
              "with a names array of at most 12 exact venue names. No coordinates or clues. "
              + json.dumps(dict(theme=theme, locality=area, mapped_names=names)))
    result = hosted_ai.complete(prompt, timeout=timeout, response_key='names')
    return verify_names(result.get('names', []), area, records)


def _original_research_priority(place, theme):
    from . import themes
    tags = place.get('tags') or {}
    text = ' '.join(str(place.get(k) or '') for k in ('name','description','summary','overview','topics','categories'))
    score = 4 * bool(themes.evidence(place, theme))
    score += 2 * bool(themes.discovery_terms(theme) & set(themes.tokens(text)))
    score += bool(place.get('heritage_url') or tags.get('wikipedia') or tags.get('wikidata'))
    score += bool(place.get('website') or tags.get('website'))
    return score


def search_queries(provider, queries, area, *, deadline=None, spacing=1.05):
    import time
    rows = {}
    for index, query in enumerate(queries):
        if deadline is not None and time.monotonic() >= deadline:
            break
        if index and spacing > 0:
            pause = spacing if deadline is None else min(spacing, max(0.0, deadline - time.monotonic()))
            if pause > 0:
                time.sleep(pause)
        if deadline is not None and time.monotonic() >= deadline:
            break
        for attempt in range(2):
            try:
                for p in provider(query, area):
                    rows[p['public_id']] = p
                break
            except ProviderCoolingDown as exc:
                pause = exc.seconds + .05
                if attempt or pause > 1.1 or (deadline is not None and time.monotonic() + pause >= deadline):
                    LOG.warning('Independent search paused by provider cooldown')
                    return list(rows.values())
                time.sleep(pause)
            except requests.RequestException as exc:
                LOG.warning('Independent search unavailable (%s)', type(exc).__name__)
                return list(rows.values())
            except (ValueError, KeyError, TypeError) as exc:
                LOG.warning('Invalid independent response (%s)', type(exc).__name__)
                break
    return list(rows.values())


def geographic_wikipedia(origin, radius, *, deadline=None):
    """Discover documented places independently of catalog coverage."""
    import time
    lat, lon = map(float, origin)
    radius = max(10, min(10000, int(radius)))
    params = {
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
    }
    pages = {}
    continuation = {}

    for attempt in range(5):
        if deadline is not None and time.monotonic() >= deadline:
            break
        try:
            # Preserve partial geographic results on provider failure.
            try:
                data = get(WIKI, {**params, **continuation})
            except requests.RequestException:
                break
        except Exception:
            if not pages:
                raise
            break

        for key, page in data.get("query", {}).get("pages", {}).items():
            pages.setdefault(key, {}).update(page)

        continuation = data.get("continue") or {}

        if not continuation:
            break

        pause = 1.1 if deadline is None else min(1.1, max(0.0, deadline - time.monotonic()))
        if pause <= 0:
            break
        time.sleep(pause)

    rows = []
    for page in pages.values():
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


def enrich_article_records(records, *, budget=6, max_pages=6, theme=None):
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

        page_id = (
            match.group(1) if match
            else record.get("wikipedia_page_id")
        )

        if not str(page_id).isdigit() or int(page_id) <= 0:
            # Merged records can retain their verified article identity
            # exclusively within nested source evidence.
            nested_ids = set()

            for entry in record.get("evidence_sources") or []:
                if not isinstance(entry, dict):
                    continue

                nested_id = re.fullmatch(
                    r"wikipedia/(\d+)",
                    str(entry.get("public_id") or "")
                )

                nested_url = re.fullmatch(
                    r"https?://en\.wikipedia\.org/\?curid=(\d+)",
                    str(entry.get("url") or "")
                )

                for candidate in (nested_id, nested_url):
                    if candidate and int(candidate.group(1)) > 0:
                        nested_ids.add(int(candidate.group(1)))

            # Do not arbitrarily select between conflicting identities.
            if len(nested_ids) != 1:
                continue

            page_id = nested_ids.pop()

        if any(
            e.get("kind") == "full_article"
            for e in record.get("evidence_sources", [])
            if isinstance(e, dict)
        ):
            continue

        targets.setdefault(str(page_id), []).append(record)

    if not targets:
        return records

    def priority(page_id):
        records = targets[page_id]
        def score(record):
            description = str(record.get("description") or "")
            administrative = bool(re.match(
                r"^(?:city|town|village|hamlet|neighborhood|"
                r"municipality|census.designated place|hamlet and CDP)"
                r"\s+(?:in|of)\b",
                description, re.I
            ))
            relevance = research_priority(record, theme) if theme else 0
            suggested = bool(record.get("_research_suggested"))
            specific_site = bool(re.search(
                r"\b(?:house|residence|home|church|chapel|"
                r"cemetery|club|bar|bathhouse|theatre|theater|"
                r"community center|community centre|memorial|"
                r"monument|historic site|meeting house)\b",
                record.get("name", "") + " " + description,
                re.I
            ))
            return (not administrative, suggested,
                    specific_site, relevance)
        return max(map(score, records))

    ordered = sorted(targets, key=priority, reverse=True)
    executor = ThreadPoolExecutor(max_workers=1)

    def research(page_id):
        if time.monotonic() >= deadline:
            return None
        return article_evidence(page_id)

    futures = {
        executor.submit(research, page_id): page_id
        for page_id in ordered[:max_pages]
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


def research_priority(place, theme):
    import re
    from . import themes

    # A documented connection takes precedence over the maximum lead
    # score (80 for source and term hits plus up to 9 for venue type).
    if themes.documentary_community_match(place, theme):
        return 90
    score = 10 * _original_research_priority(place, theme)

    tags = place.get("tags") or {}
    nested = place.get("evidence_sources") or []

    text = " ".join([
        str(place.get("kind") or ""),
        str(place.get("description") or ""),
        str(place.get("categories") or ""),
        str(place.get("taxonomy") or ""),
        str(tags),
        *[
            str(record.get(field) or "")
            for record in nested
            if isinstance(record, dict)
            for field in (
                "description", "kind", "categories", "taxonomy"
            )
        ],
    ]).casefold()

    common = (
        r"community|nonprofit|museum|archive|historical|"
        r"religious|library|cultural|association|"
        r"social service|memorial|residence|theat[er]+"
    )

    if re.search(common, text):
        score += 4

    subjects = themes.community_subjects(theme)

    if "lgbt" in subjects:
        if re.search(
            r"bar\b|nightclub|night club|dance club|"
            r"social club|bathhouse|adult entertainment|"
            r"bookstore|community|leather|sexual health|sex work|advocacy|pride|drag|kink|bdsm",
            text
        ):
            score += 5

    if "black" in subjects:
        if re.search(
            r"church|civil rights|social service|"
            r"music venue|cultural|community|"
            r"historical|education|black.owned|black.led|arts|entrepreneur|business|advocacy",
            text
        ):
            score += 5

    if "women" in subjects:
        if re.search(
            r"education|healthcare|health care|"
            r"community|social service|political|"
            r"cultural|arts|historical|association|reproductive|abortion|sex work|lesbian|advocacy",
            text
        ):
            score += 5

    return score


def recover_named_articles(records, *, limit=20):
    """Batch exact public place titles; require coordinate corroboration."""
    import math

    def norm(value):
        return " ".join(re.findall(r"\w+", str(value).casefold()))

    targets = {}
    for row in records:
        name = row.get("name")
        if not isinstance(name, str) or not name.strip() or "|" in name:
            continue
        if row.get("wikipedia_page_id") or str(row.get("public_id", "")).startswith("wikipedia/"):
            continue
        if row.get("latitude") is None or row.get("longitude") is None:
            continue
        targets.setdefault(norm(name), []).append(row)
        if len(targets) >= limit:
            break
    if not targets:
        return
    try:
        data = get(WIKI, {"action": "query", "titles": "|".join(rows[0]["name"] for rows in targets.values()),
                          "prop": "coordinates|extracts|description", "exintro": 1,
                          "explaintext": 1, "exlimit": "max", "format": "json"})
    except (requests.RequestException, ValueError):
        return
    for page in data.get("query", {}).get("pages", {}).values():
        rows = targets.get(norm(page.get("title", "")), [])
        coords = page.get("coordinates") or []
        if not coords or not page.get("pageid") or not page.get("extract"):
            continue
        for row in rows:
            try:
                lat, lon = float(row["latitude"]), float(row["longitude"])
                y, x = float(coords[0]["lat"]), float(coords[0]["lon"])
                a = math.sin(math.radians(y-lat)/2)**2 + math.cos(math.radians(lat))*math.cos(math.radians(y))*math.sin(math.radians(x-lon)/2)**2
                distance = 12742000 * math.asin(math.sqrt(min(1, max(0, a))))
            except (ValueError, TypeError, KeyError):
                continue
            if not math.isfinite(distance) or distance > 100:
                continue
            ident = str(page["pageid"])
            evidence = {"source": "wikipedia", "public_id": "wikipedia/"+ident,
                        "url": "https://en.wikipedia.org/?curid="+ident,
                        "summary": page["extract"][:4000], "attribution": "Wikipedia contributors",
                        "license": "CC-BY-SA-4.0"}
            row["wikipedia_page_id"] = ident
            row["evidence_sources"] = [*(row.get("evidence_sources") or []), evidence]
            if not row.get("summary"):
                row["summary"] = evidence["summary"]
