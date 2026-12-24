"""Vendor portability ports (R13) and list pagination (R14), offline."""

import json
import logging
from types import SimpleNamespace

import pytest

from lighthouse_poc.config import load_profile
from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.platform.dataset_versions import NoSnapshots, SqlSnapshotStore, VersionRef, diff_records, record_key
from lighthouse_poc.platform.dialect import (
    DatabricksDialect,
    PostgresDialect,
    SnowflakeDialect,
    dialect_for,
    dialect_named,
)
from lighthouse_poc.platform.naming import PlatformNames
from lighthouse_poc.platform.queries import PlatformQueries, RunFilters
from lighthouse_poc.platform.usage_source import (
    DatabricksSystemTableUsage,
    NoUsageSource,
    usage_source_for,
    usage_source_named,
)

LOG = logging.getLogger("test")
NAMES = PlatformNames("workspace", "dev_alex_")
ENV = {"DATABRICKS_HOST": "https://h", "LIGHTHOUSE_PLATFORM_PREFIX": "dev_alex_"}


# ---------------------------------------------------------------- dialects (PlatformStore port)
def test_each_dialect_renders_its_own_constructs():
    db, pg, sf = DatabricksDialect(), PostgresDialect(), SnowflakeDialect()
    assert db.percentile("x", 0.95) == "percentile_approx(x, 0.95)"
    assert pg.percentile("x", 0.5) == "percentile_cont(0.5) WITHIN GROUP (ORDER BY x)"
    assert sf.percentile("x", 0.5) == "approx_percentile(x, 0.5)"
    assert db.since("t", 6, "HOURS") == "t >= current_timestamp() - INTERVAL 6 HOURS"
    assert pg.since("t", 7, "DAYS") == "t >= now() - interval '7 days'"
    assert sf.since("t", 7, "DAYS") == "t >= dateadd(day, -7, current_timestamp())"
    assert db.arg_max("a", "b") == "max_by(a, b)" and pg.arg_max("a", "b") == "(array_agg(a ORDER BY b DESC))[1]"
    assert db.string("it's \\") == "'it\\'s \\\\'" and pg.string("it's") == "'it''s'"
    assert db.page(10, 20) == "LIMIT 10 OFFSET 20" and db.page(10) == "LIMIT 10"
    assert (
        db.tables_relation("c") == "c.information_schema.tables"
        and pg.tables_relation("c") == "information_schema.tables"
    )
    with pytest.raises(ValueError):
        db.since("t", 1, "WEEKS")


def test_dialect_is_chosen_by_the_profile_only():
    assert dialect_for(load_profile("databricks", env=ENV)).name == "databricks"
    assert dialect_named("postgres").name == "postgres"
    with pytest.raises(ConfigurationError, match="platform.dialect"):
        dialect_named("oracle")


# ---------------------------------------------------------------- named queries
def test_runs_page_filters_before_paging_and_has_no_vendor_only_sql():
    q = PlatformQueries("c.obs", "c.mkt", PostgresDialect())
    filters = RunFilters.of(prompt=["claim_settlement_review"], version=["4"], verdict=["BLOCKED"])
    sql = q.eval_runs_page(filters, 25, 50)
    assert "prompt_name = 'claim_settlement_review' OR prompt_name LIKE '%.claim_settlement_review'" in sql
    assert "prompt_version IN ('4')" in sql and "verdict IN ('BLOCKED')" in sql
    assert sql.index("WHERE") < sql.index("ORDER BY") < sql.index("LIMIT 25 OFFSET 50")
    assert q.eval_runs_count(filters).startswith("SELECT count(*) AS total FROM c.obs.eval_run WHERE")
    latest = q.latest_run_per_prompt() + q.latest_decisions(["r1"])
    assert "QUALIFY" not in latest and "row_number() OVER (PARTITION BY" in latest
    assert "percentile_cont" in q.usage_by_model(6) and "percentile_approx" not in q.usage_by_model(6)
    with pytest.raises(ValueError):
        RunFilters.of(model=["x' OR 1=1 --"])
    assert q.eval_runs_page(RunFilters(), 10_000).endswith("LIMIT 500")


