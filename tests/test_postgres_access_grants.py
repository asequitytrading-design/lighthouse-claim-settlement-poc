"""PF8: what the app's identity needs on the operational store for the access tables (the local stand-in of Lakebase's
service principal): a role that was never granted is told so, ``lighthouse platform ops grant`` lets it read and write
all seven tables and nothing else, and tables the owner makes again stay usable.

Runs only against a local Postgres (LIGHTHOUSE_TEST_PG_URL) whose user may create roles; each run uses a schema and a role
of its own and removes both.
"""

import logging
import os
import uuid
from dataclasses import replace

import pytest

URL = os.environ.get("LIGHTHOUSE_TEST_PG_URL")
pytestmark = pytest.mark.skipif(not URL, reason="LIGHTHOUSE_TEST_PG_URL not set (local Postgres only)")
LOG = logging.getLogger("test_postgres_access_grants")
TABLES = (
    "organization",
    "principal",
    "principal_identity",
    "role_binding",
    "idp_group_mapping",
    "auth_session",
    "access_audit",
)


@pytest.fixture()
def app_role():
    import psycopg
    from sqlalchemy import make_url

    from lighthouse_poc.config import OpsStoreConfig
    from lighthouse_poc.platform.ops_store import OpsMigrator, OpsStore, plain_dsn

    owner_url = make_url(URL.replace("postgresql+psycopg", "postgresql"))
    schema, role = f"t_gr_{uuid.uuid4().hex[:8]}", f"t_app_{uuid.uuid4().hex[:8]}"
    owner = psycopg.connect(plain_dsn(URL), autocommit=True)
    try:
        owner.execute(f"CREATE ROLE {role} LOGIN PASSWORD 'pw' NOSUPERUSER NOCREATEDB NOCREATEROLE")
    except psycopg.errors.InsufficientPrivilege:
        pytest.skip("the test user may not create roles")
    owner.execute(f"GRANT CONNECT ON DATABASE {owner_url.database} TO {role}")
    store = OpsStore(OpsStoreConfig(kind="postgres", url=URL, schema=schema))
    migrator = OpsMigrator(store, LOG)
    migrator.upgrade(queue=False)
    app_url = owner_url.set(drivername="postgresql+psycopg", username=role, password="pw").render_as_string(
        hide_password=False
    )
    yield store, migrator, role, schema, app_url
    owner.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    owner.execute(f"DROP OWNED BY {role}")
    owner.execute(f"DROP ROLE IF EXISTS {role}")
    owner.close()


def _access(app_url, schema):
    from lighthouse_poc.config import OpsStoreConfig, load_profile
    from lighthouse_poc.platform.access_sql import ops_access_sql

    profile = load_profile("local-postgres")
    profile = replace(profile, ops_store=OpsStoreConfig(kind="postgres", url=app_url, schema=schema))
    return ops_access_sql(profile, LOG)


def test_an_identity_that_was_never_granted_is_told_so_by_a_typed_error(app_role):
    from lighthouse_poc.api.errors import CATALOG
    from lighthouse_poc.platform.access_sql import AccessStoreNotGranted

    store, migrator, role, schema, app_url = app_role
    query, execute = _access(app_url, schema)
    with pytest.raises(AccessStoreNotGranted) as raised:
        query(f"SELECT count(*) AS n FROM {schema}.principal")
    notice = CATALOG.classify(raised.value)
    assert (
        notice.code == "access_store_not_granted"
        and "ops grant" in notice.action
        and "conversation" not in notice.message
    )
    with pytest.raises(AccessStoreNotGranted):
        execute(f"DELETE FROM {schema}.principal")


def test_after_ops_grant_the_identity_uses_all_seven_tables_and_cannot_change_the_structure(app_role):
    store, migrator, role, schema, app_url = app_role
    migrator.grant(role)
    query, execute = _access(app_url, schema)
    for table in TABLES:
        assert query(f"SELECT count(*) AS n FROM {schema}.{table}")[0]["n"] == 0
    assert (
        execute(
            f"INSERT INTO {schema}.organization (org_id, slug, name, status, created_by, created_at) "
            "VALUES ('o1', 'o1', 'One', 'active', 't', now())"
        )
        == 1
    )
    assert execute(f"UPDATE {schema}.organization SET name = 'Two' WHERE org_id = 'o1'") == 1
    assert execute(f"DELETE FROM {schema}.organization WHERE org_id = 'o1'") == 1
    from lighthouse_poc.platform.access_sql import AccessStoreNotGranted

    with pytest.raises(AccessStoreNotGranted):  # the identity is not the owner: no structure changes
        execute(f"CREATE TABLE {schema}.not_allowed (a int)")


def test_tables_the_owner_makes_again_stay_usable_without_another_grant(app_role):
    store, migrator, role, schema, app_url = app_role
    migrator.grant(role)
    migrator.downgrade("ops_0003")  # the owner drops the seven access tables ...
    migrator.upgrade(queue=False)  # ... and makes them again
    query, execute = _access(app_url, schema)
    assert all(query(f"SELECT count(*) AS n FROM {schema}.{t}")[0]["n"] == 0 for t in TABLES)
