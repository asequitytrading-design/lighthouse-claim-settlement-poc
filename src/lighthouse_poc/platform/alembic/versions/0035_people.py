"""principal.email_key, statuses invited and suspended, a home organization for every person (item UM2, ADR-044)

Revision ID: 0035_people
Revises: 0034_org_name_key
Create Date: 2026-12-18

People can be added before their first sign-in (status ``invited``) and belong to one organization, their home
(UM-D1, UM-D2). Data migration in the same revision:

* ``email_key`` (the address after Unicode NFKC, trimming and lower case; ``access/people.py``) is filled for people.
  Addresses shared by several people are only logged (principal IDs and counts, never the address) and keep an empty
  key: nothing is merged, and the unique index allows the empty keys.
* ``disabled`` becomes ``suspended``.
* ``home_org_id`` is filled for people without one: Platform Team when they hold a role there, otherwise the
  organization of their oldest role. People who hold roles in several organizations keep them and are logged.

Postgres has a unique index on ``email_key``. Unity Catalog has no unique constraint: the service checks before
writing and the store reads again after writing (``AccessStore.create_principal``). Re-runnable: every step only
fills what is empty or still has the old value.
"""
import logging
import unicodedata

from lighthouse_poc.platform.migrations import column_exists, per_dialect, run_sql

revision = "0035_people"
down_revision = "0034_org_name_key"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)
DEFAULT_ORG_ID = "agenticplatform"       # access.model.DEFAULT_ORG_ID, written out: a revision never changes with code


def _key(email: str | None) -> str | None:
    return unicodedata.normalize("NFKC", email or "").strip().lower() or None


def _homes(bindings: list[tuple]) -> dict[str, str]:
    """principal_id -> home: Platform Team when they have a role there, else the org of their oldest role."""
    held: dict[str, list[tuple]] = {}
    for principal_id, org_id, granted_at in bindings:
        held.setdefault(principal_id, []).append((str(granted_at), org_id))
    homes = {}
    for principal_id, roles in held.items():
        orgs = {org for _, org in roles}
        homes[principal_id] = DEFAULT_ORG_ID if DEFAULT_ORG_ID in orgs else min(roles)[1]
        if len(orgs) > 1:
            logger.warning("person_in_several_orgs", extra={"principal_id": principal_id, "org_count": len(orgs),
                                                              "home_org_id": homes[principal_id]})
    return homes


def _backfill() -> None:
    """Fill email_key and home_org_id row by row (the normalisation and the choice are not plain SQL on every dialect)."""
    from alembic import op
    from sqlalchemy import text
    from lighthouse_poc.platform.migrations import _context
    context, names, _ = _context()
    if context.is_offline_mode():
        run_sql("UPDATE {mkt}.principal SET email_key = lower(trim(email)) "
                "WHERE email_key IS NULL AND email IS NOT NULL AND kind = 'user'",
                "UPDATE {mkt}.principal SET home_org_id = 'agenticplatform' WHERE home_org_id IS NULL AND kind = 'user' "
                "AND principal_id IN (SELECT principal_id FROM {mkt}.role_binding WHERE scope_type = 'org' "
                "AND scope_id = 'agenticplatform' AND revoked_at IS NULL)")
        return
    schema = names.marketplace
    bind = op.get_bind()
    people = bind.execute(text(f"SELECT principal_id, email, email_key, home_org_id FROM {schema}.principal "
                               "WHERE kind = 'user'")).fetchall()
    keys: dict[str, list[str]] = {}
    for principal_id, email, _, _ in people:
        if _key(email):
            keys.setdefault(_key(email), []).append(principal_id)
    shared = [ids for ids in keys.values() if len(ids) > 1]
    if shared:
        logger.warning("person_email_duplicate", extra={"addresses": len(shared),
                                                         "principal_ids": sorted(i for ids in shared for i in ids)})
    for principal_id, email, current, _ in people:
        key = _key(email)
        if key and current is None and len(keys[key]) == 1:
            bind.execute(text(f"UPDATE {schema}.principal SET email_key = :k WHERE principal_id = :p"),
                         {"k": key, "p": principal_id})
    homeless = {r[0] for r in people if r[3] is None}
    if not homeless:
        return
    rows = bind.execute(text(f"SELECT principal_id, scope_id, granted_at FROM {schema}.role_binding "
                             "WHERE scope_type = 'org' AND revoked_at IS NULL AND scope_id IS NOT NULL")).fetchall()
    for principal_id, home in _homes([tuple(r) for r in rows if r[0] in homeless]).items():
        bind.execute(text(f"UPDATE {schema}.principal SET home_org_id = :o WHERE principal_id = :p AND home_org_id IS NULL"),
                     {"o": home, "p": principal_id})


def upgrade() -> None:
    if not column_exists("mkt", "principal", "email_key"):
        run_sql("ALTER TABLE {mkt}.principal ADD COLUMNS (email_key STRING COMMENT "
                "'e-mail after NFKC, trimming and lower case: unique across the platform (UM-D3)')")
    run_sql("UPDATE {mkt}.principal SET status = 'suspended' WHERE status = 'disabled'")
    _backfill()
    run_sql(per_dialect(
        reason="Unity Catalog has no unique constraint; AccessStore.create_principal reads again after writing",
        databricks=None,
        postgres="CREATE UNIQUE INDEX IF NOT EXISTS principal_email_key_uq ON {mkt}.principal (email_key) "
                 "WHERE email_key IS NOT NULL"))


def downgrade() -> None:
    """Statuses go back to the two the earlier code knows; ``home_org_id`` stays (the column is from 0010)."""
    run_sql(per_dialect(reason="no index on this dialect", databricks=None,
                        postgres="DROP INDEX IF EXISTS {mkt}.principal_email_key_uq"),
            "UPDATE {mkt}.principal SET status = 'disabled' WHERE status IN ('suspended', 'invited')",
            "ALTER TABLE {mkt}.principal DROP COLUMNS IF EXISTS (email_key)")
