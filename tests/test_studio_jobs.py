"""Q8: the Studio's drafts and the scorer trial and check run as background jobs. The route answers ``202`` at once, a
wrong request is refused before anything waits, lists show no text, and only the person who asked reads the result."""

import time

from job_harness import Worker, studio
from test_access_enforcement import Person as _Person
from test_scorer_review import BASE, CASE, RUBRIC, _path, app  # noqa: F401 - the scorer tests' app fixture
from test_use_case_studio import RUBRIC as DRAFTED
from test_use_case_studio import URL, _studio_app

from lighthouse_poc import studio_jobs
from lighthouse_poc.jobs import REGISTRY
from lighthouse_worker.main import KIND_MODULES


def test_a_draft_starts_at_once_and_only_its_author_reads_it():
    application, _, model = _studio_app(DRAFTED)
    services = application.state.services
    dev = _Person(application, "ap-developer")
    began = time.monotonic()
    started = dev.post(f"{URL}/scorers", {"request": "No amounts of money"})
    assert started.status_code == 202 and time.monotonic() - began < 1, started.text
    assert not model.sent  # nothing was asked of the model inside the request
    job_id = started.json()["job_id"]
    real = studio_jobs.chat_model
    studio_jobs.chat_model = lambda profile, key, logger: services._model(
        key
    )  # before the worker: the job waits already
    try:
        with Worker(services) as worker:
            worker.wait(job_id)
    finally:
        studio_jobs.chat_model = real
    mine = dev.get(f"{URL}/jobs/{job_id}").json()
    assert mine["status"] == "succeeded" and mine["result"]["name"] == "no_amount" and mine["notice"] is None
    listed = next(j for j in dev.get("/api/jobs").json()["items"] if j["job_id"] == job_id)
    assert listed["result"] == {"status": "draft", "attempts": 1, "errors": 0}  # no draft text in lists
    assert "no_amount" not in str(dev.get(f"/api/jobs/{job_id}").json())
    other = _Person(application, "ap-admin")  # same organization, sees every job, but the draft is the author's
    assert other.get(f"{URL}/jobs/{job_id}").status_code == 404
    assert dev.get(f"/api/usecases/intake_triage/studio/jobs/{job_id}").status_code in (403, 404)  # another use case


def test_without_a_published_prompt_nothing_is_started():
    application, _, model = _studio_app(published=False)
    refused = _Person(application, "ap-developer").post(f"{URL}/scorers", {"request": "No amounts"})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "studio_not_published"
    assert not application.state.services.job_service.open_jobs(studio_jobs.SCORER_DRAFT) and not model.sent


def test_a_check_clicked_twice_is_one_job_and_a_decided_version_is_refused_at_once(app):  # noqa: F811
    dev = _Person(app, "ap-developer")
    dev.post(BASE, {"content": RUBRIC})
    first = dev.post(_path(action="check"), {})
    again = dev.post(_path(action="check"), {})
    assert first.status_code == again.status_code == 202
    assert again.json()["job_id"] == first.json()["job_id"] and again.json()["new"] is False
    services = app.state.services
    read = studio(dev, services, _path(action="check"), {})  # the open check runs; its result is the author's
    assert read.json()["result"]["version"]["check_status"] == "passed"
    dev.post(_path(), {"decision": "approved", "note": "fine by me"})
    refused = dev.post(_path(action="check"), {})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "scorer_already_decided"


def test_a_broken_scorer_file_is_refused_before_a_trial_starts(app):  # noqa: F811
    refused = _Person(app, "ap-developer").post(f"{BASE}/trial", {"content": "["})
    assert refused.status_code == 422
    assert not app.state.services.job_service.open_jobs(studio_jobs.SCORER_TRIAL)


