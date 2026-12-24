"""Optional independent Places search. Never infer coordinates or venue facts."""
import os
import math
import requests

URL = 'https://places.googleapis.com/v1/places:searchText'
QUERIES = {
    'local favorites': 'popular independent cafes bakeries bars bookshops neighborhood hangouts local favorites',
    'hidden history': 'historic sites local history museums historic landmarks',
    'lgbt history': 'LGBTQ queer lesbian gay bars community centers historic sites',
    'green spaces': 'public parks gardens nature reserves',
    'art & culture': 'public art galleries museums theaters cultural centers',
    'architecture & design': 'notable architecture historic buildings design landmarks',
}


def discover(origin, radius, theme, route=None):
    key = os.getenv('GOOGLE_PLACES_API_KEY')
    if not key:
        return []
    # A rectangular restriction covers the route as well as the starting point.
    points = route or [origin]
    pad = (400 if route else radius) / 111000
    lon_pad = pad / max(0.01, min(math.cos(math.radians(p[0])) for p in points))
    low = {'latitude': max(-90, min(p[0] for p in points)-pad),
           'longitude': max(-180, min(p[1] for p in points)-lon_pad)}
    high = {'latitude': min(90, max(p[0] for p in points)+pad),
            'longitude': min(180, max(p[1] for p in points)+lon_pad)}
    response = requests.post(URL, headers={
        'X-Goog-Api-Key': key,
        'X-Goog-FieldMask': 'places.id,places.displayName,places.location,places.businessStatus,places.primaryType,places.types,places.editorialSummary,places.googleMapsUri,places.websiteUri,places.rating,places.userRatingCount',
    }, json={'textQuery': QUERIES.get(theme, theme + ' public places and community sites'),
             'locationRestriction': {'rectangle': {'low': low, 'high': high}},
             'pageSize': 20}, timeout=(2, 5))
    response.raise_for_status()
    rows = []
    for p in response.json().get('places', []):
        if p.get('businessStatus') in ('CLOSED_PERMANENTLY', 'CLOSED_TEMPORARILY'):
            continue
        name = p.get('displayName', {}).get('text')
        loc = p.get('location', {})
        if not name or 'latitude' not in loc or 'longitude' not in loc:
            continue
        kind = p.get('primaryType', '').replace('_', ' ')
        summary = p.get('editorialSummary', {}).get('text', '')
        tags = {}
        mapping = {'cafe': ('amenity','cafe'), 'coffee_shop': ('amenity','cafe'), 'bar': ('amenity','bar'), 'pub': ('amenity','pub'), 'restaurant': ('amenity','restaurant'), 'bakery': ('shop','bakery'), 'book_store': ('shop','books'), 'park': ('leisure','park'), 'library': ('amenity','library'), 'night_club': ('amenity','nightclub'), 'community_center': ('amenity','community_centre'), 'movie_theater': ('amenity','cinema'), 'ice_cream_shop': ('amenity','ice_cream')}
        for typ in [p.get('primaryType'), *p.get('types', [])]:
            if typ in mapping:
                field, value = mapping[typ]
                tags[field] = value
        if theme == 'local favorites' and (not tags or p.get('userRatingCount', 0) < 5):
            continue
        rows.append(dict(name=name, latitude=loc['latitude'], longitude=loc['longitude'],
                         source='places_search', description=kind, summary=summary, tags=tags,
                         url=p.get('googleMapsUri', ''), website=p.get('websiteUri', '')))
    return rows
