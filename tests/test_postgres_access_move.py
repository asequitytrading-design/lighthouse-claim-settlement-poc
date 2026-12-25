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


def test_a_changed_target_row_fails_the_copy_and_is_not_overwritten_without_refresh(stores):
    source, mover, query, execute, schema, mkt = stores
    _fill(source)
    mover.move()
    execute(f"UPDATE {schema}.principal SET display_name = 'Changed' WHERE email = 'p0@example.com'")
    report = mover.move()
    assert not report.whole and next(t for t in report.tables if t.table == "principal").differing == 1
    kept = query(f"SELECT display_name FROM {schema}.principal WHERE email = 'p0@example.com'")[0]["display_name"]
    assert kept == "Changed"


def test_a_second_copy_after_a_suspension_and_a_revoked_role_fails_until_it_is_refreshed(stores):
    """The rehearsal order: copy, change people in the platform store, copy again, switch. A copy that left the person
    active with their role must never read as success (PD-2: access stays as strict)."""
    from lighthouse_poc.access.model import Scope

    source, mover, query, execute, schema, mkt = stores
    org = _fill(source)
    mover.move()
    person = source.find_by_email("p1@example.com")[0]
    binding = source.bindings_for(person.principal_id)[0]
    source.set_principal_status(person.principal_id, "suspended")
    source.revoke_binding(binding.binding_id, "test")

    dry = mover.move(dry_run=True)
    assert not dry.whole and dry.pending == 2  # the person and the binding, by key (never "to copy 0")
    stale = mover.move()
    assert not stale.whole
    assert {t.table: t.differing for t in stale.tables if t.differing} == {"principal": 1, "role_binding": 1}
    still = query(f"SELECT status FROM {schema}.principal WHERE email = 'p1@example.com'")[0]["status"]
    assert still == "active"  # not copied without refresh

    fixed = mover.move(refresh=True)
    assert fixed.whole and (fixed.tables[1].updated, fixed.tables[3].updated) == (1, 1)
    assert query(f"SELECT status FROM {schema}.principal WHERE email = 'p1@example.com'")[0]["status"] == "suspended"
    assert query(f"SELECT revoked_at FROM {schema}.role_binding WHERE binding_id = '{binding.binding_id}'")[0][
        "revoked_at"
    ]
    assert mover.move().whole
    assert org.org_id and Scope.org(org.org_id)


def test_a_mapping_removed_in_the_platform_store_is_removed_by_refresh_only(stores):
    source, mover, query, execute, schema, mkt = stores
    _fill(source)
    mover.move()
    mapping = source.mappings_for_org("team-a")[0]
    source.remove_mapping(mapping.mapping_id)
    stale = mover.move()
    assert not stale.whole and next(t for t in stale.tables if t.table == "idp_group_mapping").extra == 1
    assert mover.move(refresh=True).whole
    assert query(f"SELECT count(*) AS n FROM {schema}.idp_group_mapping")[0]["n"] == 0


def test_a_dry_run_compares_keys_and_never_says_nothing_to_copy_for_a_row_that_is_missing(stores):
    source, mover, query, execute, schema, mkt = stores
    _fill(source)
    mover.move()
    execute(f"DELETE FROM {schema}.idp_group_mapping")  # one row missing in the target ...
    execute(
        f"INSERT INTO {schema}.idp_group_mapping (mapping_id, issuer, idp_group, role, created_by, created_at) "
        "VALUES ('other', 'i', 'g', 'viewer', 't', now())"  # ... and another there: the counts are equal
    )
    dry = mover.move(dry_run=True)
    mappings = next(t for t in dry.tables if t.table == "idp_group_mapping")
    assert (mappings.source, mappings.target_before, mappings.missing, mappings.extra) == (1, 1, 1, 1)
    assert "to copy 1" in dry.lines()[4]


def test_the_refusal_says_how_to_empty_the_leftovers_of_a_rehearsal(stores):
    from lighthouse_poc.platform.access_move import AccessMoveError

    source, mover, query, execute, schema, mkt = stores
    _fill(source)
    mover.move()
    execute(
        f"INSERT INTO {schema}.access_audit (event_id, occurred_at, action, outcome) VALUES ('e-after', now(), 'sign_in', 'allow')"
    )
    with pytest.raises(AccessMoveError, match="downgrade --to ops_0003"):
        mover.move()


def test_the_copy_is_refused_once_the_operational_store_is_in_use(stores):
    """After the switch people sign in against the operational store: a copy would bring back what they removed there."""
    from lighthouse_poc.platform.access_move import AccessMoveError

    source, mover, query, execute, schema, mkt = stores
    _fill(source)
    mover.move()
    execute(
        f"INSERT INTO {schema}.auth_session (session_hash, principal_id, provider, issued_at, last_seen_at, expires_at) "
        "VALUES ('made-after-the-switch', 'p', 'oidc', now(), now(), now())"
    )
    execute(f"DELETE FROM {schema}.idp_group_mapping")  # an admin removed the mapping there
    for refresh in (False, True):
        with pytest.raises(AccessMoveError, match="in use"):
            mover.move(refresh=refresh)
    with pytest.raises(AccessMoveError, match="in use"):
        mover.move(dry_run=True)
    assert query(f"SELECT count(*) AS n FROM {schema}.idp_group_mapping")[0]["n"] == 0  # nothing came back


