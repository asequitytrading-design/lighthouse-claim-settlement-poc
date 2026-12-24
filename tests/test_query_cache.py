"""PF3: a cached read is dropped only by a write to a table it reads (docs/spec-performance.md, PF3).

``AppServices`` caches warehouse reads for a short time. Every table belongs to a domain; a write drops the reads of
its domains; the access store's writer drops only the ``access`` domain (sessions, people, bindings, audit hold
nothing the features read); a statement or table this does not know drops and is dropped by everything.
"""

import logging

import pytest

from lighthouse_poc.api import request_timing as rt
from lighthouse_poc.api.query_cache import TABLE_DOMAINS, domains_of, reason_of, tables_of
from lighthouse_poc.api.services import AppServices
from lighthouse_poc.api.settings import AppSettings
from lighthouse_poc.config import load_profile
from lighthouse_poc.sessions.store import SqliteSessionStore

LOG = logging.getLogger("test.query_cache")
MKT, OBS = "lh.ai_marketplace", "lh.ai_observability"
USAGE = f"SELECT model, count(*) AS n FROM {OBS}.v_gateway_usage GROUP BY model"
EVALS = f"SELECT run_id, score FROM {OBS}.eval_run ORDER BY started_at"
RELEASES = f"SELECT prompt_name, alias FROM {MKT}.prompt_release"
AGENTS = f"SELECT agent_id FROM {MKT}.agent a JOIN {MKT}.agent_version v ON v.agent_id = a.agent_id"


# ----------------------------------------------------------------------- the parsing
@pytest.mark.parametrize(
    "sql, tables",
    [
        (f"SELECT * FROM {OBS}.gateway_usage WHERE x = 1", {"gateway_usage"}),
        ("select * from `lh`.`ai_observability`.`eval_run`", {"eval_run"}),
        ('SELECT * FROM "lh"."ai_marketplace"."agent"', {"agent"}),
        (f"INSERT INTO {MKT}.prompt_release (a, b) VALUES (1, 2)", {"prompt_release"}),
        (f"INSERT INTO {MKT}.prompt_release\n(a, b)\nVALUES (1, 2)", {"prompt_release"}),
        (f"UPDATE {MKT}.auth_session SET last_seen_at = now() WHERE session_hash = 'h'", {"auth_session"}),
        (f"DELETE FROM {MKT}.agent_tool WHERE agent_id = 'a'", {"agent_tool"}),
        (
            f"MERGE INTO {OBS}.gateway_usage t USING {OBS}.model_invocation s ON 1 = 1",
            {"gateway_usage", "model_invocation"},
        ),
        (f"SELECT * FROM a JOIN {MKT}.agent_version v ON 1=1", {"a", "agent_version"}),
        (f"WITH t AS (SELECT 1 FROM {OBS}.eval_run) SELECT * FROM t", {"eval_run"}),
        ("SELECT * FROM generate_series(1, 3)", None),
        (f"SELECT * FROM {OBS}.eval_run r, {MKT}.agent a", None),  # a comma join: not read, so unknown
        ("SELECT 1", None),
        ("INSERT 1", None),
    ],
)
def test_the_tables_a_statement_names(sql, tables):
    assert tables_of(sql) == tables


def test_a_statement_with_an_unlisted_table_or_none_has_no_domain():
    assert domains_of(f"SELECT * FROM {MKT}.some_new_table") is None
    assert domains_of(f"SELECT * FROM {OBS}.eval_run r JOIN {MKT}.some_new_table t ON 1 = 1") is None
    assert domains_of("SELECT 1") is None
    assert domains_of(USAGE) == {"usage"} and domains_of(AGENTS) == {"agents"}


def test_views_over_two_domains_belong_to_both_and_every_access_table_to_access():
    assert domains_of(f"SELECT * FROM {OBS}.v_model_call_cost") == {"usage", "models"}
    for table in (
        "auth_session",
        "access_audit",
        "principal",
        "role_binding",
        "organization",
        "org_resource",
        "resource_share",
    ):
        assert TABLE_DOMAINS[table] == {"access"}


def test_every_table_of_the_platform_schemas_has_a_domain():
    """A new table is safe before it is listed (unknown drops everything); this keeps the list from falling behind."""
    import re
    from pathlib import Path

    created = set()
    for revision in (Path(__file__).parent.parent / "src/lighthouse_poc/platform/alembic/versions").glob("*.py"):
        created |= set(
            re.findall(r"CREATE (?:OR REPLACE )?(?:TABLE|VIEW) (?:IF NOT EXISTS )?\{\w+\}\.(\w+)", revision.read_text())
        )
    assert created, "found no CREATE statements: the pattern needs updating"
    assert sorted(t for t in created if t not in TABLE_DOMAINS) == []


