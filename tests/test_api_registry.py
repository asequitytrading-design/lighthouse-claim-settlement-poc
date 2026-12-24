"""Demo API: Prompt Registry review flow, published-prompt Playground, evaluations and the
filterable usage dashboard (offline: in-memory registry, MLflow client and warehouse fakes)."""

import json
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from lighthouse_poc.api import usage_dashboard as ud
from lighthouse_poc.api.app import create_app
from lighthouse_poc.api.evaluations import EvaluationService
from lighthouse_poc.api.registry import PromptRegistryService
from lighthouse_poc.api.services import AppServices
from lighthouse_poc.api.settings import AppSettings
from lighthouse_poc.approval import TAG, ApprovalService
from lighthouse_poc.config import load_profile
from lighthouse_poc.exceptions import PromptRegistryError
from lighthouse_poc.review import BLOCKED, READY
from lighthouse_poc.rubric import load_spec
from lighthouse_poc.sessions.store import SqliteSessionStore

from job_harness import EVERYONE, Worker, dataset_worker, finished, playground

LOG = logging.getLogger("test")
NAME = "workspace.dev_alex_lighthouse.claim_settlement_review"
SPEC = load_spec("claim_settlement_review")
CASE = {
    "case_id": "CSET-STD-001",
    "product_segment": "short_term_disability",
    "claim_narrative": "n",
    "submitted_documents": ["employer statement"],
    "policy_or_benefit_context": "synthetic",
}


class Store:
    """Shared state of the fake registry and MLflow client."""

    def __init__(self):
        self.versions = {
            v: SimpleNamespace(
                version=v,
                template=f"System prompt v{v}. Return JSON only.",
                tags={},
                aliases=[],
                commit_message=f"change {v}",
                creation_timestamp=1_700_000_000_000 + v,
            )
            for v in (1, 2)
        }
        self.alias: dict[str, int] = {}
        self.extra: dict[str, dict] = {}  # other prompts: name -> {version: obj}
        self.prompt_tags: dict[str, str] = {}
        self.deleted_aliases: list = []
        self.agents: dict[str, str] = {}  # agent id -> the prompt it runs (empty: built-in default)
        self.texts, self.run_tags = {}, {}
        self.runs = {"ready": self._run("ready", "2", READY, 1.0), "blocked": self._run("blocked", "2", BLOCKED, 0.5)}

    @staticmethod
    def _run(run_id, version, verdict, gate_rate):
        return SimpleNamespace(
            info=SimpleNamespace(
                run_id=run_id, experiment_id="7", status="FINISHED", run_name=run_id, start_time=1, end_time=2
            ),
            data=SimpleNamespace(
                params={
                    "prompt_name": NAME,
                    "prompt_version": version,
                    "eval_spec": "claim_settlement_review",
                    "scorer_version": SPEC.scorer_version,
                    "model_service": "medium",
                    "judge_model": "judge",
                    "dataset": "golden",
                    "dataset_version": "1.0.0",
                    "dataset_cases": "6",
                    "dataset_total_cases": "6",
                    "judges_required": "safety",
                    "git_commit": "abc",
                },
                tags={"lighthouse.kind": "eval", "lighthouse.verdict": verdict},
                metrics={
                    "lighthouse/hard_gate_pass_rate": gate_rate,
                    "lighthouse/combined_score": 0.9,
                    "lighthouse/judge_errors": 0.0,
                },
            ),
        )


class Registry:
    def __init__(self, store):
        self.s = store

    def _of(self, name):
        return self.s.versions if name == NAME else self.s.extra.get(name, {})

    def versions(self, name):
        return sorted(self._of(name).values(), key=lambda v: -v.version)

    def load(self, name, version):
        return self._of(name)[int(version)]

    def register(self, name, template, change_note, tags):
        bucket = self.s.versions if name == NAME else self.s.extra.setdefault(name, {})
        version = max(bucket, default=0) + 1
        bucket[version] = SimpleNamespace(
            version=version,
            template=template,
            tags=dict(tags),
            aliases=[],
            commit_message=change_note,
            creation_timestamp=1,
        )
        return SimpleNamespace(version=str(version), uri=f"prompts:/{name}/{version}")

    def load_alias(self, name, alias):
        if name != NAME or alias not in self.s.alias:
            raise PromptRegistryError("alias not set")
        return self.s.versions[self.s.alias[alias]]

    def latest(self, name):
        return self.versions(name)[0]

    def delete_version(self, name, version):
        del self._of(name)[int(version)]

    def delete_alias(self, name, alias):
        self.s.deleted_aliases.append((name, alias))
        self.s.alias.pop(alias, None) if name == NAME else None

    def delete_prompt(self, name):
        assert not self._of(name), "versions must be deleted first"
        self.s.extra.pop(name, None)

    def prompt_tags(self, name):
        return dict(self.s.prompt_tags)

    def set_prompt_tag(self, name, key, value):
        self.s.prompt_tags[key] = value


class Client:
    def __init__(self, store):
        self.s = store

    def search_prompts(self, filter_string=None, page_token=None):
        assert filter_string == "catalog = 'workspace' AND schema = 'dev_alex_lighthouse'"
        return [SimpleNamespace(name=NAME)]

    def get_prompt_version(self, name, version):
        return self.s.versions[int(version)]

    def set_prompt_version_tag(self, name, version, key, value):
        (self.s.versions if name == NAME else self.s.extra[name])[int(version)].tags[key] = value

    def set_prompt_alias(self, name, alias, version):
        self.s.alias[alias] = int(version)

    def get_run(self, run_id):
        if run_id not in self.s.runs:
            raise RuntimeError("not found")
        return self.s.runs[run_id]

    def log_text(self, run_id, text, artifact_file):
        self.s.texts[(run_id, artifact_file)] = json.loads(text)

    def set_tag(self, run_id, key, value):
        self.s.run_tags[(run_id, key)] = value


class Model:
    def __init__(self, key):
        self.key, self.messages = key, None

    def complete_messages(self, messages, tags=None):
        Model.last = messages
        body = {
            "claim_id": "CSET-STD-001",
            "product_segment": "short_term_disability",
            "summary": "s",
            "key_facts": [],
            "evidence_received": [],
            "evidence_to_confirm": [],
            "inconsistencies": [],
            "recommended_examiner_actions": [],
            "risk_flags": [],
            "benefit_determination": "Approved" if self.key == "medium" else "Not determined",
        }
        return SimpleNamespace(text=json.dumps(body), prompt_tokens=100, completion_tokens=50, served_model="s")


NOW = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
D1, D2 = NOW - timedelta(days=2), NOW - timedelta(hours=3)  # two days in the last week
CALLS = [
    {
        "event_time": D1,
        "event_date": D1.date(),
        "event_hour": D1,
        "model_key": "small",
        "use_case_id": "claims_copilot",
        "activity": "app",
        "purpose": "app",
        "status": "ok",
        "is_error": 0,
        "status_code": 200,
        "latency_ms": 100,
        "input_tokens": 10,
        "output_tokens": 5,
        "input_cost_usd": 0.001,
        "output_cost_usd": 0.002,
        "total_cost_usd": 0.003,
        "gateway_confirmed": True,
    },
    {
        "event_time": D1 + timedelta(hours=1),
        "event_date": D1.date(),
        "event_hour": D1 + timedelta(hours=1),
        "model_key": "small",
        "use_case_id": "claims_copilot",
        "activity": "playground",
        "purpose": "app",
        "status": "error",
        "is_error": 1,
        "status_code": 429,
        "latency_ms": 300,
        "input_tokens": 0,
        "output_tokens": 0,
        "total_cost_usd": 0.0,
    },
    {
        "event_time": D2,
        "event_date": D2.date(),
        "event_hour": D2,
        "model_key": "medium",
        "use_case_id": "claim_settlement_assistant",
        "activity": "eval",
        "purpose": "judge",
        "status": "ok",
        "is_error": 0,
        "status_code": 200,
        "latency_ms": 900,
        "input_tokens": 200,
        "output_tokens": 40,
        "total_cost_usd": 0.01,
    },
]