# ---------------------------------------------------------------- API paging (R14)
def _client(rows):
    from fastapi.testclient import TestClient

    from lighthouse_poc.api.app import create_app
    from lighthouse_poc.api.services import AppServices
    from lighthouse_poc.api.settings import AppSettings
    from lighthouse_poc.sessions.store import SqliteSessionStore

    profile = load_profile("databricks", env={**ENV, "LIGHTHOUSE_RECORD_USAGE": "false"})
    seen = []

    def query(sql):
        seen.append(sql)
        if "count(*) AS total" in sql:
            return [{"total": len(rows)}]
        if "SELECT DISTINCT prompt_name" in sql:
            return [
                {
                    "prompt_name": r["prompt_name"],
                    "prompt_version": r["prompt_version"],
                    "model_key": "m",
                    "verdict": r["verdict"],
                }
                for r in rows
            ]
        if "eval_run" in sql and "ORDER BY finished_at DESC" in sql:
            offset = int(sql.split("OFFSET ")[1]) if "OFFSET" in sql else 0
            limit = int(sql.split("LIMIT ")[1].split()[0])
            return rows[offset : offset + limit]
        if "v_model_call_cost" in sql:
            from datetime import datetime, timedelta, timezone

            now = datetime.now(timezone.utc).replace(tzinfo=None)
            return [
                {
                    "event_time": now - timedelta(minutes=i),
                    "event_date": (now - timedelta(minutes=i)).date(),
                    "model_key": "m" if i % 2 else "n",
                    "status": "ok",
                    "latency_ms": i,
                }
                for i in range(23)
            ]
        return []

    services = AppServices(
        profile,
        AppSettings(session_store="sqlite", sqlite_path=":memory:"),
        SqliteSessionStore(":memory:"),
        LOG,
        query=query,
        registry_service=SimpleNamespace(list_prompts=lambda: []),
    )
    return TestClient(create_app(services)), seen


def test_runs_table_pages_on_the_server_with_total_and_facets():
    rows = [
        {
            "run_id": f"r{i}",
            "experiment_id": "7",
            "prompt_name": "w.s.p",
            "prompt_version": str(i % 3),
            "verdict": "READY" if i % 2 else "BLOCKED",
        }
        for i in range(27)
    ]
    client, seen = _client(rows)
    page = client.get("/api/evals/runs?limit=10&offset=20").json()
    assert [r["run_id"] for r in page["runs"]] == [f"r{i}" for i in range(20, 27)]
    assert page["total"] == 27 and page["offset"] == 20 and page["limit"] == 10
    assert page["facets"]["prompt"] == ["p"] and page["facets"]["verdict"] == ["BLOCKED", "READY"]
    filtered = client.get("/api/evals/runs?limit=10&offset=0&verdict=BLOCKED&prompt=p").json()
    assert any("verdict IN ('BLOCKED')" in s and "LIKE '%.p'" in s and "LIMIT 10" in s for s in seen)
    assert filtered["total"] == 27  # fake ignores filters; the SQL carries them
    assert client.get("/api/evals/runs?limit=10&offset=0&model=x'--").status_code == 400
    assert "runs" in client.get("/api/evals/runs").json() and "total" not in client.get("/api/evals/runs").json()


def test_dashboard_calls_page_after_filters():
    client, _ = _client([])
    page = client.get("/api/dashboard/calls?days=90&limit=5&offset=5&model_key=m").json()
    assert page["total"] == 11 and len(page["calls"]) == 5 and page["offset"] == 5
    assert all(c["model_key"] == "m" for c in page["calls"])
    assert client.get("/api/dashboard/calls?model_key=x'").status_code == 400


