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


def wiki_search(query, area):
    data = get(WIKI, {'action':'query','generator':'search','gsrsearch':query+' '+area,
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


def persist(rows):
    from flask import has_app_context
    from sqlalchemy.dialects.postgresql import insert
    from sqlalchemy.exc import SQLAlchemyError
    from ..models.source import CatalogPlace, db
    if not has_app_context():
        return
    # Explicit whitelist: never store route, distance, search or player data.
    fields = ('name','latitude','longitude','tags','source','public_id','summary','description','url','attribution','license')
    records = [dict(id=p['public_id'],source=p['source'],latitude=p['latitude'],longitude=p['longitude'],
                    playable=True,data={k:p[k] for k in fields if k in p}) for p in rows if p.get('public_id')]
    if not records:
        return
    try:
        with db.engine.begin() as conn:
            if conn.dialect.name != 'postgresql':
                return
            stmt = insert(CatalogPlace.__table__).values(records)
            conn.execute(stmt.on_conflict_do_nothing(index_elements=['id']))
    except SQLAlchemyError as exc:
        LOG.warning('Public catalog persistence unavailable (%s)',type(exc).__name__)


def subject_queries(theme):
    # Same query templates for every theme; no city or venue constants.
    return [theme, theme + ' community center', theme + ' cultural landmarks', theme + ' local organizations']


def discover(theme, area):
    from concurrent.futures import ThreadPoolExecutor
    queries = subject_queries(theme)
    def search(query):
        try:
            return photon(query, area)
        except Exception as exc:
            LOG.warning('Photon discovery unavailable (%s)', type(exc).__name__)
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
    # One bounded independent map lookup for an unmatched lead. Existing
    # geographic discovery still runs, and caller checks theme and distance.
    missing = next((n for n in wanted if n not in matched), None)
    if missing:
        try:
            rows.extend(p for p in photon(missing, area) if norm(p["name"]) == missing)
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            LOG.warning("AI lead verification unavailable (%s)", type(exc).__name__)
    return rows
