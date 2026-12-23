"""The worker hosting test's report is safe to paste: identifiers masked, the probe's line found (no Databricks here)."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("worker_hosting_test", ROOT / "scripts" / "worker_hosting_test.py")
hosting = importlib.util.module_from_spec(spec)
sys.modules["worker_hosting_test"] = hosting
spec.loader.exec_module(hosting)


def test_identifiers_are_masked():
    mask = hosting.Masker("ep-abc.lake.internal", "someone.x")
    text = mask(
        "user someone.x@client.example at adb-1234567890123456.7.azuredatabricks.net, org 9999888877776666, "
        "host ep-abc.lake.internal, run 0a1b2c3d-1111-2222-3333-444455556666, /Workspace/Users/someone.x@client.example/f"
    )
    for leaked in ("someone", "client.example", "1234567890123456", "9999888877776666", "ep-abc", "0a1b2c3d"):
        assert leaked not in text
    assert "<host>" in text and "<number>" in text and "<id>" in text


def test_the_probe_report_line_is_found_in_job_logs():
    report = {"jobs": 3, "succeeded": 3, "store": "lakebase"}
    logs = "noise\n" + hosting.MARK + json.dumps(report) + "\nmore noise"
    assert hosting.find_probe_report(logs) == report
    assert hosting.find_probe_report("no report here") is None
    assert hosting.MARK == __import__("lighthouse_worker.probe", fromlist=["x"]).REPORT_MARK


def test_error_lines_keep_only_what_went_wrong():
    lines = hosting.error_lines("ok\nTraceback (most recent call last):\n  x\npsycopg.OperationalError: refused\nfine")
    assert lines == ["Traceback (most recent call last):", "psycopg.OperationalError: refused"]


def test_a_pooled_host_stops_the_test_with_a_report(tmp_path, monkeypatch):
    out = tmp_path / "r.txt"
    test = hosting.HostingTest(
        hosting.main.__globals__["argparse"].Namespace(
            host="ep-x-pooler.lake.internal", out=str(out), spaced=1, burst=1, app_profile="databricks-serving"
        )
    )
    with pytest.raises(SystemExit) as stop:
        test.direct_host("2 direct host")
    assert stop.value.code == 1
    text = out.read_text()
    assert "-pooler" in text and "ep-x" not in text and "WORKER HOSTING TEST" in text