# ---------------------------------------------------------------- DatasetStore (own snapshots)
class _Table:
    """A tiny in-memory stand-in for eval_dataset_snapshot (enough SQL for the store)."""

    def __init__(self):
        self.rows, self.statements = [], []

    def execute(self, sql):
        self.statements.append(sql)
        if sql.startswith("DELETE"):
            self.rows = [r for r in self.rows if f"dataset_version = {r[1]}" not in sql]
        elif sql.startswith("INSERT"):
            values = sql.split(" VALUES ", 1)[1]
            for chunk in values[1:-1].split("), ("):
                parts = [p.strip() for p in _split(chunk)]
                self.rows.append(parts)

    def query(self, sql):
        if "SELECT DISTINCT dataset_version" in sql:
            return [{"dataset_version": v} for v in sorted({int(r[1]) for r in self.rows})]
        version = int(sql.split("dataset_version = ")[1].split()[0])
        return [
            {
                "record_key": json.loads(_unq(r[2])),
                "dataset_record_id": None,
                "inputs_json": _unq(r[4]),
                "expectations_json": _unq(r[5]),
                "tags_json": _unq(r[6]),
            }
            for r in self.rows
            if int(r[1]) == version
        ]


def _split(chunk):
    out, buf, quoted, i = [], "", False, 0
    while i < len(chunk):
        ch = chunk[i]
        if ch == "\\" and quoted:
            buf += chunk[i : i + 2]
            i += 2
            continue
        if ch == "'":
            quoted = not quoted
        if ch == "," and not quoted:
            out.append(buf)
            buf = ""
        else:
            buf += ch
        i += 1
    out.append(buf)
    return out


def _unq(text):
    text = text.strip()
    if text == "NULL":
        return "null"
    body = text[1:-1].replace("\\'", "'").replace("\\\\", "\\")
    return body if not text.startswith("'") else (body if body.startswith(("{", "[")) else json.dumps(body))


def test_snapshot_store_round_trips_versions_without_vendor_history():
    table = _Table()
    store = SqlSnapshotStore("c.mkt.eval_dataset_snapshot", table.query, table.execute, LOG)
    v1 = [
        {"inputs": {"m": "a"}, "expectations": {"x": 1}, "tags": {"case_id": "A"}},
        {"inputs": {"m": "it's b"}, "expectations": {}, "tags": {"case_id": "B"}},
    ]
    v2 = [
        {"inputs": {"m": "a"}, "expectations": {"x": 2}, "tags": {"case_id": "A"}},
        {"inputs": {"m": "c"}, "expectations": {}, "tags": {"case_id": "C"}},
    ]
    assert store.save("c.s.uc_demo", 1, v1) == "written" and store.save("c.s.uc_demo", 2, v2) == "written"
    assert store.versions("c.s.uc_demo") == {1, 2}
    loaded = store.load("c.s.uc_demo", 1)
    assert {r["tags"]["case_id"]: r["inputs"]["m"] for r in loaded} == {"A": "a", "B": "it's b"}
    assert store.load("c.s.uc_demo", 9) is None
    diff = diff_records(store.load("c.s.uc_demo", 1), store.load("c.s.uc_demo", 2))
    assert [r["key"] for r in diff["added"]] == ["C"] and [r["key"] for r in diff["removed"]] == ["B"]
    assert diff["changed"][0]["key"] == "A" and diff["unchanged"] == 0
    assert all("VERSION AS OF" not in s and "DESCRIBE HISTORY" not in s for s in table.statements)


def test_snapshot_failures_are_skipped_not_raised():
    def broken(sql):
        raise RuntimeError("TABLE_OR_VIEW_NOT_FOUND")

    store = SqlSnapshotStore("c.mkt.eval_dataset_snapshot", broken, broken, LOG)
    assert store.save("d", 1, [{"inputs": {}, "tags": {"case_id": "A"}}]).startswith(
        "skipped: snapshot table unavailable"
    )
    assert store.versions("d") == set() and store.load("d", 1) is None
    assert NoSnapshots().save("d", 1, []).startswith("skipped")


