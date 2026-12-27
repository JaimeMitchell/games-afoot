"""Rank verified candidates, then choose compatible walking sequences."""
import logging
import math
import re
import time
import unicodedata
from contextvars import ContextVar

import requests

from . import providers, themes

round_trip_budget = ContextVar("round_trip_budget", default=None)
_OSRM = "https://routing.openstreetmap.de/routed-foot/table/v1/driving"
_VALHALLA = "https://valhalla1.openstreetmap.de/sources_to_targets"
_FALLBACK_POINTS = 10  # Public pedestrian matrices allow 100 source-target pairs.
_LOG = logging.getLogger(__name__)


class WalkingDistancesUnavailable(ValueError):
    """A pedestrian routing provider failed, independently of the hunt input."""


def point(p):
    return float(p["latitude"]), float(p["longitude"])


def stop_key(place):
    """Keep each branch's clues attached to its own provider coordinates."""
    return place["name"], point(place)


def source_names(p):
    tags = p.get("tags") or {}
    names = [p["name"], *p.get("aliases", [])]
    for field in ("official_name", "alt_name", "short_name", "name:en"):
        names.extend(tags.get(field, "").split(";"))
    return {name.strip() for name in names if name.strip()}


def identities(p):
    result = set()
    for name in source_names(p):
        name = unicodedata.normalize("NFKD", name.casefold()).replace("&", " and ")
        name = re.sub(r"\s*\([^()]*\)$", "", name.strip())
        words = re.findall(r"[^\W_]+", name)
        if words and words[0] == "the":
            words.pop(0)
        if words:
            result.add(" ".join(words))
    return result


def public_evidence(record):
    fields = (
        "source", "public_id", "url", "wikipedia_url", "website",
        "heritage_url", "account_url", "summary",
        "description", "overview", "website_evidence",
        "website_evidence_url", "documentary_evidence", "websites", "attribution", "license"
    )
    rows = list(record.get("evidence_sources") or [])
    item = {k: record[k] for k in fields if record.get(k)}
    if item and item not in rows:
        rows.append(item)
    return rows


def merge(records, distance):
    import math
    from collections import defaultdict
    from itertools import product

    kept = []
    index = {}
    spatial = defaultdict(list)

    def cell(record):
        lat, lon = map(math.radians, point(record))
        radius = 6371000
        size = 310
        return (
            math.floor(radius * math.cos(lat) * math.cos(lon) / size),
            math.floor(radius * math.cos(lat) * math.sin(lon) / size),
            math.floor(radius * math.sin(lat) / size),
        )

    offsets = tuple(product((-1, 0, 1), repeat=3))

    for p in records:
        location_cell = cell(p)
        ids = identities(p)
        tags = p.get("tags") or {}
        if tags.get("wikidata"):
            ids.add(("wikidata", tags["wikidata"]))
        matches = sorted({i for key in ids for i in index.get(key, [])})
        i = next((i for i in matches if distance(point(kept[i]), point(p)) <= 75), None)
        if i is None:
            nearby_indices = sorted(
                j
                for dx, dy, dz in offsets
                for j in spatial.get((
                    location_cell[0] + dx,
                    location_cell[1] + dy,
                    location_cell[2] + dz
                ), ())
            )
            i = next((
                j for j in nearby_indices
                if distance(point(kept[j]), point(p)) <= 300
                and documented_same_building(kept[j], p)
            ), None)
        if i is None:
            i = len(kept)
            kept.append(dict(p, tags=dict(tags), aliases=list(p.get("aliases", []))))
            spatial[location_cell].append(i)
        else:
            target = kept[i]
            evidence = public_evidence(target)
            for item in public_evidence(p):
                if item not in evidence:
                    evidence.append(item)
            target["evidence_sources"] = evidence
            target["aliases"] = sorted((source_names(target) | source_names(p)) - {target["name"]})
            target["tags"].update({k: v for k, v in tags.items() if not target["tags"].get(k)})
            # A longer registry entry must not replace the account while
            # leaving its attribution attached to a different story.
            account = p.get("overview") or p.get("summary")
            if not target.get("account_url") and p.get("account_url") and account:
                target.update(overview=account, account_url=p["account_url"])
            elif not target.get("account_url") and len(p.get("overview") or "") > len(target.get("overview") or ""):
                target["overview"] = p["overview"]
            for field in ("summary", "description", "heritage_url", "kind", "wikidata_description"):
                if len(p.get(field) or "") > len(target.get(field) or ""):
                    target[field] = p[field]
            for field in ("website", "account_url", "wikipedia_title", "url"):
                if not target.get(field) and p.get(field):
                    target[field] = p[field]
            # Preserve alternate public URLs when the richer record is merged.
            urls = []
            for record in (target, p):
                values = record.get("websites") or []
                if isinstance(values, str):
                    values = [values]
                urls.extend(v for v in values if isinstance(v, str))
            if urls:
                target["websites"] = list(dict.fromkeys(urls))
            for field in ("topics", "eras", "categories"):
                target[field] = list(dict.fromkeys((target.get(field) or []) + (p.get(field) or [])))
        for key in ids:
            index.setdefault(key, set()).add(i)
    return kept


