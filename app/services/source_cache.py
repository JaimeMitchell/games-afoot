"""Fail open if the cache migration has not run yet."""
import logging
from time import time, monotonic
from concurrent.futures import ThreadPoolExecutor, TimeoutError

from flask import has_app_context
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from ..models.source import SourceCache
from ..db import db

TTL = 86400
_CACHE_POOL = ThreadPoolExecutor(max_workers=2)


def exchange(keys=(), updates=None, deadline=None):
    if not has_app_context():
        return {}
    engine = db.engine
    if deadline is None or engine.dialect.name != "postgresql":
        return _exchange(engine, keys, updates)
    # Include pool checkout and cold database startup in the enrichment budget.
    if deadline <= monotonic():
        return {}
    job = _CACHE_POOL.submit(_exchange, engine, tuple(keys), updates)
    try:
        return job.result(timeout=max(0, deadline - monotonic()))
    except TimeoutError:
        job.cancel()
        return {}


def _exchange(engine, keys, updates):
    now = int(time())
    table = SourceCache.__table__
    try:
        with engine.begin() as conn:
            postgres = conn.dialect.name == "postgresql"
            if postgres:
                conn.exec_driver_sql("SET LOCAL statement_timeout = '750ms'")
            if updates:
                conn.execute(delete(table).where(table.c.expires <= now))
                insert = pg_insert if postgres else sqlite_insert
                stmt = insert(table).values([dict(key=k, data=v, expires=now+TTL)
                                             for k, v in updates.items()])
                conn.execute(stmt.on_conflict_do_update(index_elements=["key"], set_={
                    "data": stmt.excluded.data, "expires": stmt.excluded.expires}))
            else:
                return dict(conn.execute(select(table.c.key, table.c.data).where(
                    table.c.key.in_(keys), table.c.expires > now)).all())
    except SQLAlchemyError:
        logging.getLogger(__name__).warning("Source cache unavailable")
    return {}
