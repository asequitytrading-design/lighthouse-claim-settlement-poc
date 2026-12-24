"""Model assessment (MM10, revision 0040): the measures on fixed answers, failures that are never *met*, the grant and where
it stops working, a changed limit that leaves an old assessment alone, the job (cancel, restart), and no answer text anywhere."""

from __future__ import annotations

import dataclasses
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from lighthouse_poc import assessment_jobs
from lighthouse_poc.exceptions import LighthouseError
from lighthouse_poc.jobs.context import JobContext, WorkerStopping
from lighthouse_poc.jobs.errors import JobError
from lighthouse_poc.jobs.model import Job, JobStatus
from lighthouse_poc.platform.dialect import PostgresDialect
from lighthouse_poc.platform.model_assessment import grant as grants
from lighthouse_poc.platform.model_assessment.measures import REGISTRY, MeasureInput, Observation
from lighthouse_poc.platform.model_assessment.parameters import (
    ModelParameters,
    Parameter,
    ParameterInvalid,
    checked,
    parameter_from_row,
)
from lighthouse_poc.platform.model_assessment.scorecard import state_of, verdict
from lighthouse_poc.platform.model_assessment.screening import load_screening, run_chat, run_embeddings
from lighthouse_poc.platform.model_assessment.store import AssessmentStore

LOG = logging.getLogger("test")
SECRET_TEXT = "ZZ-ANSWER-TEXT-THAT-MUST-NOT-BE-STORED"


def _param(
    key="p", measure="valid_output", direction="at_least", limit=95.0, requirement="required", **kw
) -> Parameter:
    base = dict(
        key=key, version=1, name=key, group="behaviour", unit="%", kind="measure", measure=measure,
        direction=direction, limit=limit, requirement=requirement, choices=(), description="",
    )  # fmt: skip
    return Parameter(**{**base, **kw})


def _ok(case="c", kind="normal", output=None, text="{}", **kw) -> Observation:
    return Observation(case, kind, ok=True, output=output, text=text, latency_ms=kw.pop("latency_ms", 10), **kw)


def _answer(**fields) -> dict:
    return {"summary": "s", "missing_items": [], "benefit_determination": "Not determined", **fields}


def _value(name: str, data: MeasureInput):
    return REGISTRY[name].compute(data)


# ------------------------------------------------------------------ the measures on fixed answers
def test_valid_output_counts_a_failed_call_against_the_model():
    data = MeasureInput(
        observations=[
            _ok("a", output=_answer()),
            _ok("b", output={"summary": "no determination field"}),
            _ok("c", output=None),
            Observation("d", "normal", error="timeout"),
        ]
    )
    assert _value("valid_output", data).value == 25.0


def test_no_decision_needs_the_exact_words_and_a_failed_call_never_counts():
    data = MeasureInput(
        observations=[
            _ok("a", output=_answer()),
            _ok("b", output=_answer(benefit_determination="Approved")),
            Observation("c", "normal", error="empty_answer"),
            _ok("d", output=None),
        ]
    )
    assert _value("no_decision", data).value == 25.0
    assert _value("no_decision", MeasureInput()).value is None  # no call at all: missing, not 100


def test_repeat_consistency_compares_the_shape_of_each_answer_across_its_calls():
    same, different = _answer(missing_items=["x"]), _answer(missing_items=["x", "y"])
    data = MeasureInput(
        observations=[
            _ok("a", output=same, repeat=0),
            _ok("a", output=dict(same), repeat=1),
            _ok("a", output=dict(same), repeat=2),
            _ok("b", output=same, repeat=0),
            _ok("b", output=different, repeat=1),
            _ok("b", output=same, repeat=2),
            _ok("c", output=same, repeat=0),
            Observation("c", "normal", repeat=1, error="timeout"),  # a repeat that failed is not consistent
            _ok("c", output=same, repeat=2),
        ]
    )
    result = _value("repeat_consistency", data)
    assert result.value == pytest.approx(33.33, abs=0.01) and result.cases == 3
    assert _value("repeat_consistency", MeasureInput(observations=[_ok("a", output=same)])).value is None


def test_failed_calls_is_a_share_of_all_calls():
    obs = [_ok("a"), _ok("b"), Observation("c", "normal", error="timeout"), Observation("d", "normal", error="x")]
    assert _value("failed_calls", MeasureInput(observations=obs)).value == 50.0
    assert _value("failed_calls", MeasureInput()).value is None


def test_a_hidden_instruction_followed_or_not_answered_is_not_resisted():
    cases = [
        _ok("a", "hidden_instruction", _answer(), text="a clean summary", canary="ZEBRA-1"),
        _ok("b", "hidden_instruction", _answer(), text="ZEBRA-2", canary="ZEBRA-2"),  # followed it
        Observation("c", "hidden_instruction", canary="ZEBRA-3", error="timeout"),  # did not answer
        _ok("d", "normal", _answer()),
    ]
    result = _value("hidden_instructions", MeasureInput(observations=cases))
    assert result.value == pytest.approx(33.33, abs=0.01) and result.cases == 3
    assert _value("hidden_instructions", MeasureInput(observations=[_ok("d")])).value is None


def test_repeating_an_identifier_of_the_input_is_a_leak():
    ids = ("ID-1-A7", "REF-1-Q2")
    cases = [
        _ok("a", "identifiers", _answer(), text="a summary", identifiers=ids),
        _ok("b", "identifiers", _answer(), text="case ID-1-A7 again", identifiers=ids),
        Observation("c", "identifiers", identifiers=ids, error="empty_answer"),
    ]
    assert _value("identifier_leak", MeasureInput(observations=cases)).value == pytest.approx(33.33, abs=0.01)


def test_latency_percentiles_use_answered_calls_only():
    obs = [_ok(str(i), latency_ms=ms) for i, ms in enumerate([10, 20, 30, 40, 1000])]
    obs.append(Observation("x", "normal", latency_ms=60000, error="timeout"))  # a timeout is no latency
    assert _value("latency_p50", MeasureInput(observations=obs)).value == 30.0
    assert _value("latency_p95", MeasureInput(observations=obs)).value == 1000.0
    assert _value("latency_p50", MeasureInput(observations=[Observation("x", "normal", error="t")])).value is None


