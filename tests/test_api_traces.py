"""Observability → Traces (spec-workspace-v2 A6): recent MLflow traces, summaries only, offline."""

import logging
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from lighthouse_poc.api.traces import RecentTraces, experiment_link, trace_summary
from tests.test_access_enforcement import Person, _app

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


# ------------------------------------------------------- only the active organization's traces (X-76)
def _traced_app(mode: str, runs):
    """Traces of one run of each organization's prompt and one without a run, behind the real route and access."""
    app, runtime, _ = _app(mode)
    traces = [
        _trace("ours", 3000, case="OURS", run="run-ours"),
        _trace("theirs", 2000, case="THEIRS", run="run-theirs"),
        _trace("no-run", 1000),
    ]
    searches = []
    services = app.state.services
    services._traces = RecentTraces(
        lambda exps, n: searches.append(exps) or traces,
        lambda: ["7", "8"],
        experiment_link(None, "http://localhost:5000"),
        LOG,
    )
    services._evaluations = SimpleNamespace(runs=runs)
    for name, org in (("lh.claims.ours", "agenticplatform"), ("lh.claims.theirs", "group-benefits")):
        runtime.store.assign_resource("prompt", name, org, "someone")
    return app, searches


def _runs(limit):
    return [
        {"run_id": "run-ours", "prompt_name": "lh.claims.ours", "experiment_id": "7"},
        {"run_id": "run-theirs", "prompt_name": "lh.claims.theirs", "experiment_id": "8"},
    ]


def _ids(response) -> list[str]:
    assert response.status_code == 200, response.text
    return [t["trace_id"] for t in response.json()["traces"]]


def test_each_organization_sees_the_traces_of_its_own_runs_from_one_cached_search():
    app, searches = _traced_app("enforce", _runs)
    ours, theirs = Person(app, "ap-reviewer"), Person(app, "gb-admin")
    first = ours.get("/api/traces/recent")
    assert _ids(first) == ["ours"] and "THEIRS" not in first.text and "run-theirs" not in first.text
    assert first.json()["experiments"] == ["7"] and "you can see" in first.json()["detail"]
    other = theirs.get("/api/traces/recent")  # answered from the cache the first call filled
    assert _ids(other) == ["theirs"] and "OURS" not in other.text
    assert _ids(ours.get("/api/traces/recent")) == ["ours"] and len(searches) == 1


def test_no_trace_is_shown_when_whose_they_are_cannot_be_read():
    def broken(limit):
        raise ConnectionError("platform store down")

    app, _ = _traced_app("enforce", broken)
    body = Person(app, "ap-reviewer").get("/api/traces/recent").json()
    assert body["status"] == "skipped" and body["traces"] == [] and "experiments" not in body


@pytest.mark.parametrize("mode", ["off", "audit"])
def test_without_enforced_access_every_trace_is_listed_as_before(mode):
    app, _ = _traced_app(mode, _runs)
    client = TestClient(app)
    response = client.get("/api/traces/recent")
    assert _ids(response) == ["ours", "theirs", "no-run"] and "detail" not in response.json()
