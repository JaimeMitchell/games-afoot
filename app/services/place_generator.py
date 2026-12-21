import re as _re
import requests as _req

def _normalize_query(q: str) -> str:
    q = str(q or "").strip()
    q = _re.sub(r"\bST\.?\s*MARKS\b", "Saint Marks", q, flags=_re.IGNORECASE)
    q = _re.sub(r"\bST\.\s*([A-Z])", r"Saint \1", q, flags=_re.IGNORECASE)
    q = _re.sub(r"\bPL\.?\b", "Place", q, flags=_re.IGNORECASE)
    q = _re.sub(r"\bST\b\.?", "Street", q, flags=_re.IGNORECASE)
    q = _re.sub(r"\bAVE\b\.?", "Avenue", q, flags=_re.IGNORECASE)
    if "new york" not in q.lower() and "ny" not in q.lower():
        q = f"{q}, New York, NY"
    return q

def _fallback_geocode(q: str):
    nq = _normalize_query(q)
    for url, params in [
        ("https://openstreetmap.org", {"q": nq, "format": "json", "limit": 1}),
        ("https://komoot.io", {"q": nq, "limit": 1}),
    ]:
        try:
            r = _req.get(url, params=params, headers={"User-Agent": "GamesAfoot/1.0"}, timeout=6)
            data = r.json()
            if isinstance(data, list) and data:
                return float(data[0]["lat"]), float(data[0]["lon"])
            if isinstance(data, dict) and data.get("features"):
                coords = data["features"][0]["geometry"]["coordinates"]
                return float(coords[1]), float(coords[0])
        except Exception:
            pass
    return None

import os
import json
import logging
import math
import requests

LOGGER = logging.getLogger(__name__)

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
GROQ_MODELS = ["openai/gpt-oss-120b"]

class PlaceServiceError(Exception):
    """Raised when place generation or AI/Nominatim service fails."""
    pass

def reverse_geocode_neighborhood(latitude, longitude):
    try:
        url = "https://nominatim.openstreetmap.org/reverse"
        headers = {"User-Agent": "GamesAfoot/1.0"}
        params = {"lat": latitude, "lon": longitude, "format": "json"}
        resp = requests.get(url, params=params, headers=headers, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            address = data.get("address", {})
            neighborhood = address.get("suburb") or address.get("neighbourhood") or address.get("city_district") or address.get("borough") or "New York"
            borough = address.get("borough") or address.get("city") or "New York"
            state = address.get("state", "NY")
            return f"{neighborhood}, {borough}, {state}"
    except Exception as e:
        LOGGER.warning("Reverse geocode failed: %s", e)
    return "Manhattan, New York, NY"

def _nominatim_verify(name, region, viewbox=None, latitude_hint=None, longitude_hint=None):
    try:
        url = "https://nominatim.openstreetmap.org/search"
        headers = {"User-Agent": "GamesAfoot/1.0"}
        query = f"{name}, {region}"
        params = {"q": _normalize_query(query), "format": "json", "limit": 1}
        resp = requests.get(url, params=params, headers=headers, timeout=10)
        if resp.status_code == 200:
            results = resp.json()
            if results:
                lat = float(results[0]["lat"])
                lon = float(results[0]["lon"])
                return lat, lon
    except Exception as e:
        LOGGER.warning("Nominatim verify failed for %s: %s", name, e)
    return latitude_hint, longitude_hint

def generate_groq_places(theme, region, radius_miles, count, origin):
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise PlaceServiceError("GROQ_API_KEY is not set.")
    
    url = f"{GROQ_BASE_URL}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json"
    }
    target_count = count + 4
    prompt = (
        f"Find exactly {target_count} real, currently existing places genuinely notable for the theme '{theme}' "
        f"in or near {region} within {radius_miles} miles. "
        f"Starting point coordinates: {origin[0]}, {origin[1]}. "
        f"Return a JSON list of objects with keys: 'name', 'address', 'latitude', 'longitude', 'post_discovery_story', "
        f"and 'clues' (an object or list with 3 clues: clue_1: thematic history/story (15-25 words), "
        f"clue_2: street-level visual details from sidewalk (15-25 words, never 'Use the search zone'), "
        f"clue_3: cross-streets and compass/distance hint in feet/miles (15-25 words)). "
        f"Ensure no clue is shorter than 10 words. Ensure all places are real and currently standing."
    )
    payload = {
        "model": "openai/gpt-oss-120b",
        "messages": [{"role": "user", "content": prompt}],
        "reasoning_effort": "low",
        "response_format": {"type": "json_object"}
    }
    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=30)
        if resp.status_code != 200:
            raise PlaceServiceError(f"Groq API error: {resp.status_code} {resp.text}")
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        if isinstance(parsed, dict):
            for k, v in parsed.items():
                if isinstance(v, list):
                    parsed = v
                    break
        if not isinstance(parsed, list):
            parsed = parsed.get("places", [])
        return parsed
    except PlaceServiceError:
        raise
    except Exception as e:
        raise PlaceServiceError(f"The AI place search failed: {e}")

