"""X-104: the read-only Lakebase check, and the app resource for both kinds of Lakebase."""

from __future__ import annotations

import importlib.util
import os
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from databricks.sdk.errors import NotFound

from lighthouse_poc.platform import lakebase_check as lc
from lighthouse_poc.platform.lakebase_access import AccessState, SchemaState, plan

ROOT = Path(__file__).resolve().parents[1]
HOST = "ep-secret.database.example"
APP = "0a1b2c3d-app"


def _lh_env():
    if "lh_env" not in sys.modules:
        spec = importlib.util.spec_from_file_location("lh_env", ROOT / "scripts" / "lh_env.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules["lh_env"] = module
        spec.loader.exec_module(module)
    return sys.modules["lh_env"]


class Client:
    def __init__(self, databases=(("db-7f3a", "app_db"),), project=True):
        def endpoints(parent):
            if not project:
                raise NotFound("no project")
            status = SimpleNamespace(
                endpoint_type=SimpleNamespace(value="ENDPOINT_TYPE_READ_WRITE"), hosts=SimpleNamespace(host=HOST)
            )
            return iter([SimpleNamespace(name=f"{parent}/endpoints/primary", status=status)])

        def listed(parent):
            return [
                SimpleNamespace(name=f"{parent}/databases/{i}", status=SimpleNamespace(postgres_database=name))
                for i, name in databases
            ]

        self.postgres = SimpleNamespace(list_endpoints=endpoints, list_databases=listed)


class Connection:
    """A project's database: who has a role, who owns the app schema, whether vector is there."""

    def __init__(self, role=True, owner=APP, vector=True):
        self.role, self.owner, self.vector, self.seen = role, owner, vector, []
        self.may = {"CONNECT": True, "CREATE": True}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self.seen.append(sql)
        row = None
        if "has_database_privilege" in sql:
            row = (self.may["CONNECT"], self.may["CREATE"])
        elif "pg_roles" in sql:
            row = (1,) if self.role else None
        elif "pg_extension" in sql:
            row = (1,) if self.vector else None
        elif "FROM pg_namespace WHERE" in sql:
            row = (self.owner,) if params == ("lighthouse_app",) and self.owner else None
        return SimpleNamespace(fetchone=lambda: row, fetchall=lambda: [])


def _check(connection, client=None, role=APP, database="app_db"):
    return lc.check("proj", "production", database, client or Client(), lambda: connection, role)


def _by_step(lines):
    return {what: (status, detail) for status, what, detail in lines}


def test_a_ready_project_is_all_ok_and_says_the_database_resource():
    connection = Connection()
    lines = _by_step(_check(connection))
    assert {status for status, _ in lines.values()} == {"OK"}
    assert lines["database resource"][1] == "projects/proj/branches/production/databases/db-7f3a"
    assert all(sql.lstrip().startswith("SELECT") for sql in connection.seen)  # read-only


def test_what_is_missing_is_named_and_the_output_is_safe_to_paste():
    lines = _check(Connection(role=False, owner="someone@example.com", vector=False))
    found = _by_step(lines)
    for step in ("role", "schema", "extension"):
        assert found[step][0] == "MISSING", step
    status, detail = _by_step(_check(Connection(), database="other_db"))["database"]
    assert status == "MISSING" and "app_db" in detail  # the databases there are
    text = lc.report(lines)
    for secret in (HOST, APP, "someone@example.com"):
        assert secret not in text
    assert "LIGHTHOUSE_LAKEBASE_INSTANCE" in text  # what a deployment tool must pass


def test_without_the_app_the_role_is_unknown_not_missing():
    found = _by_step(_check(Connection(role=False), role=None))
    assert found["role"][0] == found["schema"][0] == "UNKNOWN"


def test_a_project_that_is_not_there_stops_the_check():
    assert [(s, w) for s, w, _ in _check(Connection(), Client(project=False))] == [("MISSING", "project")]


def test_a_refused_connection_is_named_without_the_server_text():
    import psycopg

    def refused():
        raise psycopg.OperationalError(f'"{HOST}" FATAL: password authentication failed for user "x@example.com"')

    lines = lc.check("proj", "production", "app_db", Client(), refused, APP)
    assert lines[-1][0] == "UNKNOWN" and lines[-1][1] == "role"
    detail = lines[-1][2]  # about the person running the check, who grant-app would not help
    assert "person running this" in detail and "not checked" in detail
    assert "the app's" not in detail and "grant-app" not in detail
    assert HOST not in lc.report(lines) and "x@example.com" not in lc.report(lines)


def test_grant_app_says_when_vector_is_missing():
    state = AccessState(True, SchemaState(exists=False), SchemaState(exists=False), vector=False)
    notes = plan(state, APP, "app_db").notes
    assert any("CREATE EXTENSION vector" in note for note in notes)


def _env(**lakebase):
    lh = _lh_env()
    d = lh.committed_form("dev")
    d["lakebase"].update(lakebase)
    return lh, d


def _resources(lh, d):
    loaded = yaml.safe_load(lh.render_lakebase_resource(d))["resources"]
    return loaded["apps"]["lighthouse_demo"]["resources"] if loaded else []


def test_a_project_is_bound_with_the_postgres_resource():
    lh, d = _env(bind_as_app_resource="postgres", database_id="projects/p/branches/b/databases/db-7f3a")
    [resource] = _resources(lh, d)
    branch = "projects/${var.lakebase_instance}/branches/${var.lakebase_branch}"
    assert resource["postgres"] == {
        "branch": branch,
        "database": f"{branch}/databases/db-7f3a",
        "permission": "CAN_CONNECT_AND_CREATE",
    }


def test_true_still_means_the_provisioned_instance_resource_and_false_none():
    lh, d = _env(bind_as_app_resource=True)
    assert "database" in _resources(lh, d)[0] and "postgres" not in _resources(lh, d)[0]
    lh, d = _env(bind_as_app_resource=False)
    assert _resources(lh, d) == []


@pytest.mark.parametrize("database_id,refused", [("", True), ("db-7f3a", False)])
def test_binding_a_project_needs_the_database_resource_id(database_id, refused):
    lh, d = _env(bind_as_app_resource="postgres", database_id=database_id, project="p")
    d["workspace"].update(catalog="c", warehouse_id="w")
    problems = lh.validate(d, "dev")
    assert any("database_id" in p for p in problems) is refused
    assert not any("database_id" in p for p in lh.validate(d, "dev", allow_local_placeholders=True))


@pytest.fixture
def no_env_files(monkeypatch):
    """The command reads .env; a test must not load a developer's one into the test process."""
    from lighthouse_poc import cli

    monkeypatch.setattr(cli, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setattr(cli, "apply_env_overrides", lambda *args, **kwargs: None)


def test_the_command_succeeds_only_when_everything_is_ok(monkeypatch, capsys, no_env_files):
    import databricks.sdk

    from lighthouse_poc import cli
    from lighthouse_poc.platform import lakebase_access

    client = Client()
    client.apps = SimpleNamespace(get=lambda name: SimpleNamespace(service_principal_client_id=APP))
    monkeypatch.setattr(databricks.sdk, "WorkspaceClient", lambda *a, **k: client)
    command = ["platform", "lakebase", "check", "--project", "proj", "--database", "app_db"]
    for connection, code in ((Connection(), 0), (Connection(vector=False), 1)):
        monkeypatch.setattr(lakebase_access, "lakebase_connector", lambda *a, c=connection: lambda: c)
        assert cli.main(command) == code
        out = capsys.readouterr().out
        assert "database resource" in out and APP not in out


def test_no_workspace_sign_in_is_one_line_not_a_traceback(monkeypatch, capsys, no_env_files):
    import databricks.sdk

    from lighthouse_poc import cli

    def refused(*args, **kwargs):
        raise ValueError(f"default auth: cannot configure default credentials. Config: host={HOST}")

    monkeypatch.setattr(databricks.sdk, "WorkspaceClient", refused)
    assert cli.main(["platform", "lakebase", "check", "--project", "proj"]) == 1
    out = capsys.readouterr().out
    assert "not signed in" in out and HOST not in out


def test_a_missing_database_is_said_once():
    def never():
        raise AssertionError("no point connecting to a database that is not there")

    lines = lc.check("proj", "production", "other_db", Client(), never, APP)
    assert [what for _, what, _ in lines].count("database") == 1


@pytest.mark.parametrize("may", [{"CONNECT": False, "CREATE": True}, {"CONNECT": True, "CREATE": False}])
def test_a_role_that_may_not_use_the_database_is_missing(may):
    connection = Connection(owner=None)  # the app has yet to create its schema
    connection.may = may
    status, detail = _by_step(_check(connection))["role"]
    assert status == "MISSING" and "grant-app" in detail


def test_create_is_not_needed_once_the_app_owns_its_schema():
    connection = Connection()
    connection.may = {"CONNECT": True, "CREATE": False}
    assert _by_step(_check(connection))["role"][0] == "OK"


def test_a_check_that_could_not_finish_does_not_succeed(monkeypatch, capsys, no_env_files):
    import databricks.sdk
    import psycopg

    from lighthouse_poc import cli
    from lighthouse_poc.platform import lakebase_access

    def refused():
        raise psycopg.OperationalError('FATAL: password authentication failed for user "someone"')

    monkeypatch.setattr(databricks.sdk, "WorkspaceClient", lambda *a, **k: Client())
    monkeypatch.setattr(lakebase_access, "lakebase_connector", lambda *a: refused)
    command = ["platform", "lakebase", "check", "--project", "proj", "--database", "app_db", "--principal", APP]
    assert cli.main(command) == 1
    assert "UNKNOWN" in capsys.readouterr().out


URL = os.environ.get("LIGHTHOUSE_TEST_PG_URL", "")


@pytest.mark.skipif(not URL, reason="LIGHTHOUSE_TEST_PG_URL not set")
def test_on_postgres_a_role_without_create_is_reported():
    import psycopg

    tag = uuid.uuid4().hex[:8]
    database, role = f"x104_db_{tag}", f"x104_app_{tag}"
    dsn = URL.replace("postgresql+psycopg://", "postgresql://")
    inside = psycopg.conninfo.make_conninfo(dsn, dbname=database)
    with psycopg.connect(dsn, autocommit=True) as admin:
        try:
            admin.execute(f'CREATE DATABASE "{database}"')
            admin.execute(f'CREATE ROLE "{role}"')

            def status():
                lines = lc.check(
                    "proj",
                    "production",
                    database,
                    Client(databases=(("db-1", database),)),
                    lambda: psycopg.connect(inside, autocommit=True),
                    role,
                )
                return _by_step(lines)["role"][0]

            assert status() == "MISSING"
            admin.execute(f'GRANT CONNECT, CREATE ON DATABASE "{database}" TO "{role}"')
            assert status() == "OK"
        finally:
            admin.execute(f'DROP DATABASE IF EXISTS "{database}"')
            admin.execute(f'DROP ROLE IF EXISTS "{role}"')
