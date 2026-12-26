"""Operational store on a real Postgres (Q1, ADR-048): our chain up and down, PgQueuer's upgrade idempotent.

Runs only when LIGHTHOUSE_TEST_PG_URL points at a local Postgres (scripts/check_before_pr.py sets it). Each run uses
its own schema and drops it afterwards. Never point it at a shared database.
"""

import logging
import os
import uuid

import pytest

URL = os.environ.get("LIGHTHOUSE_TEST_PG_URL")
ACCESS_TABLES = {
    "organization",
    "principal",
    "principal_identity",
    "role_binding",
    "idp_group_mapping",
    "auth_session",
    "access_audit",
}
INDEX_TABLES = {"prompt_index", "prompt_version_index", "experiment_index", "index_state"}
pytestmark = pytest.mark.skipif(not URL, reason="LIGHTHOUSE_TEST_PG_URL not set (local Postgres only)")
LOG = logging.getLogger("test")


@pytest.fixture()
def store():
    from sqlalchemy import create_engine, text

    from lighthouse_poc.config import OpsStoreConfig
    from lighthouse_poc.platform.ops_store import OpsStore, sqlalchemy_url

    try:
        import pgqueuer  # noqa: F401
    except ImportError:  # never a silent skip of the Postgres tests (X-50): say what to install
        pytest.fail("PgQueuer is missing: install the extra 'jobs' (python3 scripts/setup_local.py)")
    schema = f"t_ops_{uuid.uuid4().hex[:8]}"
    yield OpsStore(OpsStoreConfig(kind="postgres", url=URL, schema=schema))
    engine = create_engine(sqlalchemy_url(URL))
    with engine.begin() as connection:
        connection.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
    engine.dispose()


def _tables(store):
    from sqlalchemy import text

    engine = store.engine()
    with engine.connect() as connection:
        rows = (
            connection.execute(
                text("SELECT table_name FROM information_schema.tables WHERE table_schema = :s"), {"s": store.schema}
            )
            .scalars()
            .all()
        )
    engine.dispose()
    return set(rows)


def test_upgrade_downgrade_and_upgrade_again(store):
    from lighthouse_poc.platform.ops_store import BEHIND, OK, OpsMigrator, ops_status

    migrator = OpsMigrator(store, LOG)
    assert migrator.current() == []
    migrator.upgrade()
    assert migrator.current() == ["ops_0005"]
    assert {"job", "job_event", "schedule_run", "ops_alembic_version", "lh_pgqueuer"} <= _tables(store)
    assert ACCESS_TABLES <= _tables(store)  # PF8: the access store's tables
    assert INDEX_TABLES <= _tables(store)  # PF12: the index of prompts and experiments
    assert ops_status(store.config, LOG).status == OK
    migrator.downgrade("base")
    assert migrator.current() == [] and not ({"job", "job_event", "schedule_run"} | ACCESS_TABLES) & _tables(store)
    assert "lh_pgqueuer" in _tables(store)  # PgQueuer's tables stay
    assert ops_status(store.config, LOG).status == BEHIND
    migrator.upgrade()
    assert migrator.current() == ["ops_0005"] and ops_status(store.config, LOG).status == OK
    migrator.downgrade("ops_0004")  # one step back: only the index tables go (PF12)
    assert migrator.current() == ["ops_0004"] and not INDEX_TABLES & _tables(store) and ACCESS_TABLES <= _tables(store)
    migrator.downgrade("ops_0003")  # one more: only the access tables go (PF8)
    assert migrator.current() == ["ops_0003"] and not ACCESS_TABLES & _tables(store) and "job" in _tables(store)
    migrator.downgrade("ops_0001")  # two more: only schedule_run goes
    assert migrator.current() == ["ops_0001"] and "schedule_run" not in _tables(store) and "job" in _tables(store)


def test_pgqueuer_upgrade_is_idempotent(store):
    from lighthouse_poc.platform.ops_store import OpsMigrator

    migrator = OpsMigrator(store, LOG)
    migrator.upgrade()
    before = _tables(store)
    migrator.queue_upgrade()
    migrator.queue_upgrade()
    assert _tables(store) == before and migrator.queue_ready()


