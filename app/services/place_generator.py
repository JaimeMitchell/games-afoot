import logging
import math
import os
import re
import time
import json
from difflib import SequenceMatcher

import requests


LOGGER = logging.getLogger(__name__)
USER_AGENT = "GamesAfoot/1.0 (open-source location-based scavenger hunt)"
NOMINATIM_URL = "https://nominatim.openstreetmap.org"
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
GROQ_MODELS = ("openai/gpt-oss-120b", "openai/gpt-oss-20b")
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OVERPASS_FALLBACK_URLS = (
    "https://overpass.openstreetmap.fr/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
WIKIPEDIA_API_URL = "https://en.wikipedia.org/w/api.php"
WIKIDATA_API_URL = "https://www.wikidata.org/w/api.php"
ROUTE_CORRIDOR_METERS = 400
# Search broadly around the simplified path, then check against the full route.
MAX_STOP_OFFSET_METERS = 120
MIN_STOP_SEPARATION_METERS = 50
NYC_COUNTY_BOROUGHS = {
    "New York County": "Manhattan",
    "Kings County": "Brooklyn",
    "Queens County": "Queens",
    "Bronx County": "The Bronx",
    "Richmond County": "Staten Island",
}
GROQ_EXTRA_CANDIDATES = 4
# Stops must never lie beyond the chosen distance (or route corridor).
MAX_VERIFIED_RADIUS_RATIO = 1
MAX_UNVERIFIED_RADIUS_RATIO = 1
MAX_CURATION_CANDIDATES = 160
# Notable mapped places (they link to Wikidata), minus streets, neighborhoods and similar areas.
NOTABLE_FILTER = '["wikidata"][!"highway"][!"place"][!"boundary"][!"landuse"][!"route"][!"railway"]'

CUSTOM_THEME_FILTERS = [
    '["historic"]',
    '["memorial"]',
    '["tourism"="museum"]',
    '["amenity"="museum"]',
    '["tourism"="attraction"]',
    '["tourism"="artwork"]',
    '["lgbtq"]',
    '["lgbt"]',
    '["community_centre:for"~"lgbt|queer",i]',
    NOTABLE_FILTER,
    '["heritage"]',
    '["tourism"="gallery"]',
    '["amenity"="cinema"]',
    '["amenity"="library"]',
    '["amenity"="bar"]',
    '["amenity"="nightclub"]',
    '["amenity"="theatre"]',
    '["amenity"="arts_centre"]',
    '["amenity"="community_centre"]',
]

THEME_FILTERS = {
    "hidden history": [
        '["historic"]',
        '["memorial"]',
        '["heritage"]',
        '["tourism"="museum"]',
        '["amenity"="museum"]',
        NOTABLE_FILTER,
    ],
    "architecture & design": [
        '["historic"]',
        '["building"~"^(church|cathedral|castle|civic|museum|train_station)$"]',
        '["tourism"="attraction"]',
        '["amenity"="place_of_worship"]',
        '["heritage"]',
        NOTABLE_FILTER,
    ],
    "art & culture": [
        '["tourism"="artwork"]',
        '["artwork_type"]',
        '["tourism"="museum"]',
        '["amenity"="arts_centre"]',
        '["tourism"="gallery"]',
        '["amenity"="theatre"]',
        '["amenity"="cinema"]',
        '["historic"]',
        NOTABLE_FILTER,
    ],
    "green spaces": [
        '["leisure"="park"]',
        '["leisure"="garden"]',
        '["leisure"="nature_reserve"]',
        '["natural"="wood"]',
    ],
    "local favorites": [
        '["historic"]',
        '["tourism"="attraction"]',
        '["tourism"="museum"]',
        '["tourism"="artwork"]',
        '["amenity"="museum"]',
        '["leisure"="park"]',
        '["leisure"="garden"]',
        '["memorial"="plaque"]',
        NOTABLE_FILTER,
    ],
}

# Generic theme synonyms only; specific places must come from the AI or live map data.
THEME_SEARCH_EXPANSIONS = {
    "dyke": ("dyke", "lesbian", "queer", "LGBTQ", "lesbian history"),
    "lesbian": ("lesbian", "dyke", "queer", "LGBTQ", "women's history"),
    "queer": ("queer", "LGBTQ", "gay", "lesbian", "LGBT history"),
    "lgbt": ("LGBT", "LGBTQ", "LGBTQI", "LGBTQIA", "queer", "gay", "lesbian",
             "bisexual", "transgender", "intersex"),
    "jazz": ("jazz", "jazz club", "jazz history", "music venue"),
}


class PlaceServiceError(Exception):
    """Raised when the public place search cannot provide usable results."""


def _overpass_query(latitude, longitude, radius_meters, game_type, filters=None):
    if filters is None:
        filters = THEME_FILTERS.get(
            str(game_type).strip().casefold(),
            THEME_FILTERS["local favorites"],
        )
    clauses = "\n".join(
        f'  nwr(around:{radius_meters},{latitude},{longitude}){tag_filter};'
        for tag_filter in filters
    )
    return f"[out:json][timeout:10];\n(\n{clauses}\n);\nout center tags;"


def _element_position(element):
    if "lat" in element and "lon" in element:
        return float(element["lat"]), float(element["lon"])
    center = element.get("center", {})
    if "lat" in center and "lon" in center:
        return float(center["lat"]), float(center["lon"])
    return None


def _distance_meters(origin, destination):
    lat1, lon1 = map(math.radians, origin)
    lat2, lon2 = map(math.radians, destination)
    lat_delta, lon_delta = lat2 - lat1, lon2 - lon1
    haversine = (
        math.sin(lat_delta / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(lon_delta / 2) ** 2
    )
    return 6_371_000 * 2 * math.atan2(math.sqrt(haversine), math.sqrt(1 - haversine))


def _route_metrics(point, route_coordinates):
    if not route_coordinates:
        return math.inf, math.inf

    point_latitude, point_longitude = point
    cumulative_distance = 0.0
    nearest_distance = math.inf
    nearest_progress = math.inf
    for start, end in zip(route_coordinates, route_coordinates[1:]):
        segment_length = _distance_meters(start, end)
        longitude_scale = 111_320 * math.cos(
            math.radians((start[0] + end[0] + point_latitude) / 3)
        )
        start_x = (start[1] - point_longitude) * longitude_scale
        start_y = (start[0] - point_latitude) * 111_320
        end_x = (end[1] - point_longitude) * longitude_scale
        end_y = (end[0] - point_latitude) * 111_320
        delta_x, delta_y = end_x - start_x, end_y - start_y
        segment_squared = delta_x * delta_x + delta_y * delta_y
        fraction = 0.0 if segment_squared == 0 else max(
            0.0,
            min(1.0, -(start_x * delta_x + start_y * delta_y) / segment_squared),
        )
        distance = math.hypot(
            start_x + fraction * delta_x,
            start_y + fraction * delta_y,
        )
        if distance < nearest_distance:
            nearest_distance = distance
            nearest_progress = cumulative_distance + fraction * segment_length
        cumulative_distance += segment_length
    return nearest_distance, nearest_progress


def _route_length(route_coordinates):
    return sum(
        _distance_meters(start, end)
        for start, end in zip(route_coordinates, route_coordinates[1:])
    )


def _thin_route(route_coordinates, max_points=60):
    if len(route_coordinates) <= max_points:
        return list(route_coordinates)
    step = (len(route_coordinates) - 1) / (max_points - 1)
    return [route_coordinates[round(index * step)] for index in range(max_points)]


def _sample_route_coordinates(route_coordinates, max_points=16):
    if len(route_coordinates) <= 2:
        return route_coordinates

    segment_lengths = [
        _distance_meters(start, end)
        for start, end in zip(route_coordinates, route_coordinates[1:])
    ]
    total_length = sum(segment_lengths)
    if total_length == 0:
        return [route_coordinates[0]]

    sample_count = min(max_points, max(2, math.ceil(total_length / 800) + 1))
    sample_distances = [
        total_length * index / (sample_count - 1)
        for index in range(sample_count)
    ]
    samples = []
    segment_index = 0
    segment_start_distance = 0.0
    for sample_distance in sample_distances:
        while (
            segment_index < len(segment_lengths) - 1
            and segment_start_distance + segment_lengths[segment_index] < sample_distance
        ):
            segment_start_distance += segment_lengths[segment_index]
            segment_index += 1
        segment_length = segment_lengths[segment_index]
        fraction = (
            0.0
            if segment_length == 0
            else (sample_distance - segment_start_distance) / segment_length
        )
        start = route_coordinates[segment_index]
        end = route_coordinates[segment_index + 1]
        samples.append([
            start[0] + fraction * (end[0] - start[0]),
            start[1] + fraction * (end[1] - start[1]),
        ])
    return samples


def _validate_route_coordinates(route_coordinates):
    if not isinstance(route_coordinates, list) or not 2 <= len(route_coordinates) <= 250:
        raise ValueError("The destination route is invalid. Please try a shorter route.")
    normalized = []
    for point in route_coordinates:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise ValueError("The destination route contains invalid coordinates.")
        latitude, longitude = map(float, point)
        if (
            not math.isfinite(latitude)
            or not math.isfinite(longitude)
            or not -90 <= latitude <= 90
            or not -180 <= longitude <= 180
        ):
            raise ValueError("The destination route contains invalid coordinates.")
        normalized.append((latitude, longitude))
    return normalized


def find_landmarks(
    latitude,
    longitude,
    radius_meters,
    count,
    game_type,
    filters=None,
    route_coordinates=None,
):
    landmarks = _overpass_places(
        latitude,
        longitude,
        radius_meters,
        game_type,
        filters=filters,
        route_coordinates=route_coordinates,
    )
    if filters == CUSTOM_THEME_FILTERS:
        # A generic bar next door must not displace a tagged venue before matching.
        return landmarks
    return _spread_landmarks(landmarks, count)


def _post_overpass(query):
    error = None
    # The main public Overpass server regularly returns 502/429, so try a mirror too.
    for url in (OVERPASS_URL, *OVERPASS_FALLBACK_URLS):
        try:
            response = requests.post(
                url,
                data={"data": query},
                headers={"User-Agent": USER_AGENT},
                timeout=(3, 12),
            )
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as caught:
            error = caught
            LOGGER.warning("OpenStreetMap Overpass search via %s failed: %s", url, caught)
    raise PlaceServiceError(
        "The public map search is temporarily unavailable. Please try again."
    ) from error


# OpenStreetMap marks closed or demolished places with lifecycle prefixes.
LIFECYCLE_PREFIXES = ("disused", "abandoned", "demolished", "razed", "removed", "was", "destroyed")


def _is_defunct_element(tags):
    return any(
        key.split(":", 1)[0] in LIFECYCLE_PREFIXES and ":" in key
        for key in tags
    ) or tags.get("disused") == "yes" or tags.get("abandoned") == "yes"


def _overpass_places(
    latitude,
    longitude,
    radius_meters,
    game_type,
    filters=None,
    route_coordinates=None,
):
    """Every named OpenStreetMap place in the search area, nearest (or first on the route) first."""
    if route_coordinates:
        if filters is None:
            filters = THEME_FILTERS.get(
                str(game_type).strip().casefold(),
                THEME_FILTERS["local favorites"],
            )
        path = ",".join(
            f"{point[0]},{point[1]}" for point in _thin_route(route_coordinates)
        )
        clauses = "\n".join(
            f'  nwr(around:{ROUTE_CORRIDOR_METERS},{path}){tag_filter};'
            for tag_filter in filters
        )
        query = f"[out:json][timeout:10];\n(\n{clauses}\n);\nout center tags;"
    else:
        query = _overpass_query(
            latitude, longitude, radius_meters, game_type, filters=filters
        )
    payload = _post_overpass(query)

    if payload.get("remark"):
        LOGGER.error("Overpass returned an error: %s", payload["remark"])
        raise PlaceServiceError(
            "The public map search could not complete. Please try again."
        )

    origin = (latitude, longitude)
    found = {}
    for element in payload.get("elements", []):
        tags = element.get("tags", {})
        name = (tags.get("name") or tags.get("official_name") or "").strip()
        if tags.get("access") in {"private", "no"} or _is_defunct_element(tags):
            continue
        position = _element_position(element)
        if not name or not position:
            continue

        limit = ROUTE_CORRIDOR_METERS if filters == CUSTOM_THEME_FILTERS else MAX_STOP_OFFSET_METERS
        fit = _place_fit(position, origin, radius_meters, route_coordinates, limit) if route_coordinates else None
        if route_coordinates and fit is None:
            continue
        route_distance, route_progress = fit[1:] if fit else (None, None)
        key = (name.casefold(), round(position[0], 5), round(position[1], 5))
        found[key] = {
            "name": name,
            "latitude": position[0],
            "longitude": position[1],
            "tags": tags,
            "distance": _distance_meters(origin, position),
            "route_distance": route_distance,
            "route_progress": route_progress,
        }

    sort_key = "route_progress" if route_coordinates else "distance"
    if filters == CUSTOM_THEME_FILTERS:
        return sorted(found.values(), key=lambda place: place[sort_key])
    return _dedupe_nearby(
        sorted(found.values(), key=lambda place: place[sort_key])
    )


def _dedupe_nearby(places, min_meters=MIN_STOP_SEPARATION_METERS):
    """Keep the first place of any group sitting within min_meters of each other."""
    kept = []
    for place in places:
        position = (float(place["latitude"]), float(place["longitude"]))
        if all(
            _distance_meters(position, (float(other["latitude"]), float(other["longitude"])))
            > min_meters
            for other in kept
        ):
            kept.append(place)
    return kept


def _spread_landmarks(landmarks, count):
    if len(landmarks) <= count:
        return landmarks
    if count == 1:
        return landmarks[:1]
    last_index = len(landmarks) - 1
    indices = sorted({round(index * last_index / (count - 1)) for index in range(count)})
    return [landmarks[index] for index in indices]


def _normalized_title(value):
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def find_wikipedia_places(latitude, longitude, radius_meters, count):
    """Fetch nearby Wikipedia pages and extracts in one bounded request."""
    try:
        response = requests.get(
            WIKIPEDIA_API_URL,
            params={
                "action": "query",
                "generator": "geosearch",
                "ggscoord": f"{latitude}|{longitude}",
                "ggsradius": min(radius_meters, 10000),
                "ggslimit": min(150, max(10, count * 4)),
                "prop": "coordinates|extracts|description",
                "exintro": "1",
                "explaintext": "1",
                "exlimit": "max",
                "exchars": 400,
                "ggsnamespace": "0",
                "format": "json",
            },
            headers={"User-Agent": USER_AGENT},
            timeout=(2, 8),
        )
        response.raise_for_status()
        pages = response.json().get("query", {}).get("pages", {})
    except (requests.RequestException, ValueError) as error:
        LOGGER.warning("Nearby Wikipedia search unavailable: %s", error)
        return []

    places = []
    origin = (latitude, longitude)
    for page in pages.values():
        name = page.get("title", "").strip()
        description = (page.get("description") or "").casefold()
        if not name or _is_non_landmark_page(name, description):
            continue
        coordinates = page.get("coordinates") or []
        if not coordinates:
            continue
        point = coordinates[0]
        position = (float(point["lat"]), float(point["lon"]))
        distance = _distance_meters(origin, position)
        if distance > radius_meters:
            continue
        places.append({
            "name": name,
            "latitude": position[0],
            "longitude": position[1],
            "tags": {},
            "distance": distance,
            "summary": (page.get("extract") or "").strip(),
            "description": (page.get("description") or "").strip(),
        })
    return sorted(places, key=lambda place: place["distance"])


def _canonical_theme(theme):
    # Preserve the player's display label; normalize only provider searches.
    return re.sub(r"\blgbt(?:q(?:ia?)?)?\b\+?", "LGBT", str(theme).strip(), flags=re.I)


def _theme_search_terms(theme):
    theme = _canonical_theme(theme)
    words = set(_normalized_title(theme).split())
    expanded = {theme}
    for keyword, terms in THEME_SEARCH_EXPANSIONS.items():
        if keyword in words:
            expanded.update(terms)
    return " OR ".join(sorted(expanded, key=lambda term: (-len(term), term)))


def _theme_relevance_words(theme):
    stop_words = {
        "history", "women", "music", "venue", "culture", "city", "new",
        "york", "manhattan", "inn", "bar", "club", "restaurant", "museum",
        "art", "wall", "honor", "archive", "archives", "landmark", "landmarks", "places",
        "sites", "spots", "locations", "hunt", "tour", "walk",
    }
    words = set(_normalized_title(_canonical_theme(theme)).split())
    for keyword, terms in THEME_SEARCH_EXPANSIONS.items():
        if keyword in words:
            words.update(
                word
                for term in terms
                for word in _normalized_title(term).split()
                if word not in stop_words
            )
    return {word for word in words if len(word) > 2 and word not in stop_words}


def _theme_fallback_search_query(theme):
    return _theme_search_terms(theme)


def find_themed_wikipedia_places(
    latitude,
    longitude,
    radius_meters,
    count,
    theme,
    route_coordinates=None,
):
    """Search Wikipedia for theme-matching articles, with a slight radius expansion."""
    terms = _theme_search_terms(theme)
    search_radius = radius_meters * 1.5
    # Look for local articles before applying the exact walking-path checks.
    center = (latitude, longitude)
    coverage = search_radius
    if route_coordinates:
        samples = _sample_route_coordinates(route_coordinates, max_points=3)
        center = samples[len(samples) // 2] if len(samples) > 2 else tuple(
            (a + b) / 2 for a, b in zip(samples[0], samples[-1])
        )
        coverage = max(_distance_meters(center, point) for point in route_coordinates) + ROUTE_CORRIDOR_METERS
    km = max(1, math.ceil(coverage / 1000))
    local_terms = f"({terms}) nearcoord:{km}km,{center[0]:.6f},{center[1]:.6f}"
    article_options = {
        "prop": "coordinates|extracts|description|categories",
        "colimit": "max", "cllimit": "max", "clshow": "!hidden",
        "exintro": "1", "explaintext": "1", "exlimit": "max", "exchars": 900,
    }
    try:
        response = requests.get(
            WIKIPEDIA_API_URL,
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": local_terms,
                "gsrnamespace": "0",
                "gsrlimit": 150,
                **article_options,
                "format": "json",
            },
            headers={"User-Agent": USER_AGENT},
            timeout=(2, 8),
        )
        response.raise_for_status()
        pages = response.json().get("query", {}).get("pages", {})
    except (requests.RequestException, ValueError) as error:
        LOGGER.warning("Theme Wikipedia search unavailable: %s", error)
        pages = {}

    theme_words = _theme_relevance_words(theme)
    origin = (latitude, longitude)
    places = []
    seen_positions = []

    def add_page(page):
        name = (page.get("title") or "").strip()
        description = (page.get("description") or "").strip()
        extract = (page.get("extract") or "").strip()
        categories = [item["title"].split(":", 1)[-1] for item in page.get("categories", [])]
        searchable = _normalized_title(" ".join([name, description, extract, *categories]))
        if not name or not theme_words.intersection(searchable.split()):
            return
        if _is_non_landmark_page(name, description.casefold()):
            return
        coordinates = page.get("coordinates") or []
        if not coordinates:
            return
        try:
            position = (
                float(coordinates[0]["lat"]),
                float(coordinates[0]["lon"]),
            )
        except (KeyError, TypeError, ValueError):
            return
        distance = _distance_meters(origin, position)
        route_distance = route_progress = None
        if route_coordinates:
            fit = _place_fit(position, origin, radius_meters, route_coordinates, ROUTE_CORRIDOR_METERS)
            if fit is None:
                return
            _, route_distance, route_progress = fit
        elif distance > search_radius:
            return
        if any(
            _distance_meters(position, seen_position) < 5
            for seen_position in seen_positions
        ):
            return
        seen_positions.append(position)
        places.append({
            "name": name,
            "latitude": position[0],
            "longitude": position[1],
            "tags": {},
            "categories": categories,
            "distance": distance,
            "route_distance": route_distance,
            "route_progress": route_progress,
            "summary": extract,
            "description": description,
            "page_id": page.get("pageid"),
        })

    for page in pages.values():
        add_page(page)

    if len(places) < count:
        try:
            fallback_response = requests.get(
                WIKIPEDIA_API_URL,
                params={
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": _theme_fallback_search_query(theme),
                    "gsrnamespace": "0",
                    "gsrlimit": 50,
                    **article_options,
                    "format": "json",
                },
                headers={"User-Agent": USER_AGENT},
                timeout=(2, 6),
            )
            fallback_response.raise_for_status()
            fallback_pages = fallback_response.json().get("query", {}).get("pages", {})
            for page in fallback_pages.values():
                add_page(page)
        except (requests.RequestException, ValueError) as error:
            LOGGER.warning("Expanded theme Wikipedia search unavailable: %s", error)

    if len(places) < count:
        try:
            geosearch_response = requests.get(
                WIKIPEDIA_API_URL,
                params={
                    "action": "query",
                    "generator": "geosearch",
                    "ggscoord": f"{center[0]}|{center[1]}",
                    "ggsradius": min(max(round(coverage), 1000), 10000),
                    "ggslimit": 50,
                    "ggsnamespace": "0",
                    **article_options,
                    "format": "json",
                },
                headers={"User-Agent": USER_AGENT},
                timeout=(2, 6),
            )
            geosearch_response.raise_for_status()
            geosearch_pages = geosearch_response.json().get("query", {}).get("pages", {})
            for page in geosearch_pages.values():
                add_page(page)
        except (requests.RequestException, ValueError) as error:
            LOGGER.warning("Nearby theme Wikipedia search unavailable: %s", error)

    sort_key = "route_progress" if route_coordinates else "distance"
    places.sort(key=lambda place: place[sort_key])
    within_radius = (
        places
        if route_coordinates
        else [place for place in places if place["distance"] <= radius_meters]
    )
    if len(within_radius) >= count:
        places = within_radius[:count]
    else:
        places = places[:count]
    missing_extracts = [place for place in places if not place["summary"] and place["page_id"]]
    if missing_extracts:
        try:
            extract_response = requests.get(
                WIKIPEDIA_API_URL,
                params={
                    "action": "query",
                    "prop": "extracts",
                    "pageids": "|".join(str(place["page_id"]) for place in missing_extracts),
                    "exintro": "1",
                    "explaintext": "1",
                    "format": "json",
                },
                headers={"User-Agent": USER_AGENT},
                timeout=(2, 6),
            )
            extract_response.raise_for_status()
            extracts = extract_response.json().get("query", {}).get("pages", {})
            for place in missing_extracts:
                page = extracts.get(str(place["page_id"]), {})
                place["summary"] = (page.get("extract") or "").strip()
        except (requests.RequestException, ValueError) as error:
            LOGGER.warning("Wikipedia article extracts unavailable: %s", error)
    return places


def _is_non_landmark_page(name, description):
    broad_place_names = {
        "manhattan",
        "new york",
        "new york city",
        "civic center, manhattan",
    }
    broad_descriptions = (
        "borough in ",
        "city in ",
        "county in ",
        "most populous city",
        "neighborhood of ",
        "neighborhood in ",
        "area and neighborhood",
        "district in ",
        "residential development",
        "residential complex",
        "apartment complex",
        "apartment building",
        "public housing",
        "housing estate",
        "climate of ",
        "conflict between ",
        "air-pollution episode",
        "environmental disaster",
        "series of demonstrations",
        "protests in ",
        "riots in ",
        "riot in ",
    )
    normalized_name = _normalized_title(name)
    return normalized_name in {
        _normalized_title(value) for value in broad_place_names
    } or any(marker in description for marker in broad_descriptions)


DEFUNCT_PATTERNS = re.compile(
    r"\b(?:was|were)\s+(?:an?|the)\b"
    r"|\b(?:demolished|razed|torn down|destroyed|burned down|defunct|no longer|"
    r"ceased|closed (?:in|on|its|down|permanently)|shut down|shuttered|bulldozed)\b",
    re.IGNORECASE,
)


DEFUNCT_DESCRIPTION = re.compile(
    r"\b(?:former|formerly|defunct|demolished|destroyed|closed|ceased|disbanded|razed|lost)\b"
    r"|^\d{4}s?\b(?!.*\b(?:riot|protest|disaster|fire|march)\b)",
    re.IGNORECASE,
)


def _looks_defunct(place):
    """Wikipedia describes vanished places as 'former' or in the past tense; skip those."""
    if DEFUNCT_DESCRIPTION.search(place.get("description") or ""):
        return True
    lead = (_sentence_fragments((place.get("summary") or "")[:600]) or [""])[0]
    return bool(DEFUNCT_PATTERNS.search(lead))


NAME_STOP_WORDS = {"the", "of", "and", "at", "in", "on"}


def _name_tokens(value):
    value = re.sub(r"\s*\([^)]*\)", "", value)
    return [
        word for word in _normalized_title(value).split()
        if word not in NAME_STOP_WORDS
    ]


def _names_match(first, second):
    one, two = _name_tokens(first), _name_tokens(second)
    if not one or not two:
        return False
    joined_one, joined_two = " ".join(one), " ".join(two)
    if joined_one == joined_two:
        return True
    shorter, longer = sorted((joined_one, joined_two), key=len)
    if len(shorter) >= 6 and shorter in longer:
        return True
    overlap = len(set(one) & set(two)) / max(len(set(one)), len(set(two)))
    return overlap >= 0.67 or SequenceMatcher(None, joined_one, joined_two).ratio() >= 0.85


def _confirm_standing_in_osm(places):
    """Keep only places that currently exist as a named feature on the map at that spot."""
    if not places:
        return []
    clauses = "\n".join(
        f'  nwr(around:100,{place["latitude"]},{place["longitude"]})["name"];'
        for place in places
    )
    try:
        payload = _post_overpass(
            f"[out:json][timeout:10];\n(\n{clauses}\n);\nout center tags;"
        )
    except PlaceServiceError as error:
        LOGGER.warning("Could not confirm places on the map; dropping them: %s", error)
        return []

    elements = []
    for element in payload.get("elements", []):
        tags = element.get("tags", {})
        position = _element_position(element)
        if position is None or tags.get("access") in {"private", "no"} or _is_defunct_element(tags):
            continue
        names = [tags.get(key) for key in ("name", "official_name", "alt_name", "short_name")]
        elements.append((position, [name for name in names if name]))

    confirmed = []
    for place in places:
        position = (float(place["latitude"]), float(place["longitude"]))
        if any(
            _distance_meters(position, element_position) <= 150
            and any(_names_match(place["name"], name) for name in names)
            for element_position, names in elements
        ):
            confirmed.append(place)
    return confirmed


def _wikipedia_summary_for(place, wikipedia_places):
    target = _normalized_title(place["name"])
    matches = [
        (
            SequenceMatcher(
                None, target, _normalized_title(candidate["name"])
            ).ratio(),
            candidate,
        )
        for candidate in wikipedia_places
    ]
    if not matches:
        return ""
    score, match = max(matches, key=lambda item: item[0])
    candidate_name = _normalized_title(match["name"])
    if target in candidate_name or candidate_name in target or score >= 0.55:
        return match.get("summary", "")
    return ""


def _mask_landmark_name(text, name, aliases=()):
    if not text:
        return ""
    variants = {
        name.strip(),
        re.sub(r"\s*\([^)]*\)", "", name).strip(),
        *(alias.strip() for alias in aliases),
    }
    for variant in sorted((value for value in variants if value), key=len, reverse=True):
        article_and_name = rf"\b(?:the|a|an)\s+{re.escape(variant)}\b"
        text = re.sub(
            article_and_name,
            lambda match: (
                "This landmark"
                if match.group(0)[0].isupper()
                else "this landmark"
            ),
            text,
            flags=re.IGNORECASE,
        )
        text = re.sub(
            re.escape(variant),
            lambda match: (
                "This landmark"
                if not text[:match.start()].strip()
                else "this landmark"
            ),
            text,
            flags=re.IGNORECASE,
        )
    return text.strip()


def _sentence_fragments(text):
    cleaned = re.sub(r"\s+", " ", text).strip()
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", cleaned) if part.strip()]


def _sanitize_clue_text(text, name, aliases=()):
    if not text:
        return ""
    cleaned = re.sub(r"\([^)]*(?:pronoun(?:ced|ciation)?|/|\b(?:[A-Z]{1,2}[a-z]+-)+)[^)]*\)", "", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"\([^)]{1,40}\)", "", cleaned)
    cleaned = re.sub(
        r"\b(?:(?:commonly|also|colloquially|sometimes)\s+)?"
        r"(?:known as|called|nicknamed|written as|spelled as)\s+"
        r".+?(?=\s+(?:and|but|which|who|that)\b|[,.;!?]|$)",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    for alias in aliases:
        cleaned = re.sub(
            rf"\b{re.escape(alias)}\s+(?=(?:riots|uprising|rebellion)\b)",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
    street_types = (
        r"(?:Street|Avenue|Ave\.?|Road|Rd\.?|Boulevard|Blvd\.?|"
        r"Lane|Ln\.?|Drive|Dr\.?|Court|Ct\.?|Parkway|Pkwy\.?|Broadway"
        r")"
    )
    ordinal_streets = (
        r"(?:\d{1,3}(?:st|nd|rd|th)|First|Second|Third|Fourth|Fifth|"
        r"Sixth|Seventh|Eighth|Ninth|Tenth|Eleventh|Twelfth)"
    )
    cleaned = re.sub(
        rf"\b(?:(?:East|West|North|South)\s+)?{ordinal_streets}\s+"
        rf"(?:{street_types}|Place)(?:\s+(?:North|South|East|West))?\b",
        "a nearby street",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        rf"\b(?:\d+(?:[-–]\d+)?\s+)?"
        rf"(?:[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)?\s+){{1,2}}"
        rf"(?:{street_types}|Place)\b",
        "a nearby street",
        cleaned,
    )
    cleaned = re.sub(
        rf"\b{street_types}\s+[A-Z]\b",
        "a nearby street",
        cleaned,
    )
    cleaned = re.sub(rf"\b{street_types}\b", "a nearby street", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;.-")
    cleaned = re.sub(r"\s+[,;]\s*", " ", cleaned)
    cleaned = re.sub(
        r"\bthis landmark\s+(riots|uprising|rebellion)\b",
        r"\1",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"^(?:it|this place)\s+(?:is|was)\s+(?:and|but)\s+", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^(?:and|but)\s+", "", cleaned, flags=re.IGNORECASE)
    return _mask_landmark_name(cleaned, name, aliases)


def _tag_hint(tags):
    details = []
    historic = tags.get("historic")
    if historic:
        details.append(f"a {historic.replace('_', ' ')}")
    inscription = tags.get("inscription")
    if inscription:
        details.append(f'an inscription reads “{inscription}”')
    artist = tags.get("artist_name")
    if artist:
        details.append(f"created by {artist}")
    start_date = tags.get("start_date")
    if start_date:
        details.append(f"dating to {start_date}")
    street = tags.get("addr:street")
    if street:
        details.append(f"on {street}")
    return details


def _puzzle_clues(place):
    """Use the actual name and map details without giving away the answer."""
    tags = place.get("tags") or {}
    name = re.sub(r"\s*\([^)]*\)$", "", place["name"]).strip()
    words = re.findall(r"[^\W_]+", name)
    letters = "".join(words)
    kind = tags.get("amenity") or tags.get("tourism") or tags.get("historic")
    riddles = {
        "bar": "I share my name with a measure of music and a slab of chocolate. Here, you can order a round.",
        "pub": "My full name means a public house. My shorter name is just three letters. Where am I?",
        "nightclub": "My name promises two things — a time after sunset and a place to dance.",
        "library": "What can you take home for free, then bring back so someone else can finish the story?",
        "cinema": "The lights go down before the stars come out. Where would you buy a ticket?",
        "theatre": "I have a house full of seats and a cast without a broken bone. What am I?",
        "museum": "I collect things people travel to see. My labels tell stories, and my treasures stay put.",
        "cafe": "Where might a shot wake you up and a little foam turn into a work of art?",
    }
    first = riddles.get(kind)
    if kind in ("bar", "pub") and any(tags.get(k) in ("primary", "only") for k in ("lgbt", "lgbtq")):
        first = "Look for an LGBTQ gathering spot where a round comes in glasses and a toast needs no bread."
    if kind == "bar" and len(letters) % 2 and not tags.get("lgbtq") and not tags.get("lgbt"):
        first = "You can raise a glass here, or raise the same three-letter word to make a challenge harder."
    if not first:
        units = "letters" if letters.isalpha() else "letters and digits"
        first = f"Which nearby name has {len(letters)} {units} in all? Ignore spaces and punctuation."
        if kind and kind != "yes":
            first = f"Scout the block for a {kind.replace('_', ' ')}. " + first
    if tags.get("start_date", "").isdigit() and len(tags["start_date"]) == 4:
        first = f"Turn the clock back to {tags['start_date']}. Which nearby place traces its beginnings to that year?"
    if len(words) > 1 and len(letters) > len(words):
        initials = " · ".join(word[0].upper() for word in words)
        second = f"Read the names around you one word at a time. Which name matches {initials}?"
    elif len(letters) >= 4:
        second = f"Read the signs from both ends. The name starts with {letters[0].upper()} and ends with {letters[-1].upper()}."
    else:
        second = f"Count the words in the name. You’re looking for {len(words)}."
    return [first, second]


def improve_clues(place, clues):
    """Replace only weak hints, including those stored in older hunts."""
    if not clues or len(clues) < 2:
        return clues
    result = list(clues)
    placeholders = (
        "Use the search zone on the map", "Sourced link to the theme:",
        "Look for a distinctive landmark tucked", "Look for a distinctive public place",
        "Look for a nearby street", "Look for on ", "Look for the street.",
    )
    for index in (0, 1):
        text = (result[index] or "").strip()
        category = re.fullmatch(
            r"(?:An? |Look for an? )(bar|pub|cafe|museum|nightclub|library|theatre|"
            r"cinema|public place|restaurant|park|gallery|historic landmark)"
            r"(?:, mapped by the community as LGBTQ-focused)?[.]?", text, re.I,
        )
        if category and not place.get("tags"):
            place = {**place, "tags": {"amenity": category[1].lower()}}
        if category or text.startswith(placeholders) or (index == 1 and text == result[0]):
            result[index] = _puzzle_clues(place)[index]
    return result


def build_clues(place, summary):
    name = place["name"]
    tags = place.get("tags", {})
    aliases = re.findall(
        r"\b(?:known as|called|nicknamed|written as|spelled as)\s+"
        r"['\"“‘]?(?:the\s+)?"
        r"([A-Z][^,.;!?()\"”’]+?)"
        r"(?=\s+(?:and|but|which|who|that)\b|[,.;!?()\"”’]|$)",
        summary,
        flags=re.IGNORECASE,
    )
    name_variants = {
        name,
        re.sub(r"\s*\([^)]*\)", "", name).strip(),
    }
    sentences = _sentence_fragments(summary)
    deeper_sentences = []
    for index, sentence in enumerate(sentences):
        normalized = _normalized_title(sentence)
        normalized_without_article = re.sub(r"^(?:the|a|an)\s+", "", normalized)
        starts_with_name = any(
            normalized_without_article.startswith(_normalized_title(variant))
            for variant in name_variants
            if variant
        )
        is_lead_definition = (
            index == 0
            and (
                starts_with_name
                or re.search(
                    r"\b(?:is|are|was|were)\s+(?:a|an|the|one of)\b",
                    sentence,
                    re.IGNORECASE,
                )
            )
        )
        if is_lead_definition:
            continue
        cleaned = _sanitize_clue_text(sentence, name, aliases)
        if cleaned:
            deeper_sentences.append(cleaned)
    safe_sentences = deeper_sentences
    safe_sentences = [sentence for sentence in safe_sentences if sentence]
    tag_hints = _tag_hint(tags)
    historic = tags.get("historic", "distinctive").replace("_", " ")
    fallback = _mask_landmark_name(
        " ".join(tag_hints) or "a distinctive public place in the neighborhood",
        name,
    )
    fallback = _sanitize_clue_text(fallback, name)
    description_hint = _sanitize_clue_text(
        place.get("description", ""), name, aliases
    )

    clue_one = (
        safe_sentences[0]
        if safe_sentences
        else description_hint
        or f"Look for a {historic} landmark tucked into this neighborhood."
    )
    clue_two = (
        safe_sentences[1]
        if len(safe_sentences) > 1 and safe_sentences[1] != safe_sentences[0]
        else f"Look for {fallback}."
    )
    street = tags.get("addr:street")
    date = tags.get("start_date")
    history = f", dating to {date}" if date else ""
    location = f" on {street}" if street else " nearby"
    clue_three = (
        f"Find {name}{location}: this {historic} landmark{history} is your stop."
    )
    return improve_clues(place, [
        _mask_landmark_name(clue_one, name, aliases),
        _mask_landmark_name(clue_two, name, aliases),
        clue_three,
    ])


def generate_landmark_details(place, summary=""):
    summary = summary or place.get("summary", "")
    tags = place.get("tags", {})
    historic = tags.get("historic", "public landmark").replace("_", " ")
    description = summary or place.get("description") or (
        f"A {historic} discovered on OpenStreetMap. "
        + " ".join(_tag_hint(tags))
    ).strip()
    return {
        "name": place["name"],
        "latitude": str(place["latitude"]),
        "longitude": str(place["longitude"]),
        "description": description,
        "clues": build_clues(place, summary),
    }


def reverse_geocode_neighborhood(latitude, longitude):
    """Return a general place label, never the raw coordinates."""
    try:
        response = requests.get(
            f"{NOMINATIM_URL}/reverse",
            params={
                "lat": latitude,
                "lon": longitude,
                "format": "jsonv2",
                "zoom": 14,
                "addressdetails": 1,
            },
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en"},
            timeout=(4, 12),
        )
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as error:
        LOGGER.warning("OpenStreetMap reverse geocoding failed: %s", error)
        return None

    address = payload.get("address") or {}
    place_name = next(
        (
            address.get(field)
            for field in (
                "suburb",
                "neighbourhood",
                "quarter",
                "village",
                "town",
                "city",
                "county",
            )
            if address.get(field)
        ),
        None,
    )
    city = address.get("city") or address.get("town") or address.get("village") or address.get("county")
    borough = address.get("borough") or NYC_COUNTY_BOROUGHS.get(address.get("county"))
    state = address.get("state")
    parts = []
    for part in (
        place_name,
        borough,
        city,
        "NY" if state == "New York" else state,
    ):
        if part and part not in parts:
            parts.append(part)
    if not parts:
        display_name = str(payload.get("display_name") or "").strip()
        if display_name:
            parts.append(", ".join(display_name.split(",")[:3]))
    return ", ".join(parts) if parts else None


def _groq_candidate_payload(theme, neighborhood, destination, count, origin=None, radius_miles=None):
    destination_text = (
        f" The player is walking to {destination}; only suggest places along the walking "
        "route between the starting point and that destination."
        if destination else ""
    )
    origin_text = ""
    if origin:
        origin_text = f" The hunt starts at latitude {origin[0]:.5f}, longitude {origin[1]:.5f}"
        if radius_miles:
            origin_text += (
                f". Prioritize the matching landmarks closest to that starting point "
                f"(within {radius_miles:g} miles), listing the nearest ones first. "
                f"Never include a place farther than {radius_miles:g} miles from that point"
            )
        origin_text += "."
    return {
        "model_request": (
            f"Suggest exactly {count} distinct, real, notable landmarks in or near {neighborhood} "
            f"that match the theme: {theme}. Every place must be a different physical "
            f"building or site, including lesser-known places and not only the most "
            f"famous ones.{origin_text}{destination_text} "
            "Every clue and story must be a documented, verifiable fact (community archives, "
            "oral histories and community-run sources count as documentation), never an invented "
            "anecdote. Only include places that physically stand today and are visible or open to the "
            "public; never include demolished, closed, or replaced places, and never include "
            "a place whose only link to the theme is its neighborhood. "
            "For every place, provide a name, a best-effort street address, "
            "latitude and longitude, stands_today (true only if you are confident it exists "
            "today), a three-part clues object, and post_discovery_story. "
            "Clue 1 must be a historical/cultural story with zero landmark names, "
            "nicknames, or street addresses. Clue 2 must be a physical or architectural "
            "detail visible from the street, with zero landmark names or street addresses. "
            "Clue 3 must be a neighborhood compass using cross-streets or a directional "
            "hint without naming the building. The stops array must contain exactly "
            f"{count} objects, never fewer. Return only a JSON object shaped as "
            '{"stops":[{"name":"...", "address":"...", "latitude":..., "longitude":..., '
            '"stands_today":true, "clues":{"clue_1":"...", "clue_2":"...", "clue_3":"..."}, '
            '"post_discovery_story":"..."}]}'
        )
    }


def _groq_client():
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        return None
    try:
        from openai import OpenAI
    except ImportError:
        LOGGER.warning("The openai package is not installed")
        return None
    return OpenAI(
        api_key=api_key,
        base_url=GROQ_BASE_URL,
        timeout=20,
        max_retries=1,
    )


def _extract_stop_list(payload):
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return None
    stops = payload.get("stops")
    if isinstance(stops, list):
        return stops
    return next((value for value in payload.values() if isinstance(value, list)), None)


def _groq_stops(theme, neighborhood, destination, count, origin=None, radius_miles=None):
    client = _groq_client()
    if client is None:
        raise PlaceServiceError(
            "The AI place search is not configured: the openai package or GROQ_API_KEY is missing."
        )
    prompt = _groq_candidate_payload(
        theme, neighborhood, destination, count, origin, radius_miles
    )["model_request"]
    best = []
    last_error = None
    for model in GROQ_MODELS:
        user_prompt = prompt
        for _attempt in range(2):
            try:
                completion = client.chat.completions.create(
                    model=model,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "You are a location-based scavenger hunt generator. "
                                "Only return real places and factual, verifiable details."
                            ),
                        },
                        {"role": "user", "content": user_prompt},
                    ],
                    response_format={"type": "json_object"},
                    extra_body={"reasoning_effort": "low"},
                )
                stops = _extract_stop_list(
                    json.loads(completion.choices[0].message.content)
                )
            except Exception as error:
                last_error = error
                LOGGER.warning("Groq model %s failed: %s", model, error)
                break
            if stops is None:
                last_error = ValueError("Groq returned JSON without a list of stops")
                break
            if len(stops) > len(best):
                best = stops
            if len(stops) >= count:
                return stops
            # Models sometimes return one example instead of the full list.
            user_prompt = (
                f"{prompt} Your previous answer contained only {len(stops)} stops. "
                f"The stops array must contain {count} different objects."
            )
    if best:
        return best
    raise PlaceServiceError(
        f"The AI place search failed: {str(last_error)[:240]}"
    ) from last_error


def _bounding_box(points, margin_meters):
    """Return a Nominatim viewbox string (left,top,right,bottom) around points."""
    lat_margin = margin_meters / 111_320
    min_lat = min(point[0] for point in points) - lat_margin
    max_lat = max(point[0] for point in points) + lat_margin
    mid_lat = math.radians((min_lat + max_lat) / 2)
    lon_margin = margin_meters / (111_320 * max(math.cos(mid_lat), 0.01))
    min_lon = min(point[1] for point in points) - lon_margin
    max_lon = max(point[1] for point in points) + lon_margin
    return f"{min_lon:.6f},{max_lat:.6f},{max_lon:.6f},{min_lat:.6f}"


def _relaxed_region(latitude, longitude, fallback_area):
    if 40.4 <= latitude <= 41.0 and -74.3 <= longitude <= -73.6:
        return "New York, NY"
    return fallback_area


def _nominatim_search(query, viewbox, bounded):
    params = {"q": query, "format": "jsonv2", "limit": 5, "viewbox": viewbox}
    if bounded:
        params["bounded"] = 1
    response = requests.get(
        f"{NOMINATIM_URL}/search",
        params=params,
        headers={"User-Agent": USER_AGENT, "Accept-Language": "en"},
        timeout=(3, 6),
    )
    response.raise_for_status()
    positions = []
    for result in response.json():
        try:
            positions.append((float(result["lat"]), float(result["lon"])))
        except (KeyError, TypeError, ValueError):
            continue
    return positions


def _nominatim_verify(name, region, viewbox, latitude_hint=None, longitude_hint=None):
    """Return a verified (latitude, longitude) or None. Raises requests errors."""
    query = f"{name}, {region}"
    positions = _nominatim_search(query, viewbox, bounded=True)
    if not positions and latitude_hint is not None and longitude_hint is not None:
        hint = (float(latitude_hint), float(longitude_hint))
        positions = [
            position
            for position in _nominatim_search(query, viewbox, bounded=False)
            if _distance_meters(hint, position) <= 5000
        ]
    if not positions:
        return None
    if latitude_hint is not None and longitude_hint is not None:
        hint = (float(latitude_hint), float(longitude_hint))
        return min(positions, key=lambda position: _distance_meters(hint, position))
    return positions[0]


def _coordinates_from(stop):
    try:
        latitude = float(stop.get("latitude"))
        longitude = float(stop.get("longitude"))
    except (TypeError, ValueError):
        return None
    if (
        not math.isfinite(latitude)
        or not math.isfinite(longitude)
        or not -90 <= latitude <= 90
        or not -180 <= longitude <= 180
    ):
        return None
    return latitude, longitude


# Ordinary nouns in a place's name must stay in clues ("a public library"), only
# its distinctive words give the answer away.
GENERIC_NAME_WORDS = {
    "the", "and", "park", "garden", "gardens", "gallery", "library", "theater", "theatre",
    "memorial", "museum", "church", "center", "centre", "square", "street", "avenue",
    "house", "hall", "club", "cafe", "school", "monument", "disaster", "arts", "art",
    "foundation", "institute", "community", "public", "city", "east", "west", "north",
    "south", "saint", "village", "place", "building", "station", "market", "studio",
    "space", "bar", "lounge", "company", "society", "association", "playground",
}


def _significant_title_words(name):
    words = re.findall(r"[A-Za-z0-9]+(?:['-][A-Za-z0-9]+)*", name)
    return {
        word.casefold()
        for word in words
        if len(word) >= 4 and word.casefold() not in GENERIC_NAME_WORDS
    }


def _sanitize_groq_clue(text, name):
    cleaned = re.sub(r"\s+", " ", str(text or "").strip())
    name_variants = {
        name,
        re.sub(r"\s*\([^)]*\)", "", name).strip(),
    }
    cleaned = _mask_landmark_name(cleaned, name, name_variants)
    for word in _significant_title_words(name):
        cleaned = re.sub(
            rf"\b{re.escape(word)}\b",
            "this landmark",
            cleaned,
            flags=re.IGNORECASE,
        )
    return re.sub(r"\s+", " ", cleaned).strip(" ,;.-")


def _parse_groq_clues(stop, name):
    clues = stop.get("clues") or {}
    if isinstance(clues, dict):
        clue_one = clues.get("clue_1", "")
        clue_two = clues.get("clue_2", "")
        clue_three = clues.get("clue_3", "")
    elif isinstance(clues, list) and len(clues) >= 3:
        clue_one, clue_two, clue_three = clues[:3]
    else:
        return None

    clue_one = _sanitize_groq_clue(clue_one, name)
    clue_two = _sanitize_groq_clue(clue_two, name)
    if not clue_one or not clue_two:
        return None
    clue_three = _sanitize_groq_clue(clue_three, name)
    if not clue_three:
        address = _sanitize_groq_clue(stop.get("address", ""), name)
        clue_three = (
            f"Head toward {address} and look for the stop." if address
            else "Follow the street grid toward the next stop."
        )
    story = re.sub(r"\s+", " ", str(stop.get("post_discovery_story") or "").strip())
    return clue_one, clue_two, clue_three, story


def _groq_memory_places(
    latitude,
    longitude,
    distance_miles,
    count,
    theme,
    route_coordinates=None,
    minimum=None,
    excluded_names=(),
):
    """Ask the AI to name themed places, then keep only those verifiably inside the play area."""
    start_area = reverse_geocode_neighborhood(latitude, longitude)
    if not start_area:
        start_area = "the area around the starting point"

    destination_area = None
    if route_coordinates:
        destination_area = reverse_geocode_neighborhood(
            route_coordinates[-1][0],
            route_coordinates[-1][1],
        )

    stops = _groq_stops(
        str(theme),
        start_area,
        destination_area,
        count + GROQ_EXTRA_CANDIDATES,
        origin=(latitude, longitude),
        radius_miles=distance_miles,
    )
    radius_meters = round(distance_miles * 1609.34)
    anchor_points = (
        [(float(point[0]), float(point[1])) for point in route_coordinates]
        if route_coordinates
        else [(latitude, longitude)]
    )
    viewbox = _bounding_box(
        anchor_points,
        ROUTE_CORRIDOR_METERS * 2 if route_coordinates else radius_meters * 2,
    )
    region = _relaxed_region(latitude, longitude, start_area)

    candidates = []
    used_names = set(excluded_names)
    limit = MAX_STOP_OFFSET_METERS if str(theme).strip().casefold() in THEME_FILTERS else ROUTE_CORRIDOR_METERS
    nominatim_failures = 0
    nominatim_error = None
    for stop in stops:
        if not isinstance(stop, dict):
            continue
        name = str(stop.get("name") or "").strip()
        if not name or _normalized_title(name) in used_names:
            continue
        hint = _coordinates_from(stop)

        position = None
        verified = False
        if nominatim_failures < 2:
            try:
                position = _nominatim_verify(
                    name,
                    region,
                    viewbox,
                    hint[0] if hint else None,
                    hint[1] if hint else None,
                )
                nominatim_failures = 0
                verified = position is not None
            except (requests.RequestException, ValueError) as error:
                nominatim_failures += 1
                nominatim_error = error
                LOGGER.warning("Nominatim verification failed for %s: %s", name, error)
        # A place the map cannot confirm may be misplaced or gone, so it is dropped.
        if position is None or not verified:
            continue
        if not _is_true(stop.get("stands_today")):
            continue

        parsed = _parse_groq_clues(stop, name)
        if parsed is None:
            continue
        clue_one, clue_two, clue_three, story = parsed
        if route_coordinates:
            if _place_fit(position, (latitude, longitude), radius_meters, route_coordinates, limit) is None:
                continue
            corridor_distance, progress = _route_metrics(position, route_coordinates)
            miss, order = corridor_distance / ROUTE_CORRIDOR_METERS, progress
        else:
            distance = _distance_meters((latitude, longitude), position)
            miss, order = distance / radius_meters, distance
        candidates.append({
            "name": name,
            "latitude": str(position[0]),
            "longitude": str(position[1]),
            "description": story,
            "clues": [clue_one, clue_two, clue_three],
            "_miss": miss,
            "_order": order,
            "_verified": verified,
        })
        used_names.add(_normalized_title(name))

    # Nearest stops win. Few themed landmarks may sit inside a small radius, so
    # places just outside it are allowed; wildly distant coordinates are
    # treated as AI mistakes and dropped.
    selected = _dedupe_nearby([
        candidate
        for candidate in sorted(candidates, key=lambda item: item["_order"])
        if candidate["_miss"] <= (MAX_VERIFIED_RADIUS_RATIO if candidate["_verified"] else MAX_UNVERIFIED_RADIUS_RATIO)
    ])
    needed = min(count, 4) if minimum is None else minimum
    if len(selected) < needed:
        detail = (
            f"Groq suggested {len(stops)} places, but only {len(selected)} had "
            f"usable coordinates within a reasonable distance of the {distance_miles:g}-mile start area."
        )
        if nominatim_error:
            detail += f" OpenStreetMap lookup error: {str(nominatim_error)[:160]}"
        raise PlaceServiceError(f"The AI place search could not fill this hunt. {detail}")
    selected = selected[:count]
    for candidate in selected:
        for key in ("_miss", "_order", "_verified"):
            candidate.pop(key)
    return selected


def _place_fit(position, origin, radius_meters, route_coordinates, limit=MAX_STOP_OFFSET_METERS):
    """Return (distance_from_start, route_distance, route_progress), or None when outside the play area."""
    distance = _distance_meters(origin, position)
    if route_coordinates:
        route_distance, route_progress = _route_metrics(position, route_coordinates)
        if route_distance > limit:
            return None
        # Projection clamps places behind the start or past the finish to an endpoint.
        if not 0 < route_progress < _route_length(route_coordinates):
            return None
        start, finish = route_coordinates[0], route_coordinates[-1]
        span = _distance_meters(start, finish)
        if _distance_meters(position, finish) >= span or _distance_meters(position, start) >= span:
            return None
        return distance, route_distance, route_progress
    if distance > radius_meters:
        return None
    return distance, None, None


def _forward_stops(places, route, limit=MAX_STOP_OFFSET_METERS):
    """Keep the longest sequence advancing along the path and closing on the finish."""
    candidates = []
    for place in places:
        point = (float(place["latitude"]), float(place["longitude"]))
        fit = _place_fit(point, route[0], None, route, limit)
        if fit:
            candidates.append((fit[2], _distance_meters(point, route[-1]), place))
    candidates.sort(key=lambda item: item[:2])
    chains = []
    for progress, remaining, place in candidates:
        previous = max(
            (chain for along, left, chain in chains if along < progress and left > remaining),
            key=len, default=[],
        )
        chains.append((progress, remaining, previous + [place]))
    return max((chain for _, _, chain in chains), key=len, default=[])


def _themed_route(places, route, count):
    """Only allow wider detours when the closer stops cannot fill the hunt."""
    for limit in (MAX_STOP_OFFSET_METERS, 240, ROUTE_CORRIDOR_METERS):
        stops = _forward_stops(places, route, limit)
        if len(stops) >= count:
            break
    return stops


def _gather_real_candidates(
    latitude,
    longitude,
    radius_meters,
    count,
    theme,
    route_coordinates=None,
):
    """Real, mapped places inside the play area: coordinates come from OpenStreetMap and Wikipedia."""
    from concurrent.futures import ThreadPoolExecutor

    theme_key = str(theme).strip().casefold()
    filters = THEME_FILTERS.get(theme_key, CUSTOM_THEME_FILTERS)
    limit = ROUTE_CORRIDOR_METERS if filters == CUSTOM_THEME_FILTERS else MAX_STOP_OFFSET_METERS
    wanted = max(count * 3, 12)

    def overpass():
        try:
            return _overpass_places(
                latitude, longitude, radius_meters, theme,
                filters=filters, route_coordinates=route_coordinates,
            )
        except PlaceServiceError as error:
            LOGGER.warning("Overpass candidates unavailable: %s", error)
            return []

    def themed_wikipedia():
        try:
            return find_themed_wikipedia_places(
                latitude, longitude, radius_meters, wanted, str(theme),
                route_coordinates=route_coordinates,
            )
        except Exception as error:
            LOGGER.warning("Themed Wikipedia candidates unavailable: %s", error)
            return []

    def nearby_wikipedia():
        try:
            if route_coordinates:
                places = []
                for point in _sample_route_coordinates(route_coordinates, max_points=4):
                    places.extend(
                        find_wikipedia_places(point[0], point[1], ROUTE_CORRIDOR_METERS, 10)
                    )
                return places
            return find_wikipedia_places(latitude, longitude, radius_meters, wanted)
        except Exception as error:
            LOGGER.warning("Nearby Wikipedia candidates unavailable: %s", error)
            return []

    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [
            executor.submit(themed_wikipedia),
            executor.submit(overpass),
            executor.submit(nearby_wikipedia),
        ]
        results = [future.result() for future in futures]

    for place in results[0]:
        place["themed"] = True
    # Wikipedia also covers vanished places, so only keep ones OpenStreetMap shows today.
    for index in (0, 2):
        wiki_places = [place for place in results[index] if not _looks_defunct(place)]
        in_area = [
            place for place in wiki_places
            if _place_fit(
                (float(place["latitude"]), float(place["longitude"])),
                (latitude, longitude), radius_meters, route_coordinates, limit,
            ) is not None
        ][:30]
        results[index] = _confirm_standing_in_osm(in_area)

    origin = (latitude, longitude)
    candidates = []
    seen_names = set()
    for place in (place for group in results for place in group):
        key = _normalized_title(place["name"])
        if not key or key in seen_names:
            continue
        fit = _place_fit(
            (float(place["latitude"]), float(place["longitude"])),
            origin, radius_meters, route_coordinates, limit,
        )
        if fit is None:
            continue
        seen_names.add(key)
        candidates.append({
            **place,
            "distance": fit[0],
            "route_distance": fit[1],
            "route_progress": fit[2],
        })
    # Overpass hits on a Wikipedia-described place add little; keep one entry per spot.
    if theme_key not in THEME_FILTERS:
        words = _theme_relevance_words(theme)
        candidates.sort(key=lambda p: not (_theme_evidence(p, words) or p.get("themed")))
    candidates = _dedupe_nearby(candidates)
    order_key = "route_progress" if route_coordinates else "distance"
    candidates.sort(key=lambda place: place[order_key])
    return candidates


def _candidate_kind(place):
    tags = place.get("tags") or {}
    kind = (place.get("description") or "place")[:60]
    for field in ("historic", "tourism", "amenity", "leisure", "memorial", "artwork_type", "building"):
        if tags.get(field) and tags[field] != "yes":
            kind = f"{field}={tags[field]}"
            break
    if tags.get("lgbtq"):
        kind += f", map tag lgbtq={tags['lgbtq']}"
    return kind


def _is_true(value):
    return value is True or str(value).strip().casefold() == "true"


def _add_wikidata_descriptions(candidates):
    """Attach Wikidata's one-line description so the AI knows what each place actually is."""
    from concurrent.futures import ThreadPoolExecutor

    by_id = {}
    for place in candidates:
        wikidata_id = (place.get("tags") or {}).get("wikidata")
        if wikidata_id and re.fullmatch(r"Q\d+", wikidata_id):
            by_id.setdefault(wikidata_id, []).append(place)
    ids = list(by_id)
    if not ids:
        if any((p.get("tags") or {}).get("wikipedia") for p in candidates):
            _add_wikipedia_extracts(candidates)
        return

    def fetch(chunk):
        try:
            response = requests.get(
                WIKIDATA_API_URL,
                params={
                    "action": "wbgetentities",
                    "ids": "|".join(chunk),
                    "props": "descriptions|sitelinks",
                    "sitefilter": "enwiki",
                    "languages": "en",
                    "format": "json",
                },
                headers={"User-Agent": USER_AGENT},
                timeout=(2, 6),
            )
            response.raise_for_status()
            return response.json().get("entities", {})
        except (requests.RequestException, ValueError) as error:
            LOGGER.warning("Wikidata descriptions unavailable: %s", error)
            return {}

    chunks = [ids[index:index + 50] for index in range(0, len(ids), 50)]
    with ThreadPoolExecutor(max_workers=3) as executor:
        for entities in executor.map(fetch, chunks):
            for wikidata_id, entity in entities.items():
                description = ((entity.get("descriptions") or {}).get("en") or {}).get("value")
                title = ((entity.get("sitelinks") or {}).get("enwiki") or {}).get("title")
                for place in by_id.get(wikidata_id, []):
                    if description:
                        place["wikidata_description"] = description
                        if not place.get("description"):
                            place["description"] = description
                    if title:
                        place["wikipedia_title"] = title
    _add_wikipedia_extracts(candidates)


def _add_wikipedia_extracts(candidates):
    """Fetch article intros for places that link to Wikipedia, so clues can rest on real text."""
    from concurrent.futures import ThreadPoolExecutor

    titles = {}
    for place in candidates:
        if "categories" in place:
            continue
        tags = place.get("tags") or {}
        tag = tags.get("wikipedia", "")
        title = place.get("wikipedia_title") or (tag.split(":", 1)[1] if tag.startswith("en:") else "")
        if not title and not tags:
            title = place["name"]  # places that came from Wikipedia are named after their article
        if title:
            titles.setdefault(title, []).append(place)
    names = list(titles)
    if not names:
        return

    def fetch(chunk):
        try:
            response = requests.get(
                WIKIPEDIA_API_URL,
                params={
                    "action": "query",
                    "prop": "extracts|categories",
                    "clshow": "!hidden",
                    "cllimit": "max",
                    "titles": "|".join(chunk),
                    "redirects": "1",
                    "exintro": "1",
                    "explaintext": "1",
                    "exlimit": "max",
                    "exchars": 450,
                    "format": "json",
                },
                headers={"User-Agent": USER_AGENT},
                timeout=(2, 6),
            )
            response.raise_for_status()
            return response.json().get("query", {})
        except (requests.RequestException, ValueError) as error:
            LOGGER.warning("Wikipedia intros unavailable: %s", error)
            return {}

    chunks = [names[index:index + 20] for index in range(0, len(names), 20)]
    with ThreadPoolExecutor(max_workers=3) as executor:
        for query in executor.map(fetch, chunks):
            renamed = {
                item["from"]: item["to"]
                for key in ("normalized", "redirects")
                for item in query.get(key, [])
            }
            pages = {page.get("title"): page for page in (query.get("pages") or {}).values()}
            for requested in titles:
                final = requested
                for _ in range(2):
                    final = renamed.get(final, final)
                page = pages.get(final)
                if page:
                    extract = (page.get("extract") or "").strip()
                    categories = [
                        category["title"].split(":", 1)[-1]
                        for category in page.get("categories", [])
                    ]
                    for place in titles[requested]:
                        # A tag pointing at an unrelated article would give wrong "facts".
                        if _names_match(place["name"], final):
                            place["categories"] = categories
                            if extract and not place.get("summary"):
                                place["summary"] = extract


QUEER_THEME_WORDS = {"lgbt", "lgbtq", "lgbtqi", "lgbtqia", "queer", "gay", "lesbian", "dyke"}


def _theme_evidence(place, theme_words):
    """A sourced note linking a place to a custom theme (map tag, category, or its own text)."""
    if not theme_words:
        return None
    tags = place.get("tags") or {}
    if theme_words & QUEER_THEME_WORDS and (
        any(tags.get(key) in ("primary", "only", "yes") for key in ("lgbtq", "lgbt"))
        or re.search(r"\b(?:lgbt\w*|queer)\b", tags.get("community_centre:for", ""), re.I)
    ):
        return "mapped on OpenStreetMap as LGBTQ-focused"
    if theme_words.intersection(_normalized_title(tags.get("description", "")).split()):
        return "its map description mentions the theme"
    for category in place.get("categories") or []:
        if theme_words & set(_normalized_title(category).split()):
            return f"filed on Wikipedia under \u201c{category}\u201d"
    text = " ".join(
        part for part in (place.get("wikidata_description"), place.get("summary")) if part
    )
    if theme_words & set(_normalized_title(text).split()):
        return "its Wikipedia text mentions the theme"
    return None


def _grounded_facts(place):
    """Everything we actually know about a place from data (never from the AI's memory)."""
    tags = place.get("tags") or {}
    facts = []
    if tags.get("lgbtq") in ("primary", "only", "yes"):
        facts.append(f"mapped on OpenStreetMap as LGBTQ-focused (lgbtq={tags['lgbtq']})")
    if place.get("categories"):
        facts.append("Wikipedia categories: " + "; ".join(place["categories"][:6]) + ".")
    if place.get("summary"):
        facts.append(place["summary"])
    elif place.get("wikidata_description"):
        facts.append(place["wikidata_description"])
    elif place.get("description") and not place.get("themed"):
        facts.append(place["description"])
    for key in ("description", "inscription"):
        if tags.get(key):
            facts.append(tags[key])
    return re.sub(r"\s+", " ", " ".join(facts)).strip()


def _type_phrase(place):
    tags = place.get("tags") or {}
    description = place.get("wikidata_description")
    if description:
        return description[0].upper() + description[1:]
    for field in ("historic", "tourism", "amenity", "leisure", "memorial", "artwork_type"):
        value = tags.get(field)
        if value and value != "yes":
            word = value.replace("_", " ")
            return f"A {word}" if field != "historic" else f"A historic {word}"
    return "A public place"


def _curation_order(candidates, route_mode):
    """Theme-matched and notable places first, so nearby noise cannot crowd them out."""
    def rank(place):
        tags = place.get("tags") or {}
        notable = (
            place.get("themed") or tags.get("lgbtq") or tags.get("wikidata")
            or tags.get("wikipedia") or place.get("summary") or place.get("description")
        )
        return (0 if notable else 1, place["route_progress"] if route_mode else place["distance"])

    return sorted(candidates, key=rank)


_LAST_CURATION = {}


def _groq_json(client, model, prompt):
    completion = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a careful local-history researcher. You only state facts you are "
                    "sure of, including histories documented by the communities themselves."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        response_format={"type": "json_object"},
        extra_body={"reasoning_effort": "low"},
    )
    content = completion.choices[0].message.content
    _LAST_CURATION[model.split("/")[-1]] = f"{completion.choices[0].finish_reason}/{len(content or '')}"
    return json.loads(content)


def _candidate_lines(candidates, route_mode):
    lines = []
    for index, place in enumerate(candidates):
        where = (
            f"{round(place['route_distance'])} m off the route"
            if route_mode
            else f"{round(place['distance'])} m from the start"
        )
        facts = _grounded_facts(place)[:420] or "none"
        lines.append(f"{index}. {place['name']} | {_candidate_kind(place)} | {where} | facts: {facts}")
    return lines


def _groq_curate(theme, neighborhood, candidates, count, route_mode, require_evidence=True):
    """Ask the AI which real places genuinely belong to the theme (picks only; no clue writing).

    `count` is how many ranked picks to ask for, best first. Both models are asked in
    parallel, and places both choose come first.
    """
    from concurrent.futures import ThreadPoolExecutor

    client = _groq_client()
    if client is None:
        raise PlaceServiceError(
            "The AI place search is not configured: the openai package or GROQ_API_KEY is missing."
        )
    route_text = "The player is walking a route and all places lie on it. " if route_mode else ""
    prompt = (
        f"Theme: {theme}. Area: {neighborhood}. {route_text}Below are real, mapped places that "
        f"lie inside the play area. Choose up to {count} that have a genuine, documented "
        "connection to the theme and that still stand today (visible from the street or open "
        "to the public). Use your own knowledge, including histories documented by the "
        "communities themselves; a place whose facts say 'none' can still be a genuine match. "
        "Never choose a place that has been demolished, closed, or replaced, and never one "
        "whose only link to the theme is its neighborhood. Do not choose places you cannot "
        "connect to the theme. List them best first. Use only the ids given. For each pick "
        'return "stands_today" (true only if you are confident it exists today) and '
        '"theme_evidence" (one factual sentence naming the documented link to the theme). '
        'Return only JSON shaped as {"picks":[{"id":0,"stands_today":true,'
        '"theme_evidence":"..."}]}.\n\nPlaces:\n' + "\n".join(_candidate_lines(candidates, route_mode))
    )
    stats = _LAST_CURATION
    stats.clear()
    stats.update(candidates=len(candidates), returned=0, not_standing=0, no_evidence=0, bad_id=0)

    def ask(model):
        try:
            payload = _groq_json(client, model, prompt)
        except Exception as error:
            LOGGER.warning("Groq selection with %s failed: %s", model, error)
            stats[f"{model.split('/')[-1]}_error"] = str(error)[:80]
            return None
        picks = payload.get("picks") if isinstance(payload, dict) else None
        if picks is None:
            picks = _extract_stop_list(payload)
        return picks or []

    with ThreadPoolExecutor(max_workers=len(GROQ_MODELS)) as executor:
        answers = list(executor.map(ask, GROQ_MODELS))

    if all(answer is None for answer in answers):
        raise PlaceServiceError("The AI place search failed for every model.")

    votes = {}
    for answer in answers:
        for rank, pick in enumerate(answer or []):
            stats["returned"] += 1
            try:
                index = int(pick.get("id"))
            except (AttributeError, TypeError, ValueError):
                stats["bad_id"] += 1
                continue
            if not 0 <= index < len(candidates):
                stats["bad_id"] += 1
                continue
            if not _is_true(pick.get("stands_today")):
                stats["not_standing"] += 1
                continue
            if require_evidence and not str(pick.get("theme_evidence") or "").strip():
                stats["no_evidence"] += 1
                continue
            entry = votes.setdefault(index, {"votes": 0, "rank": rank, "pick": pick})
            entry["votes"] += 1
            entry["rank"] = min(entry["rank"], rank)
    ordered = sorted(votes.items(), key=lambda item: (-item[1]["votes"], item[1]["rank"]))
    return [
        (candidates[index], {"pick": entry["pick"], "votes": entry["votes"]})
        for index, entry in ordered
    ]


def _clue_words(text):
    return {word for word in _normalized_title(text).split() if len(word) > 4 or word.isdigit()}


def _groq_write_clues(places, theme=""):
    """Both models write clues for the verified stops; a clue is kept when they agree on its substance."""
    from concurrent.futures import ThreadPoolExecutor

    client = _groq_client()
    if client is None or not places:
        return {}
    blocks = "\n\n".join(
        f"{index}. kind: {_candidate_kind(place)}; known facts: {_grounded_facts(place)[:600] or 'none'}"
        f"; theme link: {place.get('theme_note') or 'n/a'}"
        for index, place in enumerate(places)
    )
    prompt = (
        f"Write two engaging clues per place for a walking scavenger hunt on the theme "
        f"'{theme}'. clue_1 is a short historical or cultural story about the place, "
        "including histories documented by the communities themselves. clue_2 describes "
        "something a visitor could see from the street. Both must be true; if you do not "
        "know a true story, describe the kind of place and why it fits the theme. Never "
        "invent events, performers, dates or quotes. Avoid bare categories, map instructions and source labels. "
        "Use wordplay about the name if street details are unknown. Do NOT name the place, its nicknames, "
        "its street, or any address, and give no distances. Use the known facts when "
        'present. Return only JSON shaped as {"clues":[{"id":0,"clue_1":"...",'
        '"clue_2":"..."}]}.\n\n' + blocks
    )

    def ask(model):
        payload = None
        for attempt in range(2):
            try:
                payload = _groq_json(client, model, prompt)
                break
            except Exception as error:
                LOGGER.warning("Groq clue writing with %s failed: %s", model, error)
                time.sleep(2.5)  # most failures here are rate limits from the previous call
        if payload is None:
            return {}
        result = {}
        for item in (payload.get("clues") if isinstance(payload, dict) else None) or []:
            try:
                index = int(item.get("id"))
            except (AttributeError, TypeError, ValueError):
                continue
            if 0 <= index < len(places):
                result[index] = item
        return result

    with ThreadPoolExecutor(max_workers=len(GROQ_MODELS)) as executor:
        answers = list(executor.map(ask, GROQ_MODELS))

    written = {}
    for index, place in enumerate(places):
        versions = [answer[index] for answer in answers if index in answer]
        if not versions:
            continue
        chosen = {}
        for key in ("clue_1", "clue_2"):
            texts = [str(version.get(key) or "").strip() for version in versions]
            texts = [text for text in texts if text]
            if not texts:
                continue
            if len(texts) == 2:
                first, second = _clue_words(texts[0]), _clue_words(texts[1])
                # Two models describing different "facts" means at least one is guessing.
                if not first or not second or len(first & second) / min(len(first), len(second)) < 0.2:
                    if not _supported_by(texts[0], _grounded_facts(place)):
                        continue
            chosen[key] = texts[0]
        if chosen:
            written[place["name"]] = chosen
    return written


STREET_PATTERN = re.compile(
    r"\b\d{1,5}\s+(?:[NSEW]\.?|North|South|East|West)?\s*[A-Za-z0-9]+(?:\s+[A-Za-z0-9]+)?\s+"
    r"(?:Street|St|Avenue|Ave|Place|Pl|Road|Rd|Boulevard|Blvd|Square|Bowery)\b\.?"
    r"|\b(?:(?:[NSEW]\.?|North|South|East|West)\s+)?(?:\d+(?:st|nd|rd|th)|[A-Z][a-z]+(?:'s)?)\s+"
    r"(?:Street|St|Avenue|Ave|Place|Road|Rd|Boulevard|Blvd)\b\.?",
)


def _hide_address(text, place):
    street = (place.get("tags") or {}).get("addr:street")
    if street:
        text = re.sub(re.escape(street), "a nearby street", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", STREET_PATTERN.sub("a nearby street", text)).strip()


def _spread_along_route(ranked, count, route_length):
    """Pick from best-first choices so stops are spread over the whole route, not bunched at one end."""
    if len(ranked) <= count or route_length <= 0:
        return ranked[:count]
    chosen = []
    for index in range(count):
        low = route_length * index / count
        high = route_length * (index + 1) / count
        last = index == count - 1
        for item in ranked:
            progress = item[0]["route_progress"]
            if item not in chosen and low <= progress and (progress < high or last):
                chosen.append(item)
                break
    for item in ranked:
        if len(chosen) >= count:
            break
        if item not in chosen:
            chosen.append(item)
    return chosen


COMPASS_POINTS = (
    "north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"
)


def _compass_clue(place, origin):
    latitude, longitude = float(place["latitude"]), float(place["longitude"])
    meters = _distance_meters(origin, (latitude, longitude))
    street = (place.get("tags") or {}).get("addr:street")
    if meters < 40:
        text = "It is right next to where you started"
    else:
        east = (longitude - origin[1]) * math.cos(math.radians(origin[0]))
        north = latitude - origin[0]
        bearing = (math.degrees(math.atan2(east, north)) + 360) % 360
        direction = COMPASS_POINTS[round(bearing / 45) % 8]
        # [[m:N]] is turned into feet/miles or metres by the app to match the unit toggle.
        text = f"From where you started, look about [[m:{round(meters)}]] to the {direction}"
    return text + (f", on {street}." if street else ".")


def _supported_by(clue, facts):
    """True when most of the clue's substantive words come from the supplied facts."""
    words = [word for word in _normalized_title(clue).split() if len(word) > 4 or word.isdigit()]
    if not words:
        return False
    known = set(_normalized_title(facts).split())
    return sum(word in known for word in words) / len(words) >= 0.6


def _finish_place(place, written=None, origin=None):
    """Build a stop whose clues come only from data we hold about the place."""
    name = place["name"]
    facts = _grounded_facts(place) if place.get("summary") else ""
    clues = []
    ai_clues = [
        _hide_address(_sanitize_groq_clue((written or {}).get(key), name), place)
        for key in ("clue_1", "clue_2")
    ] if written else []
    if any(text.count("a nearby street") >= 2 for text in ai_clues):
        ai_clues = []
    if len(ai_clues) == 2 and all(ai_clues):
        clues = ai_clues
    elif facts:
        for key in ("clue_1", "clue_2"):
            text = _sanitize_groq_clue((written or {}).get(key), name) if written else ""
            if text and _supported_by(text, facts):
                clues.append(text)
        if len(clues) < 2:
            clues += [
                clue for clue in build_clues(place, place["summary"])[:2] if clue not in clues
            ][: 2 - len(clues)]
    else:
        clues = _puzzle_clues(place)
    clues = improve_clues(place, clues)
    clues.append(_compass_clue(place, origin or (float(place["latitude"]), float(place["longitude"]))))
    story = ""
    if place.get("summary"):
        story = " ".join(_sentence_fragments(place["summary"])[:2])[:320]
    return {
        "name": name,
        "latitude": str(place["latitude"]),
        "longitude": str(place["longitude"]),
        "description": story or place.get("wikidata_description") or place.get("description") or "",
        "clues": clues,
    }


def generate_groq_places(
    latitude,
    longitude,
    distance_miles,
    count,
    theme,
    route_coordinates=None,
):
    """Build a hunt from real nearby places, strictly inside the distance or along the route."""
    radius_meters = round(distance_miles * 1609.34)
    route_mode = bool(route_coordinates)
    order_key = "route_progress" if route_mode else "distance"
    minimum = min(count, 2)
    preset_theme = str(theme).strip().casefold() in THEME_FILTERS

    candidates = _gather_real_candidates(
        latitude, longitude, radius_meters, count, theme, route_coordinates
    )
    selected = []
    if candidates:
        neighborhood = reverse_geocode_neighborhood(latitude, longitude) or "the area around the starting point"
        candidates_for_ai = _curation_order(candidates, route_mode)
        if not preset_theme:
            words = _theme_relevance_words(theme)
            candidates_for_ai.sort(key=lambda p: not (_theme_evidence(p, words) or p.get("themed")))
        candidates_for_ai = candidates_for_ai[:MAX_CURATION_CANDIDATES]
        _add_wikidata_descriptions(candidates_for_ai)
        try:
            chosen = _groq_curate(
                theme, neighborhood, candidates_for_ai,
                min(count * 2, 12), route_mode, require_evidence=not preset_theme,
            )
        except PlaceServiceError as error:
            LOGGER.warning("Using unthemed clues because AI curation failed: %s", error)
            chosen = []
        theme_words = set() if preset_theme else _theme_relevance_words(theme)
        for place in candidates_for_ai:
            place["theme_note"] = _theme_evidence(place, theme_words)
        if preset_theme:
            ranked = list(chosen)
        else:
            # Custom themes: places with a sourced link to the theme come first, then
            # places both AI models agree on; a lone AI pick is only a last resort.
            sourced = [(place, stop) for place, stop in chosen if place["theme_note"]]
            sourced_ids = {id(place) for place, _stop in sourced}
            sourced += [
                (place, None) for place in candidates_for_ai
                if place["theme_note"] and id(place) not in sourced_ids
            ]
            agreed = [
                (place, stop) for place, stop in chosen
                if not place["theme_note"] and stop["votes"] >= 2
            ]
            ranked = sourced + agreed
            if len(ranked) < minimum:
                ranked += [
                    (place, stop) for place, stop in chosen
                    if not place["theme_note"] and stop["votes"] < 2
                ]
        used = {id(place) for place, _stop in ranked}
        # Backups after the AI's picks: for custom themes only places whose own
        # Wikipedia text matched the theme.
        for place in candidates:
            if not preset_theme and not place.get("themed"):
                continue
            has_facts = place.get("summary") or (place.get("tags") or {}).get("historic")
            if not has_facts:
                continue
            if id(place) not in used:
                ranked.append((place, None))
                used.add(id(place))
        if route_mode:
            if not preset_theme:
                eligible = _themed_route([p for p, _ in ranked], route_coordinates, count)
                ranked = [item for item in ranked if item[0] in eligible]
            selected = _spread_along_route(ranked, count, _route_length(route_coordinates))
        else:
            selected = ranked[:count]

    written = _groq_write_clues([place for place, _stop in selected], theme)
    origin = (latitude, longitude)
    stops = [
        (place, _finish_place(place, written.get(place["name"]), origin))
        for place, _stop in selected
    ]

    # Two stops are playable, but custom hunts should try to fill every requested slot.
    if len(stops) < (minimum if preset_theme else count):
        known = {_normalized_title(stop["name"]) for _place, stop in stops}
        try:
            extra = _groq_memory_places(
                latitude, longitude, distance_miles, count - len(stops), theme,
                route_coordinates=route_coordinates, minimum=0, excluded_names=known,
            )
        except PlaceServiceError as error:
            LOGGER.warning("AI place suggestions could not add stops: %s", error)
            extra = []
        limit = MAX_STOP_OFFSET_METERS if preset_theme else ROUTE_CORRIDOR_METERS
        for stop in extra:
            if _normalized_title(stop["name"]) in known:
                continue
            position = (float(stop["latitude"]), float(stop["longitude"]))
            fit = _place_fit(position, (latitude, longitude), radius_meters, route_coordinates, limit)
            if fit is None:
                continue
            stops.append(({order_key: fit[2] if route_mode else fit[0]}, stop))

    if len(stops) < minimum:
        where = "along that route" if route_mode else f"within {distance_miles:g} mile(s) of the start"
        LOGGER.warning("Too few verified places: %s", dict(_LAST_CURATION))
        raise PlaceServiceError(
            f"Only {len(stops)} matching places were found {where}. "
            + ("Try a different theme or destination." if route_mode else "Try a different theme or a longer distance.")
        )

    stops.sort(key=lambda pair: pair[0][order_key])
    return _dedupe_nearby([stop for _place, stop in stops])[:count]


def _generate_places(
    latitude,
    longitude,
    distance_miles,
    count,
    game_type,
    route_coordinates=None,
):
    if route_coordinates is not None:
        route_coordinates = _validate_route_coordinates(route_coordinates)
    game_type = _canonical_theme(game_type)
    if os.environ.get("GROQ_API_KEY"):
        # Errors propagate so the real cause reaches the JSON error message.
        return generate_groq_places(
            latitude,
            longitude,
            distance_miles,
            count,
            game_type,
            route_coordinates=route_coordinates,
        )

    radius_meters = round(distance_miles * 1609.34)
    custom_theme = str(game_type).strip().casefold() not in THEME_FILTERS
    if custom_theme:
        osm_places = []
        try:
            osm_places = find_landmarks(
                latitude,
                longitude,
                round(radius_meters * 1.5),
                max(count * 3, 12),
                str(game_type),
                filters=CUSTOM_THEME_FILTERS,
                route_coordinates=route_coordinates,
            )
        except PlaceServiceError as error:
            LOGGER.warning("Using Wikipedia-only results after themed Overpass failure: %s", error)

        themed_places = find_themed_wikipedia_places(
            latitude,
            longitude,
            radius_meters,
            max(12, count * 3),
            str(game_type),
            route_coordinates=route_coordinates,
        )
        words = _theme_relevance_words(game_type)
        if route_coordinates:
            # A historic article can point to a vanished venue. Reuse the route
            # response first, and check unmatched names against the current map.
            matched, unchecked = [], []
            for place in themed_places:
                if _looks_defunct(place):
                    continue
                point = (float(place["latitude"]), float(place["longitude"]))
                nearby = any(
                    _distance_meters(point, (float(p["latitude"]), float(p["longitude"]))) <= 150
                    and _names_match(place["name"], p["name"])
                    for p in osm_places
                )
                (matched if nearby else unchecked).append(place)
            themed_places = matched + _confirm_standing_in_osm(unchecked)
        _add_wikidata_descriptions(osm_places)
        mapped = [
            place for place in osm_places
            if _theme_evidence(place, words) and not _looks_defunct(place)
        ]
        themed_places = _dedupe_nearby([*themed_places, *mapped])
        if themed_places:
            if osm_places:
                osm_positions = [
                    (float(place["latitude"]), float(place["longitude"]))
                    for place in osm_places
                ]
                themed_places.sort(
                    key=lambda place: (
                        min(
                            _distance_meters(
                                (float(place["latitude"]), float(place["longitude"])),
                                osm_position,
                            )
                            for osm_position in osm_positions
                        )
                        > 150,
                        place.get(
                            "route_progress" if route_coordinates else "distance",
                            math.inf,
                        ),
                    )
                )
            if route_coordinates:
                themed_places = _spread_landmarks(_themed_route(themed_places, route_coordinates, count), count)
            return [
                generate_landmark_details(place, place.get("summary", ""))
                for place in themed_places[:count]
            ]
        raise PlaceServiceError(
            "No nearby landmarks matched that theme. Try a broader theme or a larger radius."
        )

    overpass_error = None
    try:
        landmarks = find_landmarks(
            latitude,
            longitude,
            radius_meters,
            count,
            game_type,
            route_coordinates=route_coordinates,
        )
    except PlaceServiceError as error:
        LOGGER.warning("Using Wikipedia fallback after Overpass failure: %s", error)
        overpass_error = error
        landmarks = []

    wikipedia_places = find_wikipedia_places(
        latitude, longitude, radius_meters, count
    )

    names = {_normalized_title(place["name"]) for place in landmarks}
    for place in wikipedia_places:
        if not route_coordinates and len(landmarks) >= count:
            break
        normalized_name = _normalized_title(place["name"])
        if normalized_name and normalized_name not in names:
            landmarks.append(place)
            names.add(normalized_name)

    landmarks = _dedupe_nearby(landmarks)
    if route_coordinates:
        landmarks = _spread_landmarks(_forward_stops(landmarks, route_coordinates), count)
    else:
        landmarks.sort(key=lambda place: place["distance"])
    if not landmarks:
        if overpass_error:
            raise PlaceServiceError(
                "The public map and Wikipedia searches are temporarily unavailable. Please try again."
            ) from overpass_error
        raise PlaceServiceError(
            "No named public landmarks matched that area. Try a larger radius or another theme."
        )
    return [
        generate_landmark_details(
            place, _wikipedia_summary_for(place, wikipedia_places)
        )
        for place in landmarks[:count]
    ]


def generate_places(
    latitude,
    longitude,
    distance_miles,
    count,
    game_type,
    route_coordinates=None,
):
    places = _generate_places(
        latitude,
        longitude,
        distance_miles,
        count,
        game_type,
        route_coordinates=route_coordinates,
    )
    if route_coordinates:
        # Apply the same final ordering to AI, custom themes and map fallbacks.
        route = _validate_route_coordinates(route_coordinates)
        if str(game_type).strip().casefold() in THEME_FILTERS:
            places = _forward_stops(places, route)
        else:
            places = _themed_route(places, route, count)
        if not places:
            raise PlaceServiceError("No stops found ahead on this route. Try another theme or destination.")
    return _dedupe_nearby(places)


def geocode_address(address):
    # Pasted map coordinates also work for places missing from the search index.
    if re.fullmatch(r"[+-]?\d{1,2}\.\d+\s*,\s*[+-]?\d{1,3}\.\d+", address):
        lat, lon = map(float, address.split(","))
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return {"latitude": lat, "longitude": lon}
        return None

    try:
        response = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": address, "format": "jsonv2", "limit": 5},
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en"},
            timeout=(4, 12),
        )
        response.raise_for_status()
        results = response.json()
    except (requests.RequestException, ValueError) as error:
        LOGGER.exception("OpenStreetMap address lookup failed")
        raise PlaceServiceError(
            "Address lookup is temporarily unavailable. Please try again."
        ) from error

    if not results:
        return None
    matches = [
        {"latitude": float(row["lat"]), "longitude": float(row["lon"]),
         "label": row.get("display_name") or row.get("name") or address}
        for row in results
    ]
    # A single fuzzy business match can still be a different venue.
    name = results[0].get("name")
    def words(text):
        return " ".join(re.findall(r"\w+", text.casefold()))

    if len(matches) > 1 or (name and f" {words(name)} " not in f" {words(address)} "):
        return {"matches": matches}
    return {"latitude": matches[0]["latitude"], "longitude": matches[0]["longitude"]}
