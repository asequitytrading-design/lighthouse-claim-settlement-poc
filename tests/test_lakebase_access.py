"""X-71: the app's Lakebase role and schemas (plan unit tests; a real run on local Postgres)."""

from __future__ import annotations

import logging
import os
import uuid

import pytest

from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.platform.lakebase_access import AccessState, LakebaseAccess, SchemaState, plan

ROLE = "0f1e2d3c-aaaa-bbbb-cccc-1234567890ab"
LOG = logging.getLogger("test")


def _state(**kw) -> AccessState:
    base = dict(
        role_exists=True, app_schema=SchemaState(exists=True, owned_by_app=True), ops_schema=SchemaState(exists=False)
    )
    base.update(kw)
    return AccessState(**base)


def test_a_new_workspace_creates_the_role_and_leaves_the_schema_to_the_app():
    result = plan(_state(role_exists=False, app_schema=SchemaState(exists=False)), ROLE, "databricks_postgres")
    sql = result.statements
    assert sql[0] == "CREATE EXTENSION IF NOT EXISTS databricks_auth"
    assert sql[1] == f"SELECT databricks_create_role('{ROLE}', 'SERVICE_PRINCIPAL')"
    assert f'GRANT CONNECT, CREATE ON DATABASE "databricks_postgres" TO "{ROLE}"' in sql
    assert not any("OWNER" in s for s in sql)
    assert any("creates it at its first start" in n for n in result.notes)
    assert any("ops upgrade" in n for n in result.notes)  # no job schema: said, not failed


def test_a_schema_someone_made_before_is_handed_to_the_app_with_its_tables():
    app = SchemaState(exists=True, owned_by_app=False, mine=(("r", "chat_session"), ("S", "free_seq")), others=2)
    result = plan(_state(app_schema=app), ROLE, "db")
    sql = result.statements
    who = f'"{ROLE}"'
    assert sql.index(f"GRANT {who} TO CURRENT_USER") < sql.index(f"ALTER SCHEMA lighthouse_app OWNER TO {who}")
    assert f'ALTER TABLE lighthouse_app."chat_session" OWNER TO {who}' in sql
    assert f'ALTER SEQUENCE lighthouse_app."free_seq" OWNER TO {who}' in sql
    assert sql[-1] == f"REVOKE {who} FROM CURRENT_USER"
    assert any("2 objects belong to another person" in n for n in result.notes)  # counted, never named


def test_done_is_left_out_and_jobs_get_grants_not_ownership():
    result = plan(_state(ops_schema=SchemaState(exists=True)), ROLE, "db")
    assert [what for what, _ in result.steps] == [
        "let it connect and create its schema",
        "let the app run jobs in lighthouse_ops",
    ]
    assert not any("OWNER" in s for s in result.statements)
    assert any(
        s.startswith("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA lighthouse_ops")
        for s in result.statements
    )


@pytest.mark.parametrize("bad", ["", 'x"; DROP', "a b", "-x"])
def test_role_and_database_must_be_plain(bad):
    with pytest.raises(ConfigurationError):
        plan(_state(), bad, "db")
    with pytest.raises(ConfigurationError):
        plan(_state(), ROLE, bad or "1x")


URL = os.environ.get("LIGHTHOUSE_TEST_PG_URL")


@pytest.mark.skipif(not URL, reason="LIGHTHOUSE_TEST_PG_URL not set (local Postgres only)")
def test_apply_on_postgres_hands_over_and_is_rerunnable():
    import psycopg

    tag = uuid.uuid4().hex[:8]
    role, app_schema, ops_schema = f"x71_app_{tag}", f"x71_app_{tag}", f"x71_ops_{tag}"
    dsn = URL.replace("postgresql+psycopg://", "postgresql://")
    admin = psycopg.connect(dsn, autocommit=True)
    database = admin.execute("SELECT current_database()").fetchone()[0]
    try:
        admin.execute(f'CREATE ROLE "{role}"')
        admin.execute(f"CREATE SCHEMA {app_schema}")
        admin.execute(f"CREATE TABLE {app_schema}.chat_session (id serial PRIMARY KEY, title text)")
        admin.execute(f"CREATE SCHEMA {ops_schema}")
        admin.execute(f"CREATE TABLE {ops_schema}.job (id int)")

        access = LakebaseAccess(lambda: psycopg.connect(dsn, autocommit=True), LOG, app_schema, ops_schema)
        before = access.report(role, database)
        assert any("hand" in what for what, _ in before.steps)
        access.apply(role, database)

        owner = admin.execute(
            "SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = %s", (app_schema,)
        ).fetchone()[0]
        table_owner = admin.execute(
            "SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = %s::regclass", (f"{app_schema}.chat_session",)
        ).fetchone()[0]
        sequence_owner = admin.execute(
            "SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = %s::regclass",
            (f"{app_schema}.chat_session_id_seq",),
        ).fetchone()[0]
        assert owner == table_owner == sequence_owner == role  # the serial's sequence followed its table
        job_owner = admin.execute(
            "SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = %s::regclass", (f"{ops_schema}.job",)
        ).fetchone()[0]
        assert job_owner != role  # jobs: grants only
        assert admin.execute("SELECT has_table_privilege(%s, %s, 'INSERT')", (role, f"{ops_schema}.job")).fetchone()[0]
        member = admin.execute(  # the membership row itself (pg_has_role is always true for a superuser)
            "SELECT count(*) FROM pg_auth_members m WHERE m.roleid = %s::regrole AND m.member = (SELECT oid FROM pg_roles WHERE rolname = current_user)",
            (f'"{role}"',),
        ).fetchone()[0]
        created_by_me = admin.execute(
            "SELECT count(*) FROM pg_auth_members m WHERE m.roleid = %s::regrole AND m.admin_option", (f'"{role}"',)
        ).fetchone()[0]
        assert (
            member == created_by_me
        )  # nothing granted beyond what creating the role gave (PG16: the creator's admin link)

        again = access.report(role, database)
        assert not any("hand" in what for what, _ in again.steps)
        access.apply(role, database)  # re-runnable
    finally:
        admin.execute(f"DROP SCHEMA IF EXISTS {app_schema} CASCADE")
        admin.execute(f"DROP SCHEMA IF EXISTS {ops_schema} CASCADE")
        admin.execute(f'REVOKE ALL ON DATABASE "{database}" FROM "{role}"')
        admin.execute(f'DROP OWNED BY "{role}"')
        admin.execute(f'DROP ROLE IF EXISTS "{role}"')
        admin.close()


def test_setup_runs_it_after_the_deploy_and_the_access_check_says_so():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    notebook = (root / "notebooks" / "00_workspace_setup.py").read_text()
    assert '"lakebase", "grant-app", "--app", app.name, "--apply"' in notebook
    assert notebook.index("Step 3b") < notebook.index("Step 4:")
    from lighthouse_poc.platform.access_check import AccessChecker

    line = AccessChecker.__dict__["_app_role"]
    assert "grant-app --apply" in line.__doc__ + str(line.__code__.co_consts)
