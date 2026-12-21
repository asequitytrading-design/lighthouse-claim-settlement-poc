"""PF3: a session's last-seen time is written at most once per interval, however many requests arrive, and idle expiry
and suspension work as before (docs/spec-performance.md, PF3)."""

import logging
import threading
from datetime import datetime, timedelta, timezone

import pytest

from lighthouse_poc.access import RoleCatalog
from lighthouse_poc.access.authorizer import Authorizer
from lighthouse_poc.access.memory_store import MemoryAccessStore
from lighthouse_poc.access.model import Scope
from lighthouse_poc.access.signin import TOUCH_EVERY, SignInService, hash_token
from lighthouse_poc.platform.access_queries import AccessQueries
from lighthouse_poc.platform.dialect import PostgresDialect

LOG = logging.getLogger("test.session_touch")
START = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.now = START

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


class World:
    def __init__(self, idle_minutes=60.0):
        self.clock = Clock()
        self.store = MemoryAccessStore(LOG, clock=self.clock)
        self.signin = SignInService(
            self.store, Authorizer(RoleCatalog.load(), self.store, mode="enforce"), idle_minutes=idle_minutes
        )
        self.person = self.store.create_principal(
            email="p@example.com",
            display_name="P",
            home_org_id="agenticplatform",
            status="active",
            email_key="p@example.com",
        )
        self.store.add_binding(self.person.principal_id, "developer", Scope.org("agenticplatform"), "manual")
        self.token = "token-1"
        self.store.create_session(
            hash_token(self.token),
            self.person.principal_id,
            "agenticplatform",
            "dev",
            self.clock() + timedelta(hours=8),
        )
        self.touches = 0
        original = self.store.touch_session

        def counting(*args, **kwargs):
            self.touches += 1
            return original(*args, **kwargs)

        self.store.touch_session = counting

    def seen(self):
        return self.store.get_session(hash_token(self.token)).last_seen_at