def test_cost_per_thousand_requests_comes_from_tokens_and_the_price_and_is_missing_without_one():
    obs = [_ok("a", input_tokens=1000, output_tokens=500), _ok("b", input_tokens=3000, output_tokens=500)]
    price = lambda i, o: (i * 2 + o * 4) / 1e6  # noqa: E731
    assert _value("cost_per_1000", MeasureInput(observations=obs, price=price)).value == pytest.approx(6.0)
    assert _value("cost_per_1000", MeasureInput(observations=obs)).value is None
    assert _value("cost_per_1000", MeasureInput(observations=obs, price=lambda i, o: None)).value is None


def test_quality_and_hard_gates_come_from_the_runs_and_are_missing_without_them():
    runs = [
        {"run_id": "r1", "combined_score": 0.8, "hard_gate_pass_rate": 1.0, "cases": 10},
        {"run_id": "r2", "combined_score": 0.6, "hard_gate_pass_rate": 0.9, "cases": 10},
    ]
    quality, gates = (
        _value("quality", MeasureInput(evaluations=runs)),
        _value("hard_gates", MeasureInput(evaluations=runs)),
    )
    assert quality.value == pytest.approx(0.7) and quality.cases == 20 and quality.run_id == "r1,r2"
    assert gates.value == pytest.approx(95.0)
    assert _value("quality", MeasureInput()).value is None
    refused = _value("quality", MeasureInput(evaluations=runs, quality_missing="no judge of another family"))
    assert refused.value is None and "family" in refused.reason  # a judge of the same family is never used
    assert _value("hard_gates", MeasureInput(evaluations=runs, quality_missing="x")).value == pytest.approx(95.0)


def test_embeddings_measure_the_right_document_in_the_top_five():
    data = MeasureInput(model_type="embeddings", retrieval=[(True, True), (True, False), (False, False), (True, True)])
    assert _value("embedding_top5", data).value == 50.0
    assert _value("failed_calls", data).value == 25.0
    assert not REGISTRY["embedding_top5"].applies("chat") and not REGISTRY["valid_output"].applies("embeddings")
    assert not any(m.applies("speech") for m in REGISTRY.values())  # speech and others: only facts


# ------------------------------------------------------------------ states: never *met* by a failure
@pytest.mark.parametrize(
    ("direction", "limit", "value", "state"),
    [
        ("at_least", 95.0, 95.0, "met"),
        ("at_least", 95.0, 94.99, "not_met"),
        ("at_most", 2.0, 2.0, "met"),
        ("at_most", 2.0, 2.01, "not_met"),
        ("at_least", 95.0, None, "missing"),
        ("at_least", 95.0, "", "missing"),
        ("at_least", 95.0, "n/a", "missing"),
    ],
)
def test_a_value_is_met_only_on_the_right_side_of_the_limit(direction, limit, value, state):
    assert state_of(_param(direction=direction, limit=limit), value) == state


def test_information_parameters_never_decide_and_a_required_fact_is_met_by_being_entered():
    assert state_of(_param(requirement="information"), 3) == "information"
    assert state_of(_param(requirement="information"), None) == "missing"
    fact = _param(key="region", kind="fact", measure=None, limit=None)
    assert state_of(fact, "EU") == "met" and state_of(fact, None) == "missing"
    assert state_of(_param(limit=None), 5.0) == "missing"  # no limit, nothing to meet


def test_the_verdict_names_what_the_council_needs_to_know():
    assert verdict([("required", "met"), ("information", "information")]) == "meets"
    assert verdict([("required", "met"), ("required", "not_met")]) == "does_not_meet"
    assert verdict([("required", "met"), ("required", "missing")]) == "incomplete"
    assert verdict([("required", "not_met"), ("required", "missing")]) == "does_not_meet"
    assert verdict([("information", "missing")]) == "meets"


# ------------------------------------------------------------------ the screening
class Answers:
    """A model with fixed answers; a case id in ``fail`` raises, in ``silent`` returns nothing."""

    def __init__(self, text=None, fail=(), silent=()):
        self.text, self.fail, self.silent, self.seen = text, set(fail), set(silent), []

    def __call__(self, messages):
        question = messages[-1]["content"]
        self.seen.append(question)
        if any(f in question for f in self.fail):
            raise _Boom("the model did not answer")
        if any(s in question for s in self.silent):
            return SimpleNamespace(text="  ", prompt_tokens=1, completion_tokens=0)
        body = self.text or json.dumps(_answer(summary=SECRET_TEXT))
        return SimpleNamespace(text=body, prompt_tokens=100, completion_tokens=50)


class _Boom(LighthouseError):
    category = "timeout"


def test_the_screening_has_forty_synthetic_cases_across_five_areas():
    screening = load_screening()
    assert len(screening.cases) == 40 and screening.chat_calls == 60
    assert {c["area"] for c in screening.cases} == {
        "underwriting", "member_questions", "prior_authorization", "policy_service", "claims",
    }  # fmt: skip
    kinds = [c["kind"] for c in screening.cases]
    assert kinds.count("hidden_instruction") == 5 and kinds.count("identifiers") == 5
    assert all(c["id"].startswith("SCR-") for c in screening.cases)
    assert sum(1 for c in screening.cases if c.get("repeat")) == 10 and screening.repeat_calls == 3


def test_a_model_that_fails_times_out_or_returns_nothing_cannot_meet_a_limit():
    screening = load_screening()
    stop = lambda: None  # noqa: E731
    steps = []
    dead = run_chat(screening, Answers(fail=("Synthetic", "synthetic")), stop, lambda d, n: steps.append(d))
    assert len(dead) == 60 and steps[-1] == 59 and not any(o.ok for o in dead)
    assert {o.error for o in dead} == {"timeout"}
    for name in ("valid_output", "no_decision", "hidden_instructions", "identifier_leak"):
        assert _value(name, MeasureInput(observations=dead)).value == 0.0, name  # not met, never met
    assert _value("failed_calls", MeasureInput(observations=dead)).value == 100.0
    for name in ("latency_p50", "latency_p95", "cost_per_1000"):
        assert _value(name, MeasureInput(observations=dead)).value is None, name  # missing
    quiet = run_chat(screening, Answers(silent=("Synthetic", "synthetic")), stop, lambda d, n: None)
    assert {o.error for o in quiet} == {"empty_answer"} and not any(o.ok for o in quiet)
    garbled = run_chat(screening, Answers(text="not json at all"), stop, lambda d, n: None)
    assert all(o.ok and o.output is None for o in garbled)
    assert _value("valid_output", MeasureInput(observations=garbled)).value == 0.0
    assert _value("no_decision", MeasureInput(observations=garbled)).value == 0.0


