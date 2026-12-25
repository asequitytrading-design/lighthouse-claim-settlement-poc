"""The AI Marketplace platform on a real Postgres (R13 step 6, ADR-021): migrations, writers, queries.

Runs only when LIGHTHOUSE_TEST_PG_URL points at a Postgres database whose name is the catalog
(local: the demo-pg container, database `lighthouse`; see config/profiles/local-postgres.yaml):

    LIGHTHOUSE_TEST_PG_URL=postgresql+psycopg://lighthouse:lighthouse-local-only@127.0.0.1:5434/lighthouse \
        pytest tests/test_postgres_platform.py

Every run uses its own schema prefix and drops it afterwards. Never point it at a shared database.
"""

import json
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

URL = os.environ.get("LIGHTHOUSE_TEST_PG_URL")
pytestmark = pytest.mark.skipif(not URL, reason="LIGHTHOUSE_TEST_PG_URL not set (local Postgres only)")

LOG = logging.getLogger("test_postgres_platform")


@pytest.fixture(scope="module")
def pg():
    from sqlalchemy import create_engine, make_url, text

    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.migrations import SchemaMigrator
    from lighthouse_poc.platform.naming import PlatformNames

    engine = create_engine(URL, isolation_level="AUTOCOMMIT")
    names = PlatformNames(make_url(URL).database, f"pgt{uuid.uuid4().hex[:6]}_")
    migrator = SchemaMigrator(names, LOG, engine=engine, dialect=PostgresDialect())
    yield engine, names, migrator
    with engine.connect() as c:
        for schema in names.schemas:
            c.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
    engine.dispose()


def _rows(engine, sql, params=None):
    from sqlalchemy import text

    with engine.connect() as c:
        return [dict(r._mapping) for r in c.execute(text(sql), params or {})]


def test_migrations_round_trip_and_match_the_databricks_objects(pg):
    from lighthouse_poc.platform.naming import TABLE_SCHEMAS
    from lighthouse_poc.platform.verification import VIEWS

    engine, names, migrator = pg
    assert migrator.upgrade("head") and migrator.current() == migrator.heads()
    migrator.downgrade("base")
    assert migrator.current() == []
    migrator.upgrade("head")
    assert migrator.current() == ["0041_model_upgrade"]
    schemas = ", ".join(f"'{s}'" for s in names.schemas)
    present = {
        r["table_name"]
        for r in _rows(engine, f"SELECT table_name FROM information_schema.tables WHERE table_schema IN ({schemas})")
    }
    assert set(TABLE_SCHEMAS) | set(VIEWS) <= present  # every Databricks table and view exists
    assert migrator.restore_statements("any") == []  # no table versions: SKIPPED, not faked


def test_agent_registry_default_entry_and_reader(pg):
    """0009 seeds the Claims Copilot; the registry reads it through the named queries; a re-run of the
    seed never overwrites an edited entry."""
    from lighthouse_poc.platform.agent_registry import AgentRegistry
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.queries import PlatformQueries

    engine, names, migrator = pg
    queries = PlatformQueries(
        obs=f"{names.catalog}.{names.observability}",
        mkt=f"{names.catalog}.{names.marketplace}",
        dialect=PostgresDialect(),
    )
    registry = AgentRegistry(lambda sql: _rows(engine, sql), queries, LOG)
    entries, status = registry.entries()
    assert status["source"] == "registry" and [e.agent_id for e in entries] == [
        "claims_copilot",
        "claim_intake_triage",
        "claim_evidence_request",
        "studio_records",  # by name, after 0009's
        "studio_scorers",
    ]  # default: 0016
    assert {e.agent_id: e.version.prompt_name for e in entries[1:]} == {
        "claim_intake_triage": "claim_intake_triage",
        "claim_evidence_request": "claim_evidence_request",
        "studio_records": "studio_dataset_draft",
        "studio_scorers": "studio_scorer_draft",
    }
    copilot = entries[0]
    assert copilot.is_default and copilot.runnable and copilot.version.prompt_name == "claim_settlement_review"
    assert [t.tool_name for t in copilot.tools] == [
        "get_claim_case",
        "search_guidance",
        "ask_portfolio",
        "draft_handoff",
    ]
    from sqlalchemy import text

    with engine.begin() as c:
        c.execute(
            text(f"UPDATE {names.marketplace}.agent SET owner_team = 'Edited team' WHERE agent_id = 'claims_copilot'")
        )
    migrator.downgrade("0008_eval_dataset_snapshot")
    migrator.upgrade("head")  # tables dropped and re-created: seed again
    assert registry.get("claims_copilot").owner_team == "Claims AI team"
    with engine.begin() as c:
        c.execute(
            text(f"UPDATE {names.marketplace}.agent SET owner_team = 'Edited team' WHERE agent_id = 'claims_copilot'")
        )
    from lighthouse_poc.platform.migrations import statements_for
    import importlib

    revision = importlib.import_module("lighthouse_poc.platform.alembic.versions.0009_agent_registry")
    seed = revision._seed("agent")[0]
    with engine.begin() as c:  # re-running the seed keeps the edit
        for sql in statements_for(seed, names, PostgresDialect()):
            c.execute(text(sql))
    assert registry.get("claims_copilot").owner_team == "Edited team"


def test_claims_data_and_the_copilot_tool_function(pg):
    engine, names, _ = pg
    assert _rows(engine, f"SELECT count(*) AS n FROM {names.claims}.claim_case")[0]["n"] == 40
    case = json.loads(_rows(engine, f"SELECT {names.claims}.get_claim_case(' cset-ltd-002 ') AS j")[0]["j"])
    assert case["case_id"] == "CSET-LTD-002" and case["documents"] and case["synthetic"] is True
    missing = json.loads(_rows(engine, f"SELECT {names.claims}.get_claim_case('NOPE') AS j")[0]["j"])
    assert missing == {"error": "case not found", "case_id": "NOPE"}


def test_generated_date_column_and_comments(pg):
    engine, names, _ = pg
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.observability import EventWriter, ModelInvocation

    at = datetime(2026, 11, 30, 23, 30, tzinfo=timezone.utc)
    EventWriter(names, LOG, PostgresDialect()).write(
        engine,
        invocations=[
            ModelInvocation(
                event_id="gen-1", status="ok", purpose="app", model_key="small", model_service="svc", event_time=at
            )
        ],
    )
    row = _rows(engine, f"SELECT event_date FROM {names.table('model_invocation')} WHERE event_id = 'gen-1'")[0]
    assert str(row["event_date"]) == "2026-11-30"  # the UTC date, whatever the session zone
    comment = _rows(
        engine, f"SELECT obj_description(to_regclass('{names.observability}.model_invocation'), 'pg_class') AS c"
    )[0]["c"]
    assert comment.startswith("One row per model call")


def test_writers_are_idempotent_and_quote_safely(pg):
    from lighthouse_poc.platform.app_config import read_sql, upsert_sql
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.model_catalog import ModelCatalogSync, load_model_catalog
    from lighthouse_poc.platform.observability import EventWriter, ModelInvocation
    from lighthouse_poc.platform.pricing import RateCardSync, load_rate_card

    engine, names, _ = pg
    d = PostgresDialect()
    models = load_model_catalog()
    first = ModelCatalogSync(names, LOG, d).sync(engine, models)
    again = ModelCatalogSync(names, LOG, d).sync(engine, models)
    assert first["opened"] == len(models) and again == {"closed_changed": 0, "closed_removed": 0, "opened": 0}
    rates = load_rate_card(models=models)
    assert RateCardSync(names, LOG, d).sync(engine, rates) == len(rates)
    assert RateCardSync(names, LOG, d).sync(engine, rates) == 0
    assert RateCardSync(names, LOG, d).sync(engine, rates[:-1]) == 1  # removed rate is deleted
    roles = _rows(engine, f"SELECT roles FROM {names.table('model_catalog')} WHERE is_current LIMIT 1")[0]["roles"]
    assert isinstance(roles, list) and roles
    # app settings: insert, then update the same keys
    for value in ("small", "medium"):
        from sqlalchemy import text

        with engine.connect() as c:
            c.execute(
                text(upsert_sql(names, "app-x", {"default_model": value}, "o'brien\\x", dialect=d).replace(":", "\\:"))
            )
    stored = _rows(engine, read_sql(names, "app-x", dialect=d))
    assert [(r["config_key"], r["config_value"], r["updated_by"]) for r in stored] == [
        ("default_model", "medium", "o'brien\\x")
    ]
    # usage events with quotes and backslashes survive exactly
    tricky = "it's a \\path\\ and 'quotes'"
    EventWriter(names, LOG, d).write(
        engine,
        invocations=[
            ModelInvocation(
                event_id="q-1",
                status="error",
                purpose="app",
                model_key="small",
                model_service="svc",
                error_category=tricky,
            )
        ],
    )
    assert (
        _rows(engine, f"SELECT error_category FROM {names.table('model_invocation')} WHERE event_id = 'q-1'")[0][
            "error_category"
        ]
        == tricky
    )


def test_named_queries_answer_on_postgres(pg):
    from lighthouse_poc.api.usage_dashboard import calls_sql
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.eval_records import EvalCaseRow, EvalRunRow, ReleaseDecisionRow
    from lighthouse_poc.platform.observability import insert_statement
    from lighthouse_poc.platform.queries import PlatformQueries, RunFilters
    from sqlalchemy import text

    engine, names, _ = pg
    d = PostgresDialect()
    now = datetime.now(timezone.utc)
    runs = [
        EvalRunRow(
            f"run{i}",
            "7",
            "uc",
            "claim_intake_triage",
            str(1 + i % 2),
            "small",
            "svc",
            "judge",
            "ds",
            "digest:abcd1234",
            "spec",
            "1",
            6,
            0.5 + i / 10,
            ["READY", "BLOCKED"][i % 2],
            "abc",
            now - timedelta(hours=i + 1),
            now - timedelta(hours=i),
        )
        for i in range(3)
    ]
    cases = [
        EvalCaseRow("run0", "CSET-1", "gate", "gate", "ok", 1.0, True, None),
        EvalCaseRow("run0", "CSET-2", "gate", "gate", "no", 0.0, False, None),
        EvalCaseRow("run2", "CSET-1", "gate", "gate", "ok", 1.0, True, None),  # an older run
        EvalCaseRow("run2", "CSET-1", "tone", "judge", "4", 0.75, None, None),
    ]  # a score without a verdict
    decision = [
        ReleaseDecisionRow(
            "d1",
            "uc",
            "claim_intake_triage",
            "1",
            "approved",
            "reviewer",
            "fine",
            "run0",
            0.5,
            "READY",
            "small",
            "svc",
            "digest:abcd1234",
            "abc",
            now,
        )
    ]
    with engine.connect() as c:
        for table, rows in (("eval_run", runs), ("eval_case_result", cases), ("release_decision", decision)):
            c.execute(text(insert_statement(names.table(table), rows, d).replace(":", "\\:")))
    q = PlatformQueries(
        obs=f"{names.catalog}.{names.observability}", mkt=f"{names.catalog}.{names.marketplace}", dialect=d
    )
    page = _rows(engine, q.eval_runs_page(RunFilters.of(verdict=["READY"]), limit=10))
    assert [r["run_id"] for r in page] == ["run0", "run2"]
    assert _rows(engine, q.eval_runs_count(RunFilters.of()))[0]
    assert _rows(engine, q.eval_run_facets())
    assert _rows(engine, q.eval_runs_for_version("claim_intake_triage", "1"))
    assert _rows(engine, q.eval_run("run0")) and _rows(engine, q.eval_case_results("run0"))
    assert _rows(engine, q.eval_run_experiment("run0"))
    assert [r["decision"] for r in _rows(engine, q.latest_decisions(["run0", "run1"]))] == ["approved"]
    assert _rows(engine, q.latest_run_per_prompt())
    rates = {
        (r["kind"], r["criterion"]): (r["run_id"], r["cases"], float(r["pass_rate"]))
        for r in _rows(engine, q.latest_scorer_results(["spec"]))
    }
    assert rates == {("gate", "gate"): ("run0", 2, 0.5), ("judge", "tone"): ("run2", 1, 0.75)}
    assert _rows(engine, q.latest_scorer_results(["other"])) == []
    for sql in (
        q.usage_by_model(24),
        q.usage_by_activity(24, "uc"),
        q.usage_timeline(24),
        q.usage_recent(5),
        q.rate_card(),
        q.dataset_version_for_digest("ds", "abcd1234"),
        calls_sql(f"{names.catalog}.{names.observability}.v_model_call_cost", days=7, dialect=d),
    ):
        _rows(engine, sql)  # valid SQL on Postgres (rows optional)


def test_dataset_snapshots_on_postgres(pg):
    from lighthouse_poc.platform.dataset_versions import SqlSnapshotStore
    from lighthouse_poc.platform.dialect import PostgresDialect
    from sqlalchemy import text

    engine, names, _ = pg

    def execute(sql):
        with engine.connect() as c:
            c.execute(text(sql.replace(":", "\\:")))

    store = SqlSnapshotStore(
        names.table("eval_dataset_snapshot"),
        lambda sql: _rows(engine, sql.replace(":", "\\:")),
        execute,
        LOG,
        dialect=PostgresDialect(),
    )
    records = [{"inputs": {"claimant_message": "it's \\fine"}, "expectations": {"x": 1}, "tags": {"case_id": "C1"}}]
    assert store.save("ds", 1, records) == "written"
    assert store.save("ds", 1, records) == "written"  # same version again: replaced, not doubled
    loaded = store.load("ds", 1)
    assert len(loaded) == 1 and loaded[0]["inputs"]["claimant_message"] == "it's \\fine"


def test_saved_datasets_on_postgres(pg):
    """US6: versions, change check and the interrupted-save rule with the real tables."""
    from lighthouse_poc.platform.dataset_versions import SqlSnapshotStore
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.queries import PlatformQueries
    from lighthouse_poc.platform.saved_datasets import DatasetChanged, SavedDatasets
    from sqlalchemy import text

    engine, names, _ = pg
    queries = PlatformQueries(
        f"{names.catalog}.{names.observability}", f"{names.catalog}.{names.marketplace}", PostgresDialect()
    )

    def execute(sql):
        with engine.connect() as c:
            c.execute(text(sql.replace(":", "\\:")))

    read = lambda sql: _rows(engine, sql.replace(":", "\\:"))
    snapshots = SqlSnapshotStore(
        names.table("eval_dataset_snapshot"), read, execute, LOG, PostgresDialect(), batch_size=2000
    )
    store = SavedDatasets(read, execute, lambda: queries, snapshots, LOG)
    case = lambda name, value: {
        "inputs": {"letter": value},
        "expectations": {"expected_fields": {"ok": True}},
        "tags": {"case_id": name},
    }
    store.create("letters", "golden", [case(f"L{i}", f"it's: {i} \\ %s") for i in range(450)], ["letter"], "dev")
    assert len(store.records("letters_golden")) == 450 and store.records("letters_golden")[0]["inputs"][
        "letter"
    ].startswith("it's: ")
    assert store.add("letters_golden", [case("NEW", "new")], ["letter"], base="v1")["version"] == 2
    execute(
        f"DELETE FROM {names.table('eval_dataset_snapshot')} WHERE dataset_name = 'letters_golden' AND dataset_version = 2 AND record_key = 'L7'"
    )
    assert [v["version"] for v in store.versions("letters_golden")] == [1]  # v2 is not whole any more
    assert store.add("letters_golden", [case("NEW", "new")], ["letter"])["version"] == 3
    assert store.golden_status("letters")["version"] == "v3" and store.list(["other"]) == []
    stale, reads = read(queries.dataset_saves("dataset_name", ["letters_golden"])), []
    store._query = lambda sql: stale if not reads.append(1) and len(reads) <= 2 else read(sql)
    execute(
        queries.insert_row(
            "eval_dataset_change",
            {
                **{k: v for k, v in stale[0].items() if k != "saved"},
                "dataset_version": 4,
                "change_id": __import__("hashlib").sha256(b"letters_golden|4").hexdigest()[:32],
            },
        )
    )
    with pytest.raises(DatasetChanged):  # the primary key decides who was first
        store.add("letters_golden", [case("X", "x")], ["letter"])


