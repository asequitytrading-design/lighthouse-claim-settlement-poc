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
    assert migrator.current() == ["0009_agent_registry"]
    schemas = ", ".join(f"'{s}'" for s in names.schemas)
    present = {r["table_name"] for r in _rows(engine, "SELECT table_name FROM information_schema.tables "
                                                      f"WHERE table_schema IN ({schemas})")}
    assert set(TABLE_SCHEMAS) | set(VIEWS) <= present          # every Databricks table and view exists
    assert migrator.restore_statements("any") == []           # no table versions: SKIPPED, not faked


def test_agent_registry_default_entry_and_reader(pg):
    """0009 seeds the Claims Copilot; the registry reads it through the named queries; a re-run of the
    seed never overwrites an edited entry."""
    from lighthouse_poc.platform.agent_registry import AgentRegistry
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.queries import PlatformQueries
    engine, names, migrator = pg
    queries = PlatformQueries(obs=f"{names.catalog}.{names.observability}", mkt=f"{names.catalog}.{names.marketplace}",
                              dialect=PostgresDialect())
    registry = AgentRegistry(lambda sql: _rows(engine, sql), queries, LOG)
    entries, status = registry.entries()
    assert status["source"] == "registry" and [e.agent_id for e in entries] == ["claims_copilot"]
    copilot = entries[0]
    assert copilot.is_default and copilot.runnable and copilot.version.prompt_name == "claim_settlement_review"
    assert [t.tool_name for t in copilot.tools] == ["get_claim_case", "search_guidance", "ask_portfolio", "draft_handoff"]
    from sqlalchemy import text
    with engine.begin() as c:
        c.execute(text(f"UPDATE {names.marketplace}.agent SET owner_team = 'Edited team' WHERE agent_id = 'claims_copilot'"))
    migrator.downgrade("0008_eval_dataset_snapshot")
    migrator.upgrade("head")                                   # tables dropped and re-created: seed again
    assert registry.get("claims_copilot").owner_team == "Claims AI team"
    with engine.begin() as c:
        c.execute(text(f"UPDATE {names.marketplace}.agent SET owner_team = 'Edited team' WHERE agent_id = 'claims_copilot'"))
    from lighthouse_poc.platform.migrations import statements_for
    import importlib
    revision = importlib.import_module("lighthouse_poc.platform.alembic.versions.0009_agent_registry")
    seed = revision._seed("agent")[0]
    with engine.begin() as c:                                  # re-running the seed keeps the edit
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
    EventWriter(names, LOG, PostgresDialect()).write(engine, invocations=[ModelInvocation(
        event_id="gen-1", status="ok", purpose="app", model_key="claims-small", model_service="svc",
        event_time=at)])
    row = _rows(engine, f"SELECT event_date FROM {names.table('model_invocation')} WHERE event_id = 'gen-1'")[0]
    assert str(row["event_date"]) == "2026-11-30"                # the UTC date, whatever the session zone
    comment = _rows(engine, f"SELECT obj_description(to_regclass('{names.observability}.model_invocation'), "
                            "'pg_class') AS c")[0]["c"]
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
    assert RateCardSync(names, LOG, d).sync(engine, rates[:-1]) == 1      # removed rate is deleted
    roles = _rows(engine, f"SELECT roles FROM {names.table('model_catalog')} WHERE is_current LIMIT 1")[0]["roles"]
    assert isinstance(roles, list) and roles
    # app settings: insert, then update the same keys
    for value in ("claims-small", "claims-medium"):
        from sqlalchemy import text
        with engine.connect() as c:
            c.execute(text(upsert_sql(names, "app-x", {"default_model": value}, "o'brien\\x", dialect=d)
                           .replace(":", "\\:")))
    stored = _rows(engine, read_sql(names, "app-x", dialect=d))
    assert [(r["config_key"], r["config_value"], r["updated_by"]) for r in stored] == [
        ("default_model", "claims-medium", "o'brien\\x")]
    # usage events with quotes and backslashes survive exactly
    tricky = "it's a \\path\\ and 'quotes'"
    EventWriter(names, LOG, d).write(engine, invocations=[ModelInvocation(
        event_id="q-1", status="error", purpose="app", model_key="claims-small", model_service="svc",
        error_category=tricky)])
    assert _rows(engine, f"SELECT error_category FROM {names.table('model_invocation')} "
                         "WHERE event_id = 'q-1'")[0]["error_category"] == tricky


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
    runs = [EvalRunRow(f"run{i}", "7", "uc", "claim_intake_triage", str(1 + i % 2), "claims-small", "svc",
                       "claims-judge", "ds", "digest:abcd1234", "spec", "1", 6, 0.5 + i / 10,
                       ["READY", "BLOCKED"][i % 2], "abc", now - timedelta(hours=i + 1), now - timedelta(hours=i))
            for i in range(3)]
    cases = [EvalCaseRow("run0", "CSET-1", "gate", "gate", "ok", 1.0, True, None)]
    decision = [ReleaseDecisionRow("d1", "uc", "claim_intake_triage", "1", "approved", "reviewer", "fine",
                                   "run0", 0.5, "READY", "claims-small", "svc", "digest:abcd1234", "abc", now)]
    with engine.connect() as c:
        for table, rows in (("eval_run", runs), ("eval_case_result", cases), ("release_decision", decision)):
            c.execute(text(insert_statement(names.table(table), rows, d).replace(":", "\\:")))
    q = PlatformQueries(obs=f"{names.catalog}.{names.observability}", mkt=f"{names.catalog}.{names.marketplace}",
                        dialect=d)
    page = _rows(engine, q.eval_runs_page(RunFilters.of(verdict=["READY"]), limit=10))
    assert [r["run_id"] for r in page] == ["run0", "run2"]
    assert _rows(engine, q.eval_runs_count(RunFilters.of()))[0]
    assert _rows(engine, q.eval_run_facets())
    assert _rows(engine, q.eval_runs_for_version("claim_intake_triage", "1"))
    assert _rows(engine, q.eval_run("run0")) and _rows(engine, q.eval_case_results("run0"))
    assert _rows(engine, q.eval_run_experiment("run0"))
    assert [r["decision"] for r in _rows(engine, q.latest_decisions(["run0", "run1"]))] == ["approved"]
    assert _rows(engine, q.latest_run_per_prompt())
    for sql in (q.usage_by_model(24), q.usage_by_activity(24, "uc"), q.usage_timeline(24), q.usage_recent(5),
                q.rate_card(), q.dataset_version_for_digest("ds", "abcd1234"),
                calls_sql(f"{names.catalog}.{names.observability}.v_model_call_cost", days=7, dialect=d)):
        _rows(engine, sql)                                     # valid SQL on Postgres (rows optional)


