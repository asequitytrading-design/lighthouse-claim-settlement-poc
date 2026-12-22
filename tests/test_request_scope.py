"""PF1: what the access layer read is reused inside one request and nowhere else (ADR-046, PD-2).

The store is the real ``AccessStore`` with a fake query function that counts the statements it is given, so the rules
of the reuse are tested without a database: one read per request, a write drops it, the end of the request ends it, and
two requests never share it. The same rules against Postgres: ``tests/test_postgres_access_context.py``.
"""

import asyncio
import threading

import pytest

from lighthouse_poc.access.request_scope import forget_all, remember, request_scope, reused
from lighthouse_poc.access.store import AccessStore
from lighthouse_poc.platform.access_queries import AccessQueries
from lighthouse_poc.platform.dialect import PostgresDialect


class Counting:
    """Answers the store's statements from canned rows and keeps every statement it saw."""

    def __init__(self):
        self.seen: list[str] = []
        self.written: list[str] = []
        self.principal_status = "active"

    def query(self, sql: str) -> list[dict]:
        self.seen.append(sql)
        if "FROM m.principal WHERE principal_id" in sql:
            return [
                {
                    "principal_id": "p1",
                    "kind": "user",
                    "email": None,
                    "display_name": "P One",
                    "status": self.principal_status,
                    "home_org_id": "o1",
                    "last_sign_in_at": None,
                }
            ]
        if "FROM m.role_binding" in sql:
            return [
                {
                    "binding_id": "b1",
                    "principal_id": "p1",
                    "role": "developer",
                    "scope_type": "org",
                    "scope_id": "o1",
                    "source": "manual",
                    "expires_at": None,
                    "revoked_at": None,
                }
            ]
        if "FROM m.organization WHERE org_id" in sql:
            return [
                {
                    "org_id": "o1",
                    "slug": "o1",
                    "name": "One",
                    "status": "active",
                    "self_approval": "allowed",
                    "created_by": None,
                    "created_at": None,
                }
            ]
        return []

    def execute(self, sql: str) -> None:
        self.written.append(sql)

    def store(self) -> AccessStore:
        return AccessStore(self.query, self.execute, AccessQueries(mkt="m", dialect=PostgresDialect()))


def _reads(counting: Counting, fragment: str) -> int:
    return sum(fragment in s for s in counting.seen)


# --------------------------------------------------------------- the scope itself
def test_a_read_is_made_once_inside_a_request_and_every_time_outside_one():
    calls = []
    with request_scope():
        assert [reused("k", lambda: calls.append(1) or "v") for _ in range(3)] == ["v", "v", "v"]
    assert len(calls) == 1
    assert [reused("k", lambda: calls.append(1) or "v") for _ in range(3)] == ["v", "v", "v"] and len(calls) == 4


def test_not_found_is_reused_too_and_a_value_put_in_by_another_read_is_used():
    calls = []
    with request_scope():
        assert reused("gone", lambda: calls.append(1)) is None and reused("gone", lambda: calls.append(1)) is None
        remember("known", "from the joined read")
        assert reused("known", lambda: calls.append(1) or "again") == "from the joined read"
    assert calls == [1]


def test_forgetting_empties_the_scope_in_place_so_the_whole_request_sees_it():
    reads = []
    with request_scope():
        reused("k", lambda: reads.append(1))
        done = threading.Event()

        def another_task_of_the_request():  # the request's thread pool: same scope, copied context
            forget_all()
            done.set()

        import contextvars

        ctx = contextvars.copy_context()
        threading.Thread(target=lambda: ctx.run(another_task_of_the_request)).start()
        assert done.wait(2)
        reused("k", lambda: reads.append(1))
    assert len(reads) == 2