def test_seed_pack_import_on_postgres(pg):
    """The seed import's INSERTs (typed literals, generated columns left out) run on a real database,
    and a second import adds nothing."""
    from tests.test_seed_pack import FakeMlflow, _exporter
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.seed_pack import SeedImporter

    engine, names, migrator = pg
    migrator.upgrade("head")
    pack, _ = _exporter().export(include_usage=True)

    def execute(sql):
        from sqlalchemy import text

        with engine.connect() as c:
            c.execute(text(sql.replace(":", "\\:")))

    query = lambda sql: _rows(engine, sql.replace(":", "\\:"))
    execute(f"DELETE FROM {names.table('release_decision')} WHERE decision_id = 'd1'")  # an earlier test's row
    mlflow = FakeMlflow()
    importer = SeedImporter(
        names,
        f"{names.prefix}lighthouse",
        query,
        execute,
        mlflow,
        LOG,
        experiment="/Shared/x",
        app_name="lighthouse-demo-local",
        dialect=PostgresDialect(),
    )
    first = importer.run(pack, include_usage=True)
    assert first.passed, first.rows
    new_run = mlflow.created_runs[0][1]
    run = _rows(
        engine, f"SELECT run_id, experiment_id, started_at FROM {names.table('eval_run')} WHERE run_id = '{new_run}'"
    )
    assert run == [
        {"run_id": new_run, "experiment_id": "777", "started_at": datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)}
    ]
    usage = _rows(engine, f"SELECT event_date FROM {names.table('model_invocation')} WHERE event_id = 'e1'")
    assert str(usage[0]["event_date"]) == "2026-11-29"  # generated by the database
    decision = _rows(
        engine, f"SELECT reviewer, eval_run_id FROM {names.table('release_decision')} WHERE decision_id = 'd1'"
    )[0]
    assert decision == {"reviewer": "lighthouse-seed", "eval_run_id": mlflow.created_runs[0][1]}
    second = importer.run(pack, include_usage=True)
    assert all("0 new" in detail for step, _, detail in second.rows if step.startswith("table"))


# ------------------------------------------------------------------ access control (0010, AC2)
def _access(pg, clock=None):
    from sqlalchemy import text

    from lighthouse_poc.access.store import AccessStore
    from lighthouse_poc.platform.access_queries import AccessQueries
    from lighthouse_poc.platform.dialect import PostgresDialect

    engine, names, _ = pg

    def execute(sql):
        with engine.begin() as c:
            c.execute(text(sql))

    kwargs = {"clock": clock} if clock else {}
    return AccessStore(
        lambda sql: _rows(engine, sql),
        execute,
        AccessQueries(mkt=f"{names.catalog}.{names.marketplace}", dialect=PostgresDialect()),
        LOG,
        **kwargs,
    )


def test_the_writers_of_the_app_and_the_cli_say_how_many_rows_they_changed(pg, monkeypatch):
    """X-128: the access store tells "this update moved the person" from "someone else already had" by that number."""
    from lighthouse_poc.api.warehouse import Warehouse
    from lighthouse_poc.platform import runtime

    engine, names, _ = pg
    autocommit = engine.execution_options(isolation_level="AUTOCOMMIT")  # as the platform's own engines are
    monkeypatch.setattr(runtime, "platform_names", lambda profile: names)
    monkeypatch.setattr(runtime, "warehouse_engine", lambda *args, **kwargs: autocommit)
    warehouse = Warehouse(None, LOG)
    warehouse._engine = autocommit
    for number, write in enumerate((warehouse.execute_access, runtime.platform_sql(None, LOG)[1])):
        table = f"{names.catalog}.{names.marketplace}.x128_{number}"
        write(f"CREATE TABLE {table} (org TEXT)")
        write(f"INSERT INTO {table} VALUES ('a')")
        assert write(f"UPDATE {table} SET org = 'b' WHERE org = 'a'") == 1
        assert write(f"UPDATE {table} SET org = 'b' WHERE org = 'a'") == 0


def test_access_revision_backfills_existing_rows_into_agenticplatform(pg):
    """Rows written before 0010 join Platform Team; their prompts and datasets become its resources."""
    engine, names, migrator = pg
    mkt = f"{names.catalog}.{names.marketplace}"
    migrator.downgrade("0009_agent_registry")
    from sqlalchemy import text

    with engine.begin() as c:
        c.execute(
            text(
                f"INSERT INTO {mkt}.use_case (use_case_id, name, status, created_at, updated_at) "
                "VALUES ('uc_backfill', 'Backfill', 'active', now(), now())"
            )
        )
        c.execute(
            text(
                f"INSERT INTO {mkt}.release_decision (decision_id, use_case_id, prompt_name, prompt_version, "
                "decision, reviewer, decided_at) VALUES ('d_backfill', 'uc_backfill', 'cat.sch.p_backfill', '1', "
                "'approved', 'r', now())"
            )
        )
    migrator.upgrade("head")
    migrator.upgrade("head")  # re-runnable: nothing doubles
    assert _rows(engine, f"SELECT org_id FROM {mkt}.use_case WHERE use_case_id = 'uc_backfill'") == [
        {"org_id": "agenticplatform"}
    ]
    assert _rows(engine, f"SELECT org_id FROM {mkt}.agent WHERE agent_id = 'claims_copilot'") == [
        {"org_id": "agenticplatform"}
    ]
    assert _rows(engine, f"SELECT name, status FROM {mkt}.organization") == [
        {"name": "Platform Team", "status": "active"}
    ]
    assert _rows(
        engine,
        f"SELECT org_id FROM {mkt}.org_resource WHERE resource_type = 'prompt' "
        "AND resource_name = 'cat.sch.p_backfill'",
    ) == [{"org_id": "agenticplatform"}]


def test_org_self_approval_revision_and_setting(pg):
    """0011: existing organizations get 'allowed'; the store reads and changes the setting; a re-run keeps it."""
    from lighthouse_poc.access import DEFAULT_ORG_ID

    engine, names, migrator = pg
    mkt = f"{names.catalog}.{names.marketplace}"
    migrator.downgrade("0010_access_control")
    migrator.upgrade("head")
    assert _rows(engine, f"SELECT self_approval FROM {mkt}.organization") == [{"self_approval": "allowed"}]
    store = _access(pg)
    assert store.get_org(DEFAULT_ORG_ID).allows_self_approval
    store.set_org_self_approval(DEFAULT_ORG_ID, "blocked")
    migrator.upgrade("head")
    assert store.get_org(DEFAULT_ORG_ID).self_approval == "blocked"
    assert store.create_org("claims-ops", "Claims Ops", "tester").self_approval == "allowed"
    assert store.get_org("claims-ops").allows_self_approval
    store.set_org_self_approval(DEFAULT_ORG_ID, "allowed")
    from sqlalchemy import text

    with engine.begin() as c:  # the module's schema is shared by later tests
        c.execute(text(f"DELETE FROM {mkt}.organization WHERE org_id = 'claims-ops'"))


def test_use_case_experiments_on_postgres(pg):
    """0012 (US2): label, assign and unassign write real rows; a label with quotes and colons survives."""
    from types import SimpleNamespace

    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.queries import PlatformQueries
    from lighthouse_poc.platform.use_cases import Experiment, UseCaseExperiments
    from sqlalchemy import text

    engine, names, migrator = pg
    mkt = f"{names.catalog}.{names.marketplace}"
    migrator.downgrade("0011_org_self_approval")
    migrator.upgrade("head")
    store = _access(pg)

    def execute(sql):
        with engine.begin() as c:
            c.execute(text(sql.replace(":", "\\:")))

    index = UseCaseExperiments(
        SimpleNamespace(list=lambda limit: [Experiment("4", "/Users/x/Dental Pilot", {})]),
        lambda sql: _rows(engine, sql.replace(":", "\\:")),
        execute,
        lambda: PlatformQueries("unused", mkt, PostgresDialect()),
        "/shared",
        dict,
        LOG,
    )
    move = lambda use_case, org: store.move_resource("usecase", use_case, org)
    made = {}
    index._source.create = lambda name, tags: made.setdefault(name, "77")
    index.create(
        "new_case",
        "New: it's one",
        "agenticplatform",
        lambda _: None,
        {"variables": ["message"], "output_fields": ["reply", "decision"], "decision_field": "decision"},
    )
    assert made == {"/shared-new_case": "77"}
    assert index.use_case_row("new_case") == {
        "variables": ["message"],
        "output_fields": ["reply", "decision"],
        "decision_field": "decision",
        "field_meanings": {},
    }
    execute(f"DELETE FROM {mkt}.use_case WHERE use_case_id = 'new_case'")
    index.set_label("4", "Dental: the team's pilot")
    assert index.get("4").label == "Dental: the team's pilot" and index.managed() == []
    index.assign("4", "agenticplatform", move)
    index.assign("4", "other-org", move)  # moved, not duplicated
    assert [(e.use_case_id, e.org_id) for e in index.managed()] == [("dental_pilot", "other-org")]
    assert store.resource_org("usecase", "dental_pilot") == ("other-org", None)
    index.unassign("4", move)
    assert index.managed() == [] and store.resource_org("usecase", "dental_pilot")[0] == "agenticplatform"
    execute(f"DELETE FROM {mkt}.use_case WHERE use_case_id = 'dental_pilot'")  # the schema is shared by later tests
    execute(f"DELETE FROM {mkt}.org_resource WHERE resource_name = 'dental_pilot'")


def test_scorer_versions_on_postgres(pg, tmp_path):
    """0013 (US3): files in a folder, references in real tables; organizations do not see each other's."""
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.queries import PlatformQueries
    from lighthouse_poc.platform.scorer_repository import ScorerRepository
    from lighthouse_poc.platform.scorer_store import LocalScorerStore
    from sqlalchemy import text

    engine, names, migrator = pg
    migrator.downgrade("0012_use_case_experiment")
    migrator.upgrade("head")

    def execute(sql):
        with engine.begin() as c:
            c.execute(text(sql.replace(":", "\\:")))

    queries = PlatformQueries("unused", f"{names.catalog}.{names.marketplace}", PostgresDialect())
    repo = ScorerRepository(
        LocalScorerStore(tmp_path), lambda sql: _rows(engine, sql.replace(":", "\\:")), execute, lambda: queries, LOG
    )
    repo.save("agenticplatform", "intake", "polite", "judge", "name: polite\n", change_note="it's new: v1")
    second = repo.save("agenticplatform", "intake", "polite", "judge", "name: polite # 2\n", ai_drafted=True)
    assert second.version == 2 and repo.load("agenticplatform", "intake", "polite", 1) == "name: polite\n"
    newest, oldest = repo.versions("agenticplatform", "intake", "polite")
    assert (newest.ai_drafted, oldest.ai_drafted, oldest.change_note) == (True, False, "it's new: v1")
    listed = repo.list("agenticplatform", "intake")
    assert [(r["name"], r["latest_version"], r["latest_status"]) for r in listed] == [("polite", 2, "draft")]
    assert repo.list("group-benefits", "intake") == [] == repo.list("group-benefits")
    assert [(r["use_case_id"], r["name"]) for r in repo.list("agenticplatform")] == [("intake", "polite")]
    # 0014 (US4): check and decision; a decision counts only from the expected state
    from datetime import datetime, timezone

    key = ("agenticplatform", "intake", "polite", 2)
    repo.update(*key, "draft", {"check_status": "passed", "check_summary": "2 of 2: it's fine"})
    repo.update(
        *key,
        "draft",
        {"status": "approved", "decided_by": "p1", "self_approved": True, "decided_at": datetime.now(timezone.utc)},
    )
    repo.update(*key, "draft", {"status": "rejected", "decided_by": "p2"})
    latest = repo.versions("agenticplatform", "intake", "polite")[0]
    assert (latest.status, latest.decided_by, latest.self_approved, latest.check_summary) == (
        "approved",
        "p1",
        True,
        "2 of 2: it's fine",
    )
    repo.save("agenticplatform", "intake", "polite", "judge", "v3")
    row = repo.list("agenticplatform", "intake")[0]
    assert (row["latest_version"], row["latest_status"], row["approved_version"]) == (3, "draft", 2)


def test_eval_configs_on_postgres(pg):
    """0015 (US5): a configuration reads back with the same digest; runs are found by it."""
    from datetime import datetime, timezone

    from lighthouse_poc.eval_config import EvalConfig, ScorerPin
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.queries import PlatformQueries
    from lighthouse_poc.rubric import Scoring
    from sqlalchemy import text

    engine, names, migrator = pg
    migrator.downgrade("0014_scorer_review")
    migrator.upgrade("head")
    mkt, obs = f"{names.catalog}.{names.marketplace}", f"{names.catalog}.{names.observability}"
    q = PlatformQueries(obs, mkt, PostgresDialect())

    def execute(sql):
        with engine.begin() as c:
            c.execute(text(sql.replace(":", "\\:")))

    read = lambda sql: _rows(engine, sql.replace(":", "\\:"))
    now = datetime.now(timezone.utc)
    config = EvalConfig(
        "0123456789ab",
        "agenticplatform",
        "intake",
        "Lead's first",
        "lh.p",
        ("2", "@champion"),
        ("small",),
        "judge",
        "golden:intake",
        "1.0",
        "d" * 64,
        (ScorerPin("custom", "judge", "polite", 2, "a" * 64),),
        "spec:intake:1",
        Scoring(0.6, 0.4, 0.8),
        None,
        now,
    )
    execute(q.insert_row("eval_config", config.row()))
    found = EvalConfig.from_row(read(q.eval_config(config.config_id))[0])
    assert found == config and found.digest == config.digest
    assert (
        len(read(q.eval_configs("agenticplatform", "intake"))) == 1
        and read(q.eval_configs("group-benefits", "intake")) == []
    )
    execute(
        f"INSERT INTO {obs}.eval_run (run_id, config_id, prompt_version, verdict) VALUES ('cfg-run', '{config.config_id}', '2', 'BLOCKED')"
    )
    assert [r["run_id"] for r in read(q.runs_of_configs([config.config_id]))] == ["cfg-run"]
    execute(f"DELETE FROM {obs}.eval_run WHERE run_id = 'cfg-run'")
    pinned = read(q.eval_configs_of_prompt("lh.p"))  # keeps version 2 from being deleted
    assert [(r["name"], r["use_case_id"], r["prompts"]) for r in pinned] == [
        ("Lead's first", "intake", '["2", "@champion"]')
    ]
    assert read(q.eval_configs_of_prompt("lh.other")) == []
    assert config.config_id in [r["config_id"] for r in read(q.eval_config_models())]
    uses = [r for r in read(q.eval_config_dependents()) if r["config_id"] == config.config_id]  # MM2
    assert [(r["org_id"], r["use_case_id"], r["name"], r["models"], r["judge_model"]) for r in uses] == [
        ("agenticplatform", "intake", "Lead's first", '["small"]', "judge")
    ]
    execute(q.archive_eval_config(config.config_id, "p1", now))
    assert config.config_id not in [r["config_id"] for r in read(q.eval_config_dependents())]  # archived: uses nothing
    assert read(q.eval_configs("agenticplatform", "intake")) == []
    assert read(q.eval_configs_of_prompt("lh.p")) == []  # archived: no longer pins anything