def score(p, theme, facts, limit, radius):
    tags = p.get("tags") or {}
    # Presets have already passed their category filter. Apply the same
    # baseline to every eligible record, regardless of source or community.
    relevance = .55 + .45 * themes.evidence(p, theme)
    history = min(1, .5 * bool(p.get("heritage_url") or tags.get("historic") or tags.get("heritage"))
                  + .25 * bool(p.get("eras") or tags.get("start_date") or re.search(r"\b[12]\d{3}", facts))
                  + .25 * bool(p.get("topics") or p.get("categories") or tags.get("artist_name")))
    evidence = min(1, len(facts) / 450)
    # A documented community connection earns the same credit regardless
    # of narrative length, year or formal landmark designation.
    if themes.documentary_community_match(p, theme):
        history = evidence = 1.0
    cost = p["distance"] / radius if p["route_distance"] is None else p["route_distance"] / limit
    p["_kind"] = p.get("kind") or next((tags[k] for k in ("amenity", "tourism", "historic", "leisure") if tags.get(k)), "other")
    p["_score"] = 35 * relevance + 25 * history + 20 * evidence + 15 * max(0, 1 - cost)
    return p["_score"]


def choose(pool, count, route, distance, ready=()):
    """Bound the search while preserving alternative forward paths and validated stops."""
    budget = round_trip_budget.get()
    if budget is not None:
        return choose_round_trip(pool, count, distance, budget, ready)
    order = sorted(pool, key=lambda p: (p["route_progress"], -distance(point(p), route[-1])) if route else p["distance"])
    remaining = [distance(point(p), route[-1]) for p in order] if route else []
    gaps = [[distance(point(p), point(q)) for q in order] for p in order]
    states = {0: [(0, 0, 0, (), frozenset())]}
    for i, p in enumerate(order):
        for size in range(min(i, count-1), -1, -1):
            bucket = states.setdefault(size+1, [])
            for freshness, saved, score_sum, seq, kinds in states.get(size, []):
                if route and seq and remaining[seq[-1]] <= remaining[i]:
                    continue
                if any(gaps[i][j] <= 22.86 or order[j]["name"] == p["name"] for j in seq):
                    continue
                near = [j for j in seq if gaps[i][j] <= 40]
                if len(near) > 1 or any(gaps[j][k] <= 40 for j in near for k in seq if j != k):
                    continue
                bonus = 5 if p["_kind"] not in kinds else 0
                bucket.append((freshness - int(p.get("_repeat", False)), saved + int(stop_key(p) in ready), score_sum + p["_score"] + bonus,
                               seq + (i,), kinds | {p["_kind"]}))
            bucket.sort(key=lambda state: state[:3], reverse=True)
            del bucket[80:]
    best = next(states[n][0] for n in range(count, -1, -1) if states.get(n))
    return [order[i] for i in best[3]]


def order_open(origin_lat, origin_lon, stops, distance_func, return_to_start=False, destination=None,
               max_meters=None, walking_cache=None, route_summary=None):
    """Exact shortest sequence over the selected stops, using walking distances only."""
    points = [(origin_lat, origin_lon)] + [point(stop) for stop in stops]
    if destination is not None:
        points.append(tuple(destination))
    matrix = _trip_matrix(points, walking_cache)
    order, cost = shortest_order(matrix, len(stops), 0 if return_to_start else len(points)-1 if destination is not None else None)
    if order is None:
        raise ValueError("No connected walking route for these stops. Please search again.")
    if max_meters is not None and cost > max_meters:
        raise ValueError("These stops exceed your total walking distance. Try fewer stops, a different theme, or a longer distance.")
    if max_meters is not None and route_summary is not None:
        route_summary["walking_distance_m"] = cost
    return [stops[i - 1] for i in order]