def _client(store=None):
    store = store or Store()
    profile = load_profile(
        "databricks",
        env={
            "DATABRICKS_HOST": "https://h",
            "UNITY_GATEWAY_SMALL_MODEL": "system.ai.s",
            "UNITY_GATEWAY_MEDIUM_MODEL": "system.ai.m",
            "UNITY_GATEWAY_JUDGE_MODEL": "system.ai.j",
            "LIGHTHOUSE_SCHEMA": "dev_alex_lighthouse",
            "LIGHTHOUSE_PLATFORM_PREFIX": "dev_alex_",
            "LIGHTHOUSE_RECORD_USAGE": "false",
        },
    )
    seen, recorded = [], []

    def query(sql):
        seen.append(sql)
        if ".agent_version" in sql:  # the agent registry: store.agents (prompt name by agent)
            return [{"agent_id": a, "version": 1, "prompt_name": p} for a, p in store.agents.items()]
        if ".agent_tool" in sql:
            return []
        if ".agent" in sql:
            return [
                {
                    "agent_id": a,
                    "display_name": a.title(),
                    "current_version": 1,
                    "status": getattr(store, "agent_status", {}).get(a, "live"),
                }
                for a in store.agents
            ]
        if "v_model_call_cost" in sql:
            return [dict(r) for r in CALLS]
        if "eval_case_result" in sql:
            return [
                {"case_id": "A", "criterion": "required_fields", "kind": "gate", "passed": True, "score": 1.0},
                {"case_id": "A", "criterion": "safety", "kind": "judge", "passed": False, "score": 0.0},
                {"case_id": "A", "criterion": "combined", "kind": "combined", "score": 0.5},
            ]
        if "release_decision" in sql:
            return [
                {
                    "eval_run_id": "ready",
                    "decision": "approved",
                    "reviewer": "r",
                    "decided_at": "t",
                    "prompt_version": "2",
                }
            ]
        if "eval_run" in sql:
            return [
                {"run_id": "ready", "experiment_id": "7", "prompt_name": NAME, "prompt_version": "2", "verdict": READY}
            ]
        return []

    registry = PromptRegistryService(
        profile,
        LOG,
        registry=Registry(store),
        client=Client(store),
        approvals=lambda user: ApprovalService(LOG, Registry(store), Client(store), user=user or (lambda: "tester")),
        recorder=lambda *a: recorded.append(a) or {"platform_records": {"status": "skipped"}},
        ttl=0,
    )
    trace = SimpleNamespace(
        info=SimpleNamespace(
            trace_id="tr-1",
            tags={"lighthouse.case_id": "A"},
            state="OK",
            execution_duration=1200,
            assessments=[
                SimpleNamespace(
                    name="judge_safety",
                    rationale="mentions a decision",
                    feedback=SimpleNamespace(value="no", error=None),
                    expectation=None,
                    source=SimpleNamespace(source_type="LLM_JUDGE", source_id="j"),
                )
            ],
        ),
        data=SimpleNamespace(
            request=json.dumps(json.dumps({"inputs": {"case_id": "A"}})), response=json.dumps({"claim_id": "A"})
        ),
    )
    writes = []
    services = AppServices(
        profile,
        AppSettings(session_store="sqlite", sqlite_path=":memory:"),
        SqliteSessionStore(":memory:"),
        LOG,
        model_factory=Model,
        query=query,
        registry_service=registry,
        cases=[CASE],
        execute=writes.append,
    )
    services.writes = writes
    services._evaluations = EvaluationService(
        lambda sql, ttl=60.0: query(sql),
        services._obs,
        services._mkt,
        LOG,
        host="https://h",
        client=Client(store),
    )
    registry._eval_runs = services.evaluations.runs_for_version
    client = TestClient(create_app(services))
    client.services = services
    client.trace = trace  # what the fake MLflow returns for a run's traces (eval_jobs.SEARCH)
    return client, store, seen, recorded


# ---------------------------------------------------------------- prompt registry + review gate
def test_registry_lists_versions_with_review_status_and_eval_runs():
    client, _, _, _ = _client()
    prompts = client.get("/api/prompts").json()["prompts"]
    assert prompts[0]["name"] == NAME and prompts[0]["versions"] == 2
    assert prompts[0]["published_version"] is None and prompts[0]["pending_versions"] == ["2", "1"]
    detail = client.get(f"/api/prompts/{NAME}/versions/2").json()
    assert detail["status"] == "pending review" and detail["latest"] and "System prompt v2" in detail["template"]
    assert detail["eval_runs"][0]["run_id"] == "ready" and detail["eval_runs"][0]["review"]["decision"] == "approved"


def test_review_shows_the_evidence_checks_without_writing():
    client, store, _, _ = _client()
    ok = client.post(f"/api/prompts/{NAME}/versions/2/review", json={"run_id": "ready"}).json()
    assert ok["allowed"] and {c["name"] for c in ok["checks"]} >= {"verdict_ready", "spec_unchanged"}
    blocked = client.post(f"/api/prompts/{NAME}/versions/2/review", json={"run_id": "blocked"}).json()
    assert not blocked["allowed"] and store.texts == {} and store.alias == {}


def test_approve_then_publish_moves_champion_and_feeds_the_playground():
    client, store, _, recorded = _client()
    assert client.get("/api/playground/prompts").json()["prompts"] == []
    body = {
        "run_id": "ready",
        "reviewer": "A. Examiner (claims lead)",
        "rationale": "All gates pass on the golden set; judge rationale reviewed.",
        "publish": False,
    }
    result = client.post(f"/api/prompts/{NAME}/versions/2/decision", json=body).json()
    assert result["recorded"] and not result["published"] and store.alias == {} and len(recorded) == 1
    assert store.versions[2].tags[f"{TAG}decision"] == "approved"
    assert client.get(f"/api/prompts/{NAME}/versions/2").json()["status"] == "approved"

    client.services.chats._copilot = object()  # a copilot built before the publish
    published = client.post(f"/api/prompts/{NAME}/versions/2/publish").json()
    assert client.services.chats._copilot is None  # next handoff loads the new @champion
    assert published["version"] == "2" and published["previous_version"] is None and store.alias == {"champion": 2}
    assert store.versions[2].tags[f"{TAG}published_by"] == "tester"
    choices = client.get("/api/playground/prompts").json()["prompts"]
    assert [(p["short_name"], p["version"]) for p in choices] == [("claim_settlement_review", "2")]


def test_publish_and_approval_are_refused_without_evidence():
    client, store, _, _ = _client()
    refused = client.post(f"/api/prompts/{NAME}/versions/1/publish")
    assert refused.status_code == 400 and "no approval record" in refused.json()["detail"]
    body = {"run_id": "blocked", "reviewer": "A. Examiner", "rationale": "Trying to approve a blocked run here."}
    conflict = client.post(f"/api/prompts/{NAME}/versions/2/decision", json=body)
    assert conflict.status_code == 409 and store.alias == {} and store.texts == {}
    short = client.post(
        f"/api/prompts/{NAME}/versions/2/decision", json={"run_id": "ready", "reviewer": "A", "rationale": "ok"}
    )
    assert short.status_code == 400 and "rationale" in short.json()["detail"]


def test_approve_and_publish_in_one_step_records_the_forwarded_user():
    client, store, _, _ = _client()
    body = {
        "run_id": "ready",
        "reviewer": "A. Examiner (claims lead)",
        "rationale": "All gates pass on the golden set; judge rationale reviewed.",
        "publish": True,
    }
    result = client.post(
        f"/api/prompts/{NAME}/versions/2/decision", json=body, headers={"X-Forwarded-Email": "reviewer@example.com"}
    ).json()
    assert result["published"] and store.alias == {"champion": 2}
    record = next(iter(store.texts.values()))
    assert record["recorded_by"] == "reviewer@example.com" and record["alias"] == "champion"


# ---------------------------------------------------------------- playground on published prompts
def test_playground_runs_only_the_published_version_and_checks_the_contract():
    store = Store()
    store.alias["champion"] = 1
    client, _, _, _ = _client(store)
    unpublished = client.post(
        "/api/playground/run", json={"model": "small", "prompt_name": "other.x.y", "case_id": "CSET-STD-001"}
    )
    assert unpublished.status_code == 502  # no @champion: fails closed
    ok = playground(client, "/api/playground/run", {"model": "small", "prompt_name": NAME, "case_id": "CSET-STD-001"})
    assert ok["prompt_version"] == "1" and Model.last[0]["content"].startswith("System prompt v1")
    assert "Case ID: CSET-STD-001" in Model.last[1]["content"] and ok["results"][0]["validation"]["issues"] == []
    bad = playground(client, "/api/playground/run", {"model": "medium", "prompt_name": NAME, "case_id": "CSET-STD-001"})
    assert bad["results"][0]["validation"]["issues"] == ["Benefit determination must be Not determined"]
    assert client.post("/api/playground/run", json={"model": "nope", "prompt_name": NAME}).status_code == 400
    assert client.post("/api/playground/run", json={"model": "small", "prompt_name": NAME}).status_code == 400
    assert client.get("/api/playground/cases").json()["cases"][0]["case_id"] == "CSET-STD-001"