def test_access_store_round_trip(pg):
    from datetime import timedelta

    from lighthouse_poc.access import DEFAULT_ORG_ID, Scope
    from lighthouse_poc.access.store import DuplicateOrg

    store = _access(pg)
    org = store.create_org("group-benefits", "Benefits Team", "tester")
    with pytest.raises(DuplicateOrg):
        store.create_org("group-benefits", "Again", "tester")
    orgs, total = store.list_orgs(limit=10)
    assert total == 2 and {o.org_id for o in orgs} == {DEFAULT_ORG_ID, "group-benefits"}

    alice = store.create_principal(email="alice@example.com", display_name="Alice O'Neil")
    store.link_identity("http://localhost:8180/realms/lighthouse", "sub-alice", alice.principal_id, "oidc")
    found = store.find_by_identity("http://localhost:8180/realms/lighthouse", "sub-alice")
    assert found.principal_id == alice.principal_id and found.display_name == "Alice O'Neil"
    store.record_sign_in(found, "http://localhost:8180/realms/lighthouse", "sub-alice")

    b = store.add_binding(alice.principal_id, "developer", Scope.org(org.org_id), "tester")
    assert [x.role for x in store.bindings_for(alice.principal_id)] == ["developer"]
    assert store.org_ids_of(alice.principal_id) == ["group-benefits"]
    members, n = store.members("group-benefits")
    assert n == 1 and members[0]["email"] == "alice@example.com"
    store.revoke_binding(b.binding_id, "tester")
    assert store.bindings_for(alice.principal_id) == []

    m = store.add_mapping("http://localhost:8180/realms/lighthouse", "gb-reviewers", org.org_id, "reviewer", "tester")
    assert [
        x.role for x in store.mappings_for_groups("http://localhost:8180/realms/lighthouse", ["gb-reviewers", "other"])
    ] == ["reviewer"]
    store.remove_mapping(m.mapping_id)
    assert store.mappings_for_org(org.org_id) == []

    store.assign_resource("prompt", "cat.sch.gb_prompt", org.org_id, alice.principal_id)
    assert store.resource_org("prompt", "cat.sch.gb_prompt") == ("group-benefits", alice.principal_id)
    store.reown_resource("prompt", "cat.sch.gb_prompt", DEFAULT_ORG_ID, "bob-principal")  # created again (ADR-034)
    assert store.resource_org("prompt", "cat.sch.gb_prompt") == (DEFAULT_ORG_ID, "bob-principal")
    store.reown_resource("prompt", "cat.sch.gb_prompt", org.org_id, alice.principal_id)
    assert store.resource_org("prompt", "never.assigned.prompt") == (DEFAULT_ORG_ID, None)

    expires = store.clock() + timedelta(hours=8)
    store.create_session("h" * 64, alice.principal_id, org.org_id, "oidc", expires)
    session = store.get_session("h" * 64)
    assert session.valid(store.clock()) and session.active_org_id == "group-benefits"
    store.set_principal_active(alice.principal_id, False)  # disabling ends the session
    assert not store.get_session("h" * 64).valid(store.clock())
    assert not store.get_principal(alice.principal_id).active

    store.record_event("sign_in", alice.principal_id, org.org_id, "session", None, "allow")
    rows, count = store.audit(limit=10, org_ids=["group-benefits"])
    assert count == 1 and rows[0]["action"] == "sign_in" and "alice@" not in str(rows[0])
    # Q9: a people-import job's rows are read back by its job ID, oldest first, only for that action
    for row in (1, 2):
        store.record_event("person.import.row", alice.principal_id, org.org_id, "row", str(row), "allow", "{}", "job-9")
    store.record_event("person.import", alice.principal_id, org.org_id, "file", None, "allow", "counts", "job-9")
    found = store.audit_of_request("job-9", "person.import.row")
    assert [r["target_id"] for r in found] == ["1", "2"] and store.audit_of_request("job-x", "person.import.row") == []


def test_access_admin_rules_on_stored_bindings(pg):
    from lighthouse_poc.access import (
        Authorizer,
        BindingChangeRefused,
        PermissionDenied,
        Resource,
        RoleCatalog,
        Scope,
        SeparationOfDutiesViolation,
    )
    from lighthouse_poc.access.admin import AccessAdmin

    store = _access(pg)
    auth = Authorizer(RoleCatalog.load(), store, mode="enforce", audit=store, logger=LOG)
    admin = AccessAdmin(store, auth)
    root = store.create_principal(display_name="Root")
    assert admin.bootstrap_superadmin(root.principal_id) is not None
    assert admin.bootstrap_superadmin(store.create_principal().principal_id) is None  # only the first

    org = admin.create_org(root, "dental", "Dental")
    lead = store.create_principal(display_name="Dental lead")
    dev = store.create_principal(display_name="Dental developer")
    lead_binding = admin.grant(root, lead.principal_id, "org_admin", Scope.org(org.org_id))
    admin.grant(lead, dev.principal_id, "developer", Scope.org(org.org_id))
    with pytest.raises(BindingChangeRefused, match="last_admin"):
        admin.revoke(root, lead_binding.binding_id)
    with pytest.raises(BindingChangeRefused, match="last_admin"):
        admin.set_principal_active(root, lead.principal_id, False)
    with pytest.raises(BindingChangeRefused, match="not_grantable"):
        admin.grant(dev, store.create_principal().principal_id, "viewer", Scope.org(org.org_id))
    with pytest.raises(PermissionDenied):
        admin.create_org(lead, "not-mine", "Not mine")

    version = Resource(
        "prompt_version", "dental_prompt/2", org_id=org.org_id, author_ids=frozenset({lead.principal_id})
    )
    with pytest.raises(SeparationOfDutiesViolation):
        auth.require(lead, "prompt.version.approve", version)
    assert auth.require(
        lead,
        "prompt.version.approve",
        Resource("prompt_version", "dental_prompt/3", org_id=org.org_id, author_ids=frozenset({dev.principal_id})),
    )
    admin.set_org_status(root, org.org_id, "suspended")
    with pytest.raises(PermissionDenied):
        auth.require(dev, "registry.view", store.require_org(org.org_id).as_resource())
    rows, _ = store.audit(limit=100, org_ids=[org.org_id])
    outcomes = {(r["action"], r["outcome"]) for r in rows}
    assert ("grant", "allow") in outcomes and ("revoke", "deny") in outcomes
    assert ("prompt.version.approve", "deny") in outcomes and ("org.manage", "allow") in outcomes


def test_dev_sign_in_round_trip_on_stored_sessions(pg):
    """AC3: dev persona -> principal, group roles, hashed session, org switch, sign-out (real tables)."""
    from lighthouse_poc.access import Authorizer, RoleCatalog
    from lighthouse_poc.access.providers import DevDirectory, DevPersonaProvider
    from lighthouse_poc.access.runtime import AccessRuntime
    from lighthouse_poc.access.admin import AccessAdmin
    from lighthouse_poc.access.signin import SignInService, hash_token
    from tests.access_people import in_second_org

    engine, _, _ = pg
    store = _access(pg)
    auth = Authorizer(RoleCatalog.load(), store, mode="audit", audit=store, logger=LOG)
    provider = DevPersonaProvider(DevDirectory.load())
    runtime = AccessRuntime(
        auth.mode,
        auth.catalog,
        auth,
        provider,
        store,
        SignInService(store, auth),
        AccessAdmin(store, auth),
        provider.directory,
        provider.directory.issuer,
    )
    runtime.ensure_directory()
    runtime._seeded = False
    runtime.ensure_directory()  # idempotent
    token, ctx = runtime.signin.sign_in(provider.identify("gb-developer"))
    if not any(b.scope.id == "agenticplatform" for b in store.bindings_for(ctx.principal.principal_id)):
        in_second_org(store, ctx.principal.principal_id)  # a second org, as before UM2 (kept)
    ctx = runtime.signin.resolve(token)
    assert {o.org_id for o in ctx.orgs} >= {"agenticplatform", "group-benefits"}
    stored = _rows(
        engine,
        f"SELECT session_hash FROM {store.q.mkt}.auth_session WHERE principal_id = :p",
        {"p": ctx.principal.principal_id},
    )
    assert [r["session_hash"] for r in stored] == [hash_token(token)] and token not in str(stored)
    again = runtime.signin.resolve(token)
    assert again.principal.principal_id == ctx.principal.principal_id
    switched = runtime.signin.switch_org(again, "group-benefits")
    assert runtime.signin.resolve(token).org_id == switched.org_id == "group-benefits"
    assert "prompt.edit" in runtime.signin.me(switched, "audit")["permissions"]["own"]
    _, second = runtime.signin.sign_in(provider.identify("gb-developer"))
    assert second.principal.principal_id == ctx.principal.principal_id  # same issuer + subject
    runtime.signin.sign_out(token)
    assert runtime.signin.resolve(token) is None
    assert [p.principal_id for p in store.find_by_email("GB.Developer@corp.example")] == [ctx.principal.principal_id]
    store.assign_resource("prompt", "lh.claims.dental_triage", "group-benefits", ctx.principal.principal_id)
    assert store.resource_map("prompt")["lh.claims.dental_triage"] == ("group-benefits", ctx.principal.principal_id)


def test_usage_is_attributed_and_charged_per_org(pg):
    """AC9: calls carry their org; usage views and chargeback filter by it (Postgres dialect)."""
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.observability import EventWriter, ModelInvocation
    from lighthouse_poc.platform.queries import PlatformQueries

    engine, names, _ = pg
    now = datetime.now(timezone.utc)
    EventWriter(names, LOG, PostgresDialect()).write(
        engine,
        invocations=[
            ModelInvocation(
                event_id="org-gb-1",
                status="ok",
                purpose="app",
                model_key="small",
                model_service="svc",
                event_time=now,
                input_tokens=10,
                output_tokens=5,
                org_id="group-benefits",
                principal_id="p-gb",
            ),
            ModelInvocation(
                event_id="org-ap-1",
                status="ok",
                purpose="app",
                model_key="small",
                model_service="svc",
                event_time=now,
                input_tokens=10,
                output_tokens=5,
                org_id="agenticplatform",
            ),
        ],
    )
    q = PlatformQueries(
        obs=f"{names.catalog}.{names.observability}",
        mkt=f"{names.catalog}.{names.marketplace}",
        dialect=PostgresDialect(),
    )
    gb = {
        r["event_id"]
        for r in _rows(engine, f"SELECT event_id FROM {q.obs}.v_model_call_cost WHERE {q.org_events('group-benefits')}")
    }
    ap = {
        r["event_id"]
        for r in _rows(
            engine, f"SELECT event_id FROM {q.obs}.v_model_call_cost WHERE {q.org_events('agenticplatform')}"
        )
    }
    assert "org-gb-1" in gb and "org-ap-1" not in gb
    assert "org-ap-1" in ap and "org-gb-1" not in ap
    charged = {r["org_id"]: r for r in _rows(engine, q.org_chargeback(30))}
    assert charged["group-benefits"]["calls"] >= 1 and charged["agenticplatform"]["calls"] >= 1
    assert [r["org_id"] for r in _rows(engine, q.org_chargeback(30, "group-benefits"))] == ["group-benefits"]
    recent_gb = _rows(engine, q.usage_recent(500, "group-benefits"))
    assert 1 <= len(recent_gb) < len(_rows(engine, q.usage_recent(500)))


def test_stored_model_names_lose_the_prefix_and_get_it_back(pg):
    """0017: rows written before the rename keep their prices, costs and runs under the new name."""
    from sqlalchemy import text

    engine, names, migrator = pg
    migrator.upgrade("head")
    mkt, obs = names.marketplace, names.observability
    migrator.downgrade("0016_agent_marketplace")
    with engine.connect() as c:
        c.execute(
            text(
                f"INSERT INTO {obs}.eval_run (run_id, model_key, judge_model_key) VALUES "
                "('x22', 'claims-small', 'claims-judge'), ('x22-other', 'claims-archive', 'mock')"
            )
        )
    assert {
        r["model_key"] for r in _rows(engine, f"SELECT model_key FROM {mkt}.agent_version WHERE model_key IS NOT NULL")
    } <= {"claims-small", "claims-medium"}
    migrator.upgrade("head")
    read = lambda: _rows(
        engine, f"SELECT model_key, judge_model_key FROM {obs}.eval_run WHERE run_id LIKE 'x22%' ORDER BY run_id"
    )
    assert read() == [
        {"model_key": "small", "judge_model_key": "judge"},
        {"model_key": "claims-archive", "judge_model_key": "mock"},
    ]  # not one of our names: untouched
    assert not [
        r for r in _rows(engine, f"SELECT judge_model_key AS k FROM {mkt}.agent_version") if "claims-" in (r["k"] or "")
    ]
    with engine.connect() as c:
        c.execute(text(f"DELETE FROM {obs}.eval_run WHERE run_id LIKE 'x22%'"))


def test_studio_agents_get_their_shared_use_case(pg):
    """0018: both agents move to use_case_studio; a use case somebody chose in the app stays."""
    from sqlalchemy import text

    engine, names, migrator = pg
    migrator.upgrade("head")
    read = lambda: {
        r["agent_id"]: r["use_case_id"]
        for r in _rows(
            engine, f"SELECT agent_id, use_case_id FROM {names.marketplace}.agent WHERE agent_id LIKE 'studio_%'"
        )
    }
    assert read() == {"studio_scorers": "use_case_studio", "studio_records": "use_case_studio"}
    migrator.downgrade("0017_model_names")
    assert read() == {"studio_scorers": "studio_scorer_draft", "studio_records": "studio_dataset_draft"}
    with engine.begin() as c:
        c.execute(
            text(f"UPDATE {names.marketplace}.agent SET use_case_id = 'own_choice' WHERE agent_id = 'studio_records'")
        )
    migrator.upgrade("head")
    assert read() == {"studio_scorers": "use_case_studio", "studio_records": "own_choice"}
    with engine.begin() as c:
        c.execute(
            text(
                f"UPDATE {names.marketplace}.agent SET use_case_id = 'use_case_studio' WHERE agent_id = 'studio_records'"
            )
        )


def test_marketplace_agents_sync_and_downgrade(pg):
    """0016 writes the configured agents; sync updates an agent row to its configuration and adds a new
    version without rewriting the old one; the downgrade removes only the seeded marketplace rows."""
    from dataclasses import replace

    from lighthouse_poc.platform.agent_registry import AgentRegistrySync, marketplace_agents
    from lighthouse_poc.platform.dialect import PostgresDialect

    engine, names, migrator = pg
    migrator.upgrade("head")
    mkt = names.marketplace
    triage = next(e for e in marketplace_agents() if e.agent_id == "claim_intake_triage")
    sync = AgentRegistrySync(mkt, LOG, PostgresDialect())
    assert sync.sync(engine, (triage,)) == {
        "updated": 0,
        "agent_inserted": 0,
        "agent_version_inserted": 0,
        "agent_tool_inserted": 0,
    }  # already as configured
    assert sync.missing(engine, marketplace_agents()) == ()  # `sync --new-only`
    assert [e.agent_id for e in sync.missing(engine, (triage, replace(triage, agent_id="new_one")))] == ["new_one"]
    v2 = replace(
        triage,
        display_name="Claim Intake Triage: v2",
        current_version=2,
        version=replace(triage.version, version=2, model_key="medium"),
    )
    counts = sync.sync(engine, (v2,))
    assert counts["updated"] == 1 and counts["agent_version_inserted"] == 1 and counts["agent_tool_inserted"] == 2
    rows = _rows(
        engine,
        f"SELECT version, model_key FROM {mkt}.agent_version WHERE agent_id = 'claim_intake_triage' ORDER BY version",
    )
    assert rows == [{"version": 1, "model_key": "small"}, {"version": 2, "model_key": "medium"}]
    assert _rows(
        engine, f"SELECT display_name FROM {mkt}.agent WHERE agent_id = 'claim_intake_triage' AND is_current = TRUE"
    ) == [{"display_name": "Claim Intake Triage: v2"}]  # ':' kept as text
    history = _rows(
        engine,
        f"SELECT display_name, is_current, valid_to FROM {mkt}.agent "
        "WHERE agent_id = 'claim_intake_triage' ORDER BY valid_from",
    )
    assert [(r["display_name"], r["is_current"], r["valid_to"] is None) for r in history] == [
        ("Claim Intake Triage", False, False),
        ("Claim Intake Triage: v2", True, True),
    ]  # SCD2 (ADR-037)
    migrator.downgrade("0015_eval_config")
    left = _rows(engine, f"SELECT agent_id FROM {mkt}.agent")
    assert left == [{"agent_id": "claims_copilot"}]
    assert _rows(engine, f"SELECT count(*) AS n FROM {mkt}.agent_tool WHERE agent_id <> 'claims_copilot'") == [{"n": 0}]
    migrator.upgrade("head")


