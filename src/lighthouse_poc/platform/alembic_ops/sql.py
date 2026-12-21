"""Run a revision's statements with the store's schema in place of ``{ops}``."""

from __future__ import annotations

from alembic import context, op


def run_ops_sql(*statements: str) -> None:
    schema = context.config.attributes["ops_schema"]
    for statement in statements:
        op.execute(statement.replace("{ops}", schema))
