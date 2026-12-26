"""Shared, process-local limits for live lookups. No request or ORM state in workers."""
from concurrent.futures import ThreadPoolExecutor, wait
from collections import OrderedDict
from threading import Lock
from contextvars import ContextVar
from flask import has_app_context
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from ..db import db
from time import monotonic
import logging
import requests

LOG = logging.getLogger(__name__)
AGENT = "GamesAfoot/1.0 (https://games-afoot.vercel.app)"
POOL = ThreadPoolExecutor(max_workers=8)
SEARCH = ThreadPoolExecutor(max_workers=4)
WEBSITE = ThreadPoolExecutor(max_workers=8)
_lock = Lock()
_cache = OrderedDict()
_pending = {}
_resume = {}
_search_engine = ContextVar("search_engine", default=None)


def _search_job(engine, task):
    # Pass only the thread-safe engine. Never copy request or session state.
    token = _search_engine.set(engine)
    try:
        return task()
    finally:
        _search_engine.reset(token)


def _shared_window(provider, seconds, *, extend=False):
    engine = _search_engine.get()
    if engine is None or engine.dialect.name != "postgresql":
        return
    # PostgreSQL serializes competing reservations for the same provider.
    # No address, query, or player data is stored.
    stmt = text("""
        INSERT INTO provider_window(provider, resume_at)
        VALUES (:provider, clock_timestamp() + :seconds * interval '1 second')
        ON CONFLICT (provider) DO UPDATE SET resume_at = EXCLUDED.resume_at
        WHERE provider_window.resume_at <= clock_timestamp()
           OR (:extend AND provider_window.resume_at < EXCLUDED.resume_at)
        RETURNING provider
    """)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("SET LOCAL statement_timeout = '750ms'")
            reserved = conn.execute(stmt, dict(provider=provider, seconds=seconds,
                                               extend=extend)).scalar()
    except SQLAlchemyError as exc:
        raise requests.RequestException("Provider reservation unavailable") from exc
    if not reserved and not extend:
        raise requests.RequestException("Provider cooling down")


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
                if len(_pending) >= (48 if pool is WEBSITE else 32):
                    continue
                if pool is SEARCH and has_app_context():
                    _pending[key] = pool.submit(_search_job, db.engine, task)
                else:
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


class ProviderCoolingDown(requests.RequestException):
    """A local reservation is still active; callers may wait, never bypass it."""
    def __init__(self, seconds):
        super().__init__("Provider cooling down")
        self.seconds = max(0, seconds)


def reserve(url, interval=0):
    with _lock:
        now = monotonic()
        if _resume.get(url, 0) > now:
            raise ProviderCoolingDown(_resume[url] - now)
        _resume[url] = now + interval


def cooldown(url, response):
    retry = getattr(response, "headers", {}).get("Retry-After", "")
    delay = max(1, int(retry)) if retry.isdecimal() and len(retry) <= 8 else 60
    with _lock:
        _resume[url] = monotonic() + delay
    return delay


def check_response(url, response, *, shared=False):
    if response.status_code in (403, 429):
        delay = cooldown(url, response)
        if shared:
            _shared_window(url, delay, extend=True)
    response.raise_for_status()


def lookup(url, params, interval=0):
    reserve(url, interval)
    if interval:
        _shared_window(url, interval)
    response = requests.get(url, params=params, timeout=(1, 2), headers={
        "User-Agent": AGENT, "Accept": "application/json", "Accept-Language": "en",
    })
    check_response(url, response, shared=bool(interval))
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
