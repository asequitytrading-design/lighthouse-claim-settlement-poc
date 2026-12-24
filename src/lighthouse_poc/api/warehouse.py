"""SQL warehouse reads and writes of the API, with their query cache (X-92, moved from ``services``)."""

from __future__ import annotations

import logging
import sys
import threading
import time
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable

from .. import telemetry
from ..config import Profile
from ..platform.dialect import changed_rows
from .query_cache import ACCESS, CacheCounters, domains_of, reason_of
from .request_timing import record_cache, sql_timer, timed_sql


@dataclass
class CachedQuery:
    expires: float
    rows: list[dict]
    domains: frozenset[str] | None = None  # the domains of the tables it reads (PF3); None: unknown, any write drops it


@contextmanager
def _connected(open_connection):
    """``engine.connect()`` or ``engine.begin()`` with the wait for the connection timed on its own (X-113)."""
    with telemetry.span("db_connect", "warehouse connection"):
        context = open_connection()
        connection = context.__enter__()
    try:
        yield connection
    except BaseException:
        if not context.__exit__(*sys.exc_info()):
            raise
    else:
        context.__exit__(None, None, None)


class Warehouse:
    """The API's statements on the platform store: reads, cached per statement and dropped by the writes that change
    them (PF3), and writes. Injected ``query``/``execute`` (tests, offline) replace the real store."""

    def __init__(
        self,
        profile: Profile,
        logger: logging.Logger,
        query: Callable[[str], list[dict]] | None = None,
        execute: Callable[[str], None] | None = None,
    ):
        self.profile, self.logger = profile, logger
        self._query_fn = timed_sql(query) if query else None  # PF0: every statement is counted per request
        self._execute_fn = timed_sql(execute) if execute else None
        self._engine = None
        self._engine_lock = threading.Lock()
        self._flights: dict[tuple[int, str], Future] = {}
        self._flight_lock = threading.Lock()
        self._generation = 0  # one more with each write that drops cached reads
        self._cache: dict[str, CachedQuery] = {}
        self._cache_counters = CacheCounters()  # PF3: hits, misses and evictions with the reason
        self._refreshing: set[str] = set()

    @property
    def read(self) -> Callable[[str], list[dict]]:
        """The uncached read: what the registries and the access store use."""
        return self._query_fn or self._warehouse

    def cache_stats(self) -> dict:
        return self._cache_counters.snapshot(len(self._cache))

    def query(self, sql: str, ttl: float = 60.0) -> list[dict]:
        cached = self._cache.get(sql)
        if cached and cached.expires > time.monotonic():
            self._cache_counters.hit()
            record_cache(hits=1)
            return cached.rows
        self._cache_counters.miss()
        record_cache(misses=1)
        if cached:  # it was there, and too old
            self._count_evicted("expired", 1)
        return self._shared_read(sql, ttl)

    def _shared_read(self, sql: str, ttl: float) -> list[dict]:
        """Identical reads that arrive together run once (X-108). A write in between starts a new generation: a
        read asked for after it never gets an answer from before it, and that answer is not cached."""
        with self._flight_lock:
            generation = self._generation
            flight = self._flights.get((generation, sql))
            leads = flight is None
            if leads:
                flight = self._flights[(generation, sql)] = Future()
        if not leads:
            return flight.result()
        try:
            rows = self._query_fn(sql) if self._query_fn else self._warehouse(sql)
        except BaseException as exc:
            flight.set_exception(exc)
            raise
        else:
            if generation == self._generation:
                self._cache[sql] = CachedQuery(time.monotonic() + ttl, rows, domains_of(sql))
            flight.set_result(rows)
            return rows
        finally:
            with self._flight_lock:
                self._flights.pop((generation, sql), None)

    def query_swr(self, sql: str, ttl: float = 60.0) -> list[dict]:
        """Stale-while-revalidate: after the first load, answer from the cache at once and,
        once it is older than ttl, refresh it in the background (one refresh at a time)."""
        cached = self._cache.get(sql)
        if cached is None:
            return self.query(sql, ttl)
        self._cache_counters.hit()
        record_cache(hits=1)  # answered from the cache, fresh or stale
        if cached.expires <= time.monotonic() and sql not in self._refreshing:
            self._refreshing.add(sql)

            def refresh():
                try:
                    rows = self._query_fn(sql) if self._query_fn else self._warehouse(sql)
                    self._cache[sql] = CachedQuery(time.monotonic() + ttl, rows, domains_of(sql))
                except Exception as exc:  # keep serving the previous rows
                    self.logger.warning("background_refresh_failed", extra={"error_type": type(exc).__name__})
                finally:
                    self._refreshing.discard(sql)

            threading.Thread(target=refresh, name="swr-refresh", daemon=True).start()
        return cached.rows

    def _run_write(self, sql: str) -> int | None:
        """One write statement on the SQL warehouse, and how many rows it changed where the database says so; what it
        does to the cached reads is for the caller."""
        from sqlalchemy import text

        if self._execute_fn is not None:
            return self._execute_fn(sql)
        elif self._query_fn is not None:  # injected reads (tests, offline): never write to a real warehouse
            from ..exceptions import ConfigurationError

            raise ConfigurationError("no SQL writer configured")
        else:
            with sql_timer(), _connected(self.engine().connect) as connection:
                return changed_rows(connection.execute(text(sql.replace(":", "\\:"))))

    def execute(self, sql: str) -> None:
        """A write statement on the SQL warehouse (change log rows); drops the cached reads of the domains it writes."""
        self._run_write(sql)
        self.invalidate(domains_of(sql), "write")

    def execute_access(self, sql: str) -> int | None:
        """The access store's writes (sessions, people, bindings, audit; PF3): they drop nothing the features cache."""
        changed = self._run_write(sql)
        self.invalidate(frozenset({ACCESS}), "write")
        return changed

    def invalidate(self, domains: frozenset[str] | None, cause: str) -> None:
        """Drop the cached reads that read a table of ``domains`` (and those of unknown domains); ``None``: all of them."""
        with self._flight_lock:
            self._generation += 1
        dropped = [
            sql
            for sql, entry in list(self._cache.items())
            if domains is None or getattr(entry, "domains", None) is None or entry.domains & domains
        ]
        for sql in dropped:
            self._cache.pop(sql, None)
        self._count_evicted(reason_of(domains, cause), len(dropped))

    def _count_evicted(self, reason: str, count: int) -> None:
        self._cache_counters.evicted(reason, count)
        record_cache(evicted=count, reason=reason)

    def platform_sql(self) -> tuple:
        """Uncached (query, execute) on the platform store: access control must never read a cached
        session or binding (ADR-028). A write drops the cached reads of the domains of the tables it writes (PF3)."""
        return self.read, self.execute

    def access_sql(self) -> tuple:
        """The access store's (query, execute) (PF3): uncached reads as above, and writes that drop only the ``access``
        domain of the cached reads. The features' own stores use ``platform_sql``: their writes drop their domains."""
        return self.read, self.execute_access

    def engine(self):
        """The one engine of this process: built once, also when the first requests arrive together (X-108)."""
        from ..platform.runtime import platform_names, warehouse_engine

        if self._engine is None:
            with self._engine_lock:
                if self._engine is None:
                    self._engine = warehouse_engine(self.profile, platform_names(self.profile), self.logger)
        return self._engine

    def _warehouse(self, sql: str) -> list[dict]:
        """One read. A read whose connection turns out to be gone is tried once more on a new one; anything that
        could write is never repeated."""
        from sqlalchemy import text

        from ..platform.connection import lost_connection

        again = sql.lstrip().lower().startswith(("select", "with", "show", "describe"))
        while True:
            try:
                with sql_timer(), _connected(self.engine().connect) as connection:
                    try:
                        return [dict(r._mapping) for r in connection.execute(text(sql))]
                    except Exception as exc:
                        if lost_connection(exc):
                            connection.invalidate()  # not back into the pool
                        raise
            except Exception as exc:
                if not (again and lost_connection(exc)):
                    raise
                again = False
                self.logger.warning("warehouse_read_retried", extra={"error_type": type(exc).__name__})

    def execute_all(self, statements: list[str], transactional: Callable[[], bool]) -> None:
        """One change of several statements (agent create / edit / delete). Postgres: one transaction;
        warehouses without transactions: in the given order (callers order them so readers never see a
        half-written agent). Drops cached reads."""
        from sqlalchemy import text

        if self._execute_fn is not None or self._query_fn is not None:
            for sql in statements:
                self.execute(sql)
            return
        engine = self.engine()
        if transactional():
            engine = engine.execution_options(isolation_level="READ COMMITTED")
        with sql_timer(len(statements)), _connected(engine.begin) as connection:
            for sql in statements:
                connection.execute(text(sql.replace(":", "\\:")))  # ':' in values is not a bind parameter
        found = [domains_of(sql) for sql in statements]
        self.invalidate(None if any(d is None for d in found) else frozenset().union(*found), "write")