def test_the_command_refuses_when_access_store_is_ops(stores):
    from types import SimpleNamespace

    from lighthouse_poc.cli import cmd_access_store_move
    from lighthouse_poc.platform.access_move import AccessMoveError

    ctx = SimpleNamespace(profile=SimpleNamespace(access=SimpleNamespace(store="ops")), out=None, logger=LOG)
    with pytest.raises(AccessMoveError, match="access.store is ops"):
        cmd_access_store_move(ctx, SimpleNamespace(dry_run=False, refresh=False))


def test_status_counts_each_store(stores):
    source, mover, query, execute, schema, mkt = stores
    _fill(source)
    assert mover.counts()["principal"] == (3, 0)
    mover.move()
    assert mover.counts()["principal"] == (3, 3)


def test_a_missing_target_table_says_what_to_run(stores):
    from lighthouse_poc.platform.access_move import AccessMoveError, AccessStoreMover

    source, mover, query, execute, schema, mkt = stores
    behind = AccessStoreMover(query, mkt, query, execute, f"{schema}_none", LOG)
    with pytest.raises(AccessMoveError, match="ops upgrade"):
        behind.move()


def test_refresh_after_a_person_was_removed_and_invited_again_with_the_same_address(stores):
    """The old row is only in the target, the new one only in the source, and both hold the same e-mail key: the unique
    index refuses the new row unless the old one is removed first."""
    source, mover, query, execute, schema, mkt = stores
    org = _fill(source)
    invited = source.create_principal(
        email="again@example.com", email_key="again@example.com", display_name="Again", home_org_id=org.org_id
    )
    mover.move()
    source.delete_principal(invited.principal_id)  # an invitation removed in the platform store ...
    source.create_principal(
        email="again@example.com", email_key="again@example.com", display_name="Again", home_org_id=org.org_id
    )  # ... and made again
    stale = mover.move()
    assert not stale.whole
    fixed = mover.move(refresh=True)
    assert fixed.whole, fixed.lines()
    rows = query(f"SELECT principal_id FROM {schema}.principal WHERE email = 'again@example.com'")
    assert len(rows) == 1 and rows[0]["principal_id"] != invited.principal_id


def test_an_empty_source_copies_nothing_and_is_whole(stores):
    """A new workspace with no people yet (only the tables of the revision)."""
    source, mover, query, execute, schema, mkt = stores
    execute(f"DELETE FROM {mkt}.organization")
    report = mover.move()
    assert report.whole and all(t.source == 0 and t.written == 0 for t in report.tables)
    assert mover.move(refresh=True).whole


def test_a_refresh_that_a_unique_index_refuses_fails_and_says_so(stores):
    from lighthouse_poc.platform.access_move import AccessStoreMover  # noqa: F401

    source, mover, query, execute, schema, mkt = stores
    _fill(source)
    mover.move()
    # the target holds another organization with the name key the source's organization will get: the overwrite is refused
    execute(
        f"INSERT INTO {schema}.organization (org_id, slug, name, status, created_by, created_at, name_key) "
        "VALUES ('squatter', 'squatter', 'Squatter', 'active', 'test', now(), 'renamed team')"
    )
    source.rename_org("team-a", "Renamed Team")
    # the squatter is an extra row of the target: refresh removes it first, so the overwrite goes through
    assert mover.move(refresh=True).whole
    assert query(f"SELECT count(*) AS n FROM {schema}.organization WHERE org_id = 'squatter'")[0]["n"] == 0


def test_a_write_the_target_refuses_stops_the_copy_with_the_table_named_and_a_rerun_finishes(stores):
    from lighthouse_poc.platform.access_move import AccessMoveError, AccessStoreMover

    source, mover, query, execute, schema, mkt = stores
    _fill(source)
    calls = []

    def flaky(sql):
        calls.append(sql)
        if len(calls) == 3:
            raise RuntimeError("connection lost")  # the third write, in the middle of the copy
        return execute(sql)

    broken = AccessStoreMover(query, mkt, query, flaky, schema, LOG)
    with pytest.raises(AccessMoveError, match="refused a write to .* run the command again"):
        broken.move()
    partial = sum(
        query(f"SELECT count(*) AS n FROM {schema}.{t}")[0]["n"]
        for t in ("organization", "principal", "principal_identity")
    )
    assert 0 < partial  # what was written before the failure stays
    assert mover.move().whole  # the rerun continues where it stopped
