"""Alembic environment for the AI Marketplace platform (driven by SchemaMigrator, no alembic.ini).

SchemaMigrator puts `platform_names`, the profile's `dialect` (and, online, a live `connection`)
into config.attributes. Delta DDL is not transactional: transactional_ddl=False and one revision
at a time, so a failure leaves the version table at the last completed revision. Postgres DDL is:
one transaction per revision, so a failed revision leaves nothing behind.
"""

from alembic import context

from lighthouse_poc.platform.dialect import DatabricksDialect
from lighthouse_poc.platform.migrations import VERSION_TABLE, restore_pending_views

config = context.config
names = config.attributes["platform_names"]
dialect = config.attributes.get("dialect") or DatabricksDialect()
OPTIONS = {
    "version_table": VERSION_TABLE,
    "version_table_schema": names.marketplace,
    "transactional_ddl": dialect.transactional_ddl,
    "transaction_per_migration": True,
}


def _after_revision(ctx, step, heads, run_args) -> None:
    """Postgres: restore dependent views a revision dropped (migrations.run_sql) and did not recreate."""
    if dialect.name == "postgres" and not context.is_offline_mode():
        restore_pending_views(ctx.connection, config.attributes)


def run_offline() -> None:
    context.configure(
        url=f"{dialect.alembic_name}://", dialect_name=dialect.alembic_name, literal_binds=True, **OPTIONS
    )
    with context.begin_transaction():
        context.run_migrations()


def run_online() -> None:
    connection = config.attributes["connection"]
    context.configure(connection=connection, on_version_apply=_after_revision, **OPTIONS)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_offline()
else:
    run_online()
