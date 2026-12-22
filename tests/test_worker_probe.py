"""The worker's self-test (Q3b): every probe job runs, the report has the numbers the hosting test records."""

import asyncio
import logging
from dataclasses import replace

from lighthouse_poc.config import load_profile
from lighthouse_worker import probe


def test_the_probe_runs_its_jobs_and_reports_wake_up_and_throughput():
    profile = load_profile("local")
    profile = replace(profile, worker=replace(profile.worker, dequeue_timeout=0.2))
    report = asyncio.run(probe.run_probe(profile, burst=6, spaced=2, logger=logging.getLogger("test")))
    assert report["jobs"] == report["succeeded"] == 8
    assert report["store"] == "none" and set(report["wake_up"]) == {"p50_ms", "p95_ms", "max_ms"}
    assert report["throughput_jobs_s"] > 0


def test_probe_jobs_are_system_jobs_without_a_person():
    assert probe.PROBE.result_kind == "small" and probe.PROBE.name == "worker.probe"
    assert probe.ping(None, probe.Ping(n=3)) == {"n": 3}