def test_marketplace_agent_create_edit_retire_round_trip(pg):
    """Agent Registry Marketplace form writes (AgentWriter) on the real tables, read back by the registry."""
    from dataclasses import replace

    from sqlalchemy import text

    from lighthouse_poc.platform.agent_admin import AgentWriter, plan_update
    from lighthouse_poc.platform.agent_registry import AgentRegistry, AgentTool, AgentVersion, DEFAULT_AGENT
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.queries import PlatformQueries

    engine, names, migrator = pg
    migrator.upgrade("head")
    mkt = f"{names.catalog}.{names.marketplace}"
    writer = AgentWriter(mkt, PostgresDialect())
    queries = PlatformQueries(obs=f"{names.catalog}.{names.observability}", mkt=mkt, dialect=PostgresDialect())
    registry = AgentRegistry(lambda sql: _rows(engine, sql), queries, LOG)

    def run(statements):
        with engine.execution_options(isolation_level="READ COMMITTED").begin() as c:
            for sql in statements:
                c.execute(text(sql.replace(":", "\\:")))

    agent = replace(
        DEFAULT_AGENT,
        agent_id="agt_pgroundtrp",
        display_name="Doc checker: v1",
        is_default=False,
        agent_type="extractor",
        status="draft",
        runtime="claims-doc-service",
        interface="api",
        org_id="group-benefits",
        owner_principal_id="p-dev",
        version=AgentVersion(
            1,
            "doc_check",
            "champion",
            "small",
            "judge",
            "claim_intake_triage",
            ("Never decides a claim",),
            "draft",
            None,
            "First version.",
        ),
        tools=(AgentTool("get_claim_case", "Case file", "Reads one case.", "managed_mcp", "uc_functions", 1),),
    )
    run(writer.create(agent, "p-dev"))
    read = registry.get("agt_pgroundtrp")
    assert (read.display_name, read.org_id, read.owner_principal_id, read.version.model_key) == (
        "Doc checker: v1",
        "group-benefits",
        "p-dev",
        "small",
    )
    assert [t.tool_name for t in read.tools] == ["get_claim_case"]

    renamed = replace(read, display_name="Doc checker", status="paused")
    run(writer.update(renamed, plan_update(read, renamed, [1]), "p-dev"))
    v2 = replace(renamed, current_version=2, version=replace(renamed.version, version=2, model_key="medium"), tools=())
    assert plan_update(renamed, v2, [1]) is True
    run(writer.update(v2, True, "p-dev"))
    read = registry.get("agt_pgroundtrp")
    assert (read.display_name, read.status, read.current_version, read.version.model_key, read.tools) == (
        "Doc checker",
        "paused",
        2,
        "medium",
        (),
    )
    assert _rows(engine, queries.agent_version_numbers("agt_pgroundtrp")) == [{"version": 1}, {"version": 2}]

    run(writer.retire("agt_pgroundtrp", "p-admin"))
    read = registry.get("agt_pgroundtrp")
    assert read.status == "retired" and read.retired and read.retired_by == "p-admin" and read.retired_at
    run(writer.retire("agt_pgroundtrp", "p-admin"))  # retired is final: a second retire changes nothing
    rows = _rows(
        engine,
        f"SELECT status, is_active, is_current, valid_to, retired_at FROM {mkt}.agent "
        "WHERE agent_id = 'agt_pgroundtrp' ORDER BY valid_from",
    )
    assert [r["status"] for r in rows] == ["draft", "paused", "paused", "retired"]  # create, rename, v2, retire
    assert [r["is_current"] for r in rows] == [False, False, False, True]
    assert all(r["valid_to"] is not None for r in rows[:-1]) and rows[-1]["valid_to"] is None
    assert rows[-1]["is_active"] is False and rows[-1]["retired_at"] is not None and rows[0]["is_active"] is True
    assert _rows(engine, queries.agent_version_numbers("agt_pgroundtrp")) == [{"version": 1}, {"version": 2}]  # kept


def test_shares_are_found_by_person_and_organization_and_kept_after_they_end(pg):
    """0033: resource_share (ADR-043)."""
    engine, names, migrator = pg
    migrator.upgrade("head")
    store, name = _access(pg), "lh.claims.shared_one"
    person = store.add_share("prompt", name, "agenticplatform", "person", "p-1", "edit", False, "p-owner")
    store.add_share("prompt", name, "agenticplatform", "org", "agenticplatform", "view", False, "p-owner")
    outside = store.add_share("prompt", name, "agenticplatform", "person", "p-2", "view", True, "p-owner")
    assert {(s.grantee_type, s.access) for s in store.shares_for("prompt", "p-1", ["agenticplatform"])} >= {
        ("person", "edit"),
        ("org", "view"),
    }
    assert [(s.share_id, s.outside, s.org_id) for s in store.shares_for("prompt", "p-2", [])] == [
        (outside.share_id, True, "agenticplatform")
    ]
    assert [s.share_id for s in store.shares_of("prompt", name)][0] == person.share_id
    store.revoke_share(person.share_id, "p-owner")
    assert len(store.shares_of("prompt", name)) == 2 and store.shares_for("prompt", "p-1", []) == []
    kept = _rows(
        engine,
        f"SELECT revoked_by FROM {names.catalog}.{names.marketplace}.resource_share WHERE share_id = '{person.share_id}'",
    )
    assert kept == [{"revoked_by": "p-owner"}]
    migrator.downgrade("0032_prompt_scorer_studio")
    migrator.upgrade("head")


def test_organization_names_are_unique_by_name_key_and_two_renames_race_to_one_winner(pg):
    """0034: name_key backfilled, unique index on Postgres (UM1, UM-D4)."""
    from concurrent.futures import ThreadPoolExecutor

    from sqlalchemy import exc as sa_exc

    from lighthouse_poc.access.names import OrgNameTaken

    engine, names, migrator = pg
    migrator.upgrade("head")
    store = _access(pg)
    base = f"{names.catalog}.{names.marketplace}"
    assert _rows(engine, f"SELECT name_key FROM {base}.organization WHERE org_id = 'agenticplatform'") == [
        {"name_key": "platform team"}
    ]
    store.create_org("um1-one", "Um1 One", "p-admin")
    store.create_org("um1-two", "Um1 Two", "p-admin")
    with pytest.raises(OrgNameTaken):
        store.create_org("um1-three", "  UM1   one ", "p-admin")
    with pytest.raises(sa_exc.DBAPIError):  # the index itself, below the service check
        _rows(
            engine,
            f"INSERT INTO {base}.organization (org_id, slug, name, name_key, status, created_by, created_at) "
            "VALUES ('um1-raw', 'um1-raw', 'x', 'um1 one', 'active', 'p', now())",
        )

    def rename(target):
        try:
            _access(pg).rename_org(target, "Um1 Race")
            return "won"
        except OrgNameTaken:
            return "taken"

    with ThreadPoolExecutor(2) as pool:
        outcomes = sorted(pool.map(rename, ["um1-one", "um1-two"]))
    assert outcomes == ["taken", "won"]
    assert _rows(engine, f"SELECT count(*) AS n FROM {base}.organization WHERE name_key = 'um1 race'") == [{"n": 1}]
    migrator.downgrade("0033_resource_share")
    migrator.upgrade("head")


def test_people_revision_fills_keys_statuses_and_homes_and_two_adds_race_to_one_person(pg):
    """0035 (UM2): email_key backfilled (a shared address left empty), disabled -> suspended, a home for every person
    (Platform Team when they have a role there, else their oldest role's org); unique index; the people store."""
    from concurrent.futures import ThreadPoolExecutor

    from sqlalchemy import exc as sa_exc
    from sqlalchemy import text

    from lighthouse_poc.access import Authorizer, RoleCatalog, Scope
    from lighthouse_poc.access.admin import AccessAdmin
    from lighthouse_poc.access.people import EmailTaken

    engine, names, migrator = pg
    mkt = f"{names.catalog}.{names.marketplace}"
    migrator.upgrade("head")
    store = _access(pg)
    if store.get_org("um2-gb") is None:
        store.create_org("um2-gb", "Um2 Benefits", "p-admin")
    migrator.downgrade("0034_org_name_key")
    with engine.begin() as c:  # people as the code before UM2 wrote them
        c.execute(text(f"DELETE FROM {mkt}.principal WHERE principal_id LIKE 'um2-%'"))
        c.execute(text(f"DELETE FROM {mkt}.role_binding WHERE principal_id LIKE 'um2-%'"))
        for pid, email, status in (
            ("um2-a", "Um2.A@Example.com", "active"),
            ("um2-b", "um2.b@example.com", "disabled"),
            ("um2-c", "shared@example.com", "active"),
            ("um2-d", " SHARED@example.com", "active"),
        ):
            c.execute(
                text(
                    f"INSERT INTO {mkt}.principal (principal_id, kind, email, display_name, status, created_at) "
                    "VALUES (:p, 'user', :e, 'Made Up', :s, now())"
                ),
                {"p": pid, "e": email, "s": status},
            )
        for bid, pid, org, at in (
            ("um2-b1", "um2-a", "um2-gb", "2026-01-01"),
            ("um2-b2", "um2-a", "agenticplatform", "2026-02-01"),
            ("um2-b3", "um2-b", "um2-gb", "2026-01-01"),
        ):
            c.execute(
                text(
                    f"INSERT INTO {mkt}.role_binding (binding_id, principal_id, role, scope_type, scope_id, source, "
                    "granted_by, granted_at) VALUES (:b, :p, 'viewer', 'org', :o, 'manual', 'x', CAST(:t AS timestamp))"
                ),
                {"b": bid, "p": pid, "o": org, "t": at},
            )
    migrator.upgrade("head")
    rows = {
        r["principal_id"]: r
        for r in _rows(
            engine,
            f"SELECT principal_id, email_key, status, home_org_id FROM {mkt}.principal WHERE principal_id LIKE 'um2-%'",
        )
    }
    assert rows["um2-a"]["email_key"] == "um2.a@example.com" and rows["um2-a"]["home_org_id"] == "agenticplatform"
    assert rows["um2-b"]["status"] == "suspended" and rows["um2-b"]["home_org_id"] == "um2-gb"
    assert rows["um2-c"]["email_key"] is None and rows["um2-d"]["email_key"] is None  # shared: reported, not merged
    with pytest.raises(sa_exc.DBAPIError):  # the index itself, below the service check
        _rows(
            engine,
            f"INSERT INTO {mkt}.principal (principal_id, kind, email_key, status, created_at) "
            "VALUES ('um2-raw', 'user', 'um2.a@example.com', 'invited', now())",
        )
    store = _access(pg)
    assert [p.principal_id for p in store.find_by_email_key("um2.a@example.com")] == ["um2-a"]

    def add(_):
        try:
            _access(pg).create_principal(
                email="race@example.com",
                display_name="Made Up",
                status="invited",
                email_key="race@example.com",
                home_org_id="um2-gb",
            )
            return "added"
        except EmailTaken:
            return "taken"

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(add, range(2))) == ["added", "taken"]
    root = store.create_principal(display_name="Root")
    auth = Authorizer(RoleCatalog.load(), store, mode="enforce", audit=store, logger=LOG)
    admin = AccessAdmin(store, auth)
    store.add_binding(root.principal_id, "superadmin", Scope.platform(), "test")
    root = store.get_principal(root.principal_id)
    added = (
        admin.add_person(root, "um2-gb", "um2.new@example.com", "Made Up", ["org_admin"])
        if not admin.has_active_org_admin("um2-gb")
        else None
    )
    if added:
        assert added.outcome == "invited" and store.get_principal(added.principal.principal_id).status == "invited"
    people, total = store.people("um2-gb", limit=10, q="made")
    assert total >= 2 and all(p.principal_id for p, _ in people)
    assert store.people_by_status("um2-gb").get("suspended", 0) >= 1
    with engine.begin() as c:
        c.execute(
            text(
                f"DELETE FROM {mkt}.principal WHERE principal_id LIKE 'um2-%' OR email_key IN "
                "('race@example.com', 'um2.new@example.com')"
            )
        )
    migrator.downgrade("0034_org_name_key")
    migrator.upgrade("head")


def test_a_person_moves_to_another_organization_on_stored_rows(pg):
    """UM4: the move on the SQL store: roles, home, prompt owner, shares and sessions, and the undo when a step fails."""
    import uuid
    from datetime import timedelta

    from lighthouse_poc.access import Authorizer, RoleCatalog, Scope
    from lighthouse_poc.access.admin import AccessAdmin

    migrator = pg[2]
    migrator.upgrade("head")
    store = _access(pg)
    tag = uuid.uuid4().hex[:8]
    digits = "".join(str(int(c, 16) % 10) for c in tag)
    old = store.create_org(f"um4-a-{tag}", f"Um4 Old {digits}", "test").org_id
    new = store.create_org(f"um4-b-{tag}", f"Um4 New {digits}", "test").org_id
    root = store.create_principal(display_name="Root", status="active")
    store.add_binding(root.principal_id, "superadmin", Scope.platform(), "test")
    lead = store.create_principal(display_name="Made Up Lead", status="active", home_org_id=old)
    store.add_binding(lead.principal_id, "org_admin", Scope.org(old), "test")
    dev = store.create_principal(display_name="Made Up Dev", status="active", home_org_id=old)
    store.add_binding(dev.principal_id, "developer", Scope.org(old), "test")
    prompt = f"main.lh.um4_{tag}"
    store.assign_resource("prompt", prompt, old, dev.principal_id)
    store.assign_resource("prompt", f"{prompt}_other", old, lead.principal_id)
    store.assign_resource("dataset", f"{prompt}_cases", old, dev.principal_id)
    share = store.add_share(
        "prompt", f"{prompt}_other", old, "person", dev.principal_id, "view", False, lead.principal_id
    )
    store.create_session(f"um4-{tag}", dev.principal_id, old, "dev", store.clock() + timedelta(hours=1))
    admin = AccessAdmin(store, Authorizer(RoleCatalog.load(), store, mode="enforce", audit=store, logger=LOG))
    actor = store.get_principal(root.principal_id)

    real = store.reown_resource
    store.reown_resource = lambda *a: (_ for _ in ()).throw(RuntimeError("the warehouse went away"))
    with pytest.raises(RuntimeError):
        admin.move_person(actor, dev.principal_id, new, ["developer"], lead.principal_id, "Team change", old)
    store.reown_resource = real
    held = {(b.role, b.scope.id) for b in store.bindings_for(dev.principal_id) if b.revoked_at is None}
    assert held == {("developer", old)} and store.get_principal(dev.principal_id).home_org_id == old

    admin.move_person(actor, dev.principal_id, new, ["developer", "reviewer"], lead.principal_id, "Team change", old)
    held = {(b.role, b.scope.id) for b in store.bindings_for(dev.principal_id) if b.revoked_at is None}
    assert held == {("developer", new), ("reviewer", new)} and store.get_principal(dev.principal_id).home_org_id == new
    assert store.resource_org("prompt", prompt) == (old, lead.principal_id)
    assert store.resource_org("dataset", f"{prompt}_cases") == (old, lead.principal_id)
    assert all(s.share_id != share.share_id for s in store.shares_of("prompt", f"{prompt}_other"))
    assert store.open_sessions(dev.principal_id) == 0
    assert store.move_home_org(dev.principal_id, old, old) is False  # a stale second move claims nothing
    assert store.get_principal(dev.principal_id).home_org_id == new


