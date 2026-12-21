"""Shared, process-local limits for live lookups. No request or ORM state in workers."""
from concurrent.futures import ThreadPoolExecutor, wait
from collections import OrderedDict
from threading import Lock
from time import monotonic
import logging
import requests

LOG = logging.getLogger(__name__)
AGENT = "GamesAfoot/1.0 (https://games-afoot.vercel.app)"
POOL = ThreadPoolExecutor(max_workers=8)
SEARCH = ThreadPoolExecutor(max_workers=4)
_lock = Lock()
_cache = OrderedDict()
_pending = {}
_resume = {}


def _finish(key, ttl, future):
    with _lock:
        _pending.pop(key, None)
        if ttl and not future.cancelled() and not future.exception() and future.result():
            _cache[key] = (monotonic() + ttl, future.result())
            while len(_cache) > 128:
                _cache.popitem(last=False)


def settled(tasks, seconds, ttl=180, pool=POOL):
    """Return only successful providers by the deadline, sharing identical in-flight work."""
    results, jobs, added = {}, {}, []
    with _lock:
        for key, task in tasks.items():
            expiry, value = _cache.get(key, (0, None))
            if expiry > monotonic():
                results[key] = value
                continue
            if key not in _pending:
                if len(_pending) >= 32:
                    continue
                _pending[key] = pool.submit(task)
                added.append(key)
            jobs[key] = _pending[key]
    for key in added:
        jobs[key].add_done_callback(lambda f, k=key: _finish(k, ttl, f))
    done, _ = wait(jobs.values(), timeout=seconds)
    for key, job in jobs.items():
        if job in done:
            try:
                results[key] = job.result()
            except Exception as exc:
                LOG.warning("%s unavailable (%s)", key[0], type(exc).__name__)
    return results


def reserve(url, interval=0):
    with _lock:
        if _resume.get(url, 0) > monotonic():
            raise requests.RequestException("Provider cooling down")
        _resume[url] = monotonic() + interval


def check_response(url, response):
    if response.status_code in (403, 429):
        retry = response.headers.get("Retry-After", "")
        with _lock:
            _resume[url] = monotonic() + (int(retry) if retry.isdecimal() else 60)
    response.raise_for_status()


def lookup(url, params, interval=0):
    reserve(url, interval)
    response = requests.get(url, params=params, timeout=(1, 2), headers={
        "User-Agent": AGENT, "Accept": "application/json", "Accept-Language": "en",
    })
    check_response(url, response)
    return response.json()


def _suggest(query):
    try:
        data = lookup("https://photon.komoot.io/api/", {"q": query, "limit": 12}, 0.3)
        rows = []
        for item in data["features"]:
            p = item["properties"]
            lon, lat = item["geometry"]["coordinates"][:2]
            street = " ".join(filter(None, [p.get("housenumber"), p.get("street")]))
            parts = [p.get("name"), street, *(p.get(k) for k in ("district", "city", "state", "postcode", "country"))]
            label = ", ".join(dict.fromkeys(filter(None, parts)))
            if label and -90 <= lat <= 90 and -180 <= lon <= 180:
                rows.append(dict(label=label, latitude=lat, longitude=lon))
        if rows:
            return rows
    except (requests.RequestException, ValueError, KeyError, TypeError, IndexError):
        pass
    # Public Nominatim is reserved for explicit address submission, never typeahead.
    data = lookup("https://en.wikipedia.org/w/api.php", {
        "action": "query", "generator": "prefixsearch", "gpssearch": query,
        "gpslimit": 12, "prop": "coordinates|description", "colimit": "max", "format": "json",
    })
    rows = []
    for page in data.get("query", {}).get("pages", {}).values():
        for point in page.get("coordinates", [])[:1]:
            if -90 <= point["lat"] <= 90 and -180 <= point["lon"] <= 180:
                rows.append(dict(label=page["title"], latitude=point["lat"], longitude=point["lon"]))
    return rows


def suggestions(query):
    key = ("suggest", query.casefold())
    return settled({key: lambda: _suggest(query)}, 5, pool=SEARCH).get(key)
