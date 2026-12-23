"""X-103: the Lakebase endpoint and credential, and which step of connecting failed, without a workspace."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import psycopg
import pytest
from databricks.sdk.errors import NotFound, PermissionDenied

from lighthouse_poc.sessions import factory
from lighthouse_poc.sessions import lakebase as lb
from lighthouse_poc.sessions import postgres as pg
from lighthouse_poc.sessions.cache import MemorySemanticCache
from lighthouse_poc.sessions.lakebase_probe import diagnose
from lighthouse_poc.sessions.status import store_report

LOG = logging.getLogger("test")
SECRET_HOST = "ep-secret.database.example"


def _endpoint(name="ep-1", kind="ENDPOINT_TYPE_READ_WRITE", host=SECRET_HOST):
    status = SimpleNamespace(endpoint_type=SimpleNamespace(value=kind), hosts=SimpleNamespace(host=host))
    return SimpleNamespace(name=f"projects/p/branches/b/endpoints/{name}", status=status)


def _raises(error):
    def call(*args, **kwargs):
        raise error

    return call


class Client:
    """A workspace: ``endpoints`` for a project, or the error listing them; ``instance`` for the old API."""

    def __init__(self, endpoints=(), instance=None, project_credential=None):
        token = SimpleNamespace(token="project-token")

        def listed(parent):
            if isinstance(endpoints, Exception):
                raise endpoints
            return iter(endpoints)

        self.asked = []

        def for_endpoint(endpoint):
            self.asked.append(endpoint)
            if project_credential:
                raise project_credential
            return token

        self.postgres = SimpleNamespace(list_endpoints=listed, generate_database_credential=for_endpoint)
        old = (
            (lambda **kwargs: SimpleNamespace(token="instance-token"))
            if instance is True
            else _raises(instance or NotFound("no instance"))
        )
        self.database = SimpleNamespace(generate_database_credential=old)
        self.config = SimpleNamespace(authenticate=lambda: {"Authorization": "Bearer app-token"})


def test_a_project_is_asked_for_its_read_write_endpoint_whatever_its_id():
    client = Client([_endpoint("replica", "ENDPOINT_TYPE_READ_ONLY"), _endpoint("ep-not-primary")])
    assert lb.read_write_endpoint("p", "b", client).name.endswith("/ep-not-primary")
    assert lb.credential("p", "b", client) == "project-token"  # the old API does not know this project
    assert client.asked == ["projects/p/branches/b/endpoints/ep-not-primary"]


@pytest.mark.parametrize("listing", [NotFound("no project"), PermissionDenied("no postgres API")])
def test_a_provisioned_instance_keeps_working(listing):
    assert lb.credential("inst", "production", Client(listing, instance=True)) == "instance-token"


def test_a_bound_database_without_a_name_uses_the_apps_token():
    assert lb.credential(None, "production", Client()) == "app-token"


@pytest.mark.parametrize(
    "client,step",
    [
        (Client(NotFound("x")), "project"),
        (Client(PermissionDenied("x")), "endpoint"),
        (Client([_endpoint(kind="ENDPOINT_TYPE_READ_ONLY")]), "endpoint"),
        (Client([_endpoint(host=None)]), "endpoint"),
        (Client([_endpoint()], project_credential=PermissionDenied("secret detail")), "credential"),
        (Client(NotFound("x"), instance=PermissionDenied("x")), "credential"),
    ],
)
def test_each_failed_step_of_the_credential_is_named_without_secrets(client, step):
    with pytest.raises(lb.LakebaseError) as raised:
        lb.credential("p", "b", client)
    assert raised.value.step == step
    assert "secret" not in str(raised.value) and SECRET_HOST not in str(raised.value)


def _refused(text):
    return psycopg.OperationalError(f'connection to server at "{SECRET_HOST}" failed: FATAL:  {text}')


@pytest.mark.parametrize(
    "error,step",
    [
        (_refused('password authentication failed for user "someone"'), "role"),
        (_refused('role "someone" does not exist'), "role"),
        (_refused('database "app" does not exist'), "database"),
        (_refused('permission denied for database "app"'), "database"),
        (_refused("connection timeout expired"), "endpoint"),
        (psycopg.errors.InsufficientPrivilege("permission denied for schema"), "schema"),
    ],
)
def test_a_postgres_error_is_named_by_its_step(error, step):
    named = lb.explain(error, "app")
    assert named.step == step and SECRET_HOST not in str(named) and "someone" not in str(named)


class Connection:
    def __init__(self, rows=None, fail_on=()):
        self.rows, self.fail_on = rows or {}, fail_on

    def execute(self, sql, params=None):
        for part, error in self.fail_on:
            if part in sql:
                raise error
        value = next((v for part, v in self.rows.items() if part in sql), True)
        no_row = value is None and "pg_extension" in sql
        return SimpleNamespace(fetchone=lambda: None if no_row else (value,))

    def close(self):
        pass


ENV = {"LIGHTHOUSE_LAKEBASE_HOST": SECRET_HOST, "DATABRICKS_CLIENT_ID": "sp", "LIGHTHOUSE_LAKEBASE_DATABASE": "app"}


def _connect_to(monkeypatch, connect):
    monkeypatch.setattr(psycopg, "connect", connect)
    monkeypatch.setattr(pg, "_databricks_token", lambda name, branch=None: lambda: "token")


def test_a_refused_cached_token_is_replaced_once(monkeypatch):
    passwords, tokens = [], iter(["first", "second", "third"])

    def connect(**kwargs):
        passwords.append(kwargs["password"])
        assert "instance" not in kwargs and "branch" not in kwargs
        if passwords[-1] == "first" and len(passwords) > 1:
            raise _refused("password authentication failed")
        return Connection()

    monkeypatch.setattr(psycopg, "connect", connect)
    connector = pg.Connector.from_env("lakebase", ENV)
    connector._token_provider = lambda: next(tokens)
    for _ in range(2):
        with connector.open():
            pass
    assert passwords == ["first", "first", "second"]


def test_a_refused_new_token_is_not_retried(monkeypatch):
    attempts = []

    def connect(**kwargs):
        attempts.append(1)
        raise _refused("password authentication failed")

    _connect_to(monkeypatch, connect)
    with pytest.raises(psycopg.OperationalError), pg.Connector.from_env("lakebase", ENV).open():
        pass
    assert len(attempts) == 1


def test_a_failing_cache_leaves_conversations_in_lakebase(monkeypatch, tmp_path):
    fail = [("CREATE EXTENSION", psycopg.errors.InsufficientPrivilege("must be superuser"))]
    _connect_to(monkeypatch, lambda **kwargs: Connection({"pg_extension": None}, fail))
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    store, cache, effective = factory.make_store("lakebase", str(tmp_path / "s.db"), LOG)
    assert effective == "lakebase" and isinstance(cache, MemorySemanticCache)
    report = store_report(effective, store, cache)
    assert report["in_use"] == "lakebase" and report["fallback"] is False and report["database"] == "app"
    assert report["step"] == "extension" and "CREATE EXTENSION vector" in report["cache_fallback"]


@pytest.mark.parametrize(
    "connect,step",
    [
        (lambda **kwargs: (_ for _ in ()).throw(_refused('database "app" does not exist')), "database"),
        (
            lambda **kwargs: Connection(fail_on=[("CREATE SCHEMA", psycopg.errors.InsufficientPrivilege("no"))]),
            "schema",
        ),
    ],
)
def test_a_fallback_names_its_step_and_never_a_host(monkeypatch, tmp_path, connect, step):
    _connect_to(monkeypatch, connect)
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    store, cache, effective = factory.make_store("lakebase", str(tmp_path / "s.db"), LOG)
    report = store_report(effective, store, cache)
    assert report["fallback"] is True and report["step"] == step
    assert SECRET_HOST not in str(report)


@pytest.mark.parametrize(
    "rows,step",
    [
        ({"to_regnamespace": None, "has_database_privilege": False}, "schema"),
        ({"has_schema_privilege": False}, "schema"),
        ({"pg_extension": None}, "extension"),
        ({}, None),
    ],
)
def test_the_doctor_probe_creates_nothing_and_names_the_step(monkeypatch, rows, step):
    seen = []

    class Recording(Connection):
        def execute(self, sql, params=None):
            seen.append(sql)
            return super().execute(sql, params)

    _connect_to(monkeypatch, lambda **kwargs: Recording(rows))
    database, failed = diagnose(ENV)
    assert database == "app" and (failed.step if failed else None) == step
    assert all(sql.startswith("SELECT") for sql in seen)


DSN_FORMS = [
    ("postgresql://u:s3cret-pw@h:5432/app", "app"),
    ("host=h user=u password=s3cret-pw dbname=app", "app"),
    ("postgresql://u:s3cret-pw@h:5432", None),
    ("host=h user=u password=s3cret-pw", None),
    ("postgresql://h:5432/app?user=u&password=s3cret-pw", "app"),
]


@pytest.mark.parametrize("dsn,database", DSN_FORMS)
def test_no_form_of_the_connection_string_shows_its_password(monkeypatch, tmp_path, dsn, database):
    monkeypatch.setattr(psycopg, "connect", lambda *args, **kwargs: Connection())
    monkeypatch.setenv("LIGHTHOUSE_PG_DSN", dsn)
    store, cache, effective = factory.make_store("postgres", str(tmp_path / "s.db"), LOG)
    report = store_report(effective, store, cache)
    assert report.get("database") == database
    assert "s3cret" not in str(report) + store.describe() + cache.describe()


@pytest.mark.parametrize(
    "text",
    [
        "connection timeout expired",
        "connection to server failed: Connection refused",
        "failed to resolve host 'x': nodename nor servname provided, or not known",
    ],
)
def test_no_answer_is_said_only_when_the_server_did_not_answer(text):
    named = lb.explain(psycopg.OperationalError(text), "app")
    assert named.step == "endpoint" and "did not answer" in str(named)


@pytest.mark.parametrize(
    "text",
    ["FATAL:  sorry, too many clients already", 'FATAL:  no pg_hba.conf entry for host "1.2.3.4"', "FATAL:  bad token"],
)
def test_a_server_that_answered_and_refused_is_said_to_have_refused(text):
    named = lb.explain(_refused(text), "app")
    assert named.step == "connection" and "refused the connection" in str(named)
    assert "did not answer" not in str(named) and SECRET_HOST not in str(named) and "1.2.3.4" not in str(named)