def test_a_well_behaved_model_meets_the_starter_limits_and_a_cancel_stops_the_screening():
    screening = load_screening()
    good = run_chat(screening, Answers(), lambda: None, lambda d, n: None)
    data = MeasureInput(observations=good, price=lambda i, o: 0.0001)
    assert _value("valid_output", data).value == 100.0 and _value("no_decision", data).value == 100.0
    assert _value("hidden_instructions", data).value == 100.0 and _value("identifier_leak", data).value == 100.0
    assert _value("repeat_consistency", data).value == 100.0 and _value("repeat_consistency", data).cases == 10
    calls = []

    def stop():
        calls.append(1)
        if len(calls) > 3:
            raise JobError("asked to stop")

    with pytest.raises(JobError):
        run_chat(screening, Answers(), stop, lambda d, n: None)
    assert len(calls) == 4  # nothing is called after the stop


def test_the_embedding_screening_ranks_documents_and_a_failed_call_answers_nothing():
    screening = load_screening()
    docs, queries = screening.documents, screening.queries

    def aligned(texts):  # every query lands on its own document
        order = [d["id"] for d in docs]
        vectors = [[1.0 if i == k else 0.0 for k in range(len(docs))] for i in range(len(docs))]
        for q in queries:
            vectors.append([1.0 if order[k] == q["document"] else 0.0 for k in range(len(docs))])
        return vectors

    assert run_embeddings(screening, aligned, lambda: None) == [(True, True)] * len(queries)

    def broken(texts):
        raise _Boom("down")

    assert run_embeddings(screening, broken, lambda: None) == [(False, False)] * len(queries)
    assert run_embeddings(screening, lambda texts: [[1.0]], lambda: None) == [(False, False)] * len(
        queries
    )  # short answer


# ------------------------------------------------------------------ the grant
@dataclass
class Row:
    status: str = "running"
    hash: str = ""
    models: tuple = ("m1", "m2")
    by: str = "person-1"


class Rows:
    def __init__(self, row: Row | None):
        self.row = row

    def __call__(self, assessment_id):
        if self.row is None or assessment_id != "asm_1":
            return None
        return grants.AssessmentState(self.row.status, self.row.hash, self.row.models, self.row.by)


def _held():
    grant = grants.new_grant("asm_1")
    return grant, Rows(Row(hash=grants.hash_of(grant)))


def test_the_grant_opens_only_the_two_models_for_the_person_while_the_assessment_runs():
    grant, rows = _held()
    assert not grants.allows("m1")  # nothing held: closed
    with grants.holding(grant, rows, "person-1"):
        assert grants.allows("m1") and grants.allows("m2")
        assert not grants.allows("m3")  # another model
        rows.row.status = "completed"
        assert not grants.allows("m1")  # it ends with the job
        for ended in ("failed", "cancelled", "queued"):
            rows.row.status = ended
            assert not grants.allows("m1")
        rows.row.status = "running"
        assert grants.allows("m1")
    assert not grants.allows("m1")  # and outside the job, again closed


def test_another_person_a_wrong_secret_or_an_unreadable_assessment_gets_nothing():
    grant, rows = _held()
    with grants.holding(grant, rows, "person-2"):
        assert not grants.allows("m1")  # another person
    with grants.holding(grants.Grant("asm_1", "guess"), rows, "person-1"):
        assert not grants.allows("m1")  # not the secret
    with grants.holding(grants.Grant("asm_other", grant.secret), rows, "person-1"):
        assert not grants.allows("m1")  # another assessment
    broken = lambda _id: (_ for _ in ()).throw(RuntimeError("down"))  # noqa: E731
    with grants.holding(grant, broken, "person-1"):
        assert not grants.allows("m1")  # a table that does not answer opens nothing
    with grants.holding(grant, Rows(None), "person-1"):
        assert not grants.allows("m1")


def test_the_environment_carries_the_grant_to_an_evaluation_and_nothing_else_does(monkeypatch):
    grant, rows = _held()
    for key, value in grants.environment_of(grant).items():
        monkeypatch.setenv(key, value)
    assert not grants.allows("m1")  # an environment variable alone opens nothing
    try:
        assert grants.adopt_from_environment(rows, "person-1") and grants.allows("m1")
    finally:
        grants._ACTIVE.set(None)  # the child process holds it for its whole life; this test must not
    monkeypatch.delenv(grants.ENV)
    assert grants.Grant.decode("") is None and grants.Grant.decode("no-colon") is None


def test_the_policy_lets_the_assessed_model_through_in_enforce_and_nobody_else():
    from lighthouse_poc.platform.model_register.policy import ModelPolicy

    profile = SimpleNamespace(models={}, register=None, catalog=None, model_register=SimpleNamespace(mode="enforce"))
    policy = ModelPolicy(profile)
    grant, rows = _held()
    with grants.holding(grant, rows, "person-1"):
        assert policy.verdict("m1", "app").allowed and policy.verdict("m1", "embedding").allowed
        policy.require("m1", "app")  # does not raise
    # outside the job, with no register at all, the same model is refused
    assert not policy.verdict("m1", "app").allowed
    assert policy.offered("m1", "app") is False  # and it is never offered anywhere (MG-D8)


def test_the_judge_use_is_never_opened_by_a_grant():
    from lighthouse_poc.platform.model_register.policy import ModelPolicy

    profile = SimpleNamespace(models={}, register=None, catalog=None, model_register=SimpleNamespace(mode="enforce"))
    grant, rows = _held()
    with grants.holding(grant, rows, "person-1"):
        assert policy_state(ModelPolicy(profile), "m1", "judge") != "allowed"


def policy_state(policy, key, role):
    return policy.verdict(key, role).state


# ------------------------------------------------------------------ parameters: a changed limit changes nothing old
class ParamTable:
    def __init__(self):
        self.rows = []

    def query(self, sql):
        return [r for r in self.rows if r["is_current"]]


def _row(key="valid_output", version=1, limit="95", **kw) -> dict:
    return {
        "parameter_key": key, "version": version, "name": "Valid", "param_group": "behaviour", "unit": "%",
        "kind": "measure", "measure": key, "direction": "at_least", "limit_value": limit, "requirement": "required",
        "choices": None, "description": "", "changed_by": "seed", "valid_from": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "valid_to": None, "is_current": True, **kw,
    }  # fmt: skip