def test_a_trial_and_a_check_show_counts_only(app):  # noqa: F811
    dev = _Person(app, "ap-developer")
    tried = studio(dev, app.state.services, f"{BASE}/trial", {"content": RUBRIC}).json()
    assert tried["status"] == "succeeded" and tried["kind"] == studio_jobs.SCORER_TRIAL
    shown = studio_jobs.counts_view({"results": [{"correct": True, "rationale": "the text"}], "version": {"x": 1}})
    assert shown == {"results": 1, "correct": 1}
    assert dev.get(f"/api/usecases/{CASE}/scorers/jobs/{tried['job_id']}").status_code == 200
    assert _Person(app, "ap-reviewer").get(f"/api/usecases/{CASE}/scorers/jobs/{tried['job_id']}").status_code == 404


def test_the_kinds_are_never_retried_and_kept_a_week_for_their_author():
    assert "lighthouse_poc.studio_jobs" in KIND_MODULES
    for name, permission in (
        (studio_jobs.SCORER_DRAFT, "studio.use"),
        (studio_jobs.RECORDS_DRAFT, "studio.use"),
        (studio_jobs.SCORER_TRIAL, "eval.run"),
        (studio_jobs.SCORER_CHECK, "eval.run"),
    ):
        kind = REGISTRY.get(name)
        assert (kind.retries, kind.keep_result_days, kind.permission) == (0, studio_jobs.KEEP_DAYS, permission)
        assert kind.result_permission == permission and kind.result_view is studio_jobs.counts_view
        assert kind.resource_type == "usecase"
    assert REGISTRY.get(studio_jobs.SCORER_CHECK).dedupe_per_person


def _ctx(cancelled):
    from types import SimpleNamespace

    from lighthouse_poc.jobs.context import JobContext

    from lighthouse_poc.config import load_profile

    return JobContext(SimpleNamespace(job_id="j1"), None, 1, lambda *_: None, cancelled, load_profile("local", env={}))


def test_a_cancelled_draft_makes_no_more_model_calls():
    import pytest

    from lighthouse_poc.jobs.context import JobCancelRequested
    from test_use_case_studio import Model

    asked = {"cancel": False}
    model = Model("not json", "still not json", "nor this")  # the drafter would ask twice more to repair
    stoppable = studio_jobs.Stoppable(model, _ctx(lambda: asked["cancel"]))
    stoppable.complete_messages([{"role": "user", "content": "first"}])
    asked["cancel"] = True
    with pytest.raises(JobCancelRequested):
        stoppable.complete_messages([{"role": "user", "content": "a repair"}])
    assert len(model.sent) == 1


def test_the_answer_limit_still_applies_through_the_stop_check():
    from lighthouse_poc.config import load_profile
    from lighthouse_poc.gateway import GatewayChatClient, capped

    class Real(GatewayChatClient):  # a gateway client with only its route
        def __init__(self, route):
            self._route = route

    profile = load_profile("local", env={})
    real = Real(profile.model(profile.default_app_model))
    limited = capped(studio_jobs.Stoppable(real, _ctx(lambda: False)), 123)
    assert limited._inner._route.params["max_tokens"] == 123
    assert real._route.params.get("max_tokens") != 123  # the original model is not changed


def test_a_draft_cancelled_while_the_model_answers_is_not_kept():
    import pytest

    from lighthouse_poc.jobs.context import JobCancelRequested
    from test_use_case_studio import Model

    asked = {"cancel": False}

    class Slow(Model):  # the person cancels while the only call is under way
        def complete_messages(self, messages):
            asked["cancel"] = True
            return super().complete_messages(messages)

    request = studio_jobs.ScorerDraftRequest(
        use_case="u",
        org_id="o",
        prompt=studio_jobs.PromptRef(name="p", label="1", template="{request}"),
        model="m",
        request="No amounts of money",
    )
    real = studio_jobs.chat_model
    studio_jobs.chat_model = lambda profile, key, logger: Slow(DRAFTED)
    try:
        with pytest.raises(JobCancelRequested):
            studio_jobs.draft_scorer(_ctx(lambda: asked["cancel"]), request)
    finally:
        studio_jobs.chat_model = real
