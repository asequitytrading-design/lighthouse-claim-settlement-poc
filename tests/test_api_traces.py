"""Observability → Traces (spec-workspace-v2 A6): recent MLflow traces, summaries only, offline."""

import logging
from types import SimpleNamespace

from lighthouse_poc.api.traces import RecentTraces, experiment_link, trace_summary

LOG = logging.getLogger("test")


def _trace(trace_id, t, case=None, run=None, state="OK", assessments=()):
    return SimpleNamespace(
        info=SimpleNamespace(
            trace_id=trace_id,
            request_time=t,
            execution_duration=1500,
            state=state,
            experiment_id="7",
            tags={
                "mlflow.traceName": "evaluate_case",
                "lighthouse.prompt_version": "v4",
                **({"lighthouse.case_id": case} if case else {}),
            },
            request_metadata={"mlflow.sourceRun": run} if run else {},
            assessments=[SimpleNamespace(feedback=SimpleNamespace(value=v)) for v in assessments],
        ),
        data=SimpleNamespace(request='{"claim_narrative": "never listed"}', response="{}"),
    )


def test_recent_traces_are_newest_first_without_bodies():
    traces = [_trace("a", 1000, case="CSET-1", run="r1", assessments=("yes", "no")), _trace("b", 3000)]
    svc = RecentTraces(
        lambda exps, n: traces, lambda: ["7", "7", None], experiment_link(None, "http://localhost:5000"), LOG
    )
    out = svc.recent()
    assert out["status"] == "ok" and [r["trace_id"] for r in out["traces"]] == ["b", "a"]
    a = out["traces"][1]
    assert (
        a["case_id"] == "CSET-1"
        and a["run_id"] == "r1"
        and a["prompt_version"] == "v4"
        and a["assessments"] == 2
        and a["assessments_failed"] == 1
    )
    assert a["mlflow_url"] == "http://localhost:5000/#/experiments/7/traces" and out["experiments"] == ["7"]
    assert "never listed" not in str(out)


def test_recent_traces_report_mlflow_failures_instead_of_raising():
    def broken(exps, n):
        raise ConnectionError("mlflow down")

    out = RecentTraces(broken, lambda: ["7"], experiment_link(None, None), LOG).recent()
    assert out["status"] == "skipped" and "ConnectionError" in out["detail"] and out["traces"] == []
    none = RecentTraces(broken, lambda: [], experiment_link(None, None), LOG).recent()
    assert none["status"] == "skipped" and "No MLflow experiment" in none["detail"]


def test_experiment_links_per_host():
    assert (
        experiment_link("https://ws.example.com/", "databricks")("9")
        == "https://ws.example.com/ml/experiments/9/traces"
    )
    assert experiment_link(None, "sqlite:///mlflow.db")("9") is None
    assert trace_summary(_trace("c", None), experiment_link(None, None))["time_ms"] is None
