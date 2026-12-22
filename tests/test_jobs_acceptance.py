"""The acceptance script for the background jobs (Q14, ``scripts/jobs_acceptance.py``): its own parts, without workers.

The scenarios themselves start worker processes on a Postgres queue and take minutes; they run by hand (numbers in
``docs/metrics.md``). Here: the profile it writes loads with the run's limits, and its summary counts lost jobs.
"""

import importlib.util
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("jobs_acceptance", ROOT / "scripts" / "jobs_acceptance.py")
bench = importlib.util.module_from_spec(spec)
sys.modules["jobs_acceptance"] = bench  # its dataclasses look their module up
spec.loader.exec_module(bench)


def test_the_profile_it_writes_extends_the_base_with_the_runs_limits(tmp_path):
    from lighthouse_poc.config import load_profile

    path = bench.write_profile(
        tmp_path, "local-postgres", "q14-test", bench.settings(4, 8799, 10.0, 8, 100, schema="lh_q14_abcd1234")
    )
    profile = load_profile(str(path))
    assert profile.ops_store.kind == "postgres"  # from the base profile
    # Q14 review: the run's own schema, never the shared queue, and no schedules (a new schema makes all of them due)
    assert profile.ops_store.schema == "lh_q14_abcd1234" != load_profile("local-postgres").ops_store.schema
    assert profile.worker.schedules is False
    assert (profile.worker.mode, profile.worker.health_port, profile.worker.heartbeat_timeout) == (
        "service",
        8799,
        10.0,
    )
    assert profile.jobs.queued_per_person == 100
    assert dict(profile.jobs.kinds)["platform.probe"] == {"per_person": 4, "per_org": 1000}


@dataclass
class _Status:
    value: str


@dataclass
class _Job:
    status: _Status
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    result: dict | None


def test_the_summary_counts_a_job_that_never_ended_as_lost():
    t0 = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    done = [
        _Job(
            _Status("succeeded"), t0, t0 + timedelta(seconds=n), t0 + timedelta(seconds=n + 2), {"worker": f"h:{n % 2}"}
        )
        for n in range(4)
    ]
    stuck = _Job(_Status("running"), t0, t0 + timedelta(seconds=1), None, None)
    run = bench.summarise(bench.Run("scaling", 2, 5, 2000), [*done, stuck, None], t0.timestamp())
    assert run.lost == 2  # the running one and the one that is missing
    assert run.statuses == {"succeeded": 4, "running": 1, "missing": 1}
    assert run.by_worker == {"h:0": 2, "h:1": 2, "-": 2}
    assert run.seconds == 5.0 and run.per_minute == 48.0  # 4 ended within 5 s
    assert "| scaling | 2 | 5 × 2000 |" in bench.table([run])


def test_it_never_names_or_drops_a_schema_it_did_not_make():
    """Q14 review: its workers on the shared schema took people's running jobs; only a run schema is accepted."""
    with pytest.raises(ValueError):
        bench.settings(4, 0, 10.0, 8, 100, schema="lighthouse_ops")

    class _Store:
        schema = "lighthouse_ops"

    with pytest.raises(ValueError):
        bench.drop_schema(_Store())


def test_leftovers_are_cancelled_as_the_person_who_queued_them(caplog):
    """Q14 review: it cancelled every leftover as the first person, so the second person's stayed queued."""

    @dataclass
    class _Left:
        job_id: str
        principal_id: str
        org_id: str
        status: _Status

    cancelled, jobs = [], [_Left("a", "p1", "org-1", _Status("queued")), _Left("b", "p2", "org-2", _Status("queued"))]
    jobs.append(_Left("c", "p3", "org-3", _Status("running")))

    class _Service:
        def cancel(self, who, job_id):
            if job_id == "c":
                raise RuntimeError("store away")
            cancelled.append((who.principal_id, who.org_id, job_id))

    b = bench.Bench.__new__(bench.Bench)
    b.service, b.jobs = _Service(), lambda ids: jobs
    with caplog.at_level("WARNING", logger="jobs_acceptance"):
        b.cancel_leftovers(["a", "b", "c"])
    assert cancelled == [("p1", "org-1", "a"), ("p2", "org-2", "b")]
    assert "leftover job not cancelled" in caplog.text  # a failure is said, never swallowed


URL = os.environ.get("LIGHTHOUSE_TEST_PG_URL")


@pytest.mark.skipif(not URL, reason="LIGHTHOUSE_TEST_PG_URL not set (local Postgres only)")
def test_a_run_works_in_its_own_schema_and_drops_it(tmp_path, monkeypatch):
    """The run's queue is a new schema at head: a job on the shared schema is not in it, and it is gone afterwards."""
    import yaml
    from sqlalchemy import create_engine, text

    from lighthouse_poc.platform.ops_store import sqlalchemy_url

    base = tmp_path / "pg-base.yaml"
    base.write_text(
        yaml.safe_dump({"extends": "local-postgres", "ops_store": {"kind": "postgres", "url": URL}}), encoding="utf-8"
    )
    engine = create_engine(sqlalchemy_url(URL))
    try:
        with bench.run_schema(str(base)) as schema:
            assert schema.startswith(bench.RUN_SCHEMA_PREFIX)
            with engine.connect() as c:
                tables = {
                    r[0]
                    for r in c.execute(
                        text("SELECT table_name FROM information_schema.tables WHERE table_schema = :s"), {"s": schema}
                    )
                }
                assert "job" in tables and any(t.startswith("lh_") for t in tables)  # ours and PgQueuer's
                assert c.execute(text(f"SELECT count(*) FROM {schema}.job")).scalar() == 0  # nobody else's jobs
        with engine.connect() as c:
            gone = c.execute(
                text("SELECT count(*) FROM information_schema.schemata WHERE schema_name = :s"), {"s": schema}
            ).scalar()
        assert gone == 0
    finally:
        engine.dispose()
