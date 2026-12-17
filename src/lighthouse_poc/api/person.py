"""Who did it, as a person (ADR-040): the name recorded in ``created_by`` / ``updated_by`` / ``retired_by`` columns.

The signed-in person's e-mail (their login), else their display name, else (nothing else known) their principal ID;
without sign-in the user the host forwards (Databricks Apps), else the login name of the machine the app runs on.
Ownership and separation-of-duties checks keep using the principal ID (``owner_principal_id``, author tags): this
is only for the record of who acted, which people read.
"""
from __future__ import annotations

import getpass

from fastapi import Request


def person_name(request: Request, profile) -> str | None:
    ctx = getattr(request.state, "access", None)
    if ctx is not None:
        p = ctx.principal
        return (p.email or p.display_name or p.principal_id or "").strip() or None
    from .identity import identity_for
    forwarded = identity_for(profile).user(request.headers)
    if forwarded:
        return forwarded
    try:
        return getpass.getuser()
    except Exception:                          # no login name in some job runtimes
        return None