def shortest_order(matrix, n, end=None):
    import math
    # Held-Karp: exact optimum, including asymmetric walking distances.
    states = {(0, 0): (0, ())}
    for mask in range(1 << n):
        for last in range(n + 1):
            if (mask, last) not in states:
                continue
            cost, path = states[mask, last]
            for nxt in range(1, n + 1):
                bit = 1 << (nxt - 1)
                if mask & bit or not math.isfinite(matrix[last][nxt]):
                    continue
                key = (mask | bit, nxt)
                candidate = (cost + matrix[last][nxt], path + (nxt,))
                if key not in states or candidate < states[key]:
                    states[key] = candidate
    final = [(cost + (matrix[last][end] if end is not None else 0), path)
             for (mask, last), (cost, path) in states.items() if mask == (1 << n) - 1]
    if not final or not math.isfinite(min(final)[0]):
        return None, math.inf
    cost, path = min(final)
    return list(path), cost


def shortest_open_order(matrix):
    return shortest_order(matrix, len(matrix)-1)[0]


def _reserve_router(url):
    try:
        providers.reserve(url, interval=1.05)
    except providers.ProviderCoolingDown as busy:
        if busy.seconds > 1.05:
            raise
        time.sleep(busy.seconds)
        providers.reserve(url, interval=1.05)


def _pedestrian_matrix(points, provider):
    """Validate one complete, directed matrix. Null legs are unreachable."""
    response = None
    try:
        _reserve_router(provider)
        headers = {"User-Agent": providers.AGENT, "X-Client-Id": "games-afoot.vercel.app"}
        options = dict(headers=headers, timeout=(2, 5), allow_redirects=False)
        if provider == _OSRM:
            coords = ";".join(f"{round(lon, 6)},{round(lat, 6)}" for lat, lon in points)
            response = requests.get(f"{_OSRM}/{coords}", params={"annotations": "distance"}, **options)
        else:
            locations = [{"lat": round(a, 6), "lon": round(b, 6)} for a, b in points]
            response = requests.post(_VALHALLA, json={
                "sources": locations, "targets": locations, "costing": "pedestrian", "units": "kilometers",
            }, **options)
        providers.check_response(provider, response)
        if isinstance(response.status_code, int) and response.status_code != 200:
            raise ValueError
        data = response.json()
        if provider == _OSRM:
            if data.get("code", "Ok") != "Ok":
                raise ValueError
            rows = data["distances"]
        else:
            if data["units"] != "kilometers":
                raise ValueError
            rows = data["sources_to_targets"]
        if not isinstance(rows, list) or len(rows) != len(points):
            raise ValueError
        matrix = []
        for i, row in enumerate(rows):
            if not isinstance(row, list) or len(row) != len(points):
                raise ValueError
            meters = []
            for j, value in enumerate(row):
                if provider == _VALHALLA:
                    if value["from_index"] != i or value["to_index"] != j:
                        raise ValueError
                    value = value["distance"]
                if value is None:
                    meters.append(math.inf)
                elif type(value) in (int, float) and math.isfinite(value) and value >= 0:
                    meters.append(value if provider == _OSRM else value * 1000)
                else:
                    raise ValueError
            matrix.append(meters)
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        # URLs and exception messages can contain the player's coordinates.
        _LOG.warning("Walking table failed provider=%s points=%d status=%s reason=%s",
                     "osrm" if provider == _OSRM else "valhalla", len(points),
                     getattr(response, "status_code", None), type(exc).__name__)
        raise WalkingDistancesUnavailable("Walking distances unavailable. Please try again.") from None
    return matrix


def walking_matrix(points):
    return _pedestrian_matrix(points, _OSRM)


def _trip_matrix(points, cache):
    """Reuse verified walking distances within this hunt, including final ordering."""
    if cache is None:
        return walking_matrix(points)
    if any((a, b) not in cache for a in points for b in points):
        try:
            matrix = walking_matrix(points)
        except WalkingDistancesUnavailable:
            # Keep the independent pedestrian fallback small. If a larger
            # search fails, the planner still has the first verified route.
            if len(points) > _FALLBACK_POINTS:
                raise
            matrix = _pedestrian_matrix(points, _VALHALLA)
        cache.update({(a, b): matrix[i][j] for i, a in enumerate(points) for j, b in enumerate(points)})
    return [[cache[a, b] for b in points] for a in points]