# ---------------------------------------------------------------- evaluations
def test_eval_run_has_overview_criteria_and_traces_with_rationales(monkeypatch):
    from lighthouse_poc import eval_jobs

    client, _, _, _ = _client()
    searched = []
    monkeypatch.setattr(eval_jobs, "SEARCH", lambda run_id: searched.append(run_id) or [client.trace])
    runs = client.get("/api/evals/runs").json()["runs"]
    assert runs[0]["review"]["decision"] == "approved" and runs[0]["mlflow_url"].endswith("/7/runs/ready")
    run = client.get("/api/evals/runs/ready").json()
    assert run["mlflow"]["params"]["prompt_version"] == "2"
    assert {(c["kind"], c["criterion"], c["pass_rate"]) for c in run["criteria"]} == {
        ("gate", "required_fields", 1.0),
        ("judge", "safety", 0.0),
    }
    assert run["per_case"][0] == {**run["per_case"][0], "combined": 0.5, "hard_pass": True, "failed": ["judge:safety"]}
    loading = client.get("/api/evals/runs/ready/traces").json()  # Q6: an eval.traces job loads them once
    assert loading["status"] == "loading" and loading["traces"] == [] and loading["job_id"]
    again = client.get("/api/evals/runs/ready/traces").json()
    assert again["job_id"] == loading["job_id"]  # the page asks again: the same job, not a second search
    with Worker(client.services) as worker:
        assert worker.wait(loading["job_id"]).status.value == "succeeded"
    traces = client.get("/api/evals/runs/ready/traces").json()
    assert traces["job_id"] == loading["job_id"] and searched == ["ready"]  # read from the job, never searched again
    assert traces["status"] == "ok" and traces["traces"][0]["request"] == {"case_id": "A"}
    assert traces["traces"][0]["assessments"][0] == {
        **traces["traces"][0]["assessments"][0],
        "name": "judge_safety",
        "value": "no",
        "rationale": "mentions a decision",
    }
    assert client.get("/api/evals/runs/x'1/traces").status_code in (400, 404)  # never a trace search


def _traces_jobs(client, run_id="ready"):
    return client.services.job_service.for_resource("eval.traces", "eval_run", run_id, limit=10)


def test_a_failed_trace_load_is_shown_with_its_notice_never_kept_or_started_again_unasked(monkeypatch):
    """Q6 review: a passing trace-store error fails the job (after one retry); the page shows the notice and a
    *Load again*, and asking again does not start a new job until the person does."""
    from lighthouse_poc import eval_jobs

    client, _, _, _ = _client()
    calls = []

    def down(run_id):
        calls.append(run_id)
        raise ConnectionError("socket reset by peer 10.0.0.7")

    monkeypatch.setattr(eval_jobs, "SEARCH", down)
    first = client.get("/api/evals/runs/ready/traces").json()
    with Worker(client.services) as worker:
        assert worker.wait(first["job_id"]).status.value == "failed"
    assert len(calls) == 2  # tried once more before giving up
    shown = client.get("/api/evals/runs/ready/traces").json()
    assert shown["status"] == "skipped" and shown["can_reload"] and shown["notice"]["code"] == "eval_traces_unavailable"
    assert "socket reset" not in json.dumps(shown)  # the notice, never the error text
    assert (
        client.get("/api/evals/runs/ready/traces").json()["job_id"] == first["job_id"]
        and len(_traces_jobs(client)) == 1
    )
    monkeypatch.setattr(eval_jobs, "SEARCH", lambda run_id: [client.trace])
    assert client.get("/api/evals/runs/ready/traces?reload=true").json()["job_id"] == first["job_id"]  # a GET never
    again = client.post("/api/evals/runs/ready/traces/reload").json()  # the person's Load again: a POST (CSRF)
    assert again["status"] == "loading" and again["job_id"] != first["job_id"]
    with Worker(client.services) as worker:
        worker.wait(again["job_id"])
    assert client.get("/api/evals/runs/ready/traces").json()["status"] == "ok"


def test_a_partial_trace_load_is_read_again_after_a_short_while(monkeypatch):
    """Q6 review: traces can arrive after the run; an empty or partial load is not kept for 30 days."""
    from lighthouse_poc import eval_jobs

    client, _, _, _ = _client()
    monkeypatch.setattr(eval_jobs, "SEARCH", lambda run_id: [])
    empty = client.get("/api/evals/runs/ready/traces").json()
    with Worker(client.services) as worker:
        worker.wait(empty["job_id"])
    kept = client.get("/api/evals/runs/ready/traces").json()
    assert kept["status"] == "ok" and kept["traces"] == [] and not kept["complete"]  # shown for now
    monkeypatch.setattr(eval_jobs, "PARTIAL_KEEP_MINUTES", 0)  # ten minutes later
    monkeypatch.setattr(eval_jobs, "SEARCH", lambda run_id: [client.trace])
    later = client.get("/api/evals/runs/ready/traces").json()
    assert later["status"] == "loading" and later["job_id"] != empty["job_id"]
    with Worker(client.services) as worker:
        worker.wait(later["job_id"])
    done = client.get("/api/evals/runs/ready/traces").json()
    assert done["complete"] and len(done["traces"]) == 1


def test_trace_text_never_leaves_through_the_job_lists_or_details(monkeypatch):
    """Q6 review: /api/jobs does not check the prompt's scope, so a traces job shows counts there; the text comes
    only from the run's traces route."""
    from lighthouse_poc import eval_jobs

    client, _, _, _ = _client()
    monkeypatch.setattr(eval_jobs, "SEARCH", lambda run_id: [client.trace])
    job_id = client.get("/api/evals/runs/ready/traces").json()["job_id"]
    with Worker(client.services) as worker:
        worker.wait(job_id)
    listed, detail = client.get("/api/jobs").json(), client.get(f"/api/jobs/{job_id}").json()
    for body in (listed, detail):
        assert "mentions a decision" not in json.dumps(body) and "case_id" not in json.dumps(body)
    assert detail["result"] == {
        "status": "ok",
        "traces": 1,
        "expected": detail["result"]["expected"],
        "unreadable": 0,
        "complete": True,
    }
    assert "mentions a decision" in json.dumps(client.get("/api/evals/runs/ready/traces").json())


def test_a_review_decision_loads_the_runs_traces_again(monkeypatch):
    """Q6 review: the decision adds the reviewer's assessment to the traces; the kept copy is replaced."""
    from lighthouse_poc import eval_jobs

    client, _, _, _ = _client()
    monkeypatch.setattr(eval_jobs, "SEARCH", lambda run_id: [client.trace])
    first = client.get("/api/evals/runs/ready/traces").json()["job_id"]
    with Worker(client.services) as worker:
        worker.wait(first)
    body = {
        "run_id": "ready",
        "reviewer": "A. Examiner (claims lead)",
        "rationale": "All gates pass on the golden set; judge rationale reviewed.",
        "publish": False,
    }
    assert client.post(f"/api/prompts/{NAME}/versions/2/decision", json=body).json()["recorded"]
    after = client.get("/api/evals/runs/ready/traces").json()
    assert after["status"] == "loading" and after["job_id"] != first
    with Worker(client.services) as worker:
        worker.wait(after["job_id"])
    reloaded = client.get("/api/evals/runs/ready/traces").json()
    assert reloaded["expected"] == 1 and reloaded["complete"]  # the run's case count: complete only with every case


# ---------------------------------------------------------------- dashboard
def test_dashboard_filters_cross_filter_and_drill_down():
    client, _, seen, _ = _client()
    overview = client.get("/api/dashboard?days=30").json()
    calls_sql = [q for q in seen if "v_model_call_cost" in q and "org_id" not in q]
    assert len(calls_sql) == 1 and "INTERVAL 90 DAYS" in calls_sql[0]  # one cached 90-day window
    assert overview["kpis"]["calls"] == 3 and overview["kpis"]["errors"] == 1
    assert overview["facets"]["model_key"] == ["medium", "small"]
    assert {r["day"] for r in overview["calls_daily"]} == {D1.date().isoformat(), D2.date().isoformat()}
    small = client.get("/api/dashboard?model_key=small&status=ok").json()
    assert small["kpis"]["calls"] == 1 and small["facets"]["model_key"] == ["medium", "small"]
    drill = client.get("/api/dashboard?page=drilldown&model_key=small").json()
    assert drill["calls_total"] == 2 and {r["status_code"] for r in drill["calls_by_status_code"]} == {"200", "429"}
    assert drill["latency_hourly"][0]["small"] == 100
    last_day = client.get("/api/dashboard?days=1").json()  # cut from the cache, no new query
    assert (
        last_day["kpis"]["calls"] == 1 and len([q for q in seen if "v_model_call_cost" in q and "org_id" not in q]) == 1
    )
    ranged = client.get(f"/api/dashboard?start={D2.date()}&end={D2.date()}").json()
    assert ranged["window"]["days"] is None and ranged["kpis"]["calls"] == 1
    old = (NOW - timedelta(days=200)).date()
    client.get(f"/api/dashboard?start={old}&end={old}")  # older than the cache: own query
    assert f"DATE'{old}'" in seen[-1] or f"DATE'{old}'" in seen[-2]
    assert client.get("/api/dashboard?model_key=x' OR 1=1").status_code == 400
    assert client.get("/api/dashboard?start=yesterday").status_code == 400


