"""``(query, execute)`` on the operational Postgres for the stores that live there (PF8 access store, PF12 prompt index).

One place for what each of them needs from the connection (spec-performance PF8, review of #281):

- **Reads** use an engine in autocommit that does not test a connection before each use: one round trip per read.
  A connection that turns out to be gone (Lakebase restarted or scaled to zero) is replaced and the read repeated once.
- **Writes** use a second engine that tests the connection before it sends the statement: a write is never repeated
  blindly (the first try may have reached the database), and it is rare enough to pay for the test.
- **Typed errors:** a database that cannot be reached and an identity that may not use the tables are different
  failures; each store gives its own classes so that its notice can say what it means to a person.

Engines are kept per purpose for one profile object (a different profile object builds anew). The lock is its own:
``once_per_profile`` holds one, and a store is built inside its builds.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Any, Callable

from ..config import Profile
from ..exceptions import LighthouseError
from .dialect import changed_rows
from .ops_store import OpsStore


class OpsStoreUnavailable(LighthouseError):
    """The operational Postgres cannot be reached."""


class OpsStoreNotGranted(OpsStoreUnavailable):
    """The database is there, but the app's identity may not use the tables (``lighthouse platform ops grant``)."""


@dataclass(frozen=True)
class OpsSqlErrors:
    unavailable: type[Exception] = OpsStoreUnavailable
    not_granted: type[Exception] = OpsStoreNotGranted


def not_granted(exc: Exception) -> bool:
    original = getattr(exc, "orig", exc)
    return getattr(original, "sqlstate", None) == "42501" or type(original).__name__ == "InsufficientPrivilege"


_lock = threading.Lock()
_engines: dict[str, tuple[Profile, Any, Any]] = {}


def engines_for(profile: Profile, store: OpsStore, purpose: str) -> tuple[Any, Any]:
    """(reads, writes) of one purpose, opened on first use."""
    with _lock:
        entry = _engines.get(purpose)
        if entry is None or entry[0] is not profile:
            entry = _engines[purpose] = (
                profile,
                store.engine(pre_ping=False, autocommit=True),
                store.engine(pre_ping=True, autocommit=True),
            )
        return entry[1], entry[2]


def ops_sql(
    profile: Profile,
    logger: logging.Logger,
    purpose: str,
    store: OpsStore,
    errors: OpsSqlErrors | None = None,
    what: str = "the operational store",
) -> tuple[Callable[[str], list[dict]], Callable[[str], Any]]:
    """(query, execute) on ``store`` for one purpose; the engines are opened on first use."""
    from sqlalchemy import text

    from .connection import lost_connection

    errors = errors or OpsSqlErrors()
    reads, writes = engines_for(profile, store, purpose)

    def read(sql: str) -> list[dict]:
        with reads.connect() as connection:
            return [dict(r._mapping) for r in connection.execute(text(sql.replace(":", "\\:")))]

    def typed(exc: Exception) -> Exception:
        """The typed error for what the person must be told, or the error itself (a missing table stays as it is)."""
        from sqlalchemy.exc import OperationalError

        if not_granted(exc):
            return errors.not_granted(f"the app's identity may not use the tables of {what}")
        if isinstance(exc, OperationalError) or lost_connection(exc):
            return errors.unavailable(f"{what} cannot be reached")
        return exc

    def query(sql: str) -> list[dict]:
        try:
            try:
                return read(sql)
            except Exception as exc:
                if not lost_connection(exc):
                    raise
                logger.info("ops_store_reconnect", extra={"store": purpose})
                return read(sql)  # the pool dropped the dead connection: one more try on a new one
        except Exception as exc:
            error = typed(exc)
            if error is exc:
                raise  # not typed: as it is, never its own cause
            raise error from exc

    def execute(sql: str) -> int | None:
        try:
            with writes.begin() as connection:
                return changed_rows(connection.execute(text(sql.replace(":", "\\:"))))
        except Exception as exc:
            error = typed(exc)
            if error is exc:
                raise  # not typed: as it is, never its own cause
            raise error from exc

    return query, execute