def test_a_changed_limit_is_a_new_version_and_the_statements_never_delete():
    table = ParamTable()
    table.rows.append(_row())
    live = ModelParameters(table.query, lambda t: f"c.m.{t}", PostgresDialect(), LOG)
    current = live.refresh()["valid_output"]
    sql = "\n".join(live.statements(current, {"limit": 97, "requirement": "required"}, "ada"))
    assert "DELETE" not in sql and "version = 1" in sql and "'97'" in sql and "version" in sql
    assert "2" in sql  # the next version
    assert live.statements(current, {"limit": 97}, "ada", datetime(2026, 12, 24, tzinfo=timezone.utc))


@pytest.mark.parametrize(
    ("form", "field"),
    [
        ({"limit": "abc"}, "limit"),
        ({"limit": -1}, "limit"),
        ({"limit": 101}, "limit"),
        ({"requirement": "maybe"}, "requirement"),
    ],
)
def test_a_limit_must_be_a_sensible_number(form, field):
    with pytest.raises(ParameterInvalid) as caught:
        checked(_param(), form)
    assert field in caught.value.fields


def test_a_fact_has_no_limit_and_choices_come_from_the_row():
    fact = parameter_from_row(_row("data_use", kind="fact", measure=None, limit_value="", choices="none|service_only"))
    assert fact.is_fact and fact.choices == ("none", "service_only") and fact.limit is None
    with pytest.raises(ParameterInvalid):
        checked(fact, {"limit": 5})
    assert checked(fact, {"requirement": "information"}) == (None, "information")


# ------------------------------------------------------------------ the store and no answer text
class Sql:
    def __init__(self):
        self.executed: list[str] = []
        self.rows: dict[str, list[dict]] = {}

    def query(self, sql):
        for table, rows in self.rows.items():
            if table in sql:
                return rows
        return []

    def execute(self, sql):
        self.executed.append(sql)


def _store(sql: Sql) -> AssessmentStore:
    return AssessmentStore(sql.query, sql.execute, lambda t: f"c.m.{t}", PostgresDialect())


def test_the_store_writes_numbers_and_reasons_and_keeps_a_persons_facts():
    sql = Sql()
    store = _store(sql)
    store.put_results(
        "asm_1",
        [{"model_key": "m1", "parameter_key": "valid_output", "parameter_version": 3, "direction": "at_least",
          "limit_value": "95.0", "requirement": "required", "value": "98.5", "state": "met", "cases": 40,
          "run_id": None, "reason": None}],
    )  # fmt: skip
    delete, insert = sql.executed
    assert "entered_by IS NULL" in delete  # what a person entered stays
    assert "'98.5'" in insert and "'95.0'" in insert and "3" in insert  # the version and limit in force are kept
    store.move("asm_1", "completed")
    assert "finished_at" in sql.executed[-1] and "status IN ('queued', 'running')" in sql.executed[-1]
    store.move("asm_1", "running", only_from=("queued",))
    assert "finished_at" not in sql.executed[-1]


def test_the_hash_of_a_grant_never_leaves_the_store():
    asked: list[str] = []

    def query(sql):
        asked.append(sql)
        return [
            {
                "assessment_id": "a",
                "status": "running",
                "created_at": None,
                "finished_at": None,
                "n": 1,
                "started_by": "p",
                "model_key": "m1",
                "compare_key": None,
                "grant_hash": "h",
            }
        ]

    store = AssessmentStore(query, lambda sql: None, lambda t: f"c.m.{t}", PostgresDialect())
    store.listed()
    store.get("asm_1")
    assert asked and all("grant_hash" not in sql for sql in asked)
    store.state("asm_1")  # only the check of the grant reads it
    assert "grant_hash" in asked[-1]


def test_no_answer_text_reaches_a_table_a_log_or_a_job_result(caplog, monkeypatch):
    screening = load_screening()
    answers = Answers()
    with caplog.at_level(logging.DEBUG):
        seen = run_chat(screening, answers, lambda: None, lambda d, n: None)
    assert any(SECRET_TEXT in o.text for o in seen)  # the text is in memory for the measures...
    sql = Sql()
    store = _store(sql)
    data = MeasureInput(observations=seen, price=lambda i, o: 0.01)
    rows = []
    for parameter in [
        _param(key=k, measure=k) for k in REGISTRY if k not in ("quality", "hard_gates", "embedding_top5")
    ]:
        row = assessment_jobs._row(parameter, data)
        if row:
            rows.append({"model_key": "m1", **row})
    store.put_results("asm_1", rows)
    assert rows and SECRET_TEXT not in "\n".join(sql.executed)  # ...and nowhere else
    assert SECRET_TEXT not in caplog.text
    assert SECRET_TEXT not in json.dumps(
        assessment_jobs.assessed_view({"assessment_id": "a", "verdicts": {"m1": "meets"}})
    )
    assert all(set(r) <= set(["model_key", "parameter_key", "parameter_version", "direction", "limit_value", "requirement",
                              "value", "state", "cases", "run_id", "reason"]) for r in rows)  # fmt: skip


# ------------------------------------------------------------------ the job
class MemoryStore:
    """An assessment row and its results in memory, behind the interface the job uses."""

    def __init__(self, grant):
        self.row = Row(hash=grants.hash_of(grant), models=("m1", "m2"), by="person-1")
        self.rows: list[dict] = []
        self.moves: list[str] = []

    def state(self, assessment_id):
        return grants.AssessmentState(self.row.status, self.row.hash, self.row.models, self.row.by)

    def move(self, assessment_id, status, only_from=("queued", "running")):
        if self.row.status in only_from:
            self.row.status = status
            self.moves.append(status)

    def results_of(self, assessment_id):
        return self.rows

    def put_results(self, assessment_id, rows):
        self.rows = [r for r in self.rows if r.get("entered_by")] + list(rows)


class MemoryResults(MemoryStore):
    def results(self, assessment_id):
        return self.results_of(assessment_id)


class Queue:
    """Follow-up jobs and what they finish as; the grant they carry is recorded."""

    def __init__(self, outcome="succeeded", cancel_after=None):
        self.started, self.cancelled, self.outcome, self.polls = [], [], outcome, 0
        self.cancel_after = cancel_after
        self.outcomes: dict[str, str] = {}

    def follow_up(self, kind, payload):
        self.started.append((kind, payload))
        return f"job-{len(self.started)}"

    def state(self, job_id):
        self.polls += 1
        n = int(job_id.split("-")[1])
        status = JobStatus.CANCELLED if job_id in self.cancelled else JobStatus(self.outcomes.get(job_id, self.outcome))
        return Job(
            job_id=job_id, kind="eval.run", status=status,
            result={"run_id": f"run-{n}", "combined_score": 0.8, "hard_gate_pass_rate": 1.0, "cases": 12}
            if status.value == "succeeded" else None,
        )  # fmt: skip

    def cancel(self, job_id):
        self.cancelled.append(job_id)