def test_version_refs_and_record_keys():
    assert VersionRef.parse("v3") == VersionRef("app", 3) and str(VersionRef.parse("d12")) == "d12"
    assert VersionRef.parse(5) == VersionRef("delta", 5)  # earlier contract: bare ints
    with pytest.raises(ConfigurationError):
        VersionRef.parse("x1")
    assert record_key({"tags": {"case_id": "A"}}) == "A"
    assert record_key({"inputs": {"b": 1, "a": 2}}) == record_key({"inputs": {"a": 2, "b": 1}})


def test_dataset_versions_use_own_snapshots_on_a_non_databricks_dialect():
    from lighthouse_poc.api.datasets import DatasetService

    table = _Table()
    log = [
        {
            "dataset_version": 1,
            "delta_version": None,
            "change_note": "Created",
            "records_added": 2,
            "changed_by": "u",
            "changed_at": "t1",
            "records_updated": 0,
            "records_removed": 0,
            "record_count": 2,
            "content_digest": "a",
        },
        {
            "dataset_version": 2,
            "delta_version": None,
            "change_note": "Edit",
            "records_added": 1,
            "changed_by": "u",
            "changed_at": "t2",
            "records_updated": 0,
            "records_removed": 1,
            "record_count": 2,
            "content_digest": "b",
        },
    ]

    def query(sql):
        if "eval_dataset_change" in sql:
            return log
        if "eval_dataset_snapshot" in sql:
            return table.query(sql)
        raise AssertionError(f"unexpected SQL {sql}")

    store = SqlSnapshotStore("c.mkt.eval_dataset_snapshot", query, table.execute, LOG, PostgresDialect())
    store.save(
        "c.s.uc_demo",
        1,
        [{"inputs": {"m": "a"}, "tags": {"case_id": "A"}}, {"inputs": {"m": "b"}, "tags": {"case_id": "B"}}],
    )
    store.save(
        "c.s.uc_demo",
        2,
        [{"inputs": {"m": "a"}, "tags": {"case_id": "A"}}, {"inputs": {"m": "c"}, "tags": {"case_id": "C"}}],
    )
    svc = DatasetService(
        "c",
        "s",
        LOG,
        query,
        lambda: "7",
        change_table="c.mkt.eval_dataset_change",
        snapshots=store,
        dialect=PostgresDialect(),
    )
    assert svc.time_travel is None and svc.history("c.s.uc_demo") == []
    versions = svc.versions("c.s.uc_demo")
    assert [(v["version"], v["ref"], v["snapshot"]) for v in versions] == [(2, "v2", True), (1, "v1", True)]
    diff = svc.diff("c.s.uc_demo", "v1", "v2")
    assert diff["from"] == "v1" and [r["key"] for r in diff["added"]] == ["C"]
    with pytest.raises(ConfigurationError, match="Databricks feature"):
        svc.snapshot("c.s.uc_demo", "d4")