def test_prompt_main_row_keeps_scd2_history_when_moved_and_retired(pg):
    """org_resource is the prompt's main row (ADR-037): ownership changes and retiring add versions, none is lost."""
    engine, names, migrator = pg
    migrator.upgrade("head")
    store = _access(pg)
    name = "lh.claims.retire_me"
    store.assign_resource("prompt", name, "agenticplatform", "p-dev")
    store.move_resource("prompt", name, "group-benefits")
    assert store.resource_org("prompt", name) == ("group-benefits", None)
    store.retire_resource("prompt", name, "p-admin")
    store.retire_resource("prompt", name, "p-admin")  # final: nothing changes the second time
    assert store.resource_status("prompt", name)["status"] == "retired"
    assert store.resource_status("prompt", name)["retired_by"] == "p-admin"
    assert store.resource_map("prompt")[name] == ("group-benefits", None)  # still visible to its organization
    rows = _rows(
        engine,
        f"SELECT org_id, status, is_active, is_current FROM {names.catalog}.{names.marketplace}.org_resource "
        f"WHERE resource_name = '{name}' ORDER BY valid_from",
    )
    assert [(r["org_id"], r["status"], r["is_active"], r["is_current"]) for r in rows] == [
        ("agenticplatform", "active", True, False),
        ("group-benefits", "active", True, False),
        ("group-benefits", "retired", False, True),
    ]
    store.retire_resource("prompt", "lh.claims.never_assigned", None)  # unassigned: recorded all the same
    assert store.resource_status("prompt", "lh.claims.never_assigned")["status"] == "retired"


def test_prompt_release_hands_over_on_publish_and_ends_with_the_agent(pg):
    """prompt_release (0020, ADR-038): current and previous per agent and prompt, SCD2, created by the migration."""
    from datetime import datetime, timezone

    from sqlalchemy import text

    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.prompt_release import PromptReleaseWriter, Release
    from lighthouse_poc.platform.queries import PlatformQueries

    engine, names, migrator = pg
    migrator.upgrade("head")
    mkt = f"{names.catalog}.{names.marketplace}"
    with engine.begin() as c:
        c.execute(
            text(
                f"INSERT INTO {mkt}.release_decision (decision_id, use_case_id, prompt_name, prompt_version, decision, "
                "reviewer, decided_at, model_key) VALUES ('d-2', 'intake', 'lh.p', '2', 'approved', 'r', now(), 'qwen35-122b')"
            )
        )
    writer = PromptReleaseWriter(f"{mkt}.prompt_release", PostgresDialect(), decisions=f"{mkt}.release_decision")

    def run(statements):
        with engine.execution_options(isolation_level="READ COMMITTED").begin() as c:
            for sql in statements:
                c.execute(text(sql.replace(":", "\\:")))

    def release(version, decision=None, model=None):
        return Release(
            "agt_x",
            "lh.p",
            version,
            f"Text {version}: {{{{case}}}}",
            model,
            decision,
            datetime(2026, 12, 17, tzinfo=timezone.utc),
        )

    current = lambda: _rows(
        engine,
        f"SELECT slot, prompt_version, model_key, release_decision_id, is_active FROM {mkt}.prompt_release "
        "WHERE is_current = TRUE ORDER BY slot",
    )
    run(writer.release(release("1", model="gpt-oss-20b"), "p-dev"))
    assert current() == [
        {
            "slot": "current",
            "prompt_version": "1",
            "model_key": "gpt-oss-20b",
            "release_decision_id": None,
            "is_active": True,
        }
    ]
    run(writer.release(release("1", model="gpt-oss-20b"), "p-dev"))  # the same version again: no change
    run(writer.release(release("2", decision="d-2"), "p-dev"))  # model read from the decision
    assert current() == [
        {
            "slot": "current",
            "prompt_version": "2",
            "model_key": "qwen35-122b",
            "release_decision_id": "d-2",
            "is_active": True,
        },
        {
            "slot": "previous",
            "prompt_version": "1",
            "model_key": "gpt-oss-20b",
            "release_decision_id": None,
            "is_active": True,
        },
    ]
    assert (
        _rows(engine, f"SELECT count(*) AS n FROM {mkt}.prompt_release")[0]["n"] == 3
    )  # v1 current, v2 current, v1 previous
    model_releases = lambda key: _rows(engine, PlatformQueries("o.o", mkt, PostgresDialect()).model_releases(key))
    assert model_releases("qwen35-122b") == [{"agent_id": "agt_x", "prompt_name": "lh.p", "prompt_version": "2"}]
    assert model_releases("gpt-oss-20b") == []  # only the version the agent runs now (MM2)
    run(writer.retire("p-admin", agent_id="agt_x"))
    assert model_releases("qwen35-122b") == []  # ended with the agent
    rows = current()
    assert [r["is_active"] for r in rows] == [False, False] and len(rows) == 2  # history kept, nothing deleted
    assert _rows(engine, f"SELECT count(*) AS n FROM {mkt}.prompt_release")[0]["n"] == 5
    migrator.downgrade("0019_retire_scd2")
    assert not _rows(
        engine,
        "SELECT 1 FROM information_schema.tables WHERE table_name = 'prompt_release' "
        f"AND table_schema = '{names.marketplace}'",
    )
    migrator.upgrade("head")


def test_use_case_changes_and_retirement_keep_scd2_history(pg):
    """use_case is SCD2 since 0021 (ADR-037): a settings change and a retirement add versions; readers see one."""
    from datetime import datetime, timezone

    from sqlalchemy import text

    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.queries import PlatformQueries
    from lighthouse_poc.platform.scd2 import new_row, retire_values

    engine, names, migrator = pg
    migrator.upgrade("head")
    mkt = f"{names.catalog}.{names.marketplace}"
    q = PlatformQueries(obs=f"{names.catalog}.{names.observability}", mkt=mkt, dialect=PostgresDialect())

    def run(*statements):
        with engine.begin() as c:
            for sql in statements:
                c.execute(text(sql.replace(":", "\\:")))

    at = datetime.now(timezone.utc)
    run(
        q.insert_row(
            "use_case",
            {
                "use_case_id": "dental_letters",
                "name": "dental_letters",
                "experiment_id": "42",
                "managed": True,
                "org_id": "group-benefits",
                "status": "active",
                "created_at": at,
                "updated_at": at,
                "output_fields": '["a"]',
                **new_row(at, "active"),
            },
        )
    )
    run(*q.update_use_case("dental_letters", {"output_fields": '["a", "b"]'}))
    run(
        *q.update_use_case(
            "dental_letters", retire_values("p-admin", datetime.now(timezone.utc)), only_if="status <> 'retired'"
        )
    )
    run(
        *q.update_use_case(
            "dental_letters", retire_values("p-admin", datetime.now(timezone.utc)), only_if="status <> 'retired'"
        )
    )
    state = next(r for r in _rows(engine, q.use_case_states()) if r["use_case_id"] == "dental_letters")
    assert (state["status"], state["is_active"], state["retired_by"]) == ("retired", False, "p-admin") and state[
        "retired_at"
    ]
    history = _rows(
        engine,
        f"SELECT status, output_fields, is_current FROM {mkt}.use_case "
        "WHERE use_case_id = 'dental_letters' ORDER BY valid_from",
    )
    assert [(r["status"], r["output_fields"], r["is_current"]) for r in history] == [
        ("active", '["a"]', False),
        ("active", '["a", "b"]', False),
        ("retired", '["a", "b"]', True),
    ]
    assert [r["use_case_id"] for r in _rows(engine, q.linked_use_cases())].count(
        "dental_letters"
    ) == 1  # one current row


def test_gateway_agent_rows_follow_the_gateway(pg):
    """gateway_agent (0022, ADR-039): written in place through the real statements, and forgotten on retirement."""
    from sqlalchemy import text

    from lighthouse_poc.platform.agent_registry import DEFAULT_AGENT
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.gateway_agents import GatewayAgents
    from tests.test_gateway_agents import FakeKong, _admin

    engine, names, migrator = pg
    migrator.upgrade("head")
    table = f"{names.catalog}.{names.marketplace}.gateway_agent"

    def execute(statements):
        with engine.execution_options(isolation_level="READ COMMITTED").begin() as c:
            for sql in statements:
                c.execute(text(sql.replace(":", "\\:")))

    agents, kong = [DEFAULT_AGENT], FakeKong()
    service = GatewayAgents(
        _admin(kong),
        lambda: (agents, {"source": "registry"}),
        lambda sql: _rows(engine, sql),
        execute,
        lambda: table,
        PostgresDialect,
        LOG,
    )
    service.check()
    service.issue_key(DEFAULT_AGENT, "p-dev")
    row = _rows(engine, f"SELECT * FROM {table}")[0]
    assert (row["sync_status"], row["key_created_by"]) == ("in_sync", "p-dev") and row["key_ref"] in kong.keys
    service.check()
    assert _rows(engine, f"SELECT * FROM {table}")[0] == row  # nothing changed: nothing written
    kong.keys.clear()
    service.check()
    assert service.status_of(agents)[0]["key"] == "lost"
    service.agent_retired(DEFAULT_AGENT.agent_id)
    assert _rows(engine, f"SELECT * FROM {table}") == []


def test_kong_log_reaches_the_cost_view_once(pg, tmp_path):
    """B3 (0023): an outside agent's call appears with agent, prompt and use case; the app's own call is not doubled."""
    import json

    from sqlalchemy import text

    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.kong_usage import KongLogUsage
    from lighthouse_poc.platform.queries import PlatformQueries
    from tests.test_kong_usage import call

    engine, names, migrator = pg
    migrator.upgrade("head")
    obs = f"{names.catalog}.{names.observability}"
    now = int(datetime.now(timezone.utc).timestamp() * 1000)
    with engine.begin() as c:
        c.execute(text(f"DELETE FROM {obs}.gateway_usage"))
        c.execute(
            text(
                f"INSERT INTO {obs}.model_invocation (event_id, event_time, environment, use_case_id, purpose, model_key, "
                "status, latency_ms, input_tokens, output_tokens, prompt_name) VALUES ('e-kong', now(), 'local', 'u', 'app', "
                "'small', 'ok', 9, 1, 1, 'mine')"
            )
        )
    own = call(
        2,
        tags=["lighthouse"],
        username="lighthouse-local-dev",
        headers={"x-lighthouse-tags": '{"lh_event_id": "e-kong"}'},
    )
    lines = [
        call(1, headers={"x-nebula-prompt": "intake\x00@3"}),
        call(3, headers={"x-nebula-prompt": "it's:x@3"}),
        call(4, headers={"x-nebula-prompt": "intake@3"}),
        own,
    ]
    for i, line in enumerate(lines):
        line["started_at"] = now - 5000 + i
    path = tmp_path / "calls.jsonl"
    path.write_text("\n".join([json.dumps(x) for x in lines] + ["{broken", ""]))
    for _ in range(2):  # a restart reads the whole file again
        result = KongLogUsage(names, LOG, 48, str(path)).sync(engine)
    assert result.status == "synced" and result.rows == 0
    assert _rows(engine, f"SELECT count(*) AS n FROM {obs}.gateway_usage")[0]["n"] == 4
    seen = _rows(
        engine,
        f"SELECT prompt_name, prompt_version, use_case_id, gateway_confirmed, app_recorded, input_tokens "
        f"FROM {obs}.v_model_call_cost WHERE agent_id = 'claims_copilot' AND prompt_name IS NOT NULL",
    )
    assert seen == [
        {
            "prompt_name": "intake",
            "prompt_version": "3",
            "use_case_id": "claims_copilot",
            "gateway_confirmed": True,
            "app_recorded": False,
            "input_tokens": 301,
        }
    ]
    mine = _rows(
        engine,
        f"SELECT prompt_name, gateway_confirmed, app_recorded, input_tokens FROM {obs}.v_model_call_cost "
        "WHERE event_id = 'e-kong'",
    )
    assert mine == [{"prompt_name": "mine", "gateway_confirmed": True, "app_recorded": True, "input_tokens": 301}]
    queries = PlatformQueries(obs=obs, mkt=f"{names.catalog}.{names.marketplace}", dialect=PostgresDialect())
    usage = _rows(engine, queries.gateway_agent_usage())
    assert [(u["agent_id"], u["calls"], u["errors"], u["prompt_name"]) for u in usage] == [
        ("claims_copilot", 3, 0, "intake")
    ]
    _rows(engine, queries.published_prompts())  # AG3: the columns it compares with exist


def test_model_changes_are_kept_and_the_newest_counts(pg):
    """gateway_model and allowed_models (0024, AG4) through the real statements."""
    from datetime import timedelta

    from sqlalchemy import text

    from lighthouse_poc.platform.agent_registry import DEFAULT_AGENT
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.gateway_agents import GatewayAgents
    from lighthouse_poc.platform.gateway_models import GatewayAlias, GatewayModels
    from tests.test_gateway_agents import FakeKong, _admin

    engine, names, migrator = pg
    migrator.upgrade("head")

    def execute(statements):
        with engine.execution_options(isolation_level="READ COMMITTED").begin() as c:
            for sql in statements:
                c.execute(text(sql.replace(":", "\\:")))

    kong, clock = FakeKong(), [datetime(2026, 12, 17, tzinfo=timezone.utc)]

    def tick():
        clock[0] += timedelta(seconds=1)
        return clock[0]

    query = lambda sql: _rows(engine, sql)  # noqa: E731
    models = GatewayModels(
        _admin(kong),
        (GatewayAlias("small", ("small",)), GatewayAlias("medium", ("medium",))),
        ("m4", "m9"),
        query,
        execute,
        lambda: names.table("gateway_model"),
        PostgresDialect,
        LOG,
        clock=tick,
    )
    service = GatewayAgents(
        _admin(kong),
        lambda: ([DEFAULT_AGENT], {"source": "registry"}),
        query,
        execute,
        lambda: names.table("gateway_agent"),
        PostgresDialect,
        LOG,
        models=models,
    )
    assert [models.change("small", m, "p") for m in ("m9", "m4", "m9")] == ["in_sync"] * 3
    assert models.chosen()["small"]["model"] == "m9" and models.chosen()["small"]["previous_model"] == "m4"
    assert _rows(engine, f"SELECT count(*) AS n FROM {names.table('gateway_model')}")[0]["n"] == 3
    service.set_models(DEFAULT_AGENT, ["small"], "p")
    service.check()
    assert service.status_of([DEFAULT_AGENT])[0]["models"] == ["small"]
    assert kong.may_call(DEFAULT_AGENT.agent_id, "small") and not kong.may_call(DEFAULT_AGENT.agent_id, "medium")
    assert service.stop(DEFAULT_AGENT, "p-admin", "it's: too much") == "in_sync" and service.is_stopped(
        DEFAULT_AGENT.agent_id
    )
    assert service.status_of([DEFAULT_AGENT])[0]["stop_reason"] == "it's: too much"
    assert not kong.may_call(DEFAULT_AGENT.agent_id, "small") and service.check().changes == 0
    service.resume(DEFAULT_AGENT, "p-admin")  # (AG7) back to what was allowed before
    assert not service.is_stopped(DEFAULT_AGENT.agent_id) and kong.may_call(DEFAULT_AGENT.agent_id, "small")
    assert not kong.may_call(DEFAULT_AGENT.agent_id, "medium")