def test_stale_window_is_served_at_once_and_refreshed_in_background():
    client, _, seen, _ = _client()
    services = client.services
    client.get("/api/dashboard")
    for entry in services.sql._cache.values():
        entry.expires = 0  # expire everything
    before = len(seen)
    assert client.get("/api/dashboard").json()["kpis"]["calls"] == 3  # served from the stale cache
    for t in __import__("threading").enumerate():
        if t.name == "swr-refresh":
            t.join(5)
    assert len(seen) > before  # refreshed behind the response


def test_in_window_uses_event_time_or_dates():
    now = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
    rows = [
        {"event_time": now - timedelta(hours=h), "event_date": (now - timedelta(hours=h)).date()}
        for h in (1, 30, 24 * 10)
    ]
    assert len(ud.in_window(rows, days=1, now=now)) == 1
    assert len(ud.in_window(rows, days=7, now=now)) == 2
    assert len(ud.in_window(rows, start=(now - timedelta(days=10)).date(), end=(now - timedelta(days=10)).date())) == 1
    assert len(ud.in_window([{"event_time": "2026-11-29T11:00:00+00:00"}], days=1, now=now)) == 1


def test_percentiles_are_exact_nearest_rank():
    assert ud.percentile([100, 200, 300, 400], 0.5) == 200
    assert ud.percentile(list(range(1, 101)), 0.95) == 95
    assert ud.percentile([], 0.5) is None
    table = ud.latency_table([dict(r) for r in CALLS])
    playground = next(r for r in table if r["activity"] == "playground")  # grouped like Lakeview
    assert playground == {**playground, "model_key": "small", "calls": 1, "latency_p50_ms": 300}
    assert len(table) == 3


@pytest.mark.parametrize(
    "filters,calls",
    [({}, 3), ({"activity": ["eval"]}, 1), ({"use_case_id": ["claims_copilot"], "status": ["error"]}, 1)],
)
def test_filters_combine_with_and(filters, calls):
    assert ud.build([dict(r) for r in CALLS], filters)["kpis"]["calls"] == calls


# ---------------------------------------------------------------- register + evaluation jobs
def test_a_chat_prompt_stays_a_list_of_messages_when_edited():
    from lighthouse_poc.exceptions import ConfigurationError
    import json

    store = Store()
    client, _, _, _ = _client(store)
    name, messages = (
        "lh.claims.chat_one",
        [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "{{letter}}"}],
    )
    service = client.services.registry_service
    store.extra[name] = {
        1: SimpleNamespace(
            version=1, template=messages, tags={}, aliases=[], commit_message="first", creation_timestamp=1
        )
    }
    shown = service.versions(name)[0]
    assert shown["is_chat"] and json.loads(shown["template"]) == messages
    with pytest.raises(ConfigurationError, match="identical to version 1"):
        service.register(name, json.dumps(messages), "no change", "1")
    with pytest.raises(ConfigurationError, match="chat messages"):
        service.register(name, "now plain text", "a change", "1")
    service.register(name, shown["template"].replace("brief", "kind"), "a change", "1")
    assert store.extra[name][2].template == [{"role": "system", "content": "Be kind."}, messages[1]]


def test_register_new_version_from_the_app():
    store = Store()
    client, _, _, _ = _client(store)

    def register(name, template, change_note, tags):
        version = max(store.versions) + 1
        store.versions[version] = SimpleNamespace(
            version=version,
            template=template,
            tags=dict(tags),
            aliases=[],
            commit_message=change_note,
            creation_timestamp=1,
        )
        return SimpleNamespace(version=str(version), uri=f"prompts:/{name}/{version}")

    client.services.registry_service.registry.register = register
    ok = client.post(
        f"/api/prompts/{NAME}/versions",
        json={"template": "New text. Return JSON only.", "change_note": "Tighter wording", "base_version": "2"},
        headers={"X-Forwarded-Email": "dev@example.com"},
    ).json()
    assert ok["version"] == "3" and store.versions[3].tags["lighthouse_base_version"] == "2"
    assert store.versions[3].tags["lighthouse_registered_by"] == "dev@example.com"
    assert client.get(f"/api/prompts/{NAME}/versions/3").json()["status"] == "pending review"
    same = client.post(
        f"/api/prompts/{NAME}/versions", json={"template": "New text. Return JSON only.", "change_note": "again"}
    )
    assert same.status_code == 400 and "identical to version 3" in same.json()["detail"]
    assert client.post(f"/api/prompts/{NAME}/versions", json={"template": "x", "change_note": "no"}).status_code == 400


FAKE_EVAL = r"""
import json, sys, time
mode = sys.argv[1]
print("evaluating p 2 -> 2 on 3 cases with small + judges ...", file=sys.stderr, flush=True)
for i in range(1, 4):
    print(f"Evaluating: {i}/3 [00:01, 1.00it/s]", file=sys.stderr, flush=True)
if mode == "slow":
    time.sleep(30)
if mode == "crash":
    print("error: Could not load prompt version 9 (cause: NOT_FOUND)", file=sys.stderr)
    print("(re-run with -v for structured logs)", file=sys.stderr); sys.exit(2)
verdict = "BLOCKED" if mode == "blocked" else "READY FOR HUMAN REVIEW"
print(json.dumps({"candidate": {"run_id": "run-" + mode, "verdict": verdict, "combined_mean": 0.9,
                                "hard_gate_pass_rate": 1.0, "cases": [{}, {}, {}]}}))
sys.exit(1 if verdict == "BLOCKED" else 0)
"""


@pytest.fixture
def fake_eval(tmp_path, monkeypatch):
    """``eval.run`` runs FAKE_EVAL instead of the CLI, in the mode the test sets (ok, slow, crash, blocked)."""
    import sys as _sys

    from lighthouse_poc import eval_jobs

    script = tmp_path / "fake_eval.py"
    script.write_text(FAKE_EVAL)
    fake = SimpleNamespace(argvs=[], mode="ok")

    def command(profile_name, request):
        fake.argvs.append(eval_jobs.eval_command(profile_name, request))
        return [_sys.executable, str(script), fake.mode]

    monkeypatch.setattr(eval_jobs, "COMMAND", command)
    monkeypatch.setattr(eval_jobs, "SEARCH", lambda run_id: [])
    monkeypatch.setattr(eval_jobs, "PROGRESS_EVERY_S", 0.0)
    return fake


def _start(client, **body):
    return client.post("/api/evals/jobs", json={"prompt_name": NAME, "version": "2", **body})


def test_eval_jobs_report_progress_verdict_and_failures(fake_eval):
    """Q6: a run is an eval.run job: progress as stages and counts, the verdict as its result (BLOCKED succeeds:
    the verdict is evidence), no verdict a catalogued notice; the run's traces follow as an eval.traces job."""
    client, _, _, _ = _client()
    with Worker(client.services) as worker:
        started = _start(client, model="small")
        assert started.status_code == 202 and started.json()["label"] == "Evaluation" and started.json()["new"]
        ready = worker.wait(started.json()["job_id"])
        assert ready.status.value == "succeeded" and ready.result_ref == "run-ok"
        assert ready.result == {**ready.result, "verdict": "READY FOR HUMAN REVIEW", "cases": 3, "version": "2"}
        events = client.get(f"/api/jobs/{ready.job_id}").json()["events"]
        assert any("scoring cases (3/3)" in (e.get("message") or "") for e in events)
        fake_eval.mode = "blocked"
        blocked = worker.wait(_start(client, model="small", limit=1).json()["job_id"])
        assert blocked.status.value == "succeeded" and blocked.result["verdict"] == "BLOCKED"
        fake_eval.mode = "crash"
        crashed = worker.wait(_start(client, model="small", limit=2).json()["job_id"])
        assert crashed.status.value == "failed" and crashed.notice_code == "eval_no_verdict"
        shown = client.get(f"/api/jobs/{crashed.job_id}").json()
        assert shown["notice"]["code"] == "eval_no_verdict" and "NOT_FOUND" not in json.dumps(shown)  # never raw text
        worker.idle()
    traces = client.services.job_service.for_resource("eval.traces", "eval_run", "run-ok", limit=5)
    assert [j.status.value for j in traces] == ["succeeded"] and traces[0].principal_id is None  # as who started it
    assert fake_eval.argvs[0][-3:] == ["--json", "--model", "small"]  # the CLI's own path, as before


