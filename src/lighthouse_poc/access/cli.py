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
from .model import AccessMode, Principal, PrincipalKind
from .runtime import AccessRuntime

USER_ENV = "LIGHTHOUSE_USER"
SERVICE_ENV = "LIGHTHOUSE_PRINCIPAL_ID"          # a service principal (jobs, CI; AC10)


@dataclass(frozen=True)
class CliAccess:
    runtime: AccessRuntime
    principal: Principal


def cli_runtime(profile, logger: logging.Logger) -> AccessRuntime:
    """The app's access runtime on the profile's platform database."""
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
    return AccessRuntime.build(profile, lambda: (query, execute), logger)


def cli_access(profile, logger: logging.Logger, env: Mapping[str, str] | None = None,
               runtime: AccessRuntime | None = None) -> CliAccess | None:
    """None when access control is off; else the runtime and the CLI's principal (or NotSignedIn)."""
    if AccessMode(profile.access.mode) is AccessMode.OFF:
        return None
    env = os.environ if env is None else env
    if runtime is None:
        runtime = cli_runtime(profile, logger)
    service_id = (env.get(SERVICE_ENV) or "").strip()
    if service_id:
        found = runtime.store.get_principal(service_id)
        if found is None or not found.active or found.kind is not PrincipalKind.SERVICE:
            raise NotSignedIn(f"{SERVICE_ENV} does not name an active service principal")
        return CliAccess(runtime, found)
    email = (env.get(USER_ENV) or "").strip()
    if not email:
        raise NotSignedIn(f"access control is on: set {USER_ENV} to your e-mail (sign in to the app once first)")
    found = [p for p in runtime.store.find_by_email(email) if p.active]
    if len(found) != 1:
        raise NotSignedIn(f"{USER_ENV} does not name exactly one active person; sign in to the app once first")
    return CliAccess(runtime, found[0])