def test_requests_arriving_together_with_a_stale_time_write_it_once():
    w = World()
    w.clock.advance(minutes=5)  # the stored time is five minutes old: a touch is due
    n = 24
    all_have_read = threading.Barrier(n)
    read = w.store.resolve_session

    def read_then_wait(*args, **kwargs):
        found = read(*args, **kwargs)
        all_have_read.wait(5)  # every request holds the stale time before any of them writes: the race, forced
        return found

    w.store.resolve_session = read_then_wait
    results = []
    threads = [threading.Thread(target=lambda: results.append(w.signin.resolve(w.token))) for _ in range(n)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(results) == n and all(r is not None for r in results)  # nobody was refused
    assert w.touches == 1 and w.seen() == w.clock()


def test_no_write_while_the_time_is_fresh_and_one_when_the_interval_has_passed():
    w = World()
    w.clock.advance(seconds=30)
    for _ in range(5):
        assert w.signin.resolve(w.token) is not None
    assert w.touches == 0 and w.seen() == START  # fresh enough: nothing written
    w.clock.advance(seconds=TOUCH_EVERY.total_seconds())
    for _ in range(5):
        assert w.signin.resolve(w.token) is not None
    assert w.touches == 1


def test_the_next_interval_writes_again_once():
    w = World()
    w.clock.advance(minutes=2)
    w.signin.resolve(w.token)
    w.signin.resolve(w.token)
    assert w.touches == 1
    w.clock.advance(minutes=2)
    w.signin.resolve(w.token)
    w.signin.resolve(w.token)
    assert w.touches == 2


def test_a_clock_set_back_does_not_stop_the_writes():
    w = World()
    w.clock.advance(minutes=5)
    w.signin.resolve(w.token)
    assert w.touches == 1
    w.clock.advance(minutes=-4)  # the clock jumps back: the age is negative, not "recent"
    w.store.sessions[hash_token(w.token)] = w.store.sessions[hash_token(w.token)].__class__(
        **{**vars(w.store.sessions[hash_token(w.token)]), "last_seen_at": START}
    )
    w.signin.resolve(w.token)
    assert w.touches == 2


def test_a_failed_write_is_tried_again_by_the_next_request():
    w = World()
    w.clock.advance(minutes=5)
    original = w.store.touch_session
    calls = []

    def failing(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("the store hiccuped")
        return original(*args, **kwargs)

    w.store.touch_session = failing
    with pytest.raises(OSError):
        w.signin.resolve(w.token)
    assert w.signin.resolve(w.token) is not None and len(calls) == 2 and w.seen() == w.clock()


def test_idle_expiry_still_ends_a_session_on_time():
    w = World(idle_minutes=30.0)
    w.clock.advance(minutes=29)
    assert w.signin.resolve(w.token) is not None  # still within the idle limit: touched
    assert w.seen() == w.clock()
    w.clock.advance(minutes=29)
    assert w.signin.resolve(w.token) is not None  # the touch restarted the idle time
    w.clock.advance(minutes=31)
    assert w.signin.resolve(w.token) is None  # 31 minutes without a request: over


def test_a_person_who_keeps_using_the_app_is_not_logged_out_by_the_idle_limit():
    w = World(idle_minutes=10.0)
    for _ in range(40):  # a request every 30 s for 20 minutes
        w.clock.advance(seconds=30)
        assert w.signin.resolve(w.token) is not None
    assert w.touches >= 10  # about one a minute, not one a request


def test_a_suspension_ends_the_sessions_at_once():
    w = World()
    assert w.signin.resolve(w.token) is not None
    w.store.set_principal_status(w.person.principal_id, "suspended")
    assert w.signin.resolve(w.token) is None


def test_the_conditional_write_changes_a_session_only_when_it_is_older():
    w = World()
    w.clock.advance(minutes=5)
    cutoff = w.clock() - TOUCH_EVERY
    MemoryAccessStore.touch_session(w.store, hash_token(w.token), only_if_older_than=cutoff)
    first = w.seen()
    assert first == w.clock()
    w.clock.advance(seconds=10)
    MemoryAccessStore.touch_session(w.store, hash_token(w.token), only_if_older_than=w.clock() - TOUCH_EVERY)
    assert w.seen() == first  # written a moment ago: not again


def test_the_sql_of_the_conditional_write_names_the_age():
    queries = AccessQueries(mkt="m", dialect=PostgresDialect())
    cutoff = START
    plain = queries.touch_session("h", START)
    guarded = queries.touch_session("h", START, only_if_older_than=cutoff)
    assert "last_seen_at <" not in plain.split("WHERE")[1]
    assert guarded.split("WHERE")[1].count("last_seen_at <") == 1 and "revoked_at IS NULL" in guarded


def test_sign_in_asks_for_the_conditional_write_with_the_age_of_one_interval():
    """The claim that a second process cannot repeat the write rests on this call: it must carry the cutoff."""
    w = World()
    w.clock.advance(minutes=5)
    asked = []
    original = w.store.touch_session
    w.store.touch_session = lambda *args, **kwargs: (asked.append((args, kwargs)), original(*args, **kwargs))[1]
    w.signin.resolve(w.token)
    ((args, kwargs),) = asked
    assert args == (hash_token(w.token),) and kwargs == {"only_if_older_than": w.clock() - TOUCH_EVERY}


def test_two_processes_that_both_read_the_stale_time_change_the_row_once():
    """Two sign-in services on one store are two processes: neither knows the other's throttle."""
    w = World()
    other = SignInService(w.store, Authorizer(RoleCatalog.load(), w.store, mode="enforce"), idle_minutes=60.0)
    w.clock.advance(minutes=5)
    both_have_read = threading.Barrier(2)
    read = w.store.resolve_session

    def read_then_wait(*args, **kwargs):
        found = read(*args, **kwargs)
        both_have_read.wait(5)  # each holds the stale time before either writes
        return found

    w.store.resolve_session = read_then_wait
    changed = []
    plain = MemoryAccessStore.touch_session

    def watching(session_hash, active_org_id=None, only_if_older_than=None):
        before = w.store.sessions[session_hash]
        plain(w.store, session_hash, active_org_id, only_if_older_than)
        changed.append(w.store.sessions[session_hash] is not before)  # did this write change the row?

    w.store.touch_session = watching
    threads = [threading.Thread(target=svc.resolve, args=(w.token,)) for svc in (w.signin, other)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(changed) == 2 and sorted(changed) == [False, True]  # both asked, one changed the row
    assert w.seen() == w.clock()