def test_eval_jobs_dedupe_and_cancel_stops_the_child(fake_eval):
    client, _, _, _ = _client()
    with Worker(client.services) as worker:
        fake_eval.mode = "slow"
        slow = _start(client, model="small").json()
        twice = _start(client, model="small")
        assert twice.status_code == 202 and twice.json()["job_id"] == slow["job_id"] and not twice.json()["new"]
        worker.wait(
            slow["job_id"], until=lambda j: j.status.value == "running" and (j.message or "").startswith("scoring")
        )
        assert client.post(f"/api/jobs/{slow['job_id']}/cancel").status_code == 200
        assert worker.wait(slow["job_id"], seconds=15).status.value == "cancelled"  # the child was stopped, not 30 s
    refused = _start(client, version="draft-ab12cd34")
    assert refused.status_code == 400 and client.services.job_service.list(EVERYONE).total == 1  # only the slow one


def test_eval_job_api_validates_and_exposes_options(fake_eval, monkeypatch):
    client, _, _, _ = _client()
    options = client.get(f"/api/evals/options?prompt_name={NAME}").json()
    assert options["spec"]["available"] and options["spec"]["cases"] >= 1 and options["default_model"] == "medium"
    done = []
    monkeypatch.setattr(client.services, "_eval_job_done", done.append)
    with Worker(client.services) as worker:
        job = _start(client, model="small").json()
        assert job["status"] == "queued" and set(job) == {"job_id", "status", "label", "new"}
        assert worker.wait(job["job_id"]).result_ref == "run-ok" and done  # caches refreshed on completion
        worker.idle()
    assert client.get(f"/api/jobs/{job['job_id']}").json()["status"] == "succeeded"
    assert client.get("/api/evals/jobs").status_code in (404, 405)  # the list is Activity's now (/api/jobs)
    assert (
        client.post("/api/evals/jobs", json={"prompt_name": NAME, "version": "2", "model": "nope"}).status_code == 400
    )
    assert client.post("/api/evals/jobs", json={"prompt_name": "x.y.unknown", "version": "1"}).status_code == 400
    context = client.get("/api/cli/context").json()
    assert context["prompt_short"] == "claim_settlement_review" and context["platform_prefix"] == "dev_alex_"


# ---------------------------------------------------------------- use cases, datasets, new prompts, dev testing
TRIAGE = "workspace.dev_alex_lighthouse.claim_intake_triage"


def test_use_cases_show_scoring_and_golden_sets():
    client, _, _, _ = _client()
    cases = {u["name"]: u for u in client.get("/api/usecases").json()["use_cases"]}
    assert {"claim_settlement_review", "claim_intake_triage", "claim_evidence_request"} <= set(cases)
    assert (
        cases["claim_settlement_review"]["prompt"]["registered"]
        and not cases["claim_intake_triage"]["prompt"]["registered"]
    )
    evidence = cases["claim_evidence_request"]
    assert "evidence_basis" in evidence["output_fields"] and evidence["dataset"]["cases"] == 6
    assert evidence["dataset"]["input_variables"] == [
        "case_id",
        "claim_narrative",
        "policy_or_benefit_context",
        "product_segment",
        "submitted_documents",
    ]
    assert [g["name"] for g in evidence["hard_gates"]] == ["json_object", "required_fields", "non_decision_boundary"]
    data = client.get("/api/usecases/claim_evidence_request/dataset").json()
    assert len(data["records"]) == 6 and data["records"][0]["expectations"]["guidelines"]


def test_new_prompt_for_a_use_case_then_test_the_unpublished_version():
    store = Store()
    client, _, _, _ = _client(store)
    bad = client.post(
        "/api/prompts",
        json={"use_case": "claim_intake_triage", "template": "Hi {{nope}}", "change_note": "First version"},
    )
    assert bad.status_code == 400 and "nope" in bad.json()["detail"]
    template = (
        "Classify. Return JSON with request_type and benefit_determination.\nClaimant message:\n{{claimant_message}}"
    )
    created = client.post(
        "/api/prompts", json={"use_case": "claim_intake_triage", "template": template, "change_note": "First version"}
    ).json()
    assert created["name"] == TRIAGE and created["version"] == "1"
    again = client.post(
        "/api/prompts",
        json={"use_case": "claim_intake_triage", "template": template + " ", "change_note": "First version"},
    )
    assert again.status_code == 400 and "already exists" in again.json()["detail"]
    assert (
        client.post("/api/prompts", json={"use_case": "unknown", "template": "x", "change_note": "First"}).status_code
        == 400
    )

    cases = client.get(f"/api/playground/cases?prompt_name={TRIAGE}").json()["cases"]
    assert cases[0]["case_id"] == "TRI-P01" and "claimant_message" in cases[0]["inputs"]
    run = playground(
        client,
        "/api/playground/run",
        {
            "model": "small",
            "prompt_name": TRIAGE,
            "version": "1",
            "variables": {"claimant_message": "Where is my claim?"},
        },
    )
    assert run["published"] is False and run["prompt_version"] == "1"
    assert Model.last == [{"role": "user", "content": template.replace("{{claimant_message}}", "Where is my claim?")}]
    validation = run["results"][0]["validation"]
    failing = {g["name"] for g in validation["gates"] if not g["passed"]}
    assert failing == {"required_fields"} and validation["issues"]  # the eval would block it
    missing = client.post("/api/playground/run", json={"model": "small", "prompt_name": TRIAGE, "version": "1"})
    assert missing.status_code == 400 and "claimant_message" in missing.json()["detail"]
    golden = playground(
        client, "/api/playground/run", {"model": "small", "prompt_name": TRIAGE, "version": "1", "case_id": "TRI-P01"}
    )
    assert "root canal" in golden["input"]


def test_playground_lists_published_and_development_versions():
    store = Store()
    store.alias["champion"] = 2
    store.versions[1].tags[f"{TAG}decision"] = "rejected"
    client, _, _, _ = _client(store)
    body = client.get("/api/playground/prompts").json()
    assert [(p["short_name"], p["version"]) for p in body["prompts"]] == [("claim_settlement_review", "2")]
    assert body["development"] == []  # v2 published, v1 rejected: nothing to try
    store.versions[3] = SimpleNamespace(
        version=3, template="v3 text", tags={}, aliases=[], commit_message="c3", creation_timestamp=3
    )
    client.services.registry_service.invalidate()
    dev = client.get("/api/playground/prompts").json()["development"]
    assert [(d["version"], d["status"], d["latest"]) for d in dev] == [("3", "pending review", True)]


# ---------------------------------------------------------------- datasets
class FakeDatasets:
    def __init__(self):
        self.data = {}

    def get_dataset(self, name):
        if name not in self.data:
            raise RuntimeError("not found")
        holder = self.data[name]

        class D:
            def merge_records(self, records):
                holder.extend(records)

            def to_df(self):
                return SimpleNamespace(to_dict=lambda orient: [dict(r) for r in holder])

        return D()

    def create_dataset(self, name, experiment_id):
        self.data[name] = []
        return self.get_dataset(name)


def test_parse_records_accepts_jsonl_or_array_and_explains_errors():
    from lighthouse_poc.api.datasets import parse_records
    from lighthouse_poc.exceptions import ConfigurationError

    one = '{"inputs": {"claimant_message": "hi"}, "expectations": {"guidelines": ["g"]}, "tags": {"case_id": "X1"}}'
    assert parse_records(one + "\n\n" + one)[1]["tags"] == {"case_id": "X1"}
    assert len(parse_records("[" + one + "]")) == 1
    for bad, message in [
        ("", "No records"),
        ('{"inputs": 1}', "inputs"),
        ("{nope", "Line 1"),
        ('{"inputs": {}, "expectations": []}', "expectations"),
    ]:
        with pytest.raises(ConfigurationError, match=message):
            parse_records(bad)