def test_the_end_of_the_request_ends_the_reuse_even_for_a_stream_that_goes_on():
    reads, held = [], {}

    async def request():
        with request_scope():
            held["after"] = asyncio.current_task()
            reused("k", lambda: reads.append(1) or "first")
            held["ctx"] = __import__("contextvars").copy_context()  # what a streaming response keeps running in
        return held["ctx"].run(lambda: reused("k", lambda: reads.append(1) or "second"))

    assert asyncio.run(request()) == "second" and len(reads) == 2  # the closed scope serves nothing


def test_two_requests_at_the_same_time_never_see_each_other():
    async def one(name, other_started, mine_read):
        with request_scope():
            first = reused("who", lambda: name)
            mine_read.set()
            await other_started.wait()
            return first, reused("who", lambda: "never called")

    async def both():
        a_started, b_started = asyncio.Event(), asyncio.Event()
        return await asyncio.gather(one("alice", b_started, a_started), one("bob", a_started, b_started))

    assert asyncio.run(both()) == [("alice", "alice"), ("bob", "bob")]


def test_a_scope_inside_a_scope_starts_empty_and_leaves_the_outer_one_alone():
    with request_scope():
        reused("k", lambda: "outer")
        with request_scope():
            assert reused("k", lambda: "inner") == "inner"
        assert reused("k", lambda: "again") == "outer"


# ------------------------------------------------------------------ the store's use of it
def test_person_bindings_and_organization_are_read_once_per_request():
    counting = Counting()
    store = counting.store()
    with request_scope():
        for _ in range(4):
            assert store.get_principal("p1").principal_id == "p1"
            assert [b.role for b in store.bindings_for("p1")] == ["developer"]
            assert store.get_org("o1").org_id == "o1"
    assert (
        _reads(counting, "m.principal"),
        _reads(counting, "m.role_binding"),
        _reads(counting, "m.organization"),
    ) == (1, 1, 1)
    store.get_principal("p1")
    store.get_principal("p1")  # outside a request: every time
    assert _reads(counting, "m.principal") == 3


def test_a_write_that_can_change_access_drops_what_the_request_read():
    counting = Counting()
    store = counting.store()
    with request_scope():
        store.bindings_for("p1")
        store.get_principal("p1")
        store.set_principal_status("p1", "suspended")  # a suspension in the middle of the request
        counting.principal_status = "suspended"
        assert store.get_principal("p1").status == "suspended"
        store.bindings_for("p1")
    assert counting.written and _reads(counting, "m.principal") == 2 and _reads(counting, "m.role_binding") == 2


@pytest.mark.parametrize(
    "write",
    [
        lambda s: s.touch_session("h"),
        lambda s: s.revoke_session("h"),
        lambda s: s.record_event("some.action", "p1", "o1", "x", None, "allow"),
        lambda s: s.create_session("h", "p1", "o1", "dev", s.clock()),
    ],
)
def test_a_session_touch_an_audit_row_and_a_session_change_keep_what_was_read(write):
    counting = Counting()
    store = counting.store()
    with request_scope():
        store.get_principal("p1")
        store.bindings_for("p1")
        write(store)
        store.get_principal("p1")
        store.bindings_for("p1")
    assert counting.written  # it was written ...
    assert _reads(counting, "m.principal") == 1 and _reads(counting, "m.role_binding") == 1  # ... and nothing re-read


def test_every_other_write_of_the_store_drops_the_reads():
    """A write added to the store later is safe by default: only the three named ones skip the drop."""
    import inspect

    source = inspect.getsource(AccessStore)
    quiet = [line.strip() for line in source.splitlines() if "self._execute_raw(" in line]
    assert len(quiet) == 5 and sum("self._execute(" in line for line in source.splitlines() if "def " not in line) > 20


def test_the_list_of_organizations_can_skip_the_count():
    counting = Counting()
    store = counting.store()
    store.list_orgs(limit=500, count=False)
    assert _reads(counting, "count(*)") == 0
    store.list_orgs(limit=500)
    assert _reads(counting, "count(*)") == 1
