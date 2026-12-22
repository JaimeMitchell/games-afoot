"""Rank verified candidates, then choose compatible walking sequences."""
import re
import unicodedata
from . import themes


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


def merge(records, distance):
    kept = []
    index = {}
    for p in records:
        ids = identities(p)
        tags = p.get("tags") or {}
        if tags.get("wikidata"):
            ids.add(("wikidata", tags["wikidata"]))
        matches = sorted({i for key in ids for i in index.get(key, [])})
        i = next((i for i in matches if distance(point(kept[i]), point(p)) <= 75), None)
        if i is None:
            i = len(kept)
            kept.append(dict(p, tags=dict(tags), aliases=list(p.get("aliases", []))))
        else:
            target = kept[i]
            target["aliases"] = sorted((source_names(target) | source_names(p)) - {target["name"]})
            target["tags"].update({k: v for k, v in tags.items() if not target["tags"].get(k)})
            for field in ("summary", "description", "overview", "heritage_url", "kind", "wikidata_description"):
                if len(p.get(field) or "") > len(target.get(field) or ""):
                    target[field] = p[field]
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
    cost = p["distance"] / radius if p["route_distance"] is None else p["route_distance"] / limit
    p["_kind"] = p.get("kind") or next((tags[k] for k in ("amenity", "tourism", "historic", "leisure") if tags.get(k)), "other")
    p["_score"] = 35 * relevance + 25 * history + 20 * evidence + 15 * max(0, 1 - cost)
    return p["_score"]


def choose(pool, count, route, distance, ready=()):
    """Bound the search while preserving alternative forward paths and validated stops."""
    order = sorted(pool, key=lambda p: p["route_progress"] if route else p["distance"])
    remaining = [distance(point(p), route[-1]) for p in order] if route else []
    gaps = [[distance(point(p), point(q)) for q in order] for p in order]
    states = {0: [(0, 0, (), frozenset())]}
    for i, p in enumerate(order):
        for size in range(min(i, count-1), -1, -1):
            bucket = states.setdefault(size+1, [])
            for saved, score_sum, seq, kinds in states.get(size, []):
                if route and seq and (remaining[seq[-1]] <= remaining[i] or
                                     order[seq[-1]]["route_progress"] >= p["route_progress"]):
                    continue
                if any(gaps[i][j] <= 22.86 or order[j]["name"] == p["name"] for j in seq):
                    continue
                near = [j for j in seq if gaps[i][j] <= 40]
                if len(near) > 1 or any(gaps[j][k] <= 40 for j in near for k in seq if j != k):
                    continue
                bonus = 5 if p["_kind"] not in kinds else 0
                bucket.append((saved + int(stop_key(p) in ready), score_sum + p["_score"] + bonus,
                               seq + (i,), kinds | {p["_kind"]}))
            bucket.sort(key=lambda state: state[:2], reverse=True)
            del bucket[80:]
    best = next(states[n][0] for n in range(count, -1, -1) if states.get(n))
    return [order[i] for i in best[2]]