def test_reasons_read_well():
    assert (
        reason_of(frozenset({"usage"})) == "write:usage"
        and reason_of(frozenset({"prompts", "usage"})) == "write:prompts+usage"
    )
    assert (
        reason_of(None) == "write:unknown"
        and reason_of(frozenset({"evaluations"}), "job_done") == "job_done:evaluations"
    )


# --------------------------------------------------------------------- the services
class Warehouse:
    def __init__(self):
        self.reads: list[str] = []
        self.writes: list[str] = []

    def services(self) -> AppServices:
        return AppServices(
            load_profile("local", env={}),
            AppSettings(session_store="sqlite", sqlite_path=":memory:"),
            SqliteSessionStore(":memory:"),
            LOG,
            query=lambda sql: (self.reads.append(sql), [{"n": 1}])[1],
            execute=self.writes.append,
        )


def _warm(services: AppServices, *queries: str) -> None:
    for sql in queries:
        services.sql.query(sql, 300)


def _cached(services: AppServices) -> set[str]:
    return set(services.sql._cache)


def test_a_session_touch_and_an_audit_write_leave_a_cached_dashboard_read_in_place():
    warehouse = Warehouse()
    services = warehouse.services()
    _, write = services.access_sql()  # the access store's writer
    _warm(services, USAGE, EVALS, AGENTS)
    write(f"UPDATE {MKT}.auth_session SET last_seen_at = now() WHERE session_hash = 'h'")
    write(f"INSERT INTO {MKT}.access_audit (event_id, action) VALUES ('e', 'sign_in')")
    write(f"INSERT INTO {MKT}.role_binding (binding_id) VALUES ('b')")
    assert _cached(services) == {USAGE, EVALS, AGENTS}
    assert len(warehouse.writes) == 3 and len(warehouse.reads) == 3  # written, and nothing read again
    services.sql.query(USAGE, 300)
    assert len(warehouse.reads) == 3  # the dashboard stayed warm


def test_a_prompt_write_clears_prompt_reads_only():
    warehouse = Warehouse()
    services = warehouse.services()
    _warm(services, USAGE, EVALS, RELEASES, AGENTS)
    services.sql.execute(f"INSERT INTO {MKT}.prompt_release (prompt_name, alias) VALUES ('p', 'champion')")
    assert _cached(services) == {USAGE, EVALS, AGENTS}


@pytest.mark.parametrize(
    "write, dropped",
    [
        (f"INSERT INTO {OBS}.eval_run (run_id) VALUES ('r')", {EVALS}),
        (f"UPDATE {MKT}.agent SET status = 'retired' WHERE agent_id = 'a'", {AGENTS}),
        (f"INSERT INTO {OBS}.gateway_usage (call_id) VALUES ('c')", {USAGE}),
        (f"DELETE FROM {MKT}.agent_version WHERE agent_id = 'a'", {AGENTS}),
        (f"UPDATE {MKT}.model_price SET usd = 1", set()),  # models: nothing cached reads them here
    ],
)
def test_a_feature_write_clears_the_reads_of_its_own_domain(write, dropped):
    services = Warehouse().services()
    _warm(services, USAGE, EVALS, RELEASES, AGENTS)
    services.sql.execute(write)
    assert _cached(services) == {USAGE, EVALS, RELEASES, AGENTS} - dropped


def test_what_is_not_known_is_dropped_by_everything_and_drops_everything():
    services = Warehouse().services()
    unknown_read = f"SELECT * FROM {MKT}.some_new_table"
    _warm(services, USAGE, EVALS, unknown_read)
    services.sql.execute(f"UPDATE {MKT}.agent SET status = 'x' WHERE agent_id = 'a'")  # a known write
    assert _cached(services) == {USAGE, EVALS}  # the unknown read went with it
    _warm(services, unknown_read)
    services.sql.execute(f"INSERT INTO {MKT}.some_new_table (a) VALUES (1)")  # an unknown write
    assert _cached(services) == set()


def test_a_write_to_a_view_of_two_domains_clears_what_reads_either():
    services = Warehouse().services()
    cost = f"SELECT * FROM {OBS}.v_model_call_cost"
    _warm(services, cost, USAGE, EVALS)
    services.sql.execute(f"UPDATE {MKT}.model_price SET usd = 1")
    assert _cached(services) == {USAGE, EVALS}  # the cost view reads prices


