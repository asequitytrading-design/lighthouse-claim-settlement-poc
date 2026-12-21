"""The PgQueuer spike's pure helpers (Q0). The spike itself runs by hand against a database (ADR-048)."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "spike_pgqueuer", Path(__file__).resolve().parents[1] / "scripts" / "spike_pgqueuer.py")
spike = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = spike          # dataclasses resolve the module by name
SPEC.loader.exec_module(spike)


def test_percentile_nearest_rank():
    values = [float(v) for v in range(1, 101)]
    assert spike.percentile(values, 50) == 50.0
    assert spike.percentile(values, 95) == 95.0
    assert spike.percentile([3.0], 95) == 3.0
    assert spike.percentile([], 50) is None


def test_summarise_ms_converts_seconds():
    summary = spike.summarise_ms([0.010, 0.020, 0.030])
    assert summary == {"n": 3, "p50_ms": 20.0, "p95_ms": 30.0, "max_ms": 30.0, "mean_ms": 20.0}
    assert spike.summarise_ms([]) == {"n": 0}


def test_plain_dsn_drops_the_driver_suffix():
    assert spike.plain_dsn("postgresql+psycopg://u:p@h:5434/db") == "postgresql://u:p@h:5434/db"
    assert spike.plain_dsn("postgresql://u@h/db") == "postgresql://u@h/db"


@pytest.mark.parametrize("name", ["lighthouse_ops_spike", "lh_", "ops2"])
def test_identifier_accepts_safe_names(name):
    assert spike.identifier(name) == name


@pytest.mark.parametrize("name", ["", "Ops", "ops;drop", "2ops", "ops-x", "ops schema"])
def test_identifier_refuses_anything_else(name):
    with pytest.raises(spike.SpikeError):
        spike.identifier(name)


def test_plan_is_empty_reads_the_cli_message():
    assert spike.plan_is_empty("PgQueuer schema is already up to date.")
    assert not spike.plan_is_empty("CREATE SCHEMA IF NOT EXISTS lighthouse_ops;")


def test_parser_defaults_stay_local_and_throwaway():
    args = spike.parser().parse_args(["all", "--dsn", "postgresql://u@h/db"])
    assert args.schema == "lighthouse_ops_spike" and args.prefix == "lh_" and not args.keep


@pytest.mark.parametrize("name", ["lighthouse_ops", "public", "lighthouse_app", "ops_spike_x"])
def test_spike_schema_refuses_a_schema_it_must_not_drop(name):
    with pytest.raises(spike.SpikeError):
        spike.spike_schema(name)


def test_spike_schema_accepts_a_throwaway_name():
    assert spike.spike_schema("lighthouse_ops_spike") == "lighthouse_ops_spike"


def test_tail_keeps_the_end_of_a_log(tmp_path):
    log = tmp_path / "w.log"
    log.write_text("x" * 1000 + "the cause")
    assert spike.tail(log, chars=20).endswith("the cause")
    assert spike.tail(tmp_path / "missing.log").startswith("(no log")


def test_a_worker_that_cannot_start_reports_why():
    target = spike.Target("postgresql://nobody@127.0.0.1:1/none", "lighthouse_ops_spike", "lh_", "test")
    workers = spike.Workers(target)
    with pytest.raises(spike.SpikeError) as caught:
        workers.start("broken", ready_timeout=60)
    message = str(caught.value)
    assert "did not start" in message and "Error" in message          # the worker's own error, not only an exit code
    workers.remove_logs()