def test_new_versions_write_a_snapshot_and_older_ones_fall_back_to_delta():
    from lighthouse_poc.api.datasets import DatasetService

    records = {"r1": {"dataset_record_id": "r1", "inputs": {"m": "a"}, "expectations": {}, "tags": {"case_id": "A"}}}

    class Ds:
        digest = "abcdef1234"

        def delete_records(self, ids):
            for i in ids:
                records.pop(i, None)

        def merge_records(self, new):
            for r in new:
                records[f"n{len(records)}"] = {"dataset_record_id": f"n{len(records)}", **r}

        def to_df(self):
            return SimpleNamespace(to_dict=lambda orient: list(records.values()))

    table, log = (
        _Table(),
        [
            {
                "dataset_version": 1,
                "delta_version": 2,
                "change_note": "Created",
                "records_added": 1,
                "changed_by": "u",
                "changed_at": "t2",
                "records_updated": 0,
                "records_removed": 0,
                "record_count": 1,
                "content_digest": "x",
            }
        ],
    )

    def query(sql):
        if sql.startswith("SELECT 1"):
            return []
        if "DESCRIBE HISTORY" in sql:
            return [
                {"version": v, "timestamp": f"t{v}", "operation": op, "userName": "u"}
                for v, op in [(3, "MERGE"), (2, "MERGE"), (1, "CREATE TABLE")]
            ]
        if "VERSION AS OF 2" in sql:
            return [
                {
                    "dataset_record_id": "r1",
                    "inputs": json.dumps({"m": "a"}),
                    "expectations": "{}",
                    "tags": {"case_id": "A"},
                }
            ]
        if "eval_dataset_change" in sql:
            return log
        if "eval_dataset_snapshot" in sql:
            return table.query(sql)
        return []

    writes = []

    def execute(sql):
        writes.append(sql)
        if "eval_dataset_snapshot" in sql:
            table.execute(sql)

    store = SqlSnapshotStore("c.mkt.eval_dataset_snapshot", query, execute, LOG)
    svc = DatasetService(
        "workspace",
        "s",
        LOG,
        query,
        lambda: "7",
        datasets_api=SimpleNamespace(get_dataset=lambda name: Ds()),
        execute=execute,
        change_table="c.mkt.eval_dataset_change",
        snapshots=store,
    )
    name = "workspace.s.uc_demo"
    svc.edit(
        name,
        add=[{"inputs": {"m": "b"}, "expectations": {}, "tags": {"case_id": "B"}}],
        update=[],
        delete=[],
        note="Add B",
        variables=["m"],
        user="dev",
    )
    assert any(w.startswith("INSERT INTO c.mkt.eval_dataset_change") for w in writes)
    assert any(w.startswith("INSERT INTO c.mkt.eval_dataset_snapshot") for w in writes)
    log.append(
        {
            "dataset_version": 2,
            "delta_version": 3,
            "change_note": "Add B",
            "records_added": 1,
            "changed_by": "dev",
            "changed_at": "t3",
            "records_updated": 0,
            "records_removed": 0,
            "record_count": 2,
            "content_digest": "abcdef12",
        }
    )
    versions = svc.versions(name)
    assert [(v["version"], v["ref"]) for v in versions] == [(2, "v2"), (1, "d2")]  # v1 predates snapshots
    diff = svc.diff(name, "d2", "v2")
    assert [r["key"] for r in diff["added"]] == ["B"] and diff["from"] == 2 and diff["to"] == "v2"


# ---------------------------------------------------------------- UsageSource
def test_usage_source_is_chosen_by_the_profile_and_none_is_skipped():
    source = usage_source_for(load_profile("databricks", env=ENV), NAMES, LOG)
    assert isinstance(source, DatabricksSystemTableUsage) and "FROM system.ai_gateway.usage" in source.statement()
    assert source.target == "workspace.dev_alex_ai_observability.gateway_usage"
    none = usage_source_named("none", NAMES, LOG)
    result = none.sync(engine=None)
    assert isinstance(none, NoUsageSource) and result.status == "skipped" and result.detail.startswith("SKIPPED")
    with pytest.raises(ConfigurationError, match="platform.usage_source"):
        usage_source_named("kafka", NAMES, LOG)