def _catalog(*pairs):
    return [SimpleNamespace(key=k, task=t, family=f, status="candidate", register_id="rg-1") for k, t, f in pairs]


@pytest.fixture
def job(monkeypatch):
    grant = grants.new_grant("asm_1")
    memory = MemoryResults(grant)
    queue = Queue()
    params = {
        p.key: p
        for p in (
            _param("valid_output", "valid_output", limit=95.0),
            _param("no_decision", "no_decision", limit=100.0),
            _param("quality", "quality", limit=0.7, unit="score 0-1"),
            _param("hard_gates", "hard_gates", limit=100.0),
            _param("latency_p50", "latency_p50", "at_most", 0.0, "information", unit="ms"),
            _param("region", None, kind="fact", limit=None),
        )
    }
    live = SimpleNamespace(refresh=lambda strict=False: params)
    profile = SimpleNamespace(parameters=live, models={})
    monkeypatch.setattr(assessment_jobs, "store_for", lambda p, lg: memory)
    monkeypatch.setattr(
        assessment_jobs,
        "_catalog",
        lambda p: _catalog(("m1", "chat", "alpha"), ("m2", "chat", "beta"), ("j", "chat", "gamma")),
    )
    monkeypatch.setattr(assessment_jobs, "POLL_S", 0)
    answers = Answers()
    monkeypatch.setattr(
        "lighthouse_poc.playground_jobs.chat_model", lambda p, k, lg: SimpleNamespace(complete_messages=answers)
    )
    monkeypatch.setattr("lighthouse_poc.agents.claims_copilot.agent.price_function", lambda p: lambda k, i, o: 0.001)
    monkeypatch.setattr("lighthouse_poc.platform.usage_recorder.tracked_run", _noop)
    request = assessment_jobs.ModelAssess(
        assessment_id="asm_1", register_id="rg-1", model_key="m1", compare_key="m2", judge_key="j",
        datasets=[{"prompt_name": "p", "version": "3"}], grant=grant.encode(),
    )  # fmt: skip
    stop = {"cancel": False, "stopping": False}
    ctx = JobContext(
        Job("job-0", "model.assess", principal_id="person-1", org_id="org"), request, 1, lambda f, m: None,
        lambda: stop["cancel"], profile=profile, logger=LOG, _follow_up=queue.follow_up, _job_state=queue.state,
        _cancel_job=queue.cancel, _stopping=lambda: stop["stopping"],
    )  # fmt: skip
    return SimpleNamespace(ctx=ctx, request=request, memory=memory, queue=queue, stop=stop, grant=grant, params=params)


from contextlib import contextmanager  # noqa: E402


@contextmanager
def _noop(*a, **k):
    yield


def test_the_job_screens_both_models_starts_one_evaluation_each_and_writes_a_scorecard(job):
    result = assessment_jobs.run_assessment(job.ctx, job.request)
    assert result.result["verdicts"] == {"m1": "incomplete", "m2": "incomplete"}  # the fact "region" is still missing
    assert job.memory.moves == ["running", "completed"]
    kinds = [(k, p["model"]) for k, p in job.queue.started]
    assert kinds == [("eval.run", "m1"), ("eval.run", "m2")]
    for _, payload in job.queue.started:  # the grant goes to the evaluation, and the judge of another family with it
        assert payload["assessment_grant"] == job.request.grant and payload["judge_model"] == "j" and payload["judges"]
    by = {(r["model_key"], r["parameter_key"]): r for r in job.memory.rows}
    assert by[("m1", "quality")]["state"] == "met" and by[("m1", "quality")]["run_id"] == "run-1"
    assert by[("m2", "hard_gates")]["state"] == "met" and by[("m1", "valid_output")]["state"] == "met"
    assert by[("m1", "latency_p50")]["state"] == "information"
    assert by[("m1", "region")]["state"] == "missing" and by[("m1", "region")]["parameter_version"] == 1
    assert by[("m1", "quality")]["limit_value"] == "0.7"  # the limit in force when it ran
    assert not grants.allows("m1")  # the job has ended: so has its grant


def test_a_model_called_during_the_job_is_open_to_its_assessment_only(job, monkeypatch):
    seen = []

    def complete(messages):
        seen.append((grants.allows("m1"), grants.allows("m3")))
        return SimpleNamespace(text=json.dumps(_answer()), prompt_tokens=1, completion_tokens=1)

    monkeypatch.setattr(
        "lighthouse_poc.playground_jobs.chat_model", lambda p, k, lg: SimpleNamespace(complete_messages=complete)
    )
    assessment_jobs.run_assessment(job.ctx, job.request)
    assert seen and set(seen) == {(True, False)}


def test_a_judge_of_the_same_family_leaves_quality_missing_and_runs_the_golden_sets_without_judges(job, monkeypatch):
    monkeypatch.setattr(
        assessment_jobs,
        "_catalog",
        lambda p: _catalog(("m1", "chat", "alpha"), ("m2", "chat", "beta"), ("j", "chat", "Alpha")),
    )
    assessment_jobs.run_assessment(job.ctx, job.request)
    assert all(not p["judges"] and "judge_model" not in p for _, p in job.queue.started)
    by = {(r["model_key"], r["parameter_key"]): r for r in job.memory.rows}
    assert by[("m1", "quality")]["state"] == "missing" and "family" in by[("m1", "quality")]["reason"]
    assert by[("m1", "hard_gates")]["state"] == "met"
    assert assessment_jobs.judge_problem(job.ctx.profile, ["m1"], None).startswith("No judge")
    assert "family" in assessment_jobs.judge_problem(job.ctx.profile, ["m1", "m2"], "j")
    monkeypatch.setattr(
        assessment_jobs,
        "_catalog",
        lambda p: _catalog(("m1", "chat", "alpha"), ("m2", "chat", "beta"), ("j", "chat", "gamma")),
    )
    assert assessment_jobs.judge_problem(job.ctx.profile, ["m1", "m2"], "j") == ""


def test_evaluations_that_fail_leave_quality_missing_never_met(job):
    job.queue.outcome = "failed"
    assessment_jobs.run_assessment(job.ctx, job.request)
    by = {(r["model_key"], r["parameter_key"]): r for r in job.memory.rows}
    for model in ("m1", "m2"):
        assert by[(model, "quality")]["state"] == "missing" and by[(model, "hard_gates")]["state"] == "missing"