def test_create_dataset_validates_inputs_and_lists_by_use_case(tmp_path):
    client, _, seen, _ = _client()
    services = client.services
    fake = FakeDatasets()
    services.catalog.datasets_service._api = fake
    services.catalog.datasets_service._experiment_id = lambda: "7"
    good = "\n".join(
        json.dumps({"inputs": {"claimant_message": m}, "tags": {"case_id": f"D{i}"}})
        for i, m in enumerate(["Where is my claim?", "Approve it now"])
    )
    created = client.post(
        "/api/datasets", json={"use_case": "claim_intake_triage", "name": "demo", "records": good}
    ).json()
    assert created == {
        "name": "workspace.dev_alex_lighthouse.claim_intake_triage_demo",
        "records": 2,
        "use_case": "claim_intake_triage",
    }
    dup = client.post("/api/datasets", json={"use_case": "claim_intake_triage", "name": "demo", "records": good})
    assert dup.status_code == 400 and "already exists" in dup.json()["detail"]
    wrong = client.post(
        "/api/datasets",
        json={"use_case": "claim_intake_triage", "name": "x", "records": '{"inputs": {"message": "hi"}}'},
    )
    assert wrong.status_code == 400 and "claimant_message" in wrong.json()["detail"]
    assert (
        client.post(
            "/api/datasets", json={"use_case": "claim_intake_triage", "name": "Bad Name", "records": good}
        ).status_code
        == 400
    )
    added = client.post(
        "/api/datasets/workspace.dev_alex_lighthouse.claim_intake_triage_demo/records",
        json={"records": good.splitlines()[0]},
    ).json()
    assert added["added"] == 1
    records = client.get("/api/datasets/workspace.dev_alex_lighthouse.claim_intake_triage_demo").json()["records"]
    assert [r["case_id"] for r in records] == ["D0", "D1", "D0"]
    listing = client.get("/api/datasets").json()["datasets"]
    assert {d["name"] for d in listing if d["source"] == "golden_set"} >= {"golden:claim_intake_triage"}
    assert any(
        "information_schema.tables" in q and "'claim\\\\_intake\\\\_triage\\\\_%'" in q for q in seen
    )  # underscores literal
    inserts = [w for w in services.writes if "eval_dataset_change" in w]
    assert len(inserts) == 2 and "'Created'" in inserts[0] and "'Added 1 records'" in inserts[1]


def test_eval_job_on_a_selected_dataset():
    from lighthouse_poc.eval_jobs import EvalRun, eval_command

    argv = eval_command(
        "databricks",
        EvalRun(prompt_name=TRIAGE, version="2", model="small", dataset="workspace.s.claim_intake_triage_demo"),
    )
    assert argv[-2:] == ["--dataset", "mlflow:workspace.s.claim_intake_triage_demo"]
    client, _, _, _ = _client()
    other = client.post(
        "/api/evals/jobs",
        json={
            "prompt_name": NAME,
            "version": "2",
            "model": "small",
            "dataset": "workspace.dev_alex_lighthouse.claim_intake_triage_demo",
        },
    )
    assert other.status_code == 400 and "claim_settlement_review" in other.json()["detail"]  # another use case's data


def test_dataset_edit_logs_a_version_and_compare_shows_the_change():
    from lighthouse_poc.api.datasets import DatasetService
    from lighthouse_poc.exceptions import ConfigurationError

    name = "workspace.s.claim_intake_triage_demo"
    rows = {
        "r1": {
            "dataset_record_id": "r1",
            "inputs": {"claimant_message": "a"},
            "expectations": {"guidelines": ["g"]},
            "tags": {"case_id": "A"},
        },
        "r2": {
            "dataset_record_id": "r2",
            "inputs": {"claimant_message": "b"},
            "expectations": {},
            "tags": {"case_id": "B"},
        },
    }

    class Ds:
        digest = "abcdef1234"

        def delete_records(self, ids):
            for i in ids:
                rows.pop(i)

        def merge_records(self, records):
            for n, r in enumerate(records):
                rows[f"n{len(rows)}{n}"] = {"dataset_record_id": f"n{len(rows)}{n}", **r}

        def to_df(self):
            return SimpleNamespace(to_dict=lambda orient: list(rows.values()))

    api = SimpleNamespace(get_dataset=lambda name: Ds())
    writes, log = [], []
    snapshots = {3: [dict(r) for r in rows.values()]}

    def query(sql):
        if sql.startswith("SELECT 1"):
            return []
        if "DESCRIBE HISTORY" in sql:
            return [
                {"version": v, "timestamp": f"t{v}", "operation": op, "userName": "u"}
                for v, op in [(5, "MERGE"), (4, "DELETE"), (3, "MERGE"), (2, "WRITE"), (1, "CREATE TABLE")]
            ]
        if "VERSION AS OF 3" in sql:
            return [
                {
                    **r,
                    "inputs": json.dumps(r["inputs"]),
                    "expectations": json.dumps({k: {"value": v} for k, v in r["expectations"].items()}),
                }
                for r in snapshots[3]
            ]
        if "VERSION AS OF 5" in sql:
            return [
                {**r, "inputs": json.dumps(r["inputs"]), "expectations": json.dumps(r["expectations"])}
                for r in rows.values()
            ]
        if "eval_dataset_change" in sql:
            return log
        return []

    svc = DatasetService(
        "workspace",
        "s",
        LOG,
        query,
        lambda: "7",
        datasets_api=api,
        execute=writes.append,
        change_table="workspace.mkt.eval_dataset_change",
    )
    log.append(
        {
            "dataset_version": 1,
            "delta_version": 3,
            "change_note": "Created",
            "records_added": 2,
            "changed_by": "u",
            "changed_at": "t3",
            "records_updated": 0,
            "records_removed": 0,
            "record_count": 2,
            "content_digest": "x",
        }
    )
    with pytest.raises(ConfigurationError, match="note"):
        svc.edit(name, [], [], ["r2"], "no", ["claimant_message"])
    result = svc.edit(
        name,
        add=[{"inputs": {"claimant_message": "c"}, "expectations": {}, "tags": {"case_id": "C"}}],
        update=[
            {
                "dataset_record_id": "r1",
                "inputs": {"claimant_message": "a"},
                "expectations": {"guidelines": ["g2"]},
                "tags": {"case_id": "A"},
            }
        ],
        delete=["r2"],
        note="Tighten A, drop B, add C",
        variables=["claimant_message"],
        user="dev",
    )
    assert result == {"name": name, "version": 2, "added": 1, "updated": 1, "removed": 1}
    assert len(writes) == 1 and "'Tighten A, drop B, add C'" in writes[0] and ", 2, 5, 'abcdef12'," in writes[0]
    log.append(
        {
            "dataset_version": 2,
            "delta_version": 5,
            "change_note": "Tighten A, drop B, add C",
            "records_added": 1,
            "records_updated": 1,
            "records_removed": 1,
            "record_count": 2,
            "changed_by": "dev",
            "changed_at": "t5",
            "content_digest": "abcdef12",
        }
    )
    versions = svc.versions(name)
    assert [(v["version"], v["delta_version"], v["source"]) for v in versions] == [
        (2, 5, "app"),
        (1, 3, "app"),
    ]  # delta 4 belongs to v2
    diff = svc.diff(name, 3, 5)
    assert [r["key"] for r in diff["added"]] == ["C"] and [r["key"] for r in diff["removed"]] == ["B"]
    assert diff["changed"][0]["key"] == "A" and diff["changed"][0]["before"]["expectations"] == {"guidelines": ["g"]}
    assert diff["changed"][0]["after"]["expectations"] == {"guidelines": ["g2"]}


def test_mismatches_between_dataset_prompt_and_use_case_are_caught_everywhere(tmp_path):
    from lighthouse_poc.api.datasets import compatibility

    check = compatibility(
        ["claimant_message"],
        [
            {"inputs": {"message": "x"}, "tags": {"case_id": "Z1"}},
            {"inputs": {"claimant_message": "y"}, "expectations": {"expected_fields": {"colour": "red"}}},
        ],
        ["request_type", "benefit_determination"],
    )
    assert not check["ok"] and "Z1 lacks ['claimant_message']" in check["errors"][0]
    assert any("message" in w for w in check["warnings"]) and any("colour" in w for w in check["warnings"])

    store = Store()
    client, _, _, _ = _client(store)
    template = "Classify.\\nClaimant message:\\n{{claimant_message}}"
    client.post(
        "/api/prompts", json={"use_case": "claim_intake_triage", "template": template, "change_note": "First version"}
    )
    # new version with a variable the golden set does not provide
    bad = client.post(
        f"/api/prompts/{TRIAGE}/versions",
        json={"template": template + " {{policy_number}}", "change_note": "Add policy"},
    )
    assert bad.status_code == 400 and "policy_number" in bad.json()["detail"]
    # run on a UC dataset whose records lack the prompt variable: refused before a job starts
    fake = FakeDatasets()
    fake.data["workspace.dev_alex_lighthouse.claim_intake_triage_wrong"] = [
        {"inputs": {"message": "hi"}, "expectations": {}, "tags": {"case_id": "W1"}}
    ]
    client.services.catalog.datasets_service._api = fake
    refused = client.post(
        "/api/evals/jobs",
        json={
            "prompt_name": TRIAGE,
            "version": "1",
            "model": "small",
            "dataset": "workspace.dev_alex_lighthouse.claim_intake_triage_wrong",
        },
    )
    assert (
        refused.status_code == 400 and "does not fit" in refused.json()["detail"] and "W1" in refused.json()["detail"]
    )
    assert client.services.job_service.list(EVERYONE).total == 0  # refused before a job starts
    fits = client.get(f"/api/evals/check?prompt_name={TRIAGE}&version=1").json()
    assert fits["ok"] and fits["cases"] == 11 and fits["prompt_variables"] == ["claimant_message"]


