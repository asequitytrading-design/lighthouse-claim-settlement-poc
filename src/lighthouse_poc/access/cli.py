"""Who runs the CLI, for access checks (ADR-028, item AC8).

With ``access.mode`` other than ``off``, commands that decide (``lighthouse promote``) act as the
principal named by ``LIGHTHOUSE_USER`` (an e-mail that has signed in to the app at least once, so the
principal and its roles exist). Locally that is a dev persona's e-mail; in CI or a job it is the
service principal's (AC10). The check runs against the same platform store as the app.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Mapping

from .errors import NotSignedIn
from .model import AccessMode, Principal
from .runtime import AccessRuntime

USER_ENV = "LIGHTHOUSE_USER"


@dataclass(frozen=True)
class CliAccess:
    runtime: AccessRuntime
    principal: Principal


def cli_access(profile, logger: logging.Logger, env: Mapping[str, str] | None = None,
               runtime: AccessRuntime | None = None) -> CliAccess | None:
    """None when access control is off; else the runtime and the CLI's principal (or NotSignedIn)."""
    if AccessMode(profile.access.mode) is AccessMode.OFF:
        return None
    env = os.environ if env is None else env
    if runtime is None:
        from ..platform.runtime import platform_names, warehouse_engine
        engine = warehouse_engine(profile, platform_names(profile), logger)

        def query(sql):
            from sqlalchemy import text
            with engine.connect() as connection:
                return [dict(r._mapping) for r in connection.execute(text(sql))]

        def execute(sql):
            from sqlalchemy import text
            with engine.begin() as connection:
                connection.execute(text(sql))
        runtime = AccessRuntime.build(profile, lambda: (query, execute), logger)
    email = (env.get(USER_ENV) or "").strip()
    if not email:
        raise NotSignedIn(f"access control is on: set {USER_ENV} to your e-mail (sign in to the app once first)")
    found = [p for p in runtime.store.find_by_email(email) if p.active]
    if len(found) != 1:
        raise NotSignedIn(f"{USER_ENV} does not name exactly one active person; sign in to the app once first")
    return CliAccess(runtime, found[0])