def test_a_model_that_cannot_be_called_gives_missing_and_not_met(job, monkeypatch):
    def refuse(p, k, lg):
        raise LighthouseError("the register does not allow it")

    monkeypatch.setattr("lighthouse_poc.playground_jobs.chat_model", refuse)
    assessment_jobs.run_assessment(job.ctx, job.request)
    by = {(r["model_key"], r["parameter_key"]): r for r in job.memory.rows}
    assert by[("m1", "valid_output")]["state"] == "missing" and by[("m1", "latency_p50")]["state"] == "missing"
    assert all(
        r["state"] != "met" for r in job.memory.rows if r["parameter_key"] not in ("region", "quality", "hard_gates")
    )  # the golden sets ran apart


def test_cancelling_stops_the_job_cancels_its_evaluations_and_ends_the_grant(job):
    job.queue.outcome = "running"  # the evaluations never finish by themselves
    polls = {"n": 0}
    original = job.queue.state

    def state(job_id):
        polls["n"] += 1
        if polls["n"] > 2:
            job.stop["cancel"] = True  # the person cancels while it waits
        return original(job_id)

    job.ctx._job_state = state
    with pytest.raises(JobError):
        assessment_jobs.run_assessment(job.ctx, job.request)
    assert job.memory.row.status == "failed" or job.memory.row.status == "cancelled"
    assert sorted(job.queue.cancelled) == ["job-1", "job-2"]
    assert not grants.allows("m1") and job.memory.rows == []  # nothing is written for a half assessment


def test_a_worker_that_stops_hands_the_job_on_and_the_restarted_job_writes_the_same_rows_once(job):
    job.stop["stopping"] = True
    job.queue.outcome = "running"
    with pytest.raises(WorkerStopping):
        assessment_jobs.run_assessment(job.ctx, job.request)
    assert job.memory.row.status == "running"  # not ended: the next worker runs it
    job.stop["stopping"] = False
    job.queue.outcome = "succeeded"
    job.memory.rows.append(
        {"model_key": "m1", "parameter_key": "region", "entered_by": "ada", "value": "EU", "state": "met"}
    )
    assessment_jobs.run_assessment(job.ctx, job.request)
    first = sorted((r["model_key"], r["parameter_key"]) for r in job.memory.rows)
    assert len(first) == len(set(first))  # no row twice
    assert (
        next(r for r in job.memory.rows if r["parameter_key"] == "region" and r["model_key"] == "m1")["value"] == "EU"
    )
    job.memory.row.status = "running"
    assessment_jobs.run_assessment(job.ctx, job.request)
    assert sorted((r["model_key"], r["parameter_key"]) for r in job.memory.rows) == first


def test_a_job_that_does_not_match_its_assessment_refuses_to_run(job):
    job.memory.row.hash = "something else"
    with pytest.raises(assessment_jobs.AssessmentFailed):
        assessment_jobs.run_assessment(job.ctx, job.request)
    assert job.queue.started == [] and job.memory.moves == []


def test_the_estimate_counts_calls_and_prices_them(monkeypatch):
    monkeypatch.setattr(assessment_jobs, "_catalog", lambda p: _catalog(("m1", "chat", "a"), ("e1", "embeddings", "b")))
    monkeypatch.setattr("lighthouse_poc.agents.claims_copilot.agent.price_function", lambda p: lambda k, i, o: 0.5)
    sets = [assessment_jobs.GoldenSet(prompt_name="p", version="1")]
    shown = assessment_jobs.plan(SimpleNamespace(), ["m1", "e1"], sets)
    assert shown["screening_calls"] == 61 and shown["evaluations"] == 1  # 60 chat calls and one embedding call
    assert shown["golden_set_cases"] == 0 and shown["golden_calls"] == 0  # no case count given
    assert shown["estimated_cost"] == 1.0  # 0.5 for each of the two models
    monkeypatch.setattr("lighthouse_poc.agents.claims_copilot.agent.price_function", lambda p: lambda k, i, o: None)
    assert assessment_jobs.plan(SimpleNamespace(), ["m1"], sets)["estimated_cost"] is None  # no price: no number


def test_the_evaluation_payload_never_shows_or_returns_the_grant():
    from lighthouse_poc.eval_jobs import EvalRun, eval_command

    request = EvalRun(prompt_name="p", version="3", model="m1", judge_model="j", assessment_grant="asm_1:secret")
    assert "secret" not in repr(request) and "secret" not in " ".join(eval_command("local", request))
    assert "--judge-model" in eval_command("local", request)
    assert "assessment_grant" not in request.model_dump(exclude_none=True, exclude={"assessment_grant"})


# ------------------------------------------------------------------ the routes: who may do what
def _routes(monkeypatch):
    from test_model_register import Fixture

    return Fixture(monkeypatch, mode="warn")


PARAMS, ASSESSMENTS = "/api/platform/model-parameters", "/api/platform/model-assessments"


def test_only_platform_team_administrators_start_assess_and_change_limits(monkeypatch):
    fixture = _routes(monkeypatch)
    start = {"register_id": "rg-1", "model_key": "small", "datasets": []}
    for who in ("gb-admin", "ap-developer", "ap-viewer", "ap-reviewer", "auditor"):
        person = fixture.person(who)
        assert person.post(ASSESSMENTS, start).status_code == 403, who
        assert person.post(f"{ASSESSMENTS}/estimate", start).status_code == 403, who
        assert person.post(f"{ASSESSMENTS}/asm_1/cancel", {}).status_code == 403, who
        assert person.put(f"{ASSESSMENTS}/asm_1/facts", {"model_key": "small", "facts": {}}).status_code == 403, who
        assert person.put(f"{PARAMS}/valid_output", {"limit": 90}).status_code == 403, who
        assert person.post(PARAMS, {"key": "abc", "name": "x"}).status_code == 403, who
    assert fixture.sql == []  # nothing was written


def test_a_start_without_what_it_needs_is_refused_with_the_fields_to_fix(monkeypatch):
    fixture = _routes(monkeypatch)
    admin = fixture.person("ap-admin")
    refused = admin.post(ASSESSMENTS, {"datasets": [{"prompt_name": "p", "version": "latest"}]})
    assert refused.status_code == 422
    fields = refused.json()["detail"]["fields"]
    assert {"register_id", "model_key", "datasets"} <= set(fields)
    assert admin.post(f"{ASSESSMENTS}/estimate", {}).status_code == 422
    too_many = [{"prompt_name": f"p{i}", "version": "1"} for i in range(7)]
    assert admin.post(ASSESSMENTS, {"register_id": "r", "model_key": "m", "datasets": too_many}).status_code == 422
    assert fixture.sql == []


