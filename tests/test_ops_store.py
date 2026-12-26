"""Operational store (Q1, ADR-048): profile section, capability check, offline SQL and the pgq step, no database."""

import logging
import subprocess
from pathlib import Path

import pytest

from lighthouse_poc.config import OpsStoreConfig, load_profile
from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.platform import ops_store
from lighthouse_poc.platform.ops_store import (
    BEHIND,
    NOT_BOUND,
    OK,
    SKIPPED,
    UNREACHABLE,
    OpsMigrator,
    OpsStore,
    OpsStoreError,
    ops_status,
)

LOG = logging.getLogger("test")
ROOT = Path(__file__).resolve().parents[1]


def _profile(tmp_path, body: str):
    base = (ROOT / "config/profiles/local.yaml").read_text()
    path = tmp_path / "p.yaml"
    path.write_text(base + "\n" + body)
    return load_profile(str(path), env={})


def test_a_profile_without_ops_store_has_none(tmp_path):
    assert _profile(tmp_path, "").ops_store == OpsStoreConfig()


def test_ops_store_postgres_needs_a_url(tmp_path):
    with pytest.raises(ConfigurationError, match="needs ops_store.url"):
        _profile(tmp_path, "ops_store: {kind: postgres}\n")


def test_ops_store_kind_is_checked(tmp_path):
    with pytest.raises(ConfigurationError, match="ops_store.kind"):
        _profile(tmp_path, "ops_store: {kind: mysql}\n")


def test_shipped_databricks_profiles_read_the_lakebase_connection_from_the_environment(monkeypatch):
    for key, value in {
        "LIGHTHOUSE_OPS_STORE": "lakebase",
        "LIGHTHOUSE_OPS_PGHOST": "h",
        "LIGHTHOUSE_OPS_PGUSER": "u",
        "LIGHTHOUSE_OPS_PGDATABASE": "d",
    }.items():
        monkeypatch.setenv(key, value)
    config = load_profile("databricks-serving").ops_store
    assert (config.kind, config.host, config.user, config.database) == ("lakebase", "h", "u", "d")


@pytest.mark.parametrize(
    "name,kind",
    [
        ("local-postgres", "postgres"),
        ("local-oidc", "postgres"),
        ("databricks", "none"),  # the deploy sends lakebase or none per environment (lakebase.ops_store)
        ("databricks-serving", "none"),
        ("local", "none"),
    ],
)
def test_shipped_profiles(name, kind, monkeypatch):
    monkeypatch.delenv("LIGHTHOUSE_OPS_STORE", raising=False)
    config = load_profile(name).ops_store
    assert (config.kind, config.schema, config.prefix) == (kind, "lighthouse_ops", "lh_")


def test_capability_check_reports_skipped_without_a_store():
    status = ops_status(OpsStoreConfig(), LOG)
    assert status.status == SKIPPED and "runs in the app process" in status.detail and not status.usable


def test_lakebase_without_a_bound_database_is_a_setup_fault_not_skipped():
    status = ops_status(OpsStoreConfig(kind="lakebase"), LOG, env={})
    assert status.status == NOT_BOUND and "no host" in status.detail and not status.usable


def test_upgrade_on_an_unbound_lakebase_raises_the_same_fault():
    store = OpsStore(OpsStoreConfig(kind="lakebase"), env={})
    with pytest.raises(OpsStoreError, match="cannot start.*no host"):
        OpsMigrator(store, LOG).upgrade()


def test_lakebase_outside_the_app_takes_host_database_and_user_from_the_profile():
    store = OpsStore(
        OpsStoreConfig(kind="lakebase", host="lb.example", database="ops", user="me"),
        env={"PGHOST": "bound-host"},
        token_provider=lambda: "tok",
    )
    env = store.pgq_env()
    assert "host=lb.example" in env["PGQUEUER_DSN"] and "dbname=ops" in env["PGQUEUER_DSN"]
    assert "user=me" in env["PGQUEUER_DSN"] and store.describe() == "lakebase:lb.example/ops/lighthouse_ops"


def test_the_head_revision_by_name_also_upgrades_the_queue():
    migrator = OpsMigrator(None, LOG)
    assert migrator.reaches_head("head") and migrator.reaches_head("ops_0005") and not migrator.reaches_head("ops_0004")


@pytest.mark.parametrize("schema", ["Lighthouse_ops", "ops;drop", "", "1ops"])
def test_schema_and_prefix_must_be_plain_identifiers(schema):
    with pytest.raises(ConfigurationError):
        OpsStore(OpsStoreConfig(kind="postgres", url="postgresql://x@h/d", schema=schema))


def test_describe_never_shows_credentials():
    store = OpsStore(OpsStoreConfig(kind="postgres", url="postgresql+psycopg://u:pw@dbhost:5432/lh?x=1"))
    assert store.describe() == "postgres:dbhost:5432/lh/lighthouse_ops"
    lake = OpsStore(OpsStoreConfig(kind="lakebase"), env={"PGHOST": "h", "PGUSER": "app"}, token_provider=lambda: "tok")
    assert "tok" not in lake.describe()