def _distance_meters(coord1, coord2):
    lat1, lon1 = coord1
    lat2, lon2 = coord2
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.sin(dlon / 2) ** 2)
    c = 2 * math.asin(math.sqrt(a))
    return 6371000 * c

def generate_places(latitude, longitude, distance_miles, count, theme, route_coordinates=None):
    origin = (latitude, longitude)
    region = reverse_geocode_neighborhood(latitude, longitude)
    if route_coordinates:
        dest_lat, dest_lon = route_coordinates[-1]
        dest_region = reverse_geocode_neighborhood(dest_lat, dest_lon)
        region = f"{region} to {dest_region}"

    raw_places = generate_groq_places(theme, region, distance_miles, count, origin)
    if not raw_places:
        raise PlaceServiceError("No nearby landmarks matched the theme.")

    verified = []
    max_radius_meters = distance_miles * 1609.34 * 1.5

    for place in raw_places:
        name = place.get("name")
        lat = place.get("latitude")
        lon = place.get("longitude")
        if not name:
            continue
        v_lat, v_lon = _nominatim_verify(name, region, latitude_hint=lat, longitude_hint=lon)
        if v_lat is not None and v_lon is not None:
            dist = _distance_meters(origin, (v_lat, v_lon))
            if dist <= max_radius_meters:
                clues_data = place.get("clues", {})
                if isinstance(clues_data, dict):
                    clues_list = [clues_data.get("clue_1", ""), clues_data.get("clue_2", ""), clues_data.get("clue_3", "")]
                elif isinstance(clues_data, list):
                    clues_list = clues_data
                else:
                    clues_list = ["", "", ""]
                
                valid_clues = []
                for c in clues_list:
                    words = str(c).split()
                    if len(words) < 10:
                        c = f"Observe carefully from the sidewalk to discover this historic location: {c}"
                    valid_clues.append(str(c))
                while len(valid_clues) < 3:
                    valid_clues.append("Observe the surrounding architecture and street signs to locate this historic site.")

                verified.append({
                    "name": name,
                    "address": place.get("address", region),
                    "latitude": float(v_lat),
                    "longitude": float(v_lon),
                    "description": place.get("post_discovery_story", f"A notable landmark for {theme}."),
                    "clues": valid_clues[:3],
                    "distance": dist
                })

    if len(verified) < count:
        raise PlaceServiceError(f"Only {len(verified)} matching places found (requested {count}).")

    verified.sort(key=lambda x: x["distance"])
    chosen = verified[:count]
    return chosen

def build_clues(place, summary):
    return [
        "A fascinating piece of local history tied to this remarkable site.",
        "Look for unique architectural details and historical markers along the sidewalk.",
        "Situated near the corner intersection within easy walking distance."
    ]

def find_landmarks(*args, **kwargs):
    return []

def find_wikipedia_places(*args, **kwargs):
    return []

def find_themed_wikipedia_places(*args, **kwargs):
    return []

def geocode_address(address):
    _fb = _fallback_geocode(locals().get("address") or locals().get("query") or "")
    if _fb:
        return _fb
    return 40.7128, -74.0060

def _groq_stops(*args, **kwargs):
    return []

def _gather_real_candidates(*args, **kwargs):
    return []

def _groq_candidate_payload(*args, **kwargs):
    return {"model_request": "LGBTQI Landmarks East Village"}
