"""The acceptance script for the background jobs (Q14, ``scripts/jobs_acceptance.py``): its own parts, without workers.

The scenarios themselves start worker processes on a Postgres queue and take minutes; they run by hand (numbers in
``docs/metrics.md``). Here: the profile it writes loads with the run's limits, and its summary counts lost jobs.
"""

import importlib.util
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("jobs_acceptance", ROOT / "scripts" / "jobs_acceptance.py")
bench = importlib.util.module_from_spec(spec)
sys.modules["jobs_acceptance"] = bench  # its dataclasses look their module up
spec.loader.exec_module(bench)


def test_the_profile_it_writes_extends_the_base_with_the_runs_limits(tmp_path):
    from lighthouse_poc.config import load_profile

    path = bench.write_profile(tmp_path, "local-postgres", "q14-test", bench.settings(4, 8799, 10.0, 8, 100))
    profile = load_profile(str(path))
    assert profile.ops_store.kind == "postgres"  # from the base profile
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