def test_agent_registry_revision_is_the_head_and_renders_offline():
    from lighthouse_poc.platform.migrations import SchemaMigrator

    migrator = SchemaMigrator(NAMES, LOG)
    assert migrator.heads() == ["0040_model_assessment"]  # 0010 (access control) to 0040 follow it
    sql = migrator.offline_sql()
    assert "CREATE TABLE IF NOT EXISTS workspace.dev_alex_ai_marketplace.eval_dataset_snapshot" in sql
    for table in ("agent", "agent_version", "agent_tool"):
        assert f"CREATE TABLE IF NOT EXISTS workspace.dev_alex_ai_marketplace.{table} (" in sql
    seed = sql[sql.index("INSERT INTO workspace.dev_alex_ai_marketplace.agent (") :]
    assert "'claims_copilot', 'Claims Copilot'" in seed and "current_timestamp()" in seed
    assert (
        "WHERE NOT EXISTS (SELECT 1 FROM workspace.dev_alex_ai_marketplace.agent WHERE agent_id = 'claims_copilot')"
        in seed
    )
    assert seed.count("INSERT INTO workspace.dev_alex_ai_marketplace.agent_tool") == 4 + 6  # 0009 + 0016
    market = sql[sql.index("0016_agent_marketplace") :]  # marketplace agents, insert when missing
    for agent_id in ("claim_intake_triage", "claim_evidence_request", "studio_scorers", "studio_records"):
        assert (
            f"WHERE NOT EXISTS (SELECT 1 FROM workspace.dev_alex_ai_marketplace.agent WHERE agent_id = '{agent_id}')"
            in market
        )
    scd2 = sql[sql.index("0019_retire_scd2") :]  # agents and prompts are retired (ADR-037)
    assert "ALTER TABLE workspace.dev_alex_ai_marketplace.agent ADD COLUMNS (is_active BOOLEAN" in scd2
    assert (
        "ALTER TABLE workspace.dev_alex_ai_marketplace.agent ADD CONSTRAINT agent_pk PRIMARY KEY (agent_id, valid_from)"
        in scd2
    )
    assert (
        "ALTER TABLE workspace.dev_alex_ai_marketplace.org_resource ADD CONSTRAINT org_resource_pk "
        "PRIMARY KEY (resource_type, resource_name, valid_from)"
    ) in scd2
    assert "DELETE FROM" not in scd2
    assert (
        "CREATE TABLE IF NOT EXISTS workspace.dev_alex_ai_marketplace.prompt_release (" in sql
        and "CONSTRAINT prompt_release_pk PRIMARY KEY (agent_id, prompt_name, slot, valid_from)" in sql
    )
    notice = sql[
        sql.index("CREATE TABLE IF NOT EXISTS workspace.dev_alex_ai_marketplace.model_notice (") :
    ]  # 0038 (MM1)
    notice = notice[: notice.index("TBLPROPERTIES")]
    assert "CONSTRAINT model_notice_pk PRIMARY KEY (model_key, valid_from)" in notice
    for column in (
        "model_key STRING NOT NULL",
        "kind STRING NOT NULL",
        "cutoff_on DATE",
        "valid_to TIMESTAMP",
        "is_current BOOLEAN NOT NULL",
    ):
        assert column in notice
    register = sql[
        sql.index("CREATE TABLE IF NOT EXISTS workspace.dev_alex_ai_marketplace.model_register (") :
    ]  # 0039 (MM8)
    register = register[: register.index("TBLPROPERTIES")]
    assert "CONSTRAINT model_register_pk PRIMARY KEY (register_id, valid_from)" in register
    for column in (
        "platforms ARRAY<STRING>",
        "uses ARRAY<STRING>",
        "retires_on DATE",
        "status STRING NOT NULL",
        "is_current BOOLEAN NOT NULL",
    ):
        assert column in register
    decision = sql[sql.index("CREATE TABLE IF NOT EXISTS workspace.dev_alex_ai_marketplace.model_decision (") :]
    assert "CONSTRAINT model_decision_pk PRIMARY KEY (decision_id)" in decision[: decision.index("TBLPROPERTIES")]
    for column in ("register_id", "model_version", "platform"):
        assert f"ALTER TABLE workspace.dev_alex_ai_marketplace.model_catalog ADD COLUMNS ({column} STRING" in sql


# ---------------------------------------------------------------- ToolProvider
def _tool_profile(**platform):
    profile = load_profile("databricks", env={**ENV, "LIGHTHOUSE_GENIE_SPACE_ID": "space1"})
    from dataclasses import replace

    return replace(profile, platform=replace(profile.platform, **platform)) if platform else profile


