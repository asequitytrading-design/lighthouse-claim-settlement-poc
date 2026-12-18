"""organization.name_key: organization names unique across the platform (UM-D4, item UM1)

Revision ID: 0034_org_name_key
Revises: 0033_resource_share
Create Date: 2026-12-18

``name_key`` is the name after Unicode NFKC, trimming, collapsed spaces and case folding (``access/names.py``). The
column is backfilled here. Organizations whose keys collide are only logged (and listed by ``lighthouse platform
doctor``): nothing is renamed silently, and the unique index is created only when there is no collision; an
administrator renames one of them and re-runs the revision.

Postgres has a unique index on ``name_key``. Unity Catalog has no unique constraint: the service checks before
writing and the store reads again after writing (``AccessAdmin.rename_org``).
"""
import logging
import unicodedata

from lighthouse_poc.platform.migrations import column_exists, per_dialect, run_sql

revision = "0034_org_name_key"
down_revision = "0033_resource_share"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def _key(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name or "").split()).casefold()


def _backfill() -> None:
    """Fill name_key from name, row by row (the normalisation is not expressible in SQL on every dialect)."""
    from alembic import op
    from sqlalchemy import text
    from lighthouse_poc.platform.migrations import _context
    context, names, dialect = _context()
    if context.is_offline_mode():
        run_sql("UPDATE {mkt}.organization SET name_key = lower(trim(name)) WHERE name_key IS NULL")
        return
    schema = names.marketplace
    bind = op.get_bind()
    rows = bind.execute(text(f"SELECT org_id, name FROM {schema}.organization")).fetchall()
    keys: dict[str, list[str]] = {}
    for org_id, name in rows:
        keys.setdefault(_key(name), []).append(org_id)
    for ids in keys.values():
        if len(ids) > 1:
            logger.warning("org_name_duplicate", extra={"count": len(ids), "org_ids": sorted(ids)})
    for org_id, name in rows:
        if len(keys[_key(name)]) == 1:        # a colliding key is left empty: nothing renamed, no index yet
            bind.execute(text(f"UPDATE {schema}.organization SET name_key = :k WHERE org_id = :o"),
                         {"k": _key(name), "o": org_id})


def upgrade() -> None:
    if not column_exists("mkt", "organization", "name_key"):
        run_sql("ALTER TABLE {mkt}.organization ADD COLUMNS (name_key STRING COMMENT "
                "'name after NFKC, trimming, collapsed spaces and case folding: unique across the platform (UM-D4)')")
    _backfill()
    run_sql(per_dialect(
        reason="Unity Catalog has no unique constraint; AccessAdmin.rename_org checks before and after writing",
        databricks=None,
        postgres="CREATE UNIQUE INDEX IF NOT EXISTS organization_name_key_uq ON {mkt}.organization (name_key)"))


def downgrade() -> None:
    run_sql(per_dialect(reason="no index on this dialect", databricks=None,
                        postgres="DROP INDEX IF EXISTS {mkt}.organization_name_key_uq"),
            "ALTER TABLE {mkt}.organization DROP COLUMNS IF EXISTS (name_key)")
