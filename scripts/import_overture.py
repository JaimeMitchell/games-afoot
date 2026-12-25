"""Import normalized Overture JSONL into the existing catalog, without deleting rows."""
import argparse
import json
import math
import re
from collections import Counter
from pathlib import Path

# Translate documented categories into the existing game's vocabulary.
TAGS = {
    'bar': ('amenity', 'bar'), 'restaurant': ('amenity', 'restaurant'),
    'casual_eatery': ('amenity', 'restaurant'), 'cafe': ('amenity', 'cafe'),
    'coffee_shop': ('amenity', 'cafe'), 'museum': ('tourism', 'museum'),
    'art_gallery': ('tourism', 'gallery'), 'park': ('leisure', 'park'),
    'historic_site': ('historic', 'yes'), 'library': ('amenity', 'library'),
    'movie_theater': ('amenity', 'cinema'), 'music_venue': ('amenity', 'arts_centre'),
    'christian_place_of_worship': ('amenity', 'place_of_worship'),
    'community_center': ('amenity', 'community_centre'),
    'bakery': ('shop', 'bakery'), 'bookstore': ('shop', 'books'),
}

def normalize(raw):
    ident, name = raw['id'], raw['name']
    assert isinstance(ident, str) and ident and len(ident) < 500
    assert isinstance(name, str) and name.strip()
    lat, lon = raw['latitude'], raw['longitude']
    assert math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180
    taxonomy = raw.get('taxonomy') or {}
    basic = raw.get('basic_category')
    primary = taxonomy.get('primary') or basic or ''
    tags = dict([TAGS[basic]]) if basic in TAGS else {}
    for category in [primary, *(taxonomy.get('hierarchy') or [])]:
        if not tags and category in TAGS:
            tags = dict([TAGS[category]])
    if primary in ('charity_organization', 'social_or_community_service', 'community_center') and re.search(r'\b(?:community|cent(?:er|re))\b', name, re.I):
        tags.setdefault('amenity', 'community_centre')
        if re.search(r'\b(?:lgbt(?:q(?:i(?:a)?)?)?|queer)\b', name, re.I):
            tags['lgbt'] = 'primary'
    if primary == 'gay_bar':
        tags.update(amenity='bar', lgbt='primary')
    sources = raw['sources']
    assert sources and all(s.get('license') for s in sources)
    data = dict(raw, name=name.strip(), source='overture', tags=tags,
                description=primary.replace('_', ' '), kind=primary.replace('_', ' '))
    from app.services.website_research import website_url
    url = website_url(data)
    if url:
        data["website"] = url
    # Eligibility is provisional: existing theme, routing and clue checks still apply.
    playable = raw.get('operating_status') == 'open' and bool(tags)
    return dict(id='overture/'+ident, source='overture', latitude=lat,
                longitude=lon, playable=playable, data=data)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    rows = [normalize(json.loads(line)) for line in args.file.open() if line.strip()]
    assert rows and len({r['id'] for r in rows}) == len(rows)
    print('Validated:', len(rows), 'provisionally eligible:', sum(r['playable'] for r in rows))
    print('Status:', dict(Counter(r['data']['operating_status'] for r in rows)))
    if not args.apply:
        return
    from app import create_app
    from app.models.source import CatalogPlace, db
    from sqlalchemy import select, func
    from sqlalchemy.dialects.postgresql import insert
    app = create_app()
    with app.app_context(), db.engine.begin() as conn:
        table = CatalogPlace.__table__
        assert conn.dialect.name == 'postgresql'
        original = select(func.count()).select_from(table).where(table.c.source != 'overture')
        before = conn.scalar(original)
        for i in range(0, len(rows), 250):
            stmt = insert(table).values(rows[i:i+250])
            conn.execute(stmt.on_conflict_do_update(index_elements=['id'],
                set_={'playable': stmt.excluded.playable, 'data': stmt.excluded.data},
                where=(table.c.source == 'overture') & (~table.c.playable) & stmt.excluded.playable))
        assert conn.scalar(original) == before
        total = conn.scalar(select(func.count()).select_from(table).where(table.c.source == 'overture'))
        print('Original records unchanged:', before, 'Overture records:', total)
    print('COMMITTED')

if __name__ == '__main__':
    main()
