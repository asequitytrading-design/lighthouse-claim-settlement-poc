"""``lighthouse platform lakebase check`` (X-104): what a project has of what the app needs. Read-only.

Its output is meant to be pasted into a ticket: project, branch and database names, never a host, token, user,
application ID or other person's object.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..sessions.lakebase import LakebaseError, database_resources, explain, read_write_endpoint
from .lakebase_access import APP_SCHEMA, read_state

OK, MISSING, UNKNOWN = "OK", "MISSING", "UNKNOWN"
Line = tuple[str, str, str]  # status, what, detail

# what a deployment tool of any kind must pass to the app
APP_SETTINGS = (
    ("LIGHTHOUSE_SESSION_STORE", "lakebase"),
    ("LIGHTHOUSE_LAKEBASE_INSTANCE", "the project's name"),
    ("LIGHTHOUSE_LAKEBASE_BRANCH", "the branch (default production)"),
    ("LIGHTHOUSE_LAKEBASE_DATABASE", "the database (default databricks_postgres)"),
)


def check(
    project: str,
    branch: str,
    database: str,
    client: Any,
    connect: Callable[[], Any],
    role: str | None = None,
) -> list[Line]:
    lines: list[Line] = []
    try:
        endpoint = read_write_endpoint(project, branch, client)
    except LakebaseError as exc:
        return [(MISSING, exc.step, str(exc))]
    lines.append((OK, "project", f"{project!r}, branch {branch!r}"))
    lines.append((OK, "endpoint", f"read-write endpoint {endpoint.name.rsplit('/', 1)[-1]}"))
    try:
        databases = database_resources(project, branch, client)
    except Exception as exc:  # the rest of the check does not depend on it
        lines.append((UNKNOWN, "database resource", f"the databases could not be listed ({type(exc).__name__})"))
    else:
        resource = next((name for name, postgres in databases if postgres == database), None)
        if resource:
            lines.append((OK, "database resource", resource))
        else:
            names = ", ".join(sorted(p for _, p in databases if p)) or "none"
            lines.append((MISSING, "database", f"no database {database!r} in this branch; there is: {names}"))
            return lines
    try:
        with connect() as connection:
            state = read_state(connection, role or "")
    except Exception as exc:
        named = explain(exc, database)
        detail = str(named) if named else f"could not connect ({type(exc).__name__})"
        lines.append((UNKNOWN, named.step if named else "connection", f"as the person running this: {detail}"))
        return lines
    lines.append((OK, "connection", f"database {database!r} reached as the person running this"))
    if role is None:
        lines.append((UNKNOWN, "role", "the app is not known; name it with --app or --principal"))
    elif state.role_exists:
        lines.append((OK, "role", "the app's service principal has a Postgres role"))
    else:
        lines.append((MISSING, "role", "the app's service principal has no role (grant-app, or bind the project)"))
    schema = state.app_schema
    if not schema.exists:
        lines.append((OK, "schema", f"{APP_SCHEMA} is not there yet; the app creates it at its first start"))
    elif role is None:
        lines.append((UNKNOWN, "schema", f"{APP_SCHEMA} is there; whether the app owns it needs --app or --principal"))
    elif schema.owned_by_app and not schema.mine and not schema.others:
        lines.append((OK, "schema", f"{APP_SCHEMA} belongs to the app"))
    else:
        lines.append((MISSING, "schema", f"{APP_SCHEMA} or objects in it belong to someone else (grant-app)"))
    if state.vector:
        lines.append((OK, "extension", "vector is installed"))
    else:
        lines.append(
            (MISSING, "extension", "vector is not installed: the project's owner runs CREATE EXTENSION vector")
        )
    return lines


def report(lines: list[Line]) -> str:
    out = [f"{status:<8}{what:<19}{detail}" for status, what, detail in lines]
    out.append("")
    out.append("The app's settings (whatever deploys it must pass them):")
    out += [f"  {name} = {value}" for name, value in APP_SETTINGS]
    return "\n".join(out)
