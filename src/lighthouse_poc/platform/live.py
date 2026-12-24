"""Settings people change in the app, read from the platform tables while the app runs.

A profile is loaded once and handed to agents, judges, jobs and pages. ``live_profile`` gives it parts that follow the
tables, so a saved change applies within seconds everywhere, in every copy of the app and in evaluation jobs, without a
restart. What the tables cannot answer stays as it was last read, or as the configuration files have it.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import replace
from typing import Any, Callable

from ..config import Profile


class Live:
    """One value with a time to live. ``wait``: the first read waits for the tables; without it (a SQL warehouse that may
    have to start) readers get the files' value until the tables have answered in the background."""

    def __init__(
        self,
        load: Callable[[], Any],
        start: Any,
        logger: logging.Logger,
        name: str,
        ttl: float = 15.0,
        wait: bool = True,
    ):
        self._load, self._value, self._logger, self._name = load, start, logger, name
        self._ttl, self._wait = ttl, wait
        self._lock, self._busy = threading.Lock(), threading.local()
        self._at: float | None = None
        self._failed = False
        self._loaded = (
            False  # True once the table has answered once: before that the value is only the files' or the start
        )
        self._failed_at: float | None = None  # when the last read that settle() made failed
        self.version = 0  # counts changes: what was built from the value is built again

    def settle(self, cool_off: float = 5.0) -> bool:
        """Make sure the table has answered once, reading it now if it has not. After a read that failed, answer False for
        ``cool_off`` seconds without reading again: a list of eleven models must not make eleven reads (eleven time-outs on
        a warehouse that does not answer) for one page."""
        if self._loaded:
            return True
        if self._failed_at is not None and time.monotonic() - self._failed_at < cool_off:
            return False
        self.refresh()
        self._failed_at = None if self._loaded else time.monotonic()
        return self._loaded

    @property
    def settled(self) -> bool:
        """The table has answered at least once. Until then ``get()`` is the start value (the files'), which may not be
        what the table says; a decision that must not rest on that asks ``refresh()`` first."""
        return self._loaded

    def get(self) -> Any:
        fresh = self._at is not None and time.monotonic() - self._at < self._ttl
        if fresh or getattr(self._busy, "here", False):  # the load itself may read the profile
            return self._value
        if not self._wait:
            if not self._lock.locked():
                threading.Thread(target=self._read, args=(False,), name=f"live-{self._name}", daemon=True).start()
        else:
            self._read(self._at is None)
        return self._value

    def refresh(self, strict: bool = False) -> Any:
        """Read now: after a save, or before a comparison. ``strict``: a read that fails raises instead of answering the
        last value; for a decision that must not rest on an old answer (is there a notice to withdraw?)."""
        self._at = None
        self._read(True, strict)
        return self._value

    def _read(self, block: bool, strict: bool = False) -> None:
        if not self._lock.acquire(blocking=block):
            return  # another thread is reading; the last value is good enough
        self._busy.here = True
        try:
            # a strict read never takes this shortcut: a read that failed while it waited for the lock marks the old value
            # as fresh, and a decision must not rest on that
            if not strict and self._at is not None and time.monotonic() - self._at < self._ttl:
                return
            value = self._load()
            self._loaded = True
            if value != self._value:
                self._value, self.version = value, self.version + 1
        except Exception as exc:  # tables not there yet or not answering: the last value stays
            if strict:
                self._failed = True
                raise
            self._logger.warning(
                "live_setting_not_read", extra={"reason": self._name, "error_type": type(exc).__name__}
            )
        finally:
            self._at = None if self._failed else time.monotonic()  # a strict read that failed is asked again
            self._failed = False
            self._busy.here = False
            self._lock.release()


def live_profile(
    profile: Profile, logger: logging.Logger, sql: tuple | None = None, wait: bool | None = None
) -> Profile:
    """The profile with its models (ADR-041) and its Kong connection (ADR-042) following the platform tables. Unchanged
    without platform tables."""
    if profile.platform is None:
        return profile
    from .dialect import dialect_for
    from .model_admin import LiveCatalog, LiveModels
    from .model_notices import ModelNotices
    from .model_assessment.parameters import ModelParameters
    from .model_register import ModelRegister
    from .runtime import platform_names, platform_sql

    query = (sql or platform_sql(profile, logger))[0]
    quick = profile.platform.dialect == "postgres"
    options = {"ttl": 15.0 if quick else 600.0, "wait": quick if wait is None else wait}
    names = platform_names(profile)
    catalog = LiveCatalog(query, names.table, dialect_for(profile), logger, **options)
    notices = ModelNotices(query, names.table, dialect_for(profile), logger, **options)  # MM1
    register = ModelRegister(query, names.table, dialect_for(profile), logger, **options)  # MM8
    parameters = ModelParameters(query, names.table, dialect_for(profile), logger, **options)  # MM10
    profile = replace(
        profile,
        catalog=catalog,
        notices=notices,
        register=register,
        parameters=parameters,
        models=LiveModels(profile.models, catalog),
    )
    if profile.gateway.kind != "kong":  # the only gateway with a connection to enter (ADR-042)
        return profile
    from .gateway_connection import LiveConnection, LiveGateway

    connection = LiveConnection(profile.gateway, query, names.table, dialect_for(profile), logger, **options)
    return replace(profile, connection=connection, gateway=LiveGateway(connection))


def live_stamp(profile: Any) -> tuple:
    """Changes when a live part of the profile changed."""
    return tuple(getattr(getattr(profile, part, None), "version", 0) for part in ("catalog", "connection"))