def choose_round_trip(pool, count, distance, budget, ready=()):
    """Search alternate compatible candidate sets before writing clues."""
    origin = budget[0]
    order = sorted(pool, key=lambda p: (distance(origin, point(p)), -p.get("_score", 0)))[:60]
    if not order:
        return []
    # Include the origin in the backup router's limit. Preserve the full
    # window for barriers, disconnected paths and alternatives to repeats.
    size = _FALLBACK_POINTS - 1
    if len(order) <= size:
        return _plan_walk(order, count, budget, ready)
    nearby = sorted(order, key=lambda p: stop_key(p) not in ready)[:size]
    first = _plan_walk(nearby, count, budget, ready)
    if len(first) == count and not any(p.get("_repeat") for p in first):
        return first
    # The expanded request can use a different router. Keep the first
    # distances for final verification if the new result loses stops.
    cache = budget[2]
    expanded = dict(cache or {})
    try:
        wider = _plan_walk(order, count, (*budget[:2], expanded, *budget[3:]), ready)
    except WalkingDistancesUnavailable:
        if first:
            return first
        raise
    if len(wider) < len(first):
        return first
    if cache is not None:
        cache.update(expanded)
    return wider


def _plan_walk(order, count, budget, ready):
    origin, maximum, cache = budget[:3]
    return_home = budget[3] if len(budget) > 3 else True
    points = [origin] + [point(p) for p in order]
    matrix = _trip_matrix(points, cache)
    finish = [row[0] if return_home else 0.0 for row in matrix]
    # Keep a bounded set of shortest partial paths; do not accept an over-budget loop.
    states = [(0.0, ())]
    best = []
    for size in range(count):
        next_states = {}
        for cost, path in states:
            last = path[-1] if path else 0
            for i in range(1, len(points)):
                if i in path or any(order[i-1]["name"] == order[j-1]["name"] or points[i] == points[j] for j in path):
                    continue
                new_cost = cost + matrix[last][i]
                if not math.isfinite(new_cost) or new_cost + finish[i] > maximum:
                    continue
                seq = path + (i,)
                key = (frozenset(seq), i)
                if key not in next_states or new_cost < next_states[key][0]:
                    next_states[key] = (new_cost, seq)
        if not next_states:
            break
        states = sorted(next_states.values(), key=lambda state: state[0] + finish[state[1][-1]])[:2000]
        best = states[0][1]
    # Among equally full feasible routes, prefer new stops as in radius mode.
    # Reuse written clues next, then keep the shortest route in the sorted list.
    if best:
        repeats = {i for i, p in enumerate(order, 1) if p.get("_repeat")}
        saved = {i for i, p in enumerate(order, 1) if stop_key(p) in ready}
        if repeats or saved:
            best = max((path for _, path in states), key=lambda path: (
                -len(repeats.intersection(path)), len(saved.intersection(path))))
    _LOG.warning("Total-distance selection: candidates=%d individually_reachable=%d requested=%d "
                 "selected=%d budget_m=%.1f selected_route_m=%.1f", len(order),
                 sum(matrix[0][i] + finish[i] <= maximum for i in range(1, len(points))),
                 count, len(best), maximum,
                 sum(matrix[a][b] for a, b in zip((0,) + best, best + ((0,) if return_home else ()))) if best else 0)
    return [order[i-1] for i in best]



from functools import lru_cache as _identity_cache
import re as _identity_re

_HISTORY_PHRASES = (
    "built to house",
    "to house",
    "formerly housed",
    "formerly known as",
    "originally housed",
    "originally known as",
    "previously occupied by",
)


@_identity_cache(maxsize=8192)
def _normalized_identity(value):
    return " ".join(
        _identity_re.findall(r"[^\W_]+", value.casefold())
    )


@_identity_cache(maxsize=8192)
def _historical_document(summary, description, overview):
    text = " " + _normalized_identity(
        " ".join((summary, description, overview))
    ) + " "

    if not any(
        " " + phrase + " " in text
        for phrase in _HISTORY_PHRASES
    ):
        return ""

    return text


def documented_same_building(a, b):
    """Require explicit documentary evidence of shared premises."""
    for current, former in ((a, b), (b, a)):
        text = _historical_document(*(
            str(current.get(field) or "")
            for field in ("summary", "description", "overview")
        ))

        if not text:
            continue

        name = _normalized_identity(
            str(former.get("name", ""))
        )

        if len(name.split()) < 2:
            continue

        for phrase in _HISTORY_PHRASES:
            prefix = " " + phrase + " "

            if (
                prefix + name + " " in text
                or prefix + "the " + name + " " in text
            ):
                return True

    return False