def _build(profile, portfolio=True):
    from lighthouse_poc.agents.claims_copilot.tools import build_tools

    return build_tools(
        profile, LOG, auth=object(), embedder=object(), http=object(), grounding=False, portfolio=portfolio
    )


def test_copilot_tools_use_databricks_managed_mcp_by_default():
    tools = _build(_tool_profile())
    urls = {name: tool._client.url for name, tool in tools.items()}
    assert urls == {
        "get_claim_case": "https://h/api/2.0/mcp/functions/workspace/dev_alex_ai_claims",
        "search_guidance": "https://h/api/2.0/mcp/vector-search/workspace/dev_alex_ai_knowledge",
        "ask_portfolio": "https://h/api/2.0/mcp/genie/space1",
    }


def test_copilot_tools_can_point_at_any_mcp_servers_and_skip_missing_ones():
    profile = _tool_profile(
        tool_provider="mcp_servers",
        mcp_servers={"get_claim_case": "https://claims.internal/mcp", "search_guidance": "http://kb:8080/mcp/kb"},
    )
    tools = _build(profile)
    assert sorted(tools) == ["get_claim_case", "search_guidance"]  # no portfolio server: left out
    assert tools["get_claim_case"]._client.url == "https://claims.internal/mcp"
    assert tools["search_guidance"]._client.url == "http://kb:8080/mcp/kb"
    from lighthouse_poc.agents.tools.providers import ConfiguredMcpServers, tool_provider_for

    with pytest.raises(ConfigurationError, match="unknown tools"):
        ConfiguredMcpServers({"delete_everything": "https://x"})
    with pytest.raises(ConfigurationError, match="http"):
        ConfiguredMcpServers({"get_claim_case": "ftp://x"}).endpoint("get_claim_case")
    with pytest.raises(ConfigurationError, match="tool_provider"):
        tool_provider_for(_tool_profile(tool_provider="lambda"), NAMES, "https://h")


# ---------------------------------------------------------------- Identity
def test_identity_comes_from_the_hosts_header_by_profile():
    from lighthouse_poc.api.identity import identity_for, identity_named

    assert identity_for(load_profile("databricks", env=ENV)).user({"x-forwarded-email": "a@x"}) == "a@x"
    assert identity_named("databricks_apps").user({"x-amzn-oidc-identity": "b"}) is None
    assert identity_named("oidc_header").user({"x-amzn-oidc-identity": "b"}) == "b"
    assert identity_named("oidc_header", "X-User").user({"x-user": "c", "x-forwarded-email": "d"}) == "c"
    assert identity_named("none").as_callable({"x-forwarded-email": "a@x"}) is None
    assert identity_named("databricks_apps").as_callable({"x-forwarded-email": "a@x"})() == "a@x"
    with pytest.raises(ConfigurationError, match="platform.identity"):
        identity_named("saml")


def test_port_settings_parse_from_the_profile_yaml(tmp_path):
    import pathlib

    import yaml

    data = yaml.safe_load((pathlib.Path(__file__).parents[1] / "config/profiles/databricks.yaml").read_text())
    assert (data["platform"]["dialect"], data["platform"]["tool_provider"]) == ("databricks", "databricks_managed_mcp")
    data["platform"].update(
        dialect="postgres",
        usage_source="none",
        tool_provider="mcp_servers",
        mcp_servers={"get_claim_case": "https://c/mcp"},
        identity="oidc_header",
        identity_header="X-User",
    )
    path = tmp_path / "custom.yaml"
    path.write_text(yaml.safe_dump(data))
    platform = load_profile(str(path), env=ENV).platform
    assert (platform.dialect, platform.usage_source, platform.tool_provider, platform.identity) == (
        "postgres",
        "none",
        "mcp_servers",
        "oidc_header",
    )
    assert platform.mcp_servers == {"get_claim_case": "https://c/mcp"} and platform.identity_header == "X-User"