def test_dataset_snapshots_on_postgres(pg):
    from lighthouse_poc.platform.dataset_versions import SqlSnapshotStore
    from lighthouse_poc.platform.dialect import PostgresDialect
    from sqlalchemy import text
    engine, names, _ = pg

    def execute(sql):
        with engine.connect() as c:
            c.execute(text(sql.replace(":", "\\:")))
    store = SqlSnapshotStore(names.table("eval_dataset_snapshot"), lambda sql: _rows(engine, sql.replace(":", "\\:")),
                             execute, LOG, dialect=PostgresDialect())
    records = [{"inputs": {"claimant_message": "it's \\fine"}, "expectations": {"x": 1}, "tags": {"case_id": "C1"}}]
    assert store.save("ds", 1, records) == "written"
    assert store.save("ds", 1, records) == "written"           # same version again: replaced, not doubled
    loaded = store.load("ds", 1)
    assert len(loaded) == 1 and loaded[0]["inputs"]["claimant_message"] == "it's \\fine"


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
    execute(f"DELETE FROM {names.table('release_decision')} WHERE decision_id = 'd1'")   # an earlier test's row
    mlflow = FakeMlflow()
    importer = SeedImporter(names, f"{names.prefix}lighthouse", query, execute, mlflow, LOG,
                            experiment="/Shared/x", app_name="lighthouse-demo-local", dialect=PostgresDialect())
    first = importer.run(pack, include_usage=True)
    assert first.passed, first.rows
    new_run = mlflow.created_runs[0][1]
    run = _rows(engine, f"SELECT run_id, experiment_id, started_at FROM {names.table('eval_run')} "
                        f"WHERE run_id = '{new_run}'")
    assert run == [{"run_id": new_run, "experiment_id": "777",
                    "started_at": datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)}]
    usage = _rows(engine, f"SELECT event_date FROM {names.table('model_invocation')} WHERE event_id = 'e1'")
    assert str(usage[0]["event_date"]) == "2026-11-29"                     # generated by the database
    decision = _rows(engine, f"SELECT reviewer, eval_run_id FROM {names.table('release_decision')} "
                             "WHERE decision_id = 'd1'")[0]
    assert decision == {"reviewer": "lighthouse-seed", "eval_run_id": mlflow.created_runs[0][1]}
    second = importer.run(pack, include_usage=True)
    assert all("0 new" in detail for step, _, detail in second.rows if step.startswith("table"))
