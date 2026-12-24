"""X-108: warehouse reads cost one round trip, the engine is built once, identical reads run once, a lost
connection is replaced and a read retried once, never a write."""

from __future__ import annotations

import logging
import threading
import time

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.pool import QueuePool

from lighthouse_poc.api.services import AppServices
from lighthouse_poc.api.use_case_service import UseCaseService
from lighthouse_poc.api.settings import AppSettings
from lighthouse_poc.config import load_profile
from lighthouse_poc.platform import connection as warehouse
from lighthouse_poc.sessions.store import SqliteSessionStore


def _services(**kw) -> AppServices:
    return AppServices(
        load_profile("local", env={}),
        AppSettings(session_store="sqlite", sqlite_path=":memory:"),
        SqliteSessionStore(":memory:"),
        logging.getLogger("test.reads"),
        **kw,
    )


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def _engine(tmp_path, clock, idle=120):
    engine = create_engine(f"sqlite:///{tmp_path}/w.db", poolclass=QueuePool, pool_size=1, max_overflow=0)
    warehouse.ping_idle_connections(engine, idle, clock)
    seen: list[str] = []
    event.listen(engine, "connect", lambda raw, record: raw.set_trace_callback(seen.append))
    return engine, seen


def _read(engine):
    with engine.connect() as connection:
        connection.execute(text("SELECT 2")).fetchall()


def test_a_connection_in_use_is_not_tested_before_each_read_and_an_idle_one_is(tmp_path):
    clock = Clock()
    engine, seen = _engine(tmp_path, clock)
    for _ in range(3):
        _read(engine)
    assert seen.count("SELECT 1") == 0
    clock.now = 121
    _read(engine)
    _read(engine)
    assert seen.count("SELECT 1") == 1


def test_an_idle_connection_that_died_is_replaced(tmp_path):
    clock = Clock()
    engine, _ = _engine(tmp_path, clock)
    _read(engine)
    raw = engine.raw_connection()
    dead = raw.dbapi_connection
    raw.close()
    dead.close()
    clock.now = 121
    _read(engine)  # a new connection, no error


@pytest.mark.parametrize(
    "message,lost",
    [("Invalid SessionHandle: abc", True), ("Connection reset by peer", True), ("Table not found", False)],
)
def test_what_counts_as_a_lost_connection(message, lost):
    assert warehouse.lost_connection(RuntimeError(message)) is lost


class Flaky:
    """An engine whose first ``fails`` statements say the session is gone."""

    def __init__(self, fails: int, message: str = "Invalid SessionHandle"):
        self.fails, self.message, self.runs, self.invalidated = fails, message, 0, 0

    def connect(self):
        outer = self

        class Connection:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def invalidate(self):
                outer.invalidated += 1

            def execute(self, statement):
                outer.runs += 1
                if outer.runs <= outer.fails:
                    raise RuntimeError(outer.message)
                return []

        return Connection()


@pytest.mark.parametrize(
    "sql,fails,message,runs,raises",
    [
        ("SELECT 1", 1, "Invalid SessionHandle", 2, False),
        ("SELECT 1", 2, "Invalid SessionHandle", 2, True),
        ("SELECT 1", 1, "Table not found", 1, True),
        ("UPDATE t SET a = 1", 1, "Invalid SessionHandle", 1, True),
    ],
)
def test_a_read_is_retried_once_on_a_lost_connection_and_nothing_else_is(sql, fails, message, runs, raises):
    services = _services()
    engine = services.sql._engine = Flaky(fails, message)
    if raises:
        with pytest.raises(RuntimeError):
            services.sql._warehouse(sql)
    else:
        assert services.sql._warehouse(sql) == []
    assert engine.runs == runs


def _together(count, fn):
    results: list = []
    threads = [threading.Thread(target=lambda: results.append(fn())) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    return results


def test_identical_reads_that_arrive_together_run_once():
    ran: list[str] = []

    def slow(sql):
        ran.append(sql)
        time.sleep(0.1)
        return [{"n": 1}]

    services = _services(query=slow)
    assert _together(6, lambda: services.sql.query("SELECT a FROM t")) == [[{"n": 1}]] * 6
    assert len(ran) == 1


def test_a_read_after_a_write_never_gets_the_answer_from_before_it():
    started, go = threading.Event(), threading.Event()
    answers = iter([["old"], ["new"]])

    def query(sql):
        answer = next(answers)
        if answer == ["old"]:
            started.set()
            go.wait(5)
        return answer

    services = _services(query=query, execute=lambda sql: None)
    first: list = []
    thread = threading.Thread(target=lambda: first.append(services.sql.query("SELECT a FROM t")))
    thread.start()
    started.wait(5)
    services.sql.invalidate(None, "write")
    assert services.sql.query("SELECT a FROM t") == ["new"]
    go.set()
    thread.join(5)
    assert first == [["old"]] and services.sql.query("SELECT a FROM t") == ["new"]  # the old answer was not cached


def test_a_failed_shared_read_fails_every_caller_and_the_next_one_tries_again():
    calls: list[int] = []

    def query(sql):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("no")
        return []

    services = _services(query=query)
    with pytest.raises(RuntimeError):
        services.sql.query("SELECT a FROM t")
    assert services.sql.query("SELECT a FROM t") == []


def test_the_engine_is_built_once_when_requests_arrive_together(monkeypatch):
    built: list[int] = []

    def build(*_):
        built.append(1)
        time.sleep(0.05)
        return object()

    from lighthouse_poc.platform import runtime

    monkeypatch.setattr(runtime, "warehouse_engine", build)
    monkeypatch.setattr(runtime, "platform_names", lambda profile: None)
    services = _services()
    assert len({id(e) for e in _together(8, services.sql.engine)}) == 1 and len(built) == 1


def test_the_datasets_listing_loads_the_use_cases_once():
    from types import SimpleNamespace

    loads: list[int] = []

    def use_cases():
        loads.append(1)
        return []

    fake = SimpleNamespace(
        use_cases=use_cases,
        _app_shapes=lambda: [],
        _spec_shape=UseCaseService._spec_shape,
        datasets_service=SimpleNamespace(list=lambda names, strict=False: []),
        logger=logging.getLogger("t"),
    )
    fake.use_case_shapes = lambda cases=None: UseCaseService.use_case_shapes(fake, cases)
    UseCaseService.datasets_listing(fake)
    assert len(loads) == 1
