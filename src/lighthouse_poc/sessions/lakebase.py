"""Databricks Lakebase: the endpoint, the credential, and which step of connecting failed (X-103).

One path for conversations, background jobs and ``grant-app``. An autoscaling project is asked through the
``postgres`` API (its read-write endpoint, then a credential for that endpoint); a provisioned instance through the
``database`` API, which also stays the fallback so that a setup that worked before keeps working.

Messages name a step, a project or a database, never a host, a token or a person: health and the Doctor show them.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from ..exceptions import ConfigurationError

STEPS = ("project", "endpoint", "credential", "connection", "role", "database", "schema", "extension")
# what libpq says when nothing answered; any other refusal came from the server itself
NO_ANSWER = (
    "timeout",
    "timed out",
    "connection refused",
    "could not translate host name",
    "failed to resolve",
    "no route to host",
    "network is unreachable",
)


class LakebaseError(ConfigurationError):
    """A failed step of reaching Lakebase (one of ``STEPS``)."""

    def __init__(self, step: str, message: str):
        super().__init__(f"Lakebase {step}: {message}")
        self.step = step


@dataclass(frozen=True)
class Endpoint:
    name: str  # projects/<project>/branches/<branch>/endpoints/<endpoint>
    host: str  # the direct host, never the pooled one (the worker needs LISTEN/NOTIFY)


def _client() -> Any:
    try:
        from databricks.sdk import WorkspaceClient

        return WorkspaceClient()
    except Exception as exc:
        raise LakebaseError("credential", f"no sign-in to the Databricks workspace ({type(exc).__name__})") from exc


def read_write_endpoint(project: str, branch: str, client: Any = None) -> Endpoint:
    """The branch's read-write endpoint, whatever its ID is."""
    from databricks.sdk.errors import NotFound

    client = client or _client()
    where = f"project {project!r}, branch {branch!r}"
    try:
        endpoints = list(client.postgres.list_endpoints(parent=f"projects/{project}/branches/{branch}"))
    except NotFound as exc:
        raise LakebaseError("project", f"there is no {where}, or the app may not see it") from exc
    except Exception as exc:
        raise LakebaseError("endpoint", f"{where}: its endpoints could not be read ({type(exc).__name__})") from exc
    for endpoint in endpoints:
        status = endpoint.status
        kind = getattr(status, "endpoint_type", None)
        if getattr(kind, "value", kind) != "ENDPOINT_TYPE_READ_WRITE":
            continue
        host = status.hosts.host if status.hosts else None
        if not host:
            raise LakebaseError("endpoint", f"{where}: its endpoint has no host (is the project's compute on?)")
        return Endpoint(endpoint.name, host)
    raise LakebaseError("endpoint", f"{where}: it has no read-write endpoint")


def database_resources(project: str, branch: str, client: Any = None) -> list[tuple[str, str]]:
    """(resource name, Postgres database) of the branch's databases. The resource's ID, which an app's ``postgres``
    resource asks for, can differ from the database's name."""
    client = client or _client()
    found = client.postgres.list_databases(parent=f"projects/{project}/branches/{branch}")
    return [(d.name, getattr(d.status, "postgres_database", None) or "") for d in found]


def credential(name: str | None, branch: str, client: Any = None) -> str:
    """A short-lived database password. ``name`` is an autoscaling project or a provisioned instance; without one
    (a bound database resource) the app identity's own OAuth token is used."""
    from databricks.sdk.errors import NotFound

    client = client or _client()
    if not name:
        try:
            return client.config.authenticate()["Authorization"].split(" ", 1)[1]
        except Exception as exc:
            raise LakebaseError("credential", f"no token for the app's identity ({type(exc).__name__})") from exc
    try:
        endpoint = read_write_endpoint(name, branch, client)
    except LakebaseError as not_a_project:
        try:  # a provisioned instance has no endpoints
            return client.database.generate_database_credential(
                request_id=str(uuid.uuid4()), instance_names=[name]
            ).token
        except NotFound:
            raise not_a_project from None
        except Exception as exc:
            if not_a_project.step != "project":
                raise not_a_project from exc
            raise LakebaseError("credential", f"refused for instance {name!r} ({type(exc).__name__})") from exc
    try:
        return client.postgres.generate_database_credential(endpoint=endpoint.name).token
    except Exception as exc:
        raise LakebaseError("credential", f"refused for project {name!r} ({type(exc).__name__})") from exc


def token_refused(exc: BaseException) -> bool:
    return "password authentication failed" in str(exc).lower()


def explain(exc: BaseException, database: str = "") -> LakebaseError | None:
    """The step behind a psycopg error (its message is never passed on: it names hosts and users)."""
    if isinstance(exc, LakebaseError):
        return exc
    import psycopg

    if isinstance(exc, psycopg.errors.InsufficientPrivilege):
        return LakebaseError("schema", f"the app may not create or use its schema in database {database!r}")
    if not isinstance(exc, psycopg.OperationalError):
        return None
    text = str(exc).lower()
    if token_refused(exc) or re.search(r'role "[^"]*" does not exist', text):
        return LakebaseError(
            "role",
            "Postgres refused the app's sign-in: its identity has no role here (lighthouse platform lakebase grant-app)",
        )
    if re.search(r'database "[^"]*" does not exist', text):
        return LakebaseError("database", f"there is no database {database!r} (LIGHTHOUSE_LAKEBASE_DATABASE)")
    if "permission denied for database" in text:
        return LakebaseError("database", f"the app may not connect to database {database!r}")
    if any(sign in text for sign in NO_ANSWER):
        return LakebaseError("endpoint", "the database server did not answer (is the project's compute on?)")
    return LakebaseError("connection", "the database server refused the connection; the app's log has its reason")
