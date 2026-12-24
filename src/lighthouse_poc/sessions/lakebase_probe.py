"""The Doctor's read-only look at the conversation store's Lakebase (X-103): connect and name the step that fails.
Creates nothing and reads no conversation."""

from __future__ import annotations

from typing import Any

from .lakebase import LakebaseError, explain
from .postgres import Connector


def diagnose(env: Any, connector: Connector | None = None) -> tuple[str, LakebaseError | None]:
    """(database, the first failed step or None). Raises ``LakebaseError`` for a fault without a database."""
    connector = connector or Connector.from_env("lakebase", env)
    database, schema = connector.database, connector.schema
    try:
        with connector.open() as c:
            if c.execute("SELECT to_regnamespace(%s)", (schema,)).fetchone()[0] is None:
                usable = c.execute("SELECT has_database_privilege(current_database(), 'CREATE')").fetchone()[0]
            else:
                usable = c.execute("SELECT has_schema_privilege(%s, 'CREATE')", (schema,)).fetchone()[0]
                usable = usable and c.execute("SELECT has_schema_privilege(%s, 'USAGE')", (schema,)).fetchone()[0]
            if not usable:
                return database, LakebaseError("schema", f"the app may not create or use schema {schema!r}")
            if c.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'").fetchone() is None:
                return database, LakebaseError(
                    "extension",
                    "the vector extension is missing (the semantic cache uses memory until the project's owner runs "
                    "CREATE EXTENSION vector)",
                )
    except Exception as exc:
        named = explain(exc, database)
        if named is None:
            raise LakebaseError("endpoint", f"the check did not finish ({type(exc).__name__})") from exc
        return database, named
    return database, None