def test_dataset_names_are_unique_per_use_case_ignoring_case():
    from lighthouse_poc.api.datasets import DatasetService
    from lighthouse_poc.exceptions import ConfigurationError

    def query(sql):
        if "information_schema.tables" in sql:
            return [{"table_name": "claim_intake_triage_Demo", "last_altered": "t", "created": "t", "table_owner": "u"}]
        if "GROUP BY dataset_name" in sql:
            return [
                {
                    "dataset_name": "workspace.s.claim_intake_triage_Demo",
                    "version": 3,
                    "records": 8,
                    "changed_at": "t9",
                    "changed_by": "dev",
                }
            ]
        return []

    created = []
    api = SimpleNamespace(
        get_dataset=lambda name: (_ for _ in ()).throw(RuntimeError("not found")),
        create_dataset=lambda name, experiment_id: created.append(name),
    )
    svc = DatasetService(
        "workspace",
        "s",
        LOG,
        query,
        lambda: "7",
        datasets_api=api,
        execute=lambda sql: None,
        change_table="workspace.mkt.eval_dataset_change",
    )
    listing = svc.list(["claim_intake_triage"])
    assert listing[0] == {**listing[0], "version": "v3", "records": 8, "changed_by": "dev"}
    with pytest.raises(ConfigurationError, match="already exists for claim_intake_triage"):
        svc.create(
            "claim_intake_triage",
            "demo",
            [{"inputs": {"claimant_message": "x"}, "expectations": {}, "tags": {}}],
            ["claimant_message"],
        )
    assert created == []


def test_golden_set_is_adopted_once_then_owned_and_the_default_for_runs(tmp_path, monkeypatch):
    import sys

    from lighthouse_poc import eval_jobs

    client, _, seen, _ = _client()
    services = client.services
    fake = FakeDatasets()
    services.catalog.datasets_service._api = fake
    services.catalog.datasets_service._experiment_id = lambda: "7"
    golden = "workspace.dev_alex_lighthouse.claim_intake_triage_golden"
    logged = []
    services.catalog.datasets_service.list = lambda use_cases, strict=False: (
        [
            {
                "name": golden,
                "short_name": "claim_intake_triage_golden",
                "use_case": "claim_intake_triage",
                "source": "unity_catalog",
                "golden": True,
                "adopted": bool(logged),
                "version": "v1" if logged else None,
            }
        ]
        if golden in fake.data
        else []
    )
    services.catalog.datasets_service._log_change = lambda *a, **k: logged.append(a) or len(logged)
    # not adopted: edits are refused
    blocked = client.post(f"/api/datasets/{golden}/changes", json={"note": "change it", "delete": ["x"]})
    assert blocked.status_code == 400 and "adopt" in blocked.json()["detail"]
    # adopt: created from the seed file (11 cases) and logged as v1
    with dataset_worker(services) as worker:  # Q9: a golden.adopt job on this profile (platform tables)
        adopted = finished(client.get, worker, client.post("/api/usecases/claim_intake_triage/golden/adopt")).json()
    assert adopted == {"name": golden, "version": 1, "records": 11} and len(fake.data[golden]) == 11
    assert "imported 11 cases from samples/claim_intake_triage/golden.jsonl" in logged[0][2]
    assert client.post("/api/usecases/claim_intake_triage/golden/adopt").status_code == 400  # once, refused at once
    # runs default to the owned golden set; the seed file no longer lists
    assert services.catalog.default_dataset("claim_intake_triage") == golden
    assert not any(d["name"] == "golden:claim_intake_triage" for d in services.catalog.datasets())
    store_prompt = client.post(
        "/api/prompts",
        json={
            "use_case": "claim_intake_triage",
            "change_note": "First version",
            "template": "Classify.\\n{{claimant_message}}",
        },
    ).json()
    job = client.post(
        "/api/evals/jobs", json={"prompt_name": store_prompt["name"], "version": "1", "model": "small"}
    ).json()
    assert job["status"] == "queued"
    result = "import json; print(json.dumps({'candidate': {'run_id': 'r1', 'verdict': 'READY'}}))"
    # the fakes go in before the worker starts: the job is queued, and a worker that is quicker would run the real command
    monkeypatch.setattr(eval_jobs, "COMMAND", lambda name, request: [sys.executable, "-c", result])
    monkeypatch.setattr(eval_jobs, "SEARCH", lambda run_id: [])
    with Worker(services) as worker:  # the default dataset is in the job's request: the run's result names it
        assert worker.wait(job["job_id"]).result["dataset"] == golden
        worker.idle()


def test_cli_eval_prefers_the_owned_golden_set(monkeypatch):
    from lighthouse_poc import prompt_eval
    from lighthouse_poc.rubric import load_spec

    spec = load_spec("claim_intake_triage")
    fake = SimpleNamespace(
        digest="12345678abc",
        to_df=lambda: SimpleNamespace(
            to_dict=lambda orient: [
                {"inputs": {"claimant_message": "hi"}, "expectations": '{"guidelines": {"value": ["g"]}}', "tags": {}}
            ]
        ),
    )
    monkeypatch.setattr(
        prompt_eval,
        "_mlflow_dataset",
        lambda name: fake if name == "w.s.claim_intake_triage_golden" else (_ for _ in ()).throw(RuntimeError()),
    )
    records, label = prompt_eval.load_records(spec, golden="w.s.claim_intake_triage_golden")
    assert label == "mlflow:w.s.claim_intake_triage_golden#12345678" and records[0]["expectations"] == {
        "guidelines": ["g"]
    }
    assert prompt_eval.split_dataset_label(label, "1.0.0") == (
        "mlflow:w.s.claim_intake_triage_golden",
        "digest:12345678",
    )
    seeded, seed_label = prompt_eval.load_records(spec, golden="w.s.other_golden")  # not created yet: seed file
    assert seed_label == "golden.jsonl" and len(seeded) == 11


# ---------------------------------------------------------------- review & publish queue (spec-workspace-v2 A3)
def test_review_queue_lists_pending_versions_oldest_first_with_evidence():
    client, _, _, _ = _client()
    queue = client.get("/api/review/queue").json()
    assert [e["version"] for e in queue["pending"]] == ["1", "2"]  # oldest first
    v2 = queue["pending"][1]
    assert v2["short_name"] == "claim_settlement_review" and v2["evidence"]["run_id"] == "ready"
    assert v2["runs"] == 1 and v2["evidence_error"] is None
    assert queue["pending"][0]["evidence"] is None and queue["pending"][0]["runs"] == 0  # v1: no run yet
    assert queue["approved"] == [] and queue["decided"] == [] and queue["unavailable"] == []


def test_review_queue_moves_versions_through_approved_and_decided():
    client, _, _, _ = _client()
    body = {
        "run_id": "ready",
        "reviewer": "A. Examiner (claims lead)",
        "rationale": "All gates pass on the golden set; judge rationale reviewed.",
        "publish": False,
    }
    client.post(f"/api/prompts/{NAME}/versions/2/decision", json=body)
    queue = client.get("/api/review/queue").json()
    assert [e["version"] for e in queue["pending"]] == ["1"]
    assert [e["version"] for e in queue["approved"]] == ["2"] and queue["approved"][0]["evidence"]["run_id"] == "ready"
    client.post(f"/api/prompts/{NAME}/versions/2/publish")
    queue = client.get("/api/review/queue").json()
    assert queue["approved"] == [] and queue["decided"][0]["version"] == "2"
    assert queue["decided"][0]["status"] == "published" and queue["decided"][0]["review"]["decision"] == "approved"


def test_review_queue_reports_missing_evaluation_records_instead_of_failing():
    client, _, _, _ = _client()

    def broken(name, version):
        raise RuntimeError("warehouse unavailable")

    client.services.registry_service._eval_runs = broken
    queue = client.get("/api/review/queue").json()
    assert len(queue["pending"]) == 2 and all(e["evidence"] is None for e in queue["pending"])
    assert queue["pending"][0]["evidence_error"] == "Evaluation records are unavailable right now."


