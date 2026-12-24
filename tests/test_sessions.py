"""Session stores and the semantic cache (Postgres tests need LIGHTHOUSE_TEST_PG_DSN or the local
demo-pg container; they are skipped otherwise, e.g. in CI)."""

import os
import uuid

import pytest

from lighthouse_poc.sessions.cache import MemorySemanticCache, cosine
from lighthouse_poc.sessions.store import Message, SqliteSessionStore, _now

DSN = os.environ.get(
    "LIGHTHOUSE_TEST_PG_DSN", "postgresql://lighthouse:lighthouse-local-only@localhost:5434/lighthouse_demo"
)


def _pg_available() -> bool:
    try:
        import psycopg

        with psycopg.connect(DSN, connect_timeout=2):
            return True
    except Exception:
        return False


def _check_store(store):
    session = store.create("Prepare CSET-LTD-002", "alt-qwen-next")
    store.append(session.session_id, Message("user", "hello", _now()))
    store.append(session.session_id, Message("assistant", "hi", _now(), {"tools": [{"name": "x"}]}))
    loaded = store.get(session.session_id)
    assert [m.role for m in loaded.messages] == ["user", "assistant"]
    assert loaded.messages[1].meta == {"tools": [{"name": "x"}]}
    assert any(s.session_id == session.session_id for s in store.list())
    _check_turns(store, session.session_id)
    store.delete(session.session_id)
    assert store.get(session.session_id) is None
    assert store.turn("turn-1") is None  # a conversation's turns go with it


def _check_turns(store, session_id):
    """Q11: a turn queued by the API, started by the worker, its events read from a point on, then ended."""
    store.start_turn(session_id, "turn-1", "queued", fresh=False)
    store.start_turn(session_id, "turn-1", "running")  # the worker
    store.start_turn(session_id, "turn-1", "queued", fresh=False)  # the API, late: never resets the worker's turn
    assert store.turn("turn-1").status == "running" and store.open_turn(session_id).turn_id == "turn-1"
    assert [store.add_turn_event("turn-1", {"type": t}) for t in ("tool_call", "answer")] == [1, 2]
    assert store.turn("turn-1", after=1).events == [{"type": "answer", "seq": 2}]
    store.set_turn_status("turn-1", "done")
    assert store.open_turn(session_id) is None and not store.turn("turn-1").open
    store.start_turn(session_id, "turn-1", "running")  # handed on to another worker: starts again, events cleared
    assert store.turn("turn-1").events == []


def test_sqlite_store_round_trip():
    _check_store(SqliteSessionStore(":memory:"))
    _check_owners(SqliteSessionStore(":memory:"))


def _check_owners(store):
    """AC10: conversations carry principal + org; a person lists their own and their org's older ones."""
    mine = store.create("mine", agent_id="claims_copilot", principal_id="p1", org_id="group-benefits")
    other = store.create("other", agent_id="claims_copilot", principal_id="p2", org_id="group-benefits")
    legacy = store.create("legacy", agent_id="claims_copilot")
    assert store.get(mine.session_id).principal_id == "p1" and store.get(mine.session_id).org_id == "group-benefits"
    listed = {s.session_id for s in store.list(principal_id="p1", org_id="group-benefits")}
    assert mine.session_id in listed and other.session_id not in listed and legacy.session_id not in listed
    ap = {s.session_id for s in store.list(principal_id="p3", org_id="agenticplatform")}
    assert legacy.session_id in ap and mine.session_id not in ap
    assert {mine.session_id, other.session_id, legacy.session_id} <= {s.session_id for s in store.list(limit=500)}
    assert not store.get(other.session_id).visible_to("p1", "group-benefits")
    for s in (mine, other, legacy):
        store.delete(s.session_id)


def test_sqlite_store_created_before_access_control_gains_owner_columns(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE chat_session (session_id TEXT PRIMARY KEY, title TEXT NOT NULL, model TEXT, "
        "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, agent_id TEXT NOT NULL DEFAULT 'claims_copilot');"
        "INSERT INTO chat_session VALUES ('s0', 't', NULL, 'a', 'a', 'claims_copilot');"
    )
    conn.commit()
    conn.close()
    store = SqliteSessionStore(path)
    old = store.get("s0")
    assert old.principal_id is None and old.visible_to("anyone", "agenticplatform")


def test_memory_cache_hits_only_similar_questions_in_the_namespace():
    cache = MemorySemanticCache()
    cache.store("guidance:a", [1.0, 0.0, 0.0], {"status": "ok"})
    assert cache.lookup("guidance:a", [0.99, 0.05, 0.0], 0.95)["payload"] == {"status": "ok"}
    assert cache.lookup("guidance:a", [0.5, 0.8, 0.0], 0.95) is None  # different question
    assert cache.lookup("guidance:b", [1.0, 0.0, 0.0], 0.95) is None  # other index/model
    assert cache.stats()["hits"] == 1 and cache.clear() == 1
    assert round(cosine([1, 0], [0, 1]), 3) == 0.0


def test_guidance_search_serves_repeated_questions_from_the_cache():
    from tests.test_claims_copilot_tools import _Embedder, _vs
    from lighthouse_poc.agents.claims_copilot.tools import GUIDANCE_SPEC
    from lighthouse_poc.agents.tools.databricks_tools import GuidanceSearchTool

    cache = MemorySemanticCache()
    tool = GuidanceSearchTool(_vs([0.7]), _Embedder(), GUIDANCE_SPEC, cache=cache, cache_namespace="guidance:test")
    first = tool.run({"query": "police report missing"})
    second = tool.run({"query": "police report missing"})
    assert first.status == second.status == "ok" and "cache" not in first.data
    assert second.data["cache"]["hit"] and second.summary.endswith("cache hit")
    assert second.content == first.content and cache.stats()["entries"] == 1


@pytest.mark.skipif(not _pg_available(), reason="no local Postgres (docker compose up -d demo-pg)")
def test_postgres_store_and_pgvector_cache():
    from lighthouse_poc.sessions.postgres import Connector, PgSemanticCache, PostgresSessionStore

    connector = Connector(dsn=DSN)
    _check_store(PostgresSessionStore(connector))
    _check_owners(PostgresSessionStore(connector))
    cache = PgSemanticCache(connector)  # 1024-d, like the app
    namespace = f"test:{uuid.uuid4().hex}"

    def vec(*head):
        return list(head) + [0.0] * (1024 - len(head))

    cache.store(namespace, vec(1.0, 0.0), {"status": "ok", "content": {"q": 1}})
    hit = cache.lookup(namespace, vec(0.99, 0.05), 0.95)
    assert hit["payload"]["content"] == {"q": 1} and hit["similarity"] > 0.95
    assert cache.lookup(namespace, vec(0.0, 1.0), 0.95) is None
    assert cache.clear(namespace) == 1
    assert "localhost:5434" in connector.describe() and "lighthouse-local-only" not in connector.describe()