def test_a_change_of_several_statements_clears_the_union_of_their_domains_or_everything():
    warehouse = Warehouse()
    services = warehouse.services()
    _warm(services, USAGE, EVALS, RELEASES, AGENTS)
    services.execute_all(
        [f"INSERT INTO {MKT}.agent (agent_id) VALUES ('a')", f"INSERT INTO {MKT}.agent_tool (agent_id) VALUES ('a')"]
    )
    assert _cached(services) == {USAGE, EVALS, RELEASES}
    services.execute_all([f"INSERT INTO {MKT}.agent (agent_id) VALUES ('b')", f"UPDATE {OBS}.eval_run SET score = 1"])
    assert _cached(services) == {USAGE, RELEASES}
    services.execute_all(["INSERT 1", "INSERT 2"])  # statements it cannot read
    assert _cached(services) == set() and len(warehouse.writes) == 6


def test_a_finished_evaluation_clears_the_evaluation_reads_only():
    services = Warehouse().services()
    _warm(services, USAGE, EVALS, AGENTS)
    services._eval_job_done(None)
    assert _cached(services) == {USAGE, AGENTS}


def test_expiry_still_ends_a_cached_read(monkeypatch):
    warehouse = Warehouse()
    services = warehouse.services()
    services.sql.query(USAGE, ttl=0.0)
    services.sql.query(USAGE, ttl=0.0)
    assert len(warehouse.reads) == 2
    assert services.status.cache_stats()["query_cache"]["evictions"] == {"expired": 1}


def test_the_counters_give_hits_misses_and_every_eviction_with_its_reason():
    services = Warehouse().services()
    _warm(services, USAGE, EVALS, RELEASES)  # 3 misses
    services.sql.query(USAGE, 300)
    services.sql.query(EVALS, 300)  # 2 hits
    services.sql.execute(f"INSERT INTO {MKT}.prompt_release (prompt_name) VALUES ('p')")  # 1 dropped: write:prompts
    services.sql.execute(f"INSERT INTO {MKT}.some_new_table (a) VALUES (1)")  # 2 dropped: write:unknown
    services.access_sql()[1](f"UPDATE {MKT}.auth_session SET last_seen_at = now()")  # none dropped
    stats = services.status.cache_stats()["query_cache"]
    assert (stats["hits"], stats["misses"], stats["entries"]) == (2, 3, 0)
    assert stats["evictions"] == {"write:prompts": 1, "write:unknown": 2} and stats["evicted"] == 3


def test_the_request_log_line_names_why_entries_were_dropped(caplog):
    services = Warehouse().services()
    _warm(services, USAGE, RELEASES)
    timing = rt.RequestTiming()
    token = rt._CURRENT.set(timing)
    try:
        services.sql.execute(f"INSERT INTO {MKT}.prompt_release (prompt_name) VALUES ('p')")
        services.access_sql()[1](f"UPDATE {MKT}.auth_session SET last_seen_at = now()")
    finally:
        rt._CURRENT.reset(token)
    assert timing.cache_evicted == 1 and timing.cache_evict_reasons == {"write:prompts": 1}


def test_the_json_the_server_prints_carries_the_reasons():
    import json

    from lighthouse_poc.logging_config import JsonFormatter

    record = logging.LogRecord("x", logging.INFO, __file__, 1, "request_timing", (), None)
    record.cache_evict_reasons = "write:prompts=1"
    assert (
        json.loads(JsonFormatter().format(record))["attributes"]["lighthouse.cache_evict_reasons"] == "write:prompts=1"
    )


def test_the_features_own_stores_write_through_a_writer_that_drops_their_domains():
    """``platform_sql`` is what the evaluation, dataset, use case and scorer stores use: their writes must still drop
    the cached reads of their tables (only the access store's writer is the narrow one)."""
    services = Warehouse().services()
    _warm(services, USAGE, EVALS, AGENTS)
    services.platform_sql()[1](f"UPDATE {OBS}.eval_run SET score = 1")
    assert _cached(services) == {USAGE, AGENTS}
    services.platform_sql()[1](f"INSERT INTO {MKT}.some_new_table (a) VALUES (1)")
    assert _cached(services) == set()


def test_the_app_gives_the_access_store_the_narrow_writer(monkeypatch):
    from lighthouse_poc.access.runtime import AccessRuntime
    from lighthouse_poc.api.app import create_app

    services = Warehouse().services()
    seen = {}

    def build(profile, sql_factory, logger, host=None):
        seen["factory"] = sql_factory
        raise RuntimeError("stop here: the factory is what is checked")

    monkeypatch.setattr(AccessRuntime, "build", staticmethod(build))
    with pytest.raises(RuntimeError, match="stop here"):
        create_app(services)
    assert seen["factory"]()[1] == services.sql.execute_access
    assert services.platform_sql()[1] == services.sql.execute and services.sql.execute != services.sql.execute_access