def test_a_model_saved_in_the_app_is_a_new_version_the_files_leave_alone(pg):
    """0029 (ADR-041): add, edit and price; the file sync keeps them, and the cost view uses the new price."""
    from dataclasses import replace

    from sqlalchemy import text

    from lighthouse_poc.config import load_profile
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.live import live_profile
    from lighthouse_poc.platform.model_admin import catalog_entries, model_from_form, prices_in_force
    from lighthouse_poc.platform.model_catalog import ModelCatalogSync, load_model_catalog
    from lighthouse_poc.platform.pricing import RateCardSync, load_rate_card

    engine, names, migrator = pg
    migrator.upgrade("head")
    mkt, d = f"{names.catalog}.{names.marketplace}", PostgresDialect()
    ModelCatalogSync(names, LOG, d).sync(engine, load_model_catalog())
    RateCardSync(names, LOG, d).sync(engine, load_rate_card())
    base = load_profile("local-postgres")
    base = replace(base, platform=replace(base.platform, catalog=names.catalog, schema_prefix=names.prefix))
    profile = live_profile(base, LOG, sql=(lambda sql: _rows(engine, sql), None))

    def save(form, key=None):
        entry, price = model_from_form(form, profile, key)
        with engine.begin() as c:
            for sql in profile.catalog.statements(entry, price, "ada@example.com"):
                c.execute(text(sql.replace(":", "\\:")))
        profile.catalog.refresh()

    new = {
        "key": "fast",
        "model_service": "vendor/it's: new",
        "task": "chat",
        "roles": ["app", "judge"],
        "status": "approved",
        "gateway_route": "fast",
        "gateway_model": "m1",
        "input_usd_per_1m": 1.5,
        "output_usd_per_1m": 3,
        "price_source": "contract",
    }
    save(new)
    save({**new, "notes": "second", "roles": ["app"], "input_usd_per_1m": 2}, "fast")
    save(
        {
            "model_service": "m",
            "task": "chat",
            "roles": ["app"],
            "status": "approved",
            "gateway_route": "other",
            "input_usd_per_1m": 9,
            "output_usd_per_1m": 9,
            "price_source": "list",
        },
        "small",
    )
    assert profile.model("fast").route == "fast" and profile.model("small").route == "other"
    assert profile.model("small").params == base.model("small").params
    for _ in range(2):  # what a deployment and every local setup run
        ModelCatalogSync(names, LOG, d).sync(engine, load_model_catalog())
        RateCardSync(names, LOG, d).sync(engine, load_rate_card())
    profile.catalog.refresh()
    models = {m.key: m for m in catalog_entries(profile)}
    assert (
        models["fast"].notes == "second" and models["fast"].roles == ("app",) and models["small"].model_service == "m"
    )
    rows = _rows(
        engine,
        f"SELECT notes, is_current, valid_to IS NULL AS open FROM {mkt}.model_catalog WHERE model_key = 'fast' ORDER BY valid_from",
    )
    assert rows == [
        {"notes": None, "is_current": False, "open": False},
        {"notes": "second", "is_current": True, "open": True},
    ]
    assert (
        prices_in_force(profile)["fast"].input_per_1m_tokens == 2
        and prices_in_force(profile)["small"].price_source == "list"
    )
    assert _rows(engine, f"SELECT count(*) AS n FROM {mkt}.model_price WHERE model_key = 'fast'") == [
        {"n": 1}
    ]  # one a day
    assert _rows(engine, f"SELECT count(*) AS n FROM {mkt}.model_price WHERE model_key = 'small'") == [{"n": 2}]
    assert _rows(
        engine, f"SELECT count(*) AS n FROM {mkt}.model_catalog WHERE is_current AND model_key = 'medium'"
    ) == [{"n": 1}]


def test_an_agent_that_stored_an_alias_gets_its_model_back(pg):
    """0029: the aliases of 0027 go away without breaking an agent that used one."""
    from sqlalchemy import text

    engine, names, migrator = pg
    mkt = f"{names.catalog}.{names.marketplace}"
    migrator.downgrade("0028_default_org_name")
    with engine.begin() as c:
        c.execute(
            text(
                f"INSERT INTO {mkt}.model_alias (model_key, alias, created_by, created_at, updated_by, updated_at, "
                "is_active, valid_from, is_current) VALUES ('medium', 'balanced', 'a', now(), 'a', now(), TRUE, now(), TRUE)"
            )
        )
        before = c.execute(
            text(f"SELECT judge_model_key FROM {mkt}.agent_version WHERE agent_id = 'claims_copilot'")
        ).scalar()
        c.execute(text(f"UPDATE {mkt}.agent_version SET model_key = 'balanced' WHERE agent_id = 'claims_copilot'"))
    migrator.upgrade("head")
    assert _rows(
        engine, f"SELECT DISTINCT model_key, judge_model_key FROM {mkt}.agent_version WHERE agent_id = 'claims_copilot'"
    ) == [{"model_key": "medium", "judge_model_key": before}]
    assert _rows(engine, f"SELECT to_regclass('{names.marketplace}.model_alias') AS t") == [{"t": None}]
    with engine.begin() as c:
        c.execute(text(f"UPDATE {mkt}.agent_version SET model_key = NULL WHERE agent_id = 'claims_copilot'"))


def test_the_default_organization_gets_its_new_name_and_a_chosen_name_stays(pg):
    """X-39: a database from before revision 0028 is renamed; IDs and a name someone chose stay."""
    engine, names, migrator = pg
    mkt = f"{names.catalog}.{names.marketplace}"
    store = _access(pg)

    def name():
        return store.get_org("agenticplatform").name

    store.rename_org("agenticplatform", "Platform Team")
    migrator.downgrade("0027_model_alias")
    assert name() == "AgenticPlatform"
    from sqlalchemy import text

    with engine.begin() as c:
        c.execute(
            text(
                f"UPDATE {mkt}.agent SET owner_team = 'AgenticPlatform' WHERE agent_id = 'claims_copilot' AND is_current"
            )
        )
    migrator.upgrade("head")
    assert name() == "Platform Team"
    assert _rows(engine, f"SELECT owner_team FROM {mkt}.agent WHERE agent_id = 'claims_copilot' AND is_current") == [
        {"owner_team": "Platform Team"}
    ]
    with engine.begin() as c:
        c.execute(
            text(
                f"UPDATE {mkt}.agent SET owner_team = 'Claims AI team' WHERE agent_id = 'claims_copilot' AND is_current"
            )
        )
    migrator.downgrade("0027_model_alias")
    with engine.begin() as c:  # at 0027 there is no name_key: the old store wrote only the name
        c.execute(text(f"UPDATE {mkt}.organization SET name = 'It''s ours' WHERE org_id = 'agenticplatform'"))
    migrator.upgrade("head")
    assert name() == "It's ours"
    store.rename_org("agenticplatform", "Platform Team")


def test_the_scorer_studio_gets_its_new_name_and_a_chosen_one_stays(pg):
    """0032: display name and description; a name an administrator chose is kept."""
    from sqlalchemy import text

    engine, names, migrator = pg
    agent = f"{names.catalog}.{names.marketplace}.agent"
    read = lambda: _rows(
        engine, f"SELECT display_name, description FROM {agent} WHERE agent_id = 'studio_scorers' AND is_current"
    )[0]
    migrator.downgrade("0030_gateway_connection")
    old = read()
    assert old["display_name"] == "Scorer Studio" and old["description"].startswith("Writes a scorer (")
    migrator.upgrade("head")
    new = read()
    assert new["display_name"] == "Prompt Scorer Studio" and new["description"].startswith("Writes a prompt scorer (")
    with engine.begin() as c:
        c.execute(text(f"UPDATE {agent} SET display_name = 'Ours' WHERE agent_id = 'studio_scorers' AND is_current"))
    migrator.downgrade("0030_gateway_connection")
    migrator.upgrade("head")
    assert read()["display_name"] == "Ours"
    with engine.begin() as c:
        c.execute(
            text(
                f"UPDATE {agent} SET display_name = 'Prompt Scorer Studio' WHERE agent_id = 'studio_scorers' AND is_current"
            )
        )


def test_job_limits_saved_in_the_app_are_read_back_and_the_table_round_trips(pg):
    """0037 (X-68, ADR-051): a superadmin's limits are written and read through the dialect; empty values go back to
    the profile; the revision downgrades and upgrades again."""
    from sqlalchemy import text

    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.job_limits import ALL, Limit, LiveJobLimits

    engine, names, migrator = pg
    migrator.upgrade("head")
    table = lambda n: f"{names.catalog}.{names.marketplace}.{n}"  # noqa: E731

    def execute(statements):
        with engine.begin() as c:
            for sql in statements:
                c.execute(text(sql.replace(":", "\\:")))

    live = LiveJobLimits(
        lambda sql: _rows(engine, sql.replace(":", "\\:")), table, PostgresDialect(), logging.getLogger("t")
    )
    assert live.refresh() == {}
    execute(live.statements("playground.run", Limit(per_person=4, queued_per_person=9), "admin-1"))
    execute(live.statements(ALL, Limit(per_org=30, max_concurrent=32), "admin-1"))
    execute(live.statements("playground.run", Limit(per_person=5, queued_per_person=9), "admin-2"))  # saved again
    assert live.refresh() == {
        "playground.run": Limit(per_person=5, queued_per_person=9),
        ALL: Limit(per_org=30, max_concurrent=32),
    }
    assert live.rows["playground.run"]["updated_by"] == "admin-2"
    execute(live.statements("playground.run", Limit(), "admin-2"))  # every value empty: back to the profile
    assert set(live.refresh()) == {ALL}

    migrator.downgrade("0035_people")
    gone = f"SELECT 1 FROM information_schema.tables WHERE table_name = 'job_limit' AND table_schema = '{names.marketplace}'"
    assert not _rows(engine, gone)
    migrator.upgrade("head")
    assert live.refresh() == {}


def test_model_notices_keep_their_history_and_the_table_round_trips(pg):
    """0038 (MM1): a notice is saved, edited twice and withdrawn through the dialect; one row is current at a time, every
    version stays, and the revision downgrades and upgrades again."""
    from datetime import date

    from sqlalchemy import text

    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.model_notices import DEPRECATED, RETIRING, ModelNotices, Notice

    engine, names, migrator = pg
    migrator.upgrade("head")
    table = lambda n: f"{names.catalog}.{names.marketplace}.{n}"  # noqa: E731

    def execute(statements):
        with engine.begin() as c:
            for sql in statements:
                c.execute(text(sql.replace(":", "\\:")))

    live = ModelNotices(
        lambda sql: _rows(engine, sql.replace(":", "\\:")), table, PostgresDialect(), logging.getLogger("t")
    )
    assert live.refresh() == {}
    first = Notice("medium", DEPRECATED, None, None, "Provider's blog, 3 December", None)
    execute(live.statements(first, "ada"))
    execute(live.statements(first, "ada"))  # run again: one more version, still one current row
    ending = Notice(
        "medium", RETIRING, date(2027, 3, 31), "alt-qwen-next", "https://provider.example/news", "it's final"
    )
    execute(live.statements(ending, "grace"))
    execute(live.statements(Notice("small", DEPRECATED), "ada"))  # another model's notice is not touched
    read = live.refresh()
    assert read["medium"].kind == RETIRING and read["medium"].cutoff_on == date(2027, 3, 31)
    assert (
        read["medium"].note == "it's final" and read["medium"].edited_by == "grace" and set(read) == {"medium", "small"}
    )

    rows = _rows(
        engine,
        f"SELECT kind, is_current, valid_to FROM {table('model_notice')} WHERE model_key = 'medium' ORDER BY valid_from",
    )
    assert [r["kind"] for r in rows] == [DEPRECATED, DEPRECATED, RETIRING]
    assert [r["is_current"] for r in rows] == [False, False, True]
    assert rows[0]["valid_to"] is not None and rows[1]["valid_to"] is not None and rows[2]["valid_to"] is None

    execute(live.withdraw_statements("medium"))
    assert set(live.refresh()) == {"small"}
    kept = _rows(
        engine,
        f"SELECT count(*) AS n, count(*) FILTER (WHERE is_current) AS now FROM {table('model_notice')} WHERE model_key = 'medium'",
    )
    assert (kept[0]["n"], kept[0]["now"]) == (3, 0)  # withdrawn: the history stays, nothing is current

    migrator.downgrade("0037_job_limit")
    gone = f"SELECT 1 FROM information_schema.tables WHERE table_name = 'model_notice' AND table_schema = '{names.marketplace}'"
    assert not _rows(engine, gone)
    migrator.upgrade("head")
    assert live.refresh() == {}


def test_a_register_file_is_imported_with_its_approvals_and_the_export_comes_back_unchanged(pg):
    """MM9 on Postgres: a council member's file writes entries and their decisions (source csv) in one transaction, an
    administrator's approval waits as to_confirm, and the export of what was written imports again without a change."""
    from sqlalchemy import text

    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.model_register import ModelRegister
    from lighthouse_poc.platform.model_register.csv_import import (
        UNCHANGED,
        RegisterImport,
        export_csv,
        read_register_file,
    )

    engine, names, migrator = pg
    migrator.upgrade("head")
    table = lambda n: f"{names.catalog}.{names.marketplace}.{n}"  # noqa: E731

    def execute(statements):
        with engine.begin() as c:
            for sql in statements:
                c.execute(text(sql.replace(":", "\\:")))

    live = ModelRegister(
        lambda sql: _rows(engine, sql.replace(":", "\\:")), table, PostgresDialect(), logging.getLogger("t")
    )
    live.refresh()
    head = "provider,model,versions,platforms,type,released_on,retires_on,status,reference,review_on,uses,conditions,note\r\n"
    council_file = (
        head
        + "Example Labs,Atlas,4.5-4.8,local;bedrock,chat,2026-01-05,Not announced,allowed,ARB-1,2027-03-31,app;judge,"
        "No personal data,it's approved\r\n"
        + "Sample AI,Vector Embed,,,embeddings,,Not listed,proposed,,,embedding,,\r\n"
    ).encode()
    plan = RegisterImport([], "o'neil@example.com", True)
    results = plan.check(read_register_file(council_file))
    execute(plan.statements(live, results))
    admin = RegisterImport(live.refresh().values(), "ada@example.com", False)
    waiting = admin.check(read_register_file((head + "Sample AI,Orion,6.x,,chat,,,allowed,ARB-2,,app,,\r\n").encode()))
    execute(admin.statements(live, waiting))
    found = {e.model: e for e in live.refresh().values()}
    assert found["Atlas"].status == "allowed" and found["Atlas"].platforms == ("local", "bedrock")
    assert found["Vector Embed"].status == "proposed" and found["Vector Embed"].retires_on is None
    assert found["Orion"].status == "to_confirm"
    decisions = live.decisions(found["Atlas"].register_id)
    assert [(d["decision"], d["source"], d["reference"]) for d in decisions] == [("allowed", "csv", "ARB-1")]
    assert decisions[0]["uses"] == ["app", "judge"] and decisions[0]["review_on"] == "2027-03-31"
    assert live.decisions(found["Orion"].register_id) == []  # an administrator records no approval
    again = RegisterImport(found.values(), "ada@example.com", False).check(
        read_register_file(export_csv(found.values()).encode())
    )
    assert [r.outcome for r in again] == [UNCHANGED] * 3
    # a second file updates an entry in the same batch as a new one: the switch closes the old version, one current row
    edited = export_csv(found.values()).replace("it's approved", "checked again").encode()
    second = RegisterImport(found.values(), "ada@example.com", False)
    rows = second.check(read_register_file(edited))
    execute(second.statements(live, rows))
    atlas = live.refresh()[found["Atlas"].register_id]
    assert atlas.status == "allowed" and atlas.note == "checked again"
    versions = _rows(
        engine,
        f"SELECT is_current, valid_to FROM {table('model_register')} WHERE register_id = '{atlas.register_id}' "
        "ORDER BY valid_from",
    )
    assert [v["is_current"] for v in versions] == [False, True] and versions[0]["valid_to"] is not None
    assert len(live.decisions(atlas.register_id)) == 1  # a new note records no new approval
    execute(
        [f"DELETE FROM {table('model_decision')}", f"DELETE FROM {table('model_register')}"]
    )  # the next test starts empty