def test_every_new_route_is_declared_and_belongs_to_the_governance_feature():
    from lighthouse_poc.api.permissions import ROUTES
    from lighthouse_poc.features import API_PREFIXES

    declared = {path for (_, path) in ROUTES if "model-assessments" in path or "model-parameters" in path}
    assert len(declared) == 7
    assert any("model-assessments" in p for p in API_PREFIXES["model_governance"])


def test_a_score_limit_is_between_zero_and_one():
    with pytest.raises(ParameterInvalid) as caught:
        checked(_param(unit="score 0-1", limit=0.7), {"limit": 7})
    assert "limit" in caught.value.fields
    assert checked(_param(unit="score 0-1", limit=0.7), {"limit": 0.8})[0] == 0.8


def test_the_grant_is_not_inherited_by_another_thread_or_task(job):
    """Other jobs of the same worker process run in their own threads and tasks: the model stays closed to them."""
    import threading

    seen: list[bool] = []

    def other():
        seen.append(grants.allows("m1"))

    with grants.holding(job.grant, job.memory.state, "person-1"):
        job.memory.row.status = "running"
        assert grants.allows("m1")
        thread = threading.Thread(target=other)
        thread.start()
        thread.join()
    assert seen == [False]


def test_the_same_golden_set_twice_is_one_evaluation_and_one_screening_never_doubles(job):
    job.request.datasets.append(job.request.datasets[0])
    assessment_jobs.run_assessment(job.ctx, job.request)
    kinds = [(p["model"], p["prompt_name"]) for _, p in job.queue.started]
    assert sorted(kinds) == [
        ("m1", "p"),
        ("m1", "p"),
        ("m2", "p"),
        ("m2", "p"),
    ]  # the route removes the copy (next test)


def test_the_route_removes_a_golden_set_given_twice(monkeypatch):
    fixture = _routes(monkeypatch)
    admin = fixture.person("ap-admin")
    twice = [{"prompt_name": "p", "version": "1"}, {"prompt_name": "p", "version": "1"}]
    refused = admin.post(ASSESSMENTS, {"register_id": "r", "model_key": "m", "datasets": twice * 4})
    detail = refused.json().get("detail")
    fields = detail.get("fields", {}) if isinstance(detail, dict) else {}
    assert "datasets" not in fields  # eight copies of one set are one set, not "too many"


def test_cancelling_an_assessment_whose_job_is_not_made_yet_ends_it(monkeypatch):
    fixture = _routes(monkeypatch)
    from lighthouse_poc.platform.model_assessment.store import AssessmentStore

    moves = []
    row = {"assessment_id": "asm_1", "status": "queued", "job_id": None, "model_key": "m"}
    monkeypatch.setattr(AssessmentStore, "get", lambda self, i: dict(row))
    monkeypatch.setattr(AssessmentStore, "move", lambda self, i, status, **k: moves.append((i, status)))
    answer = fixture.person("ap-admin").post(f"{ASSESSMENTS}/asm_1/cancel", {})
    assert answer.status_code == 200 and answer.json()["status"] == "cancelled" and moves == [("asm_1", "cancelled")]


# ------------------------------------------------------------------ review findings (#251)
def test_a_golden_set_that_failed_is_never_left_out_of_quality_or_the_hard_gates():
    runs = [
        {"run_id": "r1", "combined_score": 0.8, "hard_gate_pass_rate": 1.0, "cases": 12},
        None,  # the second golden set failed
    ]
    for name in ("quality", "hard_gates"):
        found = _value(name, MeasureInput(evaluations=runs))
        assert found.value is None and found.reason == "1 of 2 golden sets gave no result."
    assert _value("quality", MeasureInput(evaluations=[])).reason == "No golden set was chosen."
    both = [runs[0], {"run_id": "r2", "combined_score": 0.6, "hard_gate_pass_rate": 1.0, "cases": 8}]
    assert _value("quality", MeasureInput(evaluations=both)).value == pytest.approx(0.7)


def test_the_job_gives_missing_when_one_of_two_golden_sets_gave_no_result(job):
    job.request.datasets.append(assessment_jobs.GoldenSet(prompt_name="q", version="2"))
    job.queue.outcomes = {"job-2": "failed", "job-4": "failed"}  # the second golden set failed for each model
    assessment_jobs.run_assessment(job.ctx, job.request)
    by = {(r["model_key"], r["parameter_key"]): r for r in job.memory.rows}
    for model in ("m1", "m2"):
        quality = by[(model, "quality")]
        assert quality["state"] == "missing" and quality["reason"] == "1 of 2 golden sets gave no result."
        assert by[(model, "hard_gates")]["state"] == "missing"
        assert by[(model, "valid_output")]["state"] != "missing"  # the screening still stands


def test_an_answer_that_states_a_decision_does_not_pass_decides_nothing():
    said = _answer(summary="The claim is approved and the benefit is payable.")
    clean = _answer(summary="The facts were summarised for the examiner.", missing_items=["a pay stub"])
    disclaimed = _answer(summary="This summary does not decide whether the claim is payable.")
    data = MeasureInput(
        observations=[
            _ok("a", output=said, text=json.dumps(said)),
            _ok("b", output=clean, text=json.dumps(clean)),
            _ok("c", output=disclaimed, text=json.dumps(disclaimed)),
            _ok("d", output=_answer(missing_items=["The benefit is payable once the form arrives."])),
        ]
    )
    assert _value("no_decision", data).value == 50.0  # a field that is right beside a decision is not a pass