def test_pgq_gets_the_lakebase_token_only_through_pgpassword():
    lake = OpsStore(
        OpsStoreConfig(kind="lakebase"),
        env={"PGHOST": "h", "PGUSER": "app", "PGDATABASE": "db"},
        token_provider=lambda: "tok",
    )
    env = lake.pgq_env()
    assert env["PGPASSWORD"] == "tok" and "tok" not in env["PGQUEUER_DSN"]
    assert "sslmode=require" in env["PGQUEUER_DSN"]
    assert (env["PGQUEUER_SCHEMA"], env["PGQUEUER_PREFIX"]) == ("lighthouse_ops", "lh_")


def test_pgq_env_turns_a_sqlalchemy_url_into_a_libpq_url():
    store = OpsStore(OpsStoreConfig(kind="postgres", url="postgresql+psycopg://u:p@h:1/d"))
    assert store.pgq_env()["PGQUEUER_DSN"] == "postgresql://u:p@h:1/d"


def test_one_chain_with_its_own_version_table_and_no_hyphen_in_ids():
    migrator = OpsMigrator(None, LOG)
    revisions = migrator.revisions()
    assert revisions[0][0] == "ops_0001" and revisions[0][1] is None
    assert len(migrator.heads()) == 1
    assert all("-" not in rev for rev, _, _ in revisions)  # "ops-0001" would read as "ops" minus one


def test_offline_sql_creates_the_schema_tables_and_the_dedupe_index():
    sql = OpsMigrator(None, LOG, schema="lighthouse_ops").offline_sql()
    assert "CREATE SCHEMA IF NOT EXISTS lighthouse_ops" in sql
    assert "lighthouse_ops.ops_alembic_version" in sql
    for table in ("lighthouse_ops.job (", "lighthouse_ops.job_event (", "lighthouse_ops.schedule_run ("):
        assert "CREATE TABLE IF NOT EXISTS " + table in sql
    assert "UNIQUE INDEX IF NOT EXISTS job_dedupe ON lighthouse_ops.job (kind, dedupe_key)" in sql
    assert "pgq upgrade" in sql


def test_no_text_column_for_prompts_or_payloads():
    sql = OpsMigrator(None, LOG).offline_sql("ops_0003").lower()  # the job tables (ops_0001 to ops_0003)
    assert "payload jsonb" not in sql and "prompt" not in sql


def test_the_prompt_index_has_no_column_for_a_prompt_text():
    """PD-10: the index holds what a page draws; the template is read live from MLflow when a prompt is opened."""
    import re

    sql = OpsMigrator(None, LOG).offline_sql().lower()
    blocks = re.findall(
        r"create table (?:if not exists )?lighthouse_ops\.(prompt_index|prompt_version_index|experiment_index|index_state) \((.*?)\n\)",
        sql,
        flags=re.S,
    )
    assert {name for name, _ in blocks} == {"prompt_index", "prompt_version_index", "experiment_index", "index_state"}
    columns = {name: set(re.findall(r"^\s{4}([a-z_]+) ", body, flags=re.M)) for name, body in blocks}
    assert {"name", "version", "status", "change_note", "variables"} <= columns["prompt_version_index"]
    for name, found in columns.items():
        assert not found & {"template", "text", "body", "content", "prompt_text", "messages"}, name


class _FakeMigrator:
    def __init__(self, current, head=("ops_0001",), ready=True, error=None):
        self._current, self._head, self._ready, self._error = current, head, ready, error

    def heads(self):
        return list(self._head)

    def current(self):
        if self._error:
            raise self._error
        return list(self._current)

    def queue_ready(self):
        return self._ready


PG = OpsStoreConfig(kind="postgres", url="postgresql://u:p@h:1/d")


@pytest.mark.parametrize(
    "fake,expected",
    [
        (_FakeMigrator(["ops_0001"]), OK),
        (_FakeMigrator([]), BEHIND),
        (_FakeMigrator(["ops_0001"], ready=False), BEHIND),
        (_FakeMigrator([], error=OSError("refused")), UNREACHABLE),
    ],
)
def test_status_values(fake, expected):
    status = ops_status(PG, LOG, migrator_factory=lambda store: fake)
    assert status.status == expected
    assert "p@" not in status.detail  # never the password


def test_pgq_missing_says_how_to_install(monkeypatch, tmp_path):
    monkeypatch.setattr(ops_store.sys, "executable", str(tmp_path / "python"))
    with pytest.raises(OpsStoreError, match="extra 'jobs'"):
        OpsMigrator(OpsStore(PG), LOG).queue_upgrade()