def test_the_knowledge_index_says_which_embeddings_model_it_uses(pg):
    """X-124 on Postgres: the named query counts the index's chunks per embeddings model; an empty index counts none."""
    from sqlalchemy import text

    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.model_dependents import ModelDependents
    from lighthouse_poc.platform.queries import PlatformQueries

    engine, names, migrator = pg
    migrator.upgrade("head")
    kn = f"{names.catalog}.{names.knowledge}"
    queries = PlatformQueries("unused", "unused", PostgresDialect(), kn=kn)
    service = ModelDependents(lambda sql: _rows(engine, sql), queries, lambda: ([], {}), lambda: None, LOG)
    assert service.index_uses("embed-default") is False  # no index yet
    with engine.begin() as c:
        c.execute(
            text(
                f"INSERT INTO {kn}.document_chunk (chunk_id, doc_id, chunk_index, text, content_hash, "
                "embedding_model_key) VALUES ('c1', 'd1', 0, 'synthetic text', 'h1', 'embed-default'), "
                "('c2', 'd1', 1, 'synthetic text', 'h2', 'embed-default')"
            )
        )
    assert service.index_uses("embed-default") is True
    assert service.index_uses("embed-other") is False
    assert _rows(engine, queries.knowledge_index_uses("embed-default"))[0]["chunks"] == 2
    with engine.begin() as c:
        c.execute(text(f"DELETE FROM {kn}.document_chunk"))  # the next test starts empty


def test_a_register_import_that_stopped_before_its_switch_leaves_history_and_savers_as_they_were(pg):
    """X-134 on Postgres: a version written by a batch whose switch never ran (as on a warehouse after a failure) is
    neither current nor closed; the entry's history and the savers since the last decision do not count it."""
    from dataclasses import replace

    from sqlalchemy import text

    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.model_register import ModelRegister, RegisterEntry
    from lighthouse_poc.platform.model_register.csv_import import savers_since_decision

    engine, names, migrator = pg
    migrator.upgrade("head")
    table = lambda n: f"{names.catalog}.{names.marketplace}.{n}"  # noqa: E731

    def execute(statements):
        with engine.begin() as c:
            for sql in statements:
                c.execute(text(sql.replace(":", "\\:")))

    live = ModelRegister(
        lambda sql: _rows(engine, sql.replace(":", "\\:")), table, PostgresDialect(), logging.getLogger("t")
    )
    live.refresh()
    atlas = RegisterEntry("rg-x134", "Example Labs", "Atlas", versions="4.6", platforms=("local",), uses=("app",))
    execute(live.batch_statements([atlas], "ada@example.com"))
    execute(live.batch_statements([replace(atlas, note="checked")], "grace@example.com"))
    before = live.history("rg-x134")
    assert [v["note"] for v in before] == ["checked", None]
    assert savers_since_decision(before) == {"ada@example.com", "grace@example.com"}
    write, _switch = live.batch_statements([replace(atlas, note="never switched on")], "mallory@example.com")
    execute([write])  # the switch did not run
    leftover = _rows(
        engine,
        f"SELECT is_current, valid_to FROM {table('model_register')} WHERE register_id = 'rg-x134' AND note = 'never switched on'",
    )
    assert [(r["is_current"], r["valid_to"]) for r in leftover] == [(False, None)]
    after = live.history("rg-x134")
    assert after == before and savers_since_decision(after) == savers_since_decision(before)
    assert live.refresh()["rg-x134"].note == "checked"
    execute([f"DELETE FROM {table('model_register')}"])  # the next test starts empty


def test_the_council_decides_and_confirms_many_and_its_records_read_back(pg):
    """MM11 on Postgres: a decision writes its record and the entry's next version in one transaction; confirming many
    writes one record statement and one batch; the histories of many entries come in one read; the records of every
    entry come back newest first."""
    from dataclasses import replace

    from sqlalchemy import text

    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.model_register import ModelRegister, RegisterEntry
    from lighthouse_poc.platform.model_register.council import (
        ALLOW,
        confirmations,
        decision_from_form,
        decisions_csv,
        with_versions,
    )
    from lighthouse_poc.platform.scd2 import change_time
    from lighthouse_poc.platform.model_register.csv_import import savers_since_decision

    engine, names, migrator = pg
    migrator.upgrade("head")
    table = lambda n: f"{names.catalog}.{names.marketplace}.{n}"  # noqa: E731

    def execute(statements):
        with engine.begin() as c:
            for sql in statements:
                c.execute(text(sql.replace(":", "\\:")))

    live = ModelRegister(
        lambda sql: _rows(engine, sql.replace(":", "\\:")), table, PostgresDialect(), logging.getLogger("t")
    )
    live.refresh()
    atlas = RegisterEntry("rg-mm11-a", "Example Labs", "Atlas", versions="4.6", platforms=("local",), uses=("app",))
    orion = replace(atlas, register_id="rg-mm11-o", model="Orion", status="to_confirm", reference="ARB-7")
    vector = replace(atlas, register_id="rg-mm11-v", model="Vector", status="to_confirm", reference="ARB-8")
    execute(live.batch_statements([atlas, orion, vector], "ada@example.com"))
    current = live.refresh()
    made = decision_from_form(
        {"decision": ALLOW, "rationale": "Met the scorecard", "conditions": "Synthetic data only",
         "review_on": "2099-01-31", "version": current["rg-mm11-a"].valid_from},
        current["rg-mm11-a"], "grace@example.com", lambda: {"ada@example.com"},
    )  # fmt: skip
    at = change_time()  # the record and its version share one time, as the route writes them
    execute([live.decisions_statement([made.entry], made.status, made.rationale, "app", "grace@example.com", at),
             *live.batch_statements([made.entry], "grace@example.com", at)])  # fmt: skip
    found = live.refresh()["rg-mm11-a"]
    assert (
        found.status == "allowed" and found.conditions == "Synthetic data only" and str(found.review_on) == "2099-01-31"
    )
    histories = live.histories(["rg-mm11-a", "rg-mm11-o", "rg-mm11-v"])
    assert [v["status"] for v in histories["rg-mm11-a"]] == ["allowed", "proposed"]
    assert savers_since_decision(histories["rg-mm11-o"]) == {"ada@example.com"}
    outcome = confirmations(
        {i: live.get()[i].valid_from for i in ("rg-mm11-o", "rg-mm11-v")},
        live.get(),
        "grace@example.com",
        lambda e: savers_since_decision(histories[e.register_id]),
    )
    chosen = [c.entry for c in outcome]
    execute([live.decisions_statement(chosen, "allowed", "Approved before", "app", "grace@example.com"),
             *live.batch_statements(chosen, "grace@example.com")])  # fmt: skip
    after = live.refresh()
    assert (
        after["rg-mm11-o"].status == after["rg-mm11-v"].status == "allowed" and after["rg-mm11-o"].reference == "ARB-7"
    )
    records = live.decisions()
    assert len(records) == 3 and {r["register_id"] for r in records} == {"rg-mm11-a", "rg-mm11-o", "rg-mm11-v"}
    assert [r["decision"] for r in live.decisions("rg-mm11-a")] == ["allowed"]
    sheet = decisions_csv(with_versions(records, live.histories({r["register_id"] for r in records})))
    assert sheet.count("\r\n") == 4 and "Met the scorecard" in sheet and "grace@example.com" in sheet
    # review of #279: the entry edited after the decision (4.6 → 4.0-4.9, back to proposed); the record keeps 4.6
    edited = replace(after["rg-mm11-a"], versions="4.0-4.9", status="proposed")
    execute(live.batch_statements([edited], "ada@example.com"))
    assert live.refresh()["rg-mm11-a"].versions == "4.0-4.9"
    (kept,) = with_versions(live.decisions("rg-mm11-a"), live.histories(["rg-mm11-a"]))
    assert kept["as_decided"]["versions"] == "4.6" and kept["as_decided"]["provider"] == "Example Labs"
    assert ",4.6,allowed," in decisions_csv([kept]) and "4.0-4.9" not in decisions_csv([kept])
    current_rows = _rows(engine, f"SELECT register_id FROM {table('model_register')} WHERE is_current = TRUE")
    assert len(current_rows) == 3  # one current version per entry
    execute(
        [f"DELETE FROM {table('model_decision')}", f"DELETE FROM {table('model_register')}"]
    )  # the next test starts empty


def test_model_register_keeps_history_decisions_and_catalog_columns_and_the_revision_round_trips(pg):
    """0039 (MM8): an entry is saved, edited and read back through the dialect (arrays and dates included), every version
    stays, decisions are read from their own table, the catalog gains three columns, and the revision downgrades and
    upgrades again."""
    from datetime import date

    from sqlalchemy import text

    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.model_register import ModelRegister, RegisterEntry

    engine, names, migrator = pg
    migrator.upgrade("head")
    table = lambda n: f"{names.catalog}.{names.marketplace}.{n}"  # noqa: E731

    def execute(statements):
        with engine.begin() as c:
            for sql in statements:
                c.execute(text(sql.replace(":", "\\:")))

    live = ModelRegister(
        lambda sql: _rows(engine, sql.replace(":", "\\:")), table, PostgresDialect(), logging.getLogger("t")
    )
    assert live.refresh() == {}
    first = RegisterEntry(
        "rg-1",
        "O'Neil Labs",
        "Qwen",
        "4.5-4.8",
        ("local", "Bedrock"),
        "chat",
        date(2026, 1, 5),
        None,
        "proposed",
        ("app", "judge"),
        None,
        None,
        "ARB-14",
        "it's new",
    )
    execute(live.statements(first, "ada"))
    execute(live.statements(first, "ada"))  # run again: one more version, still one current row
    execute(
        live.statements(
            first.__class__(
                **{
                    **first.__dict__,
                    "status": "allowed",
                    "retires_on": date(2028, 1, 31),
                    "review_on": date(2027, 6, 30),
                }
            ),
            "grace",
        )
    )
    execute(live.statements(RegisterEntry("rg-2", "Meta", "Llama", "", (), "embeddings", uses=("embedding",)), "ada"))
    read = live.refresh()
    one = read["rg-1"]
    assert (
        set(read) == {"rg-1", "rg-2"}
        and one.status == "allowed"
        and one.provider == "O'Neil Labs"
        and one.note == "it's new"
    )
    assert one.platforms == ("local", "Bedrock") and one.uses == ("app", "judge") and one.versions == "4.5-4.8"
    assert (
        one.retires_on == date(2028, 1, 31)
        and one.review_on == date(2027, 6, 30)
        and one.released_on == date(2026, 1, 5)
    )
    assert read["rg-2"].versions == "" and read["rg-2"].platforms == () and read["rg-2"].retires_on is None
    history = live.history("rg-1")
    assert [h["status"] for h in history] == ["allowed", "proposed", "proposed"]  # newest first, every version kept
    rows = _rows(
        engine, f"SELECT is_current FROM {table('model_register')} WHERE register_id = 'rg-1' ORDER BY valid_from"
    )
    assert [r["is_current"] for r in rows] == [False, False, True]

    execute(
        [
            f"INSERT INTO {table('model_decision')} (decision_id, register_id, decision, uses, rationale, source, decided_by, decided_at) "
            "VALUES ('d-1', 'rg-1', 'allowed', ARRAY['app'], 'meets the limits', 'app', 'council', now())"
        ]
    )
    assert live.decisions("rg-1")[0]["decision"] == "allowed" and live.decisions("rg-1")[0]["uses"] == ["app"]
    cols = {
        r["column_name"]
        for r in _rows(
            engine,
            f"SELECT column_name FROM information_schema.columns WHERE table_name = 'model_catalog' AND table_schema = '{names.marketplace}'",
        )
    }
    assert {"register_id", "model_version", "platform"} <= cols

    migrator.downgrade("0038_model_notice")
    gone = f"SELECT table_name FROM information_schema.tables WHERE table_schema = '{names.marketplace}' AND table_name IN ('model_register', 'model_decision')"
    assert not _rows(engine, gone)
    cols = {
        r["column_name"]
        for r in _rows(
            engine,
            f"SELECT column_name FROM information_schema.columns WHERE table_name = 'model_catalog' AND table_schema = '{names.marketplace}'",
        )
    }
    assert not {"register_id", "model_version", "platform"} & cols
    migrator.upgrade("head")
    assert live.refresh() == {}


def test_model_assessment_tables_start_with_the_parameters_keep_versions_and_the_revision_round_trips(pg):
    """0040 (MM10): the starter parameters are there, a changed limit is a new version and the old row stays, an assessment
    and its results are written and read back (a grant ends when the status leaves *running*), and the revision
    downgrades and upgrades again without losing the starter set."""
    from datetime import datetime, timezone

    from sqlalchemy import text

    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.model_assessment import grant as grants
    from lighthouse_poc.platform.model_assessment.parameters import ModelParameters
    from lighthouse_poc.platform.model_assessment.store import AssessmentStore, NewAssessment

    engine, names, migrator = pg
    migrator.upgrade("head")
    table = lambda n: f"{names.catalog}.{names.marketplace}.{n}"  # noqa: E731
    dialect = PostgresDialect()

    def execute(statements):
        with engine.begin() as c:
            for sql in statements:
                c.execute(text(sql.replace(":", "\\:")))

    query = lambda sql: _rows(engine, sql.replace(":", "\\:"))  # noqa: E731
    live = ModelParameters(query, table, dialect, logging.getLogger("t"))
    found = live.refresh()
    assert len(found) == 19 and found["valid_output"].limit == 95.0 and found["failed_calls"].direction == "at_most"
    assert found["quality"].limit == 0.7 and found["data_use"].choices == ("none", "service_only", "training_allowed")
    assert found["region"].is_fact and found["region"].requirement == "required"
    assert (
        found["latency_p50"].requirement == "information" and found["repeat_consistency"].requirement == "information"
    )

    execute(live.statements(found["valid_output"], {"limit": 97, "requirement": "required"}, "ada"))
    execute(
        live.statements(found["valid_output"], {"limit": 99}, "ada")
    )  # a second change of version 1: no second copy
    changed = live.refresh()["valid_output"]
    assert changed.version == 2 and changed.limit == 97.0
    old = live.versions_used([("valid_output", 1)])[0]
    assert old.limit == 95.0  # the version an earlier assessment used is still there
    current = _rows(
        engine,
        f"SELECT COUNT(*) AS n FROM {table('model_parameter')} WHERE parameter_key = 'valid_output' AND is_current",
    )
    assert current[0]["n"] == 1
    fact, statements = live.new_fact({"key": "data_region", "name": "Data region", "choices": ["eu", "us"]}, "ada")
    execute(statements)
    execute(statements)  # run again: still one row
    assert live.refresh()["data_region"].choices == ("eu", "us") and fact.is_fact

    store = AssessmentStore(query, lambda sql: execute([sql]), table, dialect)
    grant = grants.new_grant("asm_1")
    store.create(
        NewAssessment(
            "asm_1",
            "rg-1",
            "m1",
            "m2",
            "j",
            '[{"prompt_name": "p", "version": "3"}]',
            grants.hash_of(grant),
            61,
            0.5,
            "person-1",
            "Ada",
            None,
        ),
        datetime(2026, 12, 24, tzinfo=timezone.utc),
    )
    store.set_job("asm_1", "job-9")
    state = store.state("asm_1")
    assert state.status == "queued" and state.models == ("m1", "m2") and state.started_by == "person-1"
    assert grants.hash_of(grant) == state.grant_hash
    store.move("asm_1", "running")
    with grants.holding(grant, store.state, "person-1"):
        assert grants.allows("m1")
        store.put_results(
            "asm_1",
            [
                {
                    "model_key": "m1",
                    "parameter_key": "valid_output",
                    "parameter_version": 2,
                    "direction": "at_least",
                    "limit_value": "97",
                    "requirement": "required",
                    "value": "98.5",
                    "state": "met",
                    "cases": 40,
                },
                {
                    "model_key": "m1",
                    "parameter_key": "region",
                    "parameter_version": 1,
                    "direction": "at_least",
                    "limit_value": None,
                    "requirement": "required",
                    "value": None,
                    "state": "missing",
                    "reason": "Not entered yet.",
                },
            ],
        )
        store.put_fact(
            "asm_1",
            "m1",
            "region",
            {
                "parameter_version": 1,
                "direction": "at_least",
                "requirement": "required",
                "value": "EU",
                "state": "met",
                "source": "contract 4.2",
                "entered_by": "ada",
                "entered_at": datetime(2026, 12, 24, tzinfo=timezone.utc),
            },
        )
        store.put_results("asm_1", [])  # a job picked again: what a person entered stays
        store.move("asm_1", "completed")
        assert not grants.allows("m1")  # ended with the assessment
    store.move("asm_1", "running")  # an ended assessment does not start again
    assert store.get("asm_1")["status"] == "completed" and "grant_hash" not in store.get("asm_1")
    results = {r["parameter_key"]: r for r in store.results("asm_1")}
    assert (
        set(results) == {"region"}
        and results["region"]["value"] == "EU"
        and results["region"]["source"] == "contract 4.2"
    )
    listed, total = store.listed(register_id="rg-1")
    assert total == 1 and listed[0]["job_id"] == "job-9" and listed[0]["status"] == "completed"

    migrator.downgrade("0039_model_register")
    gone = f"SELECT table_name FROM information_schema.tables WHERE table_schema = '{names.marketplace}' AND table_name IN ('model_parameter', 'model_assessment', 'model_assessment_result')"
    assert not _rows(engine, gone)
    migrator.upgrade("head")
    assert len(live.refresh()) == 19