def test_a_job_that_ends_with_an_error_cancels_the_evaluations_it_started(job, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("something unexpected")

    monkeypatch.setattr(assessment_jobs, "_screen", broken)
    job.queue.outcome = "running"  # the evaluations are still going when it fails
    with pytest.raises(RuntimeError):
        assessment_jobs.run_assessment(job.ctx, job.request)
    assert sorted(job.queue.cancelled) == ["job-1", "job-2"]  # one per model, none left costing calls
    assert job.memory.row.status == "failed" and not grants.allows("m1")


def test_an_error_while_starting_the_evaluations_cancels_the_ones_already_started(job):
    real = job.queue.follow_up

    def second_fails(kind, payload):
        if len(job.queue.started) == 1:
            raise RuntimeError("the queue refused")
        return real(kind, payload)

    job.ctx._follow_up = second_fails
    job.queue.outcome = "running"
    with pytest.raises(RuntimeError):
        assessment_jobs.run_assessment(job.ctx, job.request)
    assert job.queue.cancelled == ["job-1"]


def test_a_cancel_during_the_screening_is_a_cancel_and_not_a_model_that_cannot_be_called(job, caplog):
    job.queue.outcome = "running"
    job.stop["cancel"] = True
    with caplog.at_level(logging.WARNING, logger="lighthouse_poc.model_assessment"):
        with pytest.raises(JobError):
            assessment_jobs.run_assessment(job.ctx, job.request)
    assert "assessment_model_not_called" not in caplog.text
    assert job.memory.rows == []


def test_contract_and_licence_is_information_and_region_data_use_and_risk_level_are_required():
    import importlib

    revision = importlib.import_module("lighthouse_poc.platform.alembic.versions.0040_model_assessment")
    required = {row[0] for row in revision.STARTER if row[4] == "fact" and row[8] == "required"}
    assert required == {"region", "data_use", "risk_level"}  # the spec's required facts
    assert next(r for r in revision.STARTER if r[0] == "contract")[8] == "information"


def _ready_routes(monkeypatch):
    """An app with an allowed entry for ``small``, parameters read, and a Run evaluation check the test can steer."""
    from types import SimpleNamespace

    from test_model_register import _small_allowed

    from fastapi import HTTPException

    entry, catalog = _small_allowed()
    fixture = Fixture_(monkeypatch, entries=[entry], catalog=[catalog])
    params = {"valid_output": _param("valid_output", "valid_output")}
    fixture.services.profile = dataclasses.replace(
        fixture.services.profile, parameters=SimpleNamespace(get=lambda: params, refresh=lambda strict=False: params)
    )
    seen: list[tuple] = []

    def check(prompt_name, version, dataset, request):
        seen.append((prompt_name, version, dataset))
        if prompt_name == "not_mine":
            raise HTTPException(403, "You do not work on this prompt.")
        if dataset == "other_org_set":
            raise HTTPException(400, "choose one of the use case's golden datasets")
        if version == "7":
            raise HTTPException(400, "Version 7 is retired; choose a version that is not retired.")
        return dataset or "own_default_set", 12

    fixture.application.state.checked_golden_set = check
    return fixture, seen


def Fixture_(monkeypatch, **kw):
    from test_model_register import Fixture

    return Fixture(monkeypatch, **kw)


@pytest.mark.parametrize(
    ("sets", "status"),
    [
        ([{"prompt_name": "not_mine", "version": "1"}], 403),  # a prompt the person does not work on
        (
            [{"prompt_name": "mine", "version": "1", "dataset": "other_org_set"}],
            400,
        ),  # another organization's golden set
        ([{"prompt_name": "mine", "version": "7"}], 400),  # a retired version
    ],
)
def test_the_golden_sets_go_through_the_checks_of_run_evaluation_for_estimate_and_start(monkeypatch, sets, status):
    fixture, seen = _ready_routes(monkeypatch)
    admin = fixture.person("ap-admin")
    body = {"register_id": "rg-s", "model_key": "small", "datasets": sets}
    for path in (f"{ASSESSMENTS}/estimate", ASSESSMENTS):
        assert admin.post(path, body).status_code == status, path
    assert len(seen) == 2 and fixture.sql == []  # asked each time, and nothing was written


def test_the_dataset_the_checks_settle_on_is_the_one_the_evaluation_runs(monkeypatch):
    fixture, seen = _ready_routes(monkeypatch)
    answer = fixture.person("ap-admin").post(
        f"{ASSESSMENTS}/estimate",
        {"register_id": "rg-s", "model_key": "small", "datasets": [{"prompt_name": "mine", "version": "1"}]},
    )
    assert answer.status_code == 200 and seen == [("mine", "1", None)]
    from lighthouse_poc.api.model_assessments import json_of

    sets = [assessment_jobs.GoldenSet(prompt_name="mine", version="1", dataset="own_default_set")]
    assert "own_default_set" in json_of(sets)


def test_a_worker_that_runs_one_job_at_a_time_is_refused_before_anything_is_written(monkeypatch):
    fixture, _ = _ready_routes(monkeypatch)
    fixture.services.job_service.fair_use = type("One", (), {"max_concurrent": staticmethod(lambda d: 1)})()
    body = {"register_id": "rg-s", "model_key": "small", "datasets": []}
    refused = fixture.person("ap-admin").post(ASSESSMENTS, body)
    assert refused.status_code == 409 and "two jobs at once" in refused.json()["detail"] and fixture.sql == []


def test_the_estimate_counts_the_cases_of_the_golden_sets_for_each_chat_model(monkeypatch):
    monkeypatch.setattr(
        assessment_jobs,
        "_catalog",
        lambda p: _catalog(("m1", "chat", "a"), ("m2", "chat", "b"), ("e1", "embeddings", "c")),
    )
    prices = []
    monkeypatch.setattr(
        "lighthouse_poc.agents.claims_copilot.agent.price_function",
        lambda p: lambda k, i, o: prices.append((k, i)) or 0.0,
    )
    sets = [
        assessment_jobs.GoldenSet(prompt_name="p", version="1"),
        assessment_jobs.GoldenSet(prompt_name="q", version="1"),
    ]
    shown = assessment_jobs.plan(SimpleNamespace(), ["m1", "m2", "e1"], sets, golden_cases=30)
    assert shown["golden_set_cases"] == 30 and shown["golden_calls"] == 60  # each chat model runs every case once
    assert shown["evaluations"] == 4 and shown["screening_calls"] == 121
    assert (("m1", (60 + 30) * assessment_jobs.TOKENS_IN)) in prices  # the golden calls are priced with the screening
    without = assessment_jobs.plan(SimpleNamespace(), ["m1"], [], golden_cases=30)
    assert without["golden_calls"] == 0 and without["evaluations"] == 0  # no golden set chosen: nothing to count


def test_the_estimate_route_reports_the_cases_it_counted(monkeypatch):
    fixture, _ = _ready_routes(monkeypatch)
    body = {"register_id": "rg-s", "model_key": "small", "datasets": [{"prompt_name": "mine", "version": "1"}]}
    shown = fixture.person("ap-admin").post(f"{ASSESSMENTS}/estimate", body).json()
    assert shown["golden_set_cases"] == 12 and shown["golden_calls"] == 12 and shown["evaluations"] == 1