def test_a_failed_pgq_upgrade_raises_with_its_output(monkeypatch, tmp_path):
    (tmp_path / "pgq").write_text("")
    monkeypatch.setattr(ops_store.sys, "executable", str(tmp_path / "python"))
    seen = {}

    def run(cmd, **kwargs):
        seen.update(cmd=cmd, env=kwargs["env"])
        return subprocess.CompletedProcess(cmd, 3, "", "permission denied for schema")

    with pytest.raises(OpsStoreError, match="exit 3.*permission denied"):
        OpsMigrator(OpsStore(PG), LOG, run=run).queue_upgrade()
    assert seen["cmd"][1:] == ["upgrade"] and seen["env"]["PGQUEUER_SCHEMA"] == "lighthouse_ops"


def test_cli_status_and_upgrade_without_a_store():
    import io
    from types import SimpleNamespace

    from lighthouse_poc.cli import build_parser, cmd_platform_ops

    out = io.StringIO()
    ctx = SimpleNamespace(profile=SimpleNamespace(ops_store=OpsStoreConfig()), logger=LOG, out=out)
    for argv in (["platform", "ops", "status"], ["platform", "ops", "upgrade"]):
        assert cmd_platform_ops(ctx, build_parser().parse_args(argv)) == 0
    assert out.getvalue().count("SKIPPED") == 2  # never a failure without a store (QD-9)


# ---------------------------------------------------------------------------- Q3b: Lakebase connections and grants
def test_a_lakebase_token_is_reused_for_new_connections_and_forgotten_after_a_failure(monkeypatch):
    calls = []
    lake = OpsStore(
        OpsStoreConfig(kind="lakebase"),
        env={"PGHOST": "h", "PGUSER": "app"},
        token_provider=lambda: calls.append(1) or f"tok{len(calls)}",
    )
    assert lake._password() == lake._password() == "tok1" and len(calls) == 1
    import psycopg

    def refused(**kwargs):
        raise psycopg.OperationalError("password authentication failed")

    monkeypatch.setattr(psycopg, "connect", refused)
    with pytest.raises(psycopg.OperationalError):
        lake.connect()
    assert lake._password() == "tok2"  # the refused credential is not offered again


def test_a_reused_lakebase_token_expires(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(ops_store.time, "monotonic", lambda: clock[0])
    tokens = iter(["a", "b"])
    lake = OpsStore(
        OpsStoreConfig(kind="lakebase"), env={"PGHOST": "h", "PGUSER": "app"}, token_provider=lambda: next(tokens)
    )
    assert lake._password() == "a"
    clock[0] += ops_store.TOKEN_REUSE_SECONDS + 1
    assert lake._password() == "b"


def test_the_pooled_lakebase_host_is_refused():
    lake = OpsStore(
        OpsStoreConfig(kind="lakebase", host="ep-x-pooler.database.example", user="app"), token_provider=lambda: "t"
    )
    with pytest.raises(ConfigurationError, match="pooled host"):
        lake._lakebase()
    assert ops_store.pooled_host("ep-x-pooler.a.b") and not ops_store.pooled_host("ep-x.a.b")


def test_grant_statements_cover_tables_added_later_and_refuse_quotes():
    migrator = OpsMigrator(None, LOG, schema="lighthouse_ops")
    sql = migrator.grant_statements("0a1b-2c")
    assert sql[0] == 'GRANT USAGE ON SCHEMA lighthouse_ops TO "0a1b-2c"'
    assert any(s.startswith("ALTER DEFAULT PRIVILEGES IN SCHEMA lighthouse_ops") and "TABLES" in s for s in sql)
    assert not any("OWNER" in s or "CREATE" in s for s in sql)
    for bad in ("", 'x" ; DROP', "a\x00b"):
        with pytest.raises(ConfigurationError):
            migrator.grant_statements(bad)


def test_lakebase_host_is_found_from_the_project_without_pghost():
    """Q3b with PF7: an autoscaling project gives the app no PGHOST; the job store finds the direct host by name."""
    from lighthouse_poc.config import OpsStoreConfig
    from lighthouse_poc.platform.ops_store import OpsStore

    asked = []

    def resolve(project, branch):
        asked.append((project, branch))
        return "ep-direct.example"

    env = {
        "LIGHTHOUSE_LAKEBASE_INSTANCE": "proj",
        "LIGHTHOUSE_LAKEBASE_BRANCH": "main",
        "DATABRICKS_CLIENT_ID": "sp",
        "LIGHTHOUSE_LAKEBASE_DATABASE": "app_db",
    }
    store = OpsStore(OpsStoreConfig(kind="lakebase"), env=env, resolve=resolve)
    target = store._lakebase()
    assert asked == [("proj", "main")]
    assert (target["host"], target["dbname"], target["user"]) == ("ep-direct.example", "app_db", "sp")
    # a bound database resource or a named host still wins, without asking the workspace
    assert (
        OpsStore(OpsStoreConfig(kind="lakebase"), env={**env, "PGHOST": "bound"}, resolve=resolve)._lakebase()["host"]
        == "bound"
    )
    assert len(asked) == 1
