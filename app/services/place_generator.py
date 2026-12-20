import logging
import math
import re
from difflib import SequenceMatcher

import requests


LOGGER = logging.getLogger(__name__)
USER_AGENT = "GamesAfoot/1.0 (open-source location-based scavenger hunt)"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
WIKIPEDIA_API_URL = "https://en.wikipedia.org/w/api.php"

THEME_FILTERS = {
    "hidden history": [
        '["historic"]',
        '["memorial"]',
        '["tourism"="museum"]',
        '["amenity"="museum"]',
    ],
    "architecture & design": [
        '["historic"]',
        '["building"~"^(church|cathedral|castle|civic|museum|train_station)$"]',
        '["tourism"="attraction"]',
        '["amenity"="place_of_worship"]',
    ],
    "art & culture": [
        '["tourism"="artwork"]',
        '["artwork_type"]',
        '["tourism"="museum"]',
        '["amenity"="arts_centre"]',
        '["historic"]',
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
    ],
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
    return f"[out:json][timeout:5];\n(\n{clauses}\n);\nout center tags;"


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


def find_landmarks(latitude, longitude, radius_meters, count, game_type, filters=None):
    query = _overpass_query(
        latitude, longitude, radius_meters, game_type, filters=filters
    )
    try:
        response = requests.post(
            OVERPASS_URL,
            data={"data": query},
            headers={"User-Agent": USER_AGENT},
            timeout=(1, 5),
        )
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as error:
        LOGGER.exception("OpenStreetMap Overpass search failed")
        raise PlaceServiceError(
            "The public map search is temporarily unavailable. Please try again."
        ) from error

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
        if tags.get("access") in {"private", "no"}:
            continue
        position = _element_position(element)
        if not name or not position:
            continue

        key = (name.casefold(), round(position[0], 5), round(position[1], 5))
        found[key] = {
            "name": name,
            "latitude": position[0],
            "longitude": position[1],
            "tags": tags,
            "distance": _distance_meters(origin, position),
        }

    landmarks = sorted(found.values(), key=lambda place: place["distance"])
    return _spread_landmarks(landmarks, count)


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
                "ggslimit": min(50, max(10, count * 4)),
                "prop": "coordinates|extracts",
                "exintro": "1",
                "explaintext": "1",
                "ggsnamespace": "0",
                "format": "json",
            },
            headers={"User-Agent": USER_AGENT},
            timeout=(1, 3.5),
        )
        response.raise_for_status()
        pages = response.json().get("query", {}).get("pages", {})
    except (requests.RequestException, ValueError) as error:
        LOGGER.warning("Nearby Wikipedia search unavailable: %s", error)
        return []

    places = []
    origin = (latitude, longitude)
    for page in pages.values():
        coordinates = page.get("coordinates") or []
        if not coordinates:
            continue
        point = coordinates[0]
        position = (float(point["lat"]), float(point["lon"]))
        distance = _distance_meters(origin, position)
        if distance > radius_meters:
            continue
        places.append({
            "name": page.get("title", "").strip(),
            "latitude": position[0],
            "longitude": position[1],
            "tags": {},
            "distance": distance,
            "summary": (page.get("extract") or "").strip(),
        })
    return sorted(places, key=lambda place: place["distance"])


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


def _mask_landmark_name(text, name):
    if not text:
        return ""
    return re.sub(re.escape(name), "this landmark", text, flags=re.IGNORECASE).strip()


def _sentence_fragments(text):
    cleaned = re.sub(r"\s+", " ", text).strip()
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", cleaned) if part.strip()]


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


def build_clues(place, summary):
    name = place["name"]
    tags = place.get("tags", {})
    safe_sentences = [
        _mask_landmark_name(sentence, name)
        for sentence in _sentence_fragments(summary)
    ]
    safe_sentences = [sentence for sentence in safe_sentences if sentence]
    tag_hints = _tag_hint(tags)
    historic = tags.get("historic", "local landmark").replace("_", " ")
    fallback = _mask_landmark_name(
        " ".join(tag_hints) or "a distinctive public place in the neighborhood",
        name,
    )

    clue_one = (
        safe_sentences[0]
        if safe_sentences
        else f"Look for a {historic} landmark tucked into this neighborhood."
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
    return [
        _mask_landmark_name(clue_one, name),
        _mask_landmark_name(clue_two, name),
        clue_three,
    ]


def generate_landmark_details(place, summary=""):
    summary = summary or place.get("summary", "")
    tags = place.get("tags", {})
    historic = tags.get("historic", "public landmark").replace("_", " ")
    description = summary or (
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


def generate_places(latitude, longitude, distance_miles, count, game_type):
    radius_meters = round(distance_miles * 1609.34)
    overpass_error = None
    try:
        landmarks = find_landmarks(
            latitude, longitude, radius_meters, count, game_type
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
        if len(landmarks) >= count:
            break
        normalized_name = _normalized_title(place["name"])
        if normalized_name and normalized_name not in names:
            landmarks.append(place)
            names.add(normalized_name)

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


def geocode_address(address):
    try:
        response = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": address, "format": "jsonv2", "limit": 1},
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
    return {"latitude": float(results[0]["lat"]), "longitude": float(results[0]["lon"])}