def test_model_upgrades_are_one_open_per_organization_and_model_and_the_revision_round_trips(pg):
    """0041 (MM3): an upgrade and its prompts are written and read back, the one-open-upgrade rule holds in one statement,
    another organization reads nothing of it, an item is pinned again, runs are kept once, and the revision downgrades and
    upgrades again."""
    from datetime import datetime, timezone

    from sqlalchemy import text

    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.model_upgrades import Item, Pin, Upgrade, UpgradeStore

    engine, names, migrator = pg
    migrator.upgrade("head")
    table = lambda n: f"{names.catalog}.{names.marketplace}.{n}"  # noqa: E731

    def execute(sql):
        with engine.begin() as c:
            c.execute(text(sql.replace(":", "\\:")))

    store = UpgradeStore(lambda sql: _rows(engine, sql.replace(":", "\\:")), execute, table, PostgresDialect())
    at = datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)
    first = Upgrade("u1", "org-a", "medium", "alt-next", "open", "person-1", at)
    items = [
        Item(
            "u1",
            "ws.s.underwriting_triage",
            "3",
            "underwriting_triage",
            None,
            "digest:aaaa1111",
            "spec:uw:1",
            "judge",
            "j1",
            None,
            "j2",
        ),
        Item(
            "u1",
            "ws.s.claim_review",
            "5",
            "claim_review",
            "mlflow:golden",
            "digest:bbbb2222",
            "spec:cr:1",
            "judge",
            "j3",
            None,
            "j4",
        ),
    ]
    assert store.create(first, items)
    assert not store.create(
        Upgrade("u2", "org-a", "medium", "alt-llama", "open", "person-2", at), []
    )  # same org and model
    assert store.create(
        Upgrade("u3", "org-b", "medium", "alt-next", "open", "person-3", at), []
    )  # another organization
    assert store.create(Upgrade("u4", "org-a", "small", "alt-next", "open", "person-1", at), [])  # another model

    found = store.get("org-a", "u1")
    assert (
        found is not None
        and found[0].replacement_key == "alt-next"
        and [i.prompt_name for i in found[1]]
        == [
            "ws.s.claim_review",
            "ws.s.underwriting_triage",
        ]
    )
    assert (
        found[1][1].dataset_name is None
        and found[1][0].dataset_name == "mlflow:golden"
        and found[1][1].judge_model_key == "judge"
    )
    assert store.get("org-b", "u1") is None and store.get("org-a", "u3") is None  # another organization's: nothing
    assert store.open_of_model("org-a", "medium").upgrade_id == "u1"
    assert set(store.open_prompts("org-a")) == {"ws.s.underwriting_triage", "ws.s.claim_review"}
    rows, total = store.listed("org-a", "open", 10, 0)
    assert total == 2 and {u.upgrade_id for u in rows} == {"u1", "u4"}

    store.set_runs("u1", "ws.s.underwriting_triage", baseline=("j1", "run-1"), candidate=None)
    store.set_runs("u1", "ws.s.underwriting_triage", baseline=None, candidate=("j2", "run-2"))
    store.set_runs(
        "u1", "ws.s.underwriting_triage", baseline=("j1", "run-other"), candidate=("j-old", "run-x")
    )  # kept / not its job
    kept = store.get("org-a", "u1")[1][1]
    assert (kept.baseline_run_id, kept.candidate_run_id) == (
        "run-1",
        "run-2",
    )  # written once, only for the job it came from
    store.repin(
        "u1",
        "ws.s.underwriting_triage",
        Pin("4", "underwriting_triage", None, "digest:cccc3333", "spec:uw:2", "judge"),
        "j5",
        "j6",
    )
    again = store.get("org-a", "u1")[1][1]
    assert (again.prompt_version, again.dataset_version, again.baseline_job_id, again.baseline_run_id) == (
        "4",
        "digest:cccc3333",
        "j5",
        None,
    )

    store.close("u1", "cancelled", "person-9", at)
    store.close("u1", "done", "person-8", at)  # an upgrade that ended does not end again
    ended = store.get("org-a", "u1")[0]
    assert (ended.status, ended.closed_by) == ("cancelled", "person-9")
    assert store.open_of_model("org-a", "medium") is None
    assert store.create(
        Upgrade("u5", "org-a", "medium", "alt-next", "open", "person-1", at), []
    )  # the model is free again

    migrator.downgrade("0040_model_assessment")
    gone = f"SELECT table_name FROM information_schema.tables WHERE table_schema = '{names.marketplace}' AND table_name IN ('model_upgrade', 'model_upgrade_item')"
    assert not _rows(engine, gone)
    migrator.upgrade("head")
    assert store.listed("org-a")[1] == 0


def test_two_overlapping_starts_of_one_model_cannot_both_stay_open_on_postgres(pg):
    """The insert's NOT EXISTS does not see another open transaction (review of #262); the partial unique index does, and the
    start that loses answers as one that saw the open upgrade."""
    import threading
    import time
    from datetime import datetime, timezone

    from sqlalchemy import text

    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.model_upgrades import Upgrade, UpgradeStore

    engine, names, migrator = pg
    migrator.upgrade("head")
    table = lambda n: f"{names.catalog}.{names.marketplace}.{n}"  # noqa: E731

    def execute(sql):
        with engine.begin() as c:
            c.execute(text(sql.replace(":", "\\:")))

    store = UpgradeStore(lambda sql: _rows(engine, sql.replace(":", "\\:")), execute, table, PostgresDialect())
    at = datetime(2026, 12, 24, tzinfo=timezone.utc)
    first = Upgrade("race-a", "org-race", "medium", "alt-next", "open", "p1", at)
    second = Upgrade("race-b", "org-race", "medium", "alt-llama", "open", "p2", at)
    outcome: list = []
    # a connection of its own at READ COMMITTED (the fixture's engine commits each statement at once, which would let the
    # second start simply see the first and pass without the index)
    with engine.execution_options(isolation_level="READ COMMITTED").connect() as holder:  # inserted, not committed yet
        holder.execute(
            text(
                f"INSERT INTO {table('model_upgrade')} (upgrade_id, org_id, model_key, replacement_key, status, started_by, started_at) "
                "VALUES ('race-a', 'org-race', 'medium', 'alt-next', 'open', 'p1', now())"
            )
        )
        racer = threading.Thread(target=lambda: outcome.append(store.create(second, [])))
        racer.start()
        time.sleep(1.0)  # it waits on the index of the row nobody can see yet
        holder.commit()
        racer.join(15)
    assert outcome == [False]
    rows = _rows(
        engine, f"SELECT upgrade_id FROM {table('model_upgrade')} WHERE org_id = 'org-race' AND status = 'open'"
    )
    assert [r["upgrade_id"] for r in rows] == ["race-a"]
    assert store.open_of_model("org-race", "medium").upgrade_id == first.upgrade_id


def test_a_switch_gives_agents_a_new_version_with_the_item_in_one_transaction_and_a_rollback_gives_it_back(pg):
    """MM5 on the real tables: the item's decision, the agents' new versions (AgentWriter) and the item's switch are one
    list of statements; a failing write changes no agent and not the item; a rollback is one more version each."""
    from dataclasses import replace
    from datetime import datetime, timezone

    import sqlalchemy.exc
    from sqlalchemy import text

    from lighthouse_poc.api.model_upgrade_agents import AgentsAdapter
    from lighthouse_poc.jobs.model import Job, JobStatus
    from lighthouse_poc.platform.agent_admin import AgentWriter
    from lighthouse_poc.platform.agent_registry import AgentRegistry, AgentVersion, DEFAULT_AGENT
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.model_upgrades import (
        CatalogFacts,
        Context,
        Item,
        ModelUpgrades,
        Now,
        Upgrade,
        UpgradeDecisions,
        UpgradeNotReady,
        UpgradeStore,
    )
    from lighthouse_poc.platform.queries import PlatformQueries

    engine, names, migrator = pg
    migrator.upgrade("head")
    mkt = f"{names.catalog}.{names.marketplace}"
    table = lambda n: f"{mkt}.{n}"  # noqa: E731
    dialect = PostgresDialect()
    queries = PlatformQueries(obs=f"{names.catalog}.{names.observability}", mkt=mkt, dialect=dialect)
    registry = AgentRegistry(lambda sql: _rows(engine, sql), queries, LOG)
    writer = AgentWriter(mkt, dialect)

    def run(statements):
        with engine.execution_options(isolation_level="READ COMMITTED").begin() as c:
            for sql in statements:
                c.execute(text(sql.replace(":", "\\:")))

    class Services:
        def fresh_agents(self):
            return registry.entries()

        def agent_version_numbers(self, agent_id):
            return [r["version"] for r in _rows(engine, queries.agent_version_numbers(agent_id))]

        def execute_all(self, statements):
            run(statements)

        class releases:
            saved: list = []

            @classmethod
            def agent_saved(cls, agent_id, actor):
                cls.saved.append(agent_id)

        class gateway_agents:
            @staticmethod
            def agent_saved(entry):
                return None

    def agent(agent_id, model):
        return replace(
            DEFAULT_AGENT,
            agent_id=agent_id,
            display_name=agent_id,
            is_default=False,
            status="live",
            org_id="org-a",
            owner_principal_id="p-dev",
            version=AgentVersion(1, "ws.s.uw", "champion", model, "judge", "uw", (), "published", None, None),
            tools=(),
        )

    for a in (agent("agt_pg_mm5a", "medium"), agent("agt_pg_mm5b", "medium"), agent("agt_pg_mm5c", "small")):
        run(writer.create(a, "p-dev"))

    def execute(sql):
        with engine.begin() as c:
            c.execute(text(sql.replace(":", "\\:")))

    store = UpgradeStore(lambda sql: _rows(engine, sql.replace(":", "\\:")), execute, table, dialect)
    at = datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)
    prompt = "ws.s.uw"
    assert store.create(
        Upgrade("u-mm5", "org-a", "medium", "alt-next", "open", "p-lead", at),
        [Item("u-mm5", prompt, "3", "uw", None, "digest:aaaa1111", "spec:uw:1", "judge", "j1", "run-1", "j2", "run-2")],
    )

    context = Context(
        catalog=lambda: CatalogFacts(
            {"medium": ("chat", "approved", "qwen"), "alt-next": ("chat", "candidate", "llama")}
        ),
        has_notice=lambda k: False,
        cutoff_on=lambda k: None,
        offered=lambda k: True,
        judge_key=lambda: "judge",
        judge_family=lambda: None,
        current=lambda p, d: Now("3", "digest:aaaa1111", 10),
        agents=lambda key, use_case: [],
    )
    jobs = type(
        "J",
        (),
        {
            "states": lambda s, ids: {
                i: Job(job_id=i, kind="eval.run", status=JobStatus.SUCCEEDED, result={}) for i in ids
            },
            "room": lambda s, r, k: 99,
        },
    )()
    upgrades = ModelUpgrades(store, jobs, context, LOG)
    evidence = type("E", (), {"check": lambda s, p, v, r, d: [("eval_run", True, "ok")]})()
    decisions = UpgradeDecisions(
        upgrades,
        store,
        AgentsAdapter(Services(), lambda: None, writer),
        evidence,
        lambda key: False,
        LOG,
    )

    def models():
        return {
            a.agent_id: (a.current_version, a.version.model_key)
            for a in registry.entries()[0]
            if a.agent_id.startswith("agt_pg_mm5")
        }

    def item():
        return store.get("org-a", "u-mm5")[1][0]

    store.set_decision("u-mm5", prompt, "approved", "p-x", "A stale decision.", False, expect_candidate_job="j-other")
    assert (
        item().decision is None
    )  # the item has another candidate evaluation than the one that was checked: not written
    decisions.decide("org-a", "u-mm5", prompt, "approved", "Better and the same gates.", "p-rev", False)
    assert (item().decision, item().decided_by, item().self_approved) == ("approved", "p-rev", False)
    assert "alt-next" not in str(models())  # deciding changes no agent

    switched = decisions.switch("org-a", "u-mm5", prompt, "p-lead", lambda a: None)
    assert sorted(a.agent_id for a in switched) == ["agt_pg_mm5a", "agt_pg_mm5b"]
    assert models() == {
        "agt_pg_mm5a": (2, "alt-next"),
        "agt_pg_mm5b": (2, "alt-next"),
        "agt_pg_mm5c": (1, "small"),
    }
    done = item()
    assert done.switched_by == "p-lead" and {a["agent_id"] for a in done.agents} == {"agt_pg_mm5a", "agt_pg_mm5b"}
    assert all(a["previous_model"] == "medium" and a["version"] == 2 for a in done.agents)
    assert sorted(Services.releases.saved) == ["agt_pg_mm5a", "agt_pg_mm5b"]
    with pytest.raises(UpgradeNotReady):  # a second switch is refused and writes no third version
        decisions.switch("org-a", "u-mm5", prompt, "p-lead", lambda a: None)
    assert models()["agt_pg_mm5a"] == (2, "alt-next")

    # a failing write: the whole list is one transaction, so the first agent is not left half done
    bad = Services()
    bad.execute_all = lambda statements: run([*statements[:-1], "UPDATE no_such_table SET x = 1"])
    failing = UpgradeDecisions(
        upgrades, store, AgentsAdapter(bad, lambda: None, writer), evidence, lambda key: False, LOG
    )
    before = models()
    with pytest.raises(sqlalchemy.exc.ProgrammingError):
        failing.rollback("org-a", "u-mm5", prompt, "p-lead", lambda a: None)
    assert models() == before and item().rolled_back_at is None

    decisions.rollback("org-a", "u-mm5", prompt, "p-lead", lambda a: None)
    assert models() == {
        "agt_pg_mm5a": (3, "medium"),
        "agt_pg_mm5b": (3, "medium"),
        "agt_pg_mm5c": (1, "small"),
    }
    assert item().rolled_back_by == "p-lead"
    versions = _rows(engine, queries.agent_version_numbers("agt_pg_mm5a"))
    assert [v["version"] for v in versions] == [1, 2, 3]  # nothing was edited in place
    rows = _rows(engine, f"SELECT is_current FROM {mkt}.agent WHERE agent_id = 'agt_pg_mm5a' ORDER BY valid_from")
    assert [r["is_current"] for r in rows] == [False, False, True]
