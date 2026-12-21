"""Alembic environment of the operational store (ADR-048): Postgres only, driven by OpsMigrator (no alembic.ini).

OpsMigrator puts `ops_schema` (and, online, a live `connection`) into config.attributes. Postgres DDL is
transactional: one transaction per revision, so a failed revision leaves nothing behind.
"""

from alembic import context

from lighthouse_poc.platform.ops_store import VERSION_TABLE

config = context.config
OPTIONS = {
    "version_table": VERSION_TABLE,
    "version_table_schema": config.attributes["ops_schema"],
    "transactional_ddl": True,
    "transaction_per_migration": True,
}


def run_offline() -> None:
    context.configure(url="postgresql://", dialect_name="postgresql", literal_binds=True, **OPTIONS)
    with context.begin_transaction():
        context.run_migrations()


def run_online() -> None:
    context.configure(connection=config.attributes["connection"], **OPTIONS)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_offline()
else:
    run_online()
