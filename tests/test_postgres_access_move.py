"""PF8: the copy of the access tables from the platform store to the operational store keeps every row.

Runs only against a local Postgres (LIGHTHOUSE_TEST_PG_URL, set by scripts/check_before_pr.py); each run uses schemas of
its own and drops them afterwards.
"""

import logging
import os
import uuid

import pytest

from lighthouse_poc.access.model import Scope

URL = os.environ.get("LIGHTHOUSE_TEST_PG_URL")
pytestmark = pytest.mark.skipif(not URL, reason="LIGHTHOUSE_TEST_PG_URL not set (local Postgres only)")
LOG = logging.getLogger("test_postgres_access_move")


@pytest.fixture()
def stores():
    """A platform schema for some people and an empty operational schema: (source store, mover, query, execute, ...)."""
    from sqlalchemy import create_engine, make_url, text

    from lighthouse_poc.access.store import AccessStore
    from lighthouse_poc.config import OpsStoreConfig
    from lighthouse_poc.platform.access_move import AccessStoreMover
    from lighthouse_poc.platform.access_queries import AccessQueries
    from lighthouse_poc.platform.dialect import PostgresDialect, changed_rows
    from lighthouse_poc.platform.migrations import SchemaMigrator
    from lighthouse_poc.platform.naming import PlatformNames
    from lighthouse_poc.platform.ops_store import OpsMigrator, OpsStore

    engine = create_engine(URL, isolation_level="AUTOCOMMIT")
    names = PlatformNames(make_url(URL).database, f"pgm{uuid.uuid4().hex[:6]}_")
    assert SchemaMigrator(names, LOG, engine=engine, dialect=PostgresDialect()).upgrade("head")
    schema = f"t_mv_{uuid.uuid4().hex[:8]}"
    OpsMigrator(OpsStore(OpsStoreConfig(kind="postgres", url=URL, schema=schema)), LOG).upgrade(queue=False)

    def query(sql):
        with engine.connect() as c:
            return [dict(r._mapping) for r in c.execute(text(sql.replace(":", "\\:")))]

    def execute(sql):
        with engine.begin() as c:
            return changed_rows(c.execute(text(sql.replace(":", "\\:"))))

    mkt = f"{names.catalog}.{names.marketplace}"
    source = AccessStore(query, execute, AccessQueries(mkt=mkt, dialect=PostgresDialect()), LOG)
    mover = AccessStoreMover(query, mkt, query, execute, schema, LOG)
    yield source, mover, query, execute, schema, mkt
    with engine.connect() as c:
        for name in (*names.schemas, schema):
            c.execute(text(f"DROP SCHEMA IF EXISTS {name} CASCADE"))
    engine.dispose()


def _fill(source):
    """An organization, people with identities and bindings, a mapping, a session and the audit lines they make."""
    org = source.create_org("team-a", "Team A", "test")
    for number in range(3):
        mail = f"p{number}@example.com"
        person = source.create_principal(email=mail, email_key=mail, display_name=f"P{number}", home_org_id=org.org_id)
        source.link_identity("https://issuer.example", f"sub-{number}", person.principal_id, "oidc")
        source.add_binding(person.principal_id, "developer", Scope.org(org.org_id), "test")
    source.add_mapping("https://issuer.example", "group-a", org.org_id, "developer", "test")
    source.create_session("hash-1", person.principal_id, org.org_id, "oidc", source.clock().replace(year=2099))
    return org


def _counts(query, schema):
    from lighthouse_poc.platform.access_move import TABLES

    return {t: query(f"SELECT count(*) AS n FROM {schema}.{t}")[0]["n"] for t in TABLES}


def test_the_copy_keeps_every_row_and_a_second_run_changes_nothing(stores):
    source, mover, query, execute, schema, mkt = stores
    _fill(source)
    wanted = _counts(query, mkt)
    assert wanted["principal"] == 3 and wanted["role_binding"] == 3 and wanted["auth_session"] == 1
    assert _counts(query, schema) == {t: 0 for t in wanted}

    dry = mover.move(dry_run=True)
    assert [t.source for t in dry.tables] == list(wanted.values()) and _counts(query, schema) == {t: 0 for t in wanted}

    report = mover.move()
    assert report.whole and all(t.differing == 0 and t.written == t.source for t in report.tables)
    assert _counts(query, schema) == wanted
    assert _counts(query, mkt) == wanted  # the source is left as it was

    again = mover.move()
    assert again.whole and all(t.written == 0 and t.target_before == t.source for t in again.tables)
    assert _counts(query, schema) == wanted


def test_a_row_the_target_refuses_fails_the_copy(stores):
    source, mover, query, execute, schema, mkt = stores
    org = _fill(source)
    key = query(f"SELECT name_key FROM {mkt}.organization WHERE org_id = '{org.org_id}'")[0]["name_key"]
    # the target already holds another organization with the same name key: its unique index refuses this one
    execute(
        f"INSERT INTO {schema}.organization (org_id, slug, name, status, created_by, created_at, name_key) "
        f"VALUES ('other', 'other', 'Other', 'active', 'test', now(), '{key}')"
    )
    report = mover.move()
    assert not report.whole
    assert next(t for t in report.tables if t.table == "organization").missing == 1


def test_a_changed_target_row_is_reported_and_never_overwritten(stores):
    source, mover, query, execute, schema, mkt = stores
    _fill(source)
    mover.move()
    execute(f"UPDATE {schema}.principal SET display_name = 'Changed' WHERE email = 'p0@example.com'")
    report = mover.move()
    assert report.whole and next(t for t in report.tables if t.table == "principal").differing == 1
    kept = query(f"SELECT display_name FROM {schema}.principal WHERE email = 'p0@example.com'")[0]["display_name"]
    assert kept == "Changed"


def test_a_missing_target_table_says_what_to_run(stores):
    from lighthouse_poc.platform.access_move import AccessMoveError, AccessStoreMover

    source, mover, query, execute, schema, mkt = stores
    behind = AccessStoreMover(query, mkt, query, execute, f"{schema}_none", LOG)
    with pytest.raises(AccessMoveError, match="ops upgrade"):
        behind.move()