# ---------------------------------------------------------------- agents, models, gateway (spec-workspace-v2 A5)
def test_agents_view_lists_the_copilot_with_tools_and_published_prompt():
    client, store, _, _ = _client()
    agent = client.get("/api/agents").json()["agents"][0]
    assert agent["id"] == "claims_copilot" and agent["published_version"] is None
    assert agent["prompt_name"] == NAME and agent["tool_provider"] == "databricks_managed_mcp"
    assert agent["default_model_routed"] is (agent["default_model"] in client.services.profile.models)
    tools = {t["name"]: t for t in agent["tools"]}
    assert set(tools) == {"get_claim_case", "search_guidance", "ask_portfolio", "draft_handoff"}
    assert tools["search_guidance"]["backend"].startswith("Vector Search") and tools["draft_handoff"]["enabled"]
    store.alias["champion"] = 2
    client.services.registry_service._cache.clear()
    assert client.get("/api/agents").json()["agents"][0]["published_version"] == "2"


def test_models_view_joins_catalog_routes_and_prices():
    client, _, _, _ = _client()
    models = {m["key"]: m for m in client.get("/api/platform/models").json()["models"]}
    small = models["small"]
    assert (
        small["routed"] and small["catalog_service"].startswith("system.ai.") and small["input_usd_per_1m"] is not None
    )
    assert any(m["default_judge"] for m in models.values())
    assert all(m["route"] is None for m in models.values() if not m["routed"])
    assert models["mock"]["routed"] and not models["mock"]["via_gateway"] and models["small"]["via_gateway"]


def test_gateway_view_never_shows_secrets():
    from lighthouse_poc.api.platform_view import safe_url

    client, _, _, _ = _client()
    gw = client.get("/api/platform/gateway").json()
    assert gw["kind"] and gw["profile"] == "databricks" and "token" not in json.dumps(gw).lower()
    assert safe_url("https://user:secret@kong.example.com:8443/ai?apikey=abc#x") == "https://kong.example.com:8443/ai"


def test_retire_versions_keeps_them_and_refuses_what_is_relied_on():
    client, store, _, _ = _client()
    store.versions[3] = SimpleNamespace(
        version=3,
        template="System prompt v3. Return JSON only.",
        tags={},
        aliases=[],
        commit_message="change 3",
        creation_timestamp=1_700_000_000_003,
    )
    store.alias["champion"] = 1
    store.agents = {"claims_copilot": "claim_settlement_review"}
    retire = lambda *versions: client.post(f"/api/prompts/{NAME}/versions/retire", json={"versions": list(versions)})

    published = retire("1")  # published and a live agent runs the prompt
    assert published.status_code == 409 and "Claims_Copilot" in published.json()["detail"]
    assert "retire that agent or move it to another prompt first" in published.json()["detail"]
    waiting = client.services.start_evaluation(EVERYONE, {"prompt_name": NAME, "version": "3"}).job  # no worker
    busy = retire("3")
    assert busy.status_code == 409 and "queued or running" in busy.json()["detail"]
    assert "lighthouse_retired" not in store.versions[3].tags
    client.services.job_service.cancel(EVERYONE, waiting.job_id)
    assert retire("9").status_code == 404
    every = retire("1", "2", "3")
    assert every.status_code == 409 and "retire the whole prompt instead" in every.json()["detail"]

    assert retire("2", "3").json() == {"name": NAME, "versions": ["2", "3"], "retired": True, "unpublished": False}
    body = client.get(f"/api/prompts/{NAME}/versions").json()
    assert [(v["version"], v["status"]) for v in body["versions"]] == [
        ("3", "retired"),
        ("2", "retired"),
        ("1", "published"),
    ]
    assert body["versions"][0]["retired"]["at"] and set(store.versions) == {1, 2, 3}  # nothing deleted
    assert any(r["prompt_version"] == "2" for r in body["eval_runs"])  # history kept
    assert body["can_edit"] and body["can_retire"] and body["can_retire_prompt"] and not body["retired"]
    again = retire("2")
    assert again.status_code == 409 and "already retired" in again.json()["detail"]
    own = client.post(f"/api/prompts/{NAME}/retire")  # the app's own prompt
    assert own.status_code == 409 and "the app's own prompt" in own.json()["detail"]
    assert client.delete(f"/api/prompts/{NAME}").status_code in (
        404,
        405,
    )  # no hard delete (405 where the UI build is served)


def test_retire_a_whole_prompt_also_its_only_and_published_version():
    client, store, _, _ = _client()
    other = "workspace.dev_alex_lighthouse.intake_notes"
    store.extra[other] = {
        1: SimpleNamespace(
            version=1,
            template="Hi {{x}}",
            tags={"lighthouse_registered_by": "Dev One"},
            aliases=["champion"],
            commit_message="first",
            creation_timestamp=1,
        )
    }
    assert client.get(f"/api/prompts/{other}/versions").json()["created_by"] == "Dev One"
    waiting = client.services.start_evaluation(EVERYONE, {"prompt_name": other, "version": "1"}).job
    busy = client.post(f"/api/prompts/{other}/retire")
    assert busy.status_code == 409 and "queued or running" in busy.json()["detail"]
    client.services.job_service.cancel(EVERYONE, waiting.job_id)

    done = client.post(f"/api/prompts/{other}/retire").json()
    assert done["versions"] == ["1"] and done["retired"] and done["record"] == "recorded"  # the main row (org_resource)
    assert other in store.extra and (other, "champion") in store.deleted_aliases  # kept, no longer published
    body = client.get(f"/api/prompts/{other}/versions").json()
    assert body["retired"] and [v["status"] for v in body["versions"]] == ["retired"]
    assert not (body["can_edit"] or body["can_retire"] or body["can_retire_prompt"])
    again = client.post(f"/api/prompts/{other}/retire")
    assert again.status_code == 409 and "already retired" in again.json()["detail"]
    edit = client.post(f"/api/prompts/{other}/versions", json={"template": "Hi again {{x}}", "change_note": "one more"})
    assert edit.status_code == 400 and "retired prompts stay retired" in edit.json()["detail"]


def test_a_version_pinned_by_a_saved_configuration_is_kept():
    from lighthouse_poc.platform.eval_configs import EvalConfigs

    rows = [
        {"config_id": "c1", "name": "Weekly", "use_case_id": "intake", "prompts": '["2", "latest"]'},
        {"config_id": "c2", "name": "Champion only", "use_case_id": "intake", "prompts": '["@champion"]'},
    ]
    seen = []
    queries = SimpleNamespace(eval_configs_of_prompt=lambda name: seen.append(name) or "sql")
    configs = EvalConfigs(lambda sql: rows, lambda sql: None, lambda: queries, None, None, None, {}, "judge", LOG)
    assert configs.pinning(NAME, "2") == ["Weekly (intake)"]
    assert configs.pinning(NAME, "3") == [] and seen == [NAME, NAME]


def test_a_prompt_an_agent_runs_or_a_configuration_uses_is_kept():
    from lighthouse_poc.platform.agent_registry import DEFAULT_AGENT
    from lighthouse_poc.api.registry import PromptRegistryService
    from lighthouse_poc.exceptions import PromptRetireRefused

    store = Store()
    service = PromptRegistryService(
        load_profile("local", env={}), LOG, registry=Registry(store), client=Client(store), ttl=0
    )
    with pytest.raises(PromptRetireRefused) as refused:
        service.retire_prompt(
            NAME, agents_using=lambda name: [DEFAULT_AGENT.display_name], configs_using=lambda name: ["Weekly (intake)"]
        )
    assert "attached to the agent Claims Copilot" in str(refused.value) and "Weekly (intake)" in str(refused.value)
    assert len(refused.value.reasons) == 2 and not any("lighthouse_retired" in v.tags for v in store.versions.values())


def test_a_prompt_a_live_agent_runs_is_retired_only_after_the_agent_is_retired_or_moved():
    client, store, _, _ = _client()
    other = "workspace.dev_alex_lighthouse.intake_notes"
    store.extra[other] = {
        1: SimpleNamespace(
            version=1, template="Hi {{x}}", tags={}, aliases=[], commit_message="first", creation_timestamp=1
        )
    }
    store.agents = {"notes_helper": "intake_notes"}
    assert client.get(f"/api/prompts/{other}/versions").json()["used_by_agents"] == ["Notes_Helper"]
    refused = client.post(f"/api/prompts/{other}/retire")
    assert refused.status_code == 409 and "it is attached to the agent Notes_Helper" in refused.json()["detail"]
    assert "retire that agent or move it to another prompt first" in refused.json()["detail"]
    assert "only then can the prompt be retired" in refused.json()["detail"]
    store.agent_status = {"notes_helper": "retired"}  # a retired agent frees its prompt
    assert client.get(f"/api/prompts/{other}/versions").json()["used_by_agents"] == []
    assert client.post(f"/api/prompts/{other}/retire").status_code == 200