def test_job_rules_hold_in_the_database(store):
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    from lighthouse_poc.platform.ops_store import OpsMigrator

    OpsMigrator(store, LOG).upgrade(queue=False)
    engine = store.engine()
    s = store.schema
    try:
        with engine.begin() as c:
            c.execute(
                text(
                    f"INSERT INTO {s}.job (job_id, kind, dedupe_key, status) VALUES "
                    "('j1', 'eval.run', 'k', 'succeeded')"
                )
            )
            c.execute(text(f"INSERT INTO {s}.job_event (job_id, seq, kind, message) VALUES ('j1', 1, 'progress', 'x')"))
        with pytest.raises(IntegrityError):  # the same key also after the job finished (QD-4)
            with engine.begin() as c:
                c.execute(text(f"INSERT INTO {s}.job (job_id, kind, dedupe_key) VALUES ('j2', 'eval.run', 'k')"))
        with engine.begin() as c:  # another kind may use the same key
            c.execute(text(f"INSERT INTO {s}.job (job_id, kind, dedupe_key) VALUES ('j3', 'dataset.import', 'k')"))
        for bad in ("status", "progress"):
            with pytest.raises(IntegrityError):
                with engine.begin() as c:
                    value = "'lost'" if bad == "status" else "1.5"
                    c.execute(text(f"INSERT INTO {s}.job (job_id, kind, {bad}) VALUES ('j4', 'x', {value})"))
        with engine.begin() as c:  # events go with their job
            c.execute(text(f"DELETE FROM {s}.job WHERE job_id = 'j1'"))
            assert c.execute(text(f"SELECT count(*) FROM {s}.job_event")).scalar() == 0
    finally:
        engine.dispose()


def test_grant_lets_another_role_use_the_store_without_owning_it(store):
    """Q3b: what `lighthouse platform ops grant` gives the app's service principal, on a real Postgres."""
    from sqlalchemy import text

    from lighthouse_poc.platform.ops_store import OpsMigrator

    migrator = OpsMigrator(store, LOG)
    migrator.upgrade("head", queue=False)
    role = f"t_app_{uuid.uuid4().hex[:8]}"
    engine = store.engine()
    try:
        with engine.begin() as connection:
            connection.execute(text(f'CREATE ROLE "{role}"'))
        assert migrator.grant(role) == 5 and migrator.grant(role) == 5  # re-runnable
        with engine.begin() as connection:

            def can(privilege):
                return connection.execute(
                    text("SELECT has_table_privilege(:r, :t, :p)"),
                    {"r": role, "t": f"{store.schema}.job", "p": privilege},
                ).scalar()

            assert can("INSERT") and can("UPDATE") and can("SELECT")
            assert not connection.execute(
                text("SELECT has_schema_privilege(:r, :s, 'CREATE')"), {"r": role, "s": store.schema}
            ).scalar()
    finally:
        with engine.begin() as connection:
            connection.execute(text(f'DROP OWNED BY "{role}"'))
            connection.execute(text(f'DROP ROLE IF EXISTS "{role}"'))
        engine.dispose()


def test_the_access_engine_sends_no_begin_or_rollback_around_a_read(store):
    """PF8: the access store reads on every request; a transaction around each read cost three round trips, not one."""
    from sqlalchemy import text

    engine = store.engine(pre_ping=False, autocommit=True)
    with engine.connect() as connection:
        assert connection.connection.dbapi_connection.autocommit is True  # psycopg sends no BEGIN
        assert connection.execute(text("SELECT 1")).scalar() == 1
        assert connection.exec_driver_sql("SHOW transaction_isolation").scalar()  # a plain read still works
    engine.dispose()
    default = store.engine()
    with default.connect() as connection:
        assert connection.connection.dbapi_connection.autocommit is False  # the jobs keep their transactions
    default.dispose()
