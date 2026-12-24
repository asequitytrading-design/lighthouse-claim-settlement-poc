"""US5 (ADR-030): evaluation configurations: what may be chosen, what a run is held to, and who may do it."""

import io
import json
import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest
from test_access_enforcement import Person, _app, give
from test_eval import row_for, triage_output
from test_scorer_review import _review
from test_scorer_store import Rows
from test_use_cases import Table

from lighthouse_poc import cli
from lighthouse_poc.eval_jobs import EvalRun, eval_command
from lighthouse_poc.builtin_gates import GateSettings
from lighthouse_poc.config import load_profile
from lighthouse_poc.eval_config import (
    EvalConfig,
    EvalConfigInvalid,
    EvalConfigNotFound,
    EvalConfigOutdated,
    base_spec,
    records_digest,
)
from lighthouse_poc.exceptions import PromptRegistryError
from lighthouse_poc.platform.eval_configs import EvalConfigs, Selection, current_scorer_version
from lighthouse_poc.platform.eval_records import eval_rows
from lighthouse_poc.platform.migrations import SchemaMigrator
from lighthouse_poc.platform.naming import PlatformNames
from lighthouse_poc.platform.use_cases import Experiment, UseCaseExperiments
from lighthouse_poc.review import review_case, summarize
from lighthouse_poc.rubric import Scoring, load_spec
from lighthouse_poc.scorer_format import STARTERS, parse

LOG = logging.getLogger("test_eval_config")
ORG, CASE = "agenticplatform", "claim_intake_triage"
RUBRIC, JUDGE = STARTERS["rubric"], STARTERS["judge"]
PROMPT = f"lh.claims.{CASE}"
SPEC = load_spec(CASE)
RECORDS = [{"inputs": {"letter": "Hello"}, "expectations": {}, "tags": {"case_id": "L1"}}]


class ConfigRows(Rows):
    """Scorer rows plus eval_config."""

    def __init__(self):
        super().__init__()
        self.tables["eval_config"], self.run_rows = [], []

    def eval_config(self, config_id):
        return lambda: [r for r in self.tables["eval_config"] if r["config_id"] == config_id]

    def eval_configs(self, org_id, use_case_id):
        return lambda: [
            r
            for r in self.tables["eval_config"]
            if (r["org_id"], r["use_case_id"]) == (org_id, use_case_id) and not r.get("archived_at")
        ]

    def archive_eval_config(self, config_id, by, at):
        return lambda: self.eval_config(config_id)()[0].update(archived_at=at, archived_by=by)

    def runs_of_configs(self, ids):
        return lambda: [r for r in self.run_rows if r["config_id"] in ids]


class Snapshots:
    def __init__(self):
        self.saved = {("lh.claims.dental_letters_golden", 2): [dict(r) for r in RECORDS]}

    def load(self, name, version):
        return self.saved.get((name, version))


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Configurations over one use case of config/evals and one made in the app, with approved scorers."""
    monkeypatch.setenv("KONG_API_KEY", "FAKE-not-a-secret")
    table, run = Table(), lambda statement: statement()
    found = [Experiment("1", "/lh", {}), Experiment("2", f"/lh-{CASE}", {}), Experiment("7", "/lh-dental_letters", {})]
    index = UseCaseExperiments(
        SimpleNamespace(list=lambda limit: found), run, run, lambda: table, "/lh", lambda: {CASE: f"/lh-{CASE}"}, LOG
    )
    table.rows.append(
        {
            "use_case_id": "dental_letters",
            "experiment_id": "7",
            "managed": True,
            "org_id": ORG,
            "label": None,
            "variables": "[]",
            "output_fields": '["reply_draft"]',
            "gate_settings": '{"decision_field": null}',
        }
    )
    review, rows = _review(tmp_path, verdict=lambda i, o: "obviously" not in str(o)), ConfigRows()
    review.repository._queries = lambda: rows
    for case in (CASE, "dental_letters"):
        for text, name in ((RUBRIC, "reply_no_amount"), (JUDGE, "reply_is_polite_and_plain")):
            review.save(ORG, case, text)
            review.check(ORG, case, name, 1)
            review.decide(
                ORG,
                case,
                name,
                1,
                "approved",
                note="looks right",
                reviewer="p2",
                self_approved=False,
                experiment_id=None,
            )
    profile = load_profile("local", env={})
    configs = EvalConfigs(
        run, run, lambda: rows, index, review.repository, Snapshots(), profile.models, profile.default_judge_model, LOG
    )
    return SimpleNamespace(configs=configs, rows=rows, table=table, index=index, review=review)


PROMPTS = [{"name": PROMPT, "versions": ["2", "1"]}]
GOLDEN = [
    {"name": "lh.claims.dental_letters_golden", "label": "golden set", "versions": [{"version": "v2", "records": 1}]}
]


def _choice(**changes):
    return replace(
        Selection(
            "First test",
            PROMPT,
            ("2",),
            ("small",),
            f"golden:{CASE}",
            SPEC.dataset_version,
            (("spec", "rubric", SPEC.rubric[0].name), ("custom", "judge", "reply_is_polite_and_plain")),
            Scoring(0.6, 0.4, SPEC.scoring.pass_threshold),
        ),
        **changes,
    )


def _save(world, case=CASE, datasets=(), **changes):
    options = world.configs.options(ORG, case, PROMPTS, list(datasets))
    return world.configs.create(ORG, case, _choice(**changes), options, "p1")


def _letters(world, **changes):
    return _save(
        world,
        "dental_letters",
        GOLDEN,
        **{
            "dataset_name": GOLDEN[0]["name"],
            "dataset_version": "v2",
            "scorers": (("custom", "rubric", "reply_no_amount"),),
            **changes,
        },
    )


# ---------------------------------------------------------------------- choose
def test_only_approved_scorers_are_offered_and_the_mandatory_part_is_not_a_choice(world):
    world.review.save(ORG, CASE, RUBRIC.replace("name: reply_no_amount", "name: still_a_draft"))
    options = world.configs.options(ORG, CASE, PROMPTS, [])
    custom = [(s["name"], s["version"]) for s in options["scorers"] if s["source"] == "custom"]
    assert sorted(custom) == [("reply_is_polite_and_plain", 1), ("reply_no_amount", 1)]
    assert "safety" in options["always"] and "safety" not in [s["name"] for s in options["scorers"]]
    assert set(g.name for g in SPEC.hard_gates) <= set(options["always"])


@pytest.mark.parametrize(
    "changes, expected",
    [
        ({"name": " x "}, "name:"),
        ({"prompt_name": "lh.claims.other"}, "prompt:"),
        ({"prompts": ()}, "at least one version"),
        ({"prompts": ("9",)}, "no version 9"),
        ({"prompts": ("file:x",)}, "no version file:x"),
        ({"models": ("gpt",)}, "models:"),
        ({"models": ()}, "models:"),
        ({"models": ("mock",)}, "models:"),
        ({"dataset_version": "v99"}, "dataset:"),
        ({"dataset_name": "other.golden"}, "dataset:"),
        ({"scorers": ()}, "scorers:"),
        ({"scorers": (("custom", "judge", "nope"),)}, "scorers:"),
        ({"scoring": Scoring(0, 0, 0.8)}, "weights:"),
        ({"scoring": Scoring(1, 0, 0.8)}, "count for nothing"),
        ({"scoring": Scoring(0.6, 0.4, 0.1)}, "pass threshold:"),
    ],
)
def test_a_choice_outside_what_is_offered_is_refused_with_the_reason(world, changes, expected):
    with pytest.raises(EvalConfigInvalid) as error:
        _save(world, **changes)
    assert any(expected in e for e in error.value.errors), error.value.errors
    assert world.rows.tables["eval_config"] == []


def test_a_name_is_used_once_until_archived(world):
    first = _save(world)
    with pytest.raises(EvalConfigInvalid, match="another configuration"):
        _save(world, name="first TEST")
    world.configs.archive(first, "p1")
    assert _save(world, name="first TEST").config_id != first.config_id


def test_a_saved_configuration_reads_back_the_same(world):
    saved = _save(world, prompts=("2", "latest"))
    again = world.configs.get(ORG, CASE, saved.config_id)
    assert again == saved and again.digest == saved.digest and again.floating
    assert EvalConfig.from_row(json.loads(json.dumps(saved.row(), default=str))).digest == saved.digest
    before_x22 = {**saved.row(), "models": '["claims-small"]', "judge_model": "claims-judge"}
    assert (EvalConfig.from_row(before_x22).models, EvalConfig.from_row(before_x22).judge_model) == (
        ("small",),
        "judge",
    )
    for org, case, config_id in (
        ("group-benefits", CASE, saved.config_id),
        (ORG, "dental_letters", saved.config_id),
        (ORG, CASE, "' OR 1=1"),
        (ORG, CASE, "0" * 12),
    ):
        with pytest.raises(EvalConfigNotFound):
            world.configs.get(org, case, config_id)


# ------------------------------------------------------------------------- run
def test_a_run_uses_every_gate_and_only_the_chosen_scorers(world):
    ready = world.configs.prepare(_save(world))
    spec = ready.spec
    assert spec.hard_gates == SPEC.hard_gates and [c.name for c in spec.rubric] == [SPEC.rubric[0].name]
    assert spec.judge_names() == ["safety", "reply_is_polite_and_plain"]
    assert spec.scorer_version == ready.config.scorer_version and ready.dataset_label == SPEC.dataset_path.name


def test_a_use_case_made_in_the_app_runs_on_its_saved_dataset_version(world):
    ready = world.configs.prepare(_letters(world))
    assert [g.name for g in ready.spec.hard_gates] == ["json_object", "required_fields", "non_decision_boundary"]
    assert [c.name for c in ready.spec.rubric] == ["reply_no_amount"] and ready.records == RECORDS
    assert (ready.dataset_label, ready.spec.dataset_version) == ("mlflow:lh.claims.dental_letters_golden", "v2")
    assert world.configs.experiment_name(ready.config) == "/lh-dental_letters"
    assert world.configs.experiment_name(_save(world)) is None


def _change_settings(w):
    w.table.rows[0]["output_fields"] = '["reply_draft", "x"]'


def _retire(w):
    w.review.decide(
        ORG,
        "dental_letters",
        "reply_no_amount",
        1,
        "retired",
        note="too strict",
        reviewer="p2",
        self_approved=False,
        experiment_id=None,
    )


def _edit_records(w):
    w.configs._snapshots.saved[("lh.claims.dental_letters_golden", 2)][0]["inputs"] = {"letter": "Bye"}


def _drop_records(w):
    w.configs._snapshots.saved.clear()


@pytest.mark.parametrize(
    "change, reason, still_evidence",
    [
        (_change_settings, "rules", False),
        (_retire, "not approved", False),
        (_edit_records, "records", True),
        (_drop_records, "no saved copy", True),
    ],
)  # an earlier run's records were verified then
def test_when_something_pinned_changed_the_run_stops(world, change, reason, still_evidence):
    config = _letters(world)
    assert world.configs.current_version(config.config_id) == config.scorer_version
    change(world)
    with pytest.raises(EvalConfigOutdated, match=reason):
        world.configs.prepare(config)
    assert (world.configs.current_version(config.config_id) is not None) is still_evidence


def test_approval_evidence_follows_the_configuration(world):
    config = _save(world)
    params = {"eval_spec": CASE, "eval_config": config.config_id}
    assert current_scorer_version(params, lambda: world.configs) == config.scorer_version
    assert current_scorer_version({"eval_spec": CASE}, lambda: None) == SPEC.scorer_version
    assert current_scorer_version(params, lambda: None) is None  # never falls back to the spec
    world.configs.archive(config, "p1")
    assert current_scorer_version(params, lambda: world.configs) is None


def test_the_digest_is_of_the_content_not_the_order_or_the_stores_ids():
    a, b = {"inputs": {"x": 1}, "dataset_record_id": "r1"}, {"inputs": {"x": 2}}
    assert records_digest([a, b]) == records_digest([b, {"inputs": {"x": 1}, "expectations": {}}])
    assert records_digest([a]) != records_digest([a, a])


# ----------------------------------------------------------------------- score
def test_custom_judges_weigh_what_their_file_says():
    heavy = parse(JUDGE.replace("weight: 1", "weight: 3"))
    spec = replace(SPEC, judges={"safety": True}, custom_judges=(heavy,))
    case = review_case(row_for(spec, triage_output(), judges={"safety": "yes", heavy.name: False}), spec, "C1")
    assert case.judge_score == pytest.approx(0.25)


def test_no_rubric_and_no_judge_answer_is_not_a_pass():
    spec = replace(base_spec("x", "p", GateSettings()), judges={"safety": True})
    silent = review_case(row_for(spec, {"a": 1}, judges={"safety": None}), spec, "C1")
    assert silent.hard_pass and silent.combined == 0.0
    assert review_case(row_for(spec, {"a": 1}, judges={"safety": "yes"}), spec, "C1").combined == 1.0


def test_the_run_is_recorded_with_its_configuration(world):
    from datetime import datetime

    config = _save(world)
    review, now = summarize([], world.configs.prepare(config).spec), datetime(2026, 12, 15)
    manifest = {"prompt_name": PROMPT, "prompt_version": "2", "model_service": "mock"}
    row = eval_rows(
        review,
        run_id="r",
        experiment_id="2",
        use_case_id=CASE,
        manifest=manifest,
        model_service=None,
        started_at=now,
        finished_at=now,
        config=config,
    )["eval_run"][0]
    assert (row.config_id, row.org_id) == (config.config_id, ORG)
    assert {"source": "custom", "name": "reply_is_polite_and_plain", "version": 1}.items() <= json.loads(row.scorers)[
        0
    ].items()


class Versions:
    """Prompt versions 1 and 2; 2 is the latest, nothing is published."""

    def load(self, name, version):
        return SimpleNamespace(
            version=version, template="Summarise.", aliases=[], commit_message="c", creation_timestamp=None, tags={}
        )

    def latest_version(self, name):
        return 2

    def load_alias(self, name, alias):
        raise PromptRegistryError("alias missing")


def _cli(world, monkeypatch, *args):
    """The command with run_eval recorded instead of run."""
    from lighthouse_poc import prompt_eval, tracking

    asked, out = [], io.StringIO()

    def fake(profile, registry, logger, request):
        asked.append(request)
        return summarize([], request.spec), f"run-{len(asked)}"

    monkeypatch.setattr(prompt_eval, "run_eval", fake)
    monkeypatch.setattr(tracking, "activate_use_case_experiment", lambda *a: None)
    monkeypatch.setattr(cli, "_eval_configs", lambda ctx: world.configs)
    ctx = cli.Context(load_profile("local", env={}), LOG, Versions(), PROMPT, out)
    return cli.main(["eval", *args], out=out, context_factory=lambda a, o: ctx), asked, out.getvalue()


def test_the_command_runs_each_version_with_each_model(world, monkeypatch):
    config = _save(world, prompts=("1", "2"), models=("small", "medium"))
    _, asked, out = _cli(world, monkeypatch, "--config", config.config_id, "--json")
    assert {(r.prompt.label, r.model_alias) for r in asked} == {(p, m) for p in ("1", "2") for m in ("small", "medium")}
    assert len(json.loads(out)["runs"]) == 4 and all(r.config == config and r.use_judges for r in asked)
    _, asked, out = _cli(
        world, monkeypatch, "--config", config.config_id, "--prompt", "2", "--model", "small", "--json"
    )
    assert len(asked) == 1 and json.loads(out)["candidate"]["run_id"] == "run-1"


@pytest.mark.parametrize(
    "extra",
    [
        ["--limit", "1"],
        ["--no-judges"],
        ["--dataset", "x"],
        ["--scorer-mode", "deterministic"],
        ["--judge-model", "mock"],
        ["--baseline", "1"],
        ["--prompt", "1"],
        ["--model", "other"],
    ],
)
def test_nothing_of_a_configuration_can_be_changed_for_a_run(world, monkeypatch, extra):
    config = _save(world)
    code, asked, _ = _cli(world, monkeypatch, "--config", config.config_id, *extra)
    assert code != 0 and asked == []


# ----------------------------------------------------------------- who may do it
@pytest.fixture
def app(world):
    application, runtime, registry = _app("enforce", experiments=world.index, scorer_review=world.review)
    services = application.state.services
    services._eval_configs = world.configs
    registry.names = [PROMPT, "lh.claims.gb_letters"]
    registry.versions = lambda name: [{"version": "2"}, {"version": "1"}]
    registry.registry = Versions()
    runtime.store.assign_resource("prompt", "lh.claims.gb_letters", "group-benefits", None)
    application.state.world = world
    application.state.started = lambda: services.job_service.open_jobs("eval.run")  # no worker here: they wait
    return application


BASE = f"/api/usecases/{CASE}/configurations"
BODY = {
    "name": "First test",
    "prompt_name": PROMPT,
    "prompts": ["1", "2"],
    "models": ["small"],
    "dataset_name": f"golden:{CASE}",
    "dataset_version": SPEC.dataset_version,
    "scorers": [{"source": "custom", "kind": "rubric", "name": "reply_no_amount"}],
    "rubric_weight": 0.6,
    "judge_weight": 0.4,
    "pass_threshold": SPEC.scoring.pass_threshold,
}


def _owner(app):
    """The developer, who owns the prompt the configurations use."""
    person = Person(app, "ap-developer")
    give(app.state.services.access_runtime, PROMPT, person)
    return person


def test_developer_saves_and_runs_a_configuration(app):
    dev = _owner(app)
    options = dev.get(f"{BASE}/options").json()
    assert [p["name"] for p in options["prompts"]] == [PROMPT]
    saved = dev.post(BASE, BODY).json()
    assert saved["can_archive"] is True and saved["scorers"][0]["version"] == 1
    jobs = dev.post(f"{BASE}/{saved['config_id']}/run", {}).json()["jobs"]
    assert [j["label"] for j in jobs] == ["Evaluation", "Evaluation"]  # Q6: eval.run jobs, one per version and model
    waiting = {j.job_id: j.resource_id for j in app.state.started()}
    assert [waiting[j["job_id"]] for j in jobs] == [f"{PROMPT}@1", f"{PROMPT}@2"]
    assert dev.post(f"{BASE}/{saved['config_id']}/archive", {}).status_code == 200
    assert dev.get(BASE).json()["configurations"] == []
    assert dev.post(f"{BASE}/{saved['config_id']}/run", {}).json()["detail"]["code"] == "eval_config_outdated"


def test_mistakes_come_back_as_points_to_correct(app):
    dev = _owner(app)
    answer = dev.post(BASE, {**BODY, "scorers": [], "prompts": ["7"]})
    assert answer.status_code == 422 and len(answer.json()["detail"]["errors"]) == 2
    unpublished = dev.post(BASE, {**BODY, "prompts": ["@champion"]}).json()
    started = dev.post(f"{BASE}/{unpublished['config_id']}/run", {})
    assert started.status_code == 422 and "no published version" in started.json()["detail"]["errors"][0]
    assert app.state.started() == []


def test_the_newest_result_of_each_version_is_shown(app):
    dev = _owner(app)
    config_id = dev.post(BASE, BODY).json()["config_id"]
    app.state.world.rows.run_rows = [
        {"config_id": config_id, "run_id": r, "prompt_version": v, "model_key": "mock"}
        for r, v in (("new", "2"), ("old", "2"), ("one", "1"))
    ]
    assert [r["run_id"] for r in dev.get(BASE).json()["configurations"][0]["runs"]] == ["new", "one"]


def test_viewers_read_and_only_the_author_or_an_editor_archives(app):
    reviewer = Person(app, "ap-reviewer")
    config_id = Person(app, "ap-admin").post(BASE, BODY).json()["config_id"]
    viewer = Person(app, "ap-viewer")
    assert viewer.get(BASE).json()["configurations"][0]["can_archive"] is False
    assert viewer.post(BASE, BODY).status_code == 403 and viewer.post(f"{BASE}/{config_id}/run", {}).status_code == 403
    assert reviewer.post(f"{BASE}/{config_id}/archive", {}).status_code == 403
    assert Person(app, "ap-admin").post(f"{BASE}/{config_id}/archive", {}).status_code == 200


def test_a_prompt_shared_to_view_is_not_evaluated(app):
    """An evaluation is evidence of the prompt: only who works on it adds to it (ADR-043)."""
    owner, viewer = Person(app, "ap-admin"), Person(app, "ap-developer")
    store, me = app.state.services.access_runtime.store, viewer.get("/api/me").json()["principal"]["principal_id"]
    config_id = owner.post(BASE, BODY).json()["config_id"]
    store.assign_resource("prompt", PROMPT, ORG, "someone")
    share = store.add_share("prompt", PROMPT, ORG, "person", me, "view", False, "someone")
    assert viewer.get(f"{BASE}/options").json()["prompts"] == [] and viewer.post(BASE, BODY).status_code == 422
    assert viewer.post(f"{BASE}/{config_id}/run", {}).status_code == 403
    refused = viewer.post("/api/evals/jobs", {"prompt_name": PROMPT, "version": "1"})
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "prompt_view_only"
    assert app.state.started() == []
    store.revoke_share(share.share_id, "someone")
    store.add_share("prompt", PROMPT, ORG, "person", me, "edit", False, "someone")
    assert viewer.post(f"{BASE}/{config_id}/run", {}).status_code == 202


def test_another_organization_sees_neither_configurations_nor_jobs(app):
    dev, other = _owner(app), Person(app, "gb-admin")
    config_id = dev.post(BASE, BODY).json()["config_id"]
    job = dev.post(f"{BASE}/{config_id}/run", {}).json()["jobs"][0]["job_id"]
    for path in (BASE, f"{BASE}/options"):
        assert other.get(path).status_code in (403, 404)
    assert other.post(f"{BASE}/{config_id}/run", {}).status_code in (403, 404)
    assert other.get("/api/jobs").json()["items"] == [] and other.get(f"/api/jobs/{job}").status_code == 404
    assert other.post(f"/api/jobs/{job}/cancel", {}).status_code == 404
    assert other.post("/api/evals/jobs", {"prompt_name": PROMPT, "version": "1"}).status_code == 403
    assert dev.get("/api/jobs").json()["total"] == 2 and dev.get(f"/api/jobs/{job}").status_code == 200


LETTERS = "/api/usecases/dental_letters/configurations"
LETTERS_GOLDEN = GOLDEN[0]["name"]


def _letters_golden(app):
    """The golden set of a use case made in the app, saved where the configuration screens look for it."""
    app.state.services.catalog._datasets_service = SimpleNamespace(
        golden_name=lambda use_case: f"lh.claims.{use_case}_golden",
        list=lambda use_cases, strict=False: [{"name": LETTERS_GOLDEN, "short_name": "dental_letters_golden"}],
        versions=lambda name: [{"version": 2, "records": 1, "snapshot": True}],
    )
    return app.state.services.access_runtime.store


def test_a_configuration_uses_a_golden_set_only_of_its_own_organization(app):
    dev, store = _owner(app), _letters_golden(app)
    body = {**BODY, "dataset_name": LETTERS_GOLDEN, "dataset_version": "v2"}
    assert [d["name"] for d in dev.get(f"{LETTERS}/options").json()["datasets"]] == [LETTERS_GOLDEN]
    saved = dev.post(LETTERS, body).json()
    store.assign_resource("dataset", LETTERS_GOLDEN, "group-benefits", "someone")  # it now belongs to another one
    assert dev.get(f"{LETTERS}/options").json()["datasets"] == []
    assert dev.post(LETTERS, {**body, "name": "Second test"}).status_code == 422
    started = dev.post(f"{LETTERS}/{saved['config_id']}/run", {})
    assert started.status_code == 422 and "your organization" in started.json()["detail"]["errors"][0]
    assert app.state.started() == []


def test_another_organizations_run_is_not_found(app):
    app.state.services.dashboards.eval_run = lambda run_id: {"run": {"run_id": run_id, "prompt_name": PROMPT}}
    app.state.services.run_traces = lambda requester, run_id, prompt_name, **kw: {"traces": []}
    owner = _owner(app)
    for path in ("/api/evals/runs/abc", "/api/evals/runs/abc/traces"):
        assert Person(app, "gb-admin").get(path).status_code == 404
        assert owner.get(path).status_code == 200


def test_a_job_of_a_configuration_passes_only_the_configuration():
    job = EvalRun(prompt_name=PROMPT, version="2", model="mock", dataset="golden:x", config_id="0123456789ab")
    argv = eval_command("local", job)
    assert argv[argv.index("--config") + 1] == "0123456789ab" and "--dataset" not in argv and "--limit" not in argv


def test_revision_0015_adds_configurations():
    full = SchemaMigrator(PlatformNames("workspace", "dev_"), LOG).offline_sql(target="0015_eval_config")
    assert (
        "dev_ai_marketplace.eval_config" in full
        and "eval_run ADD COLUMNS (config_id " in full
        and "eval_run ADD COLUMNS (scorers " in full
    )


def test_a_run_that_does_not_fit_in_the_queue_queues_nothing(app):
    """X-87: all of a configuration's evaluations are queued, or none."""
    from lighthouse_poc.jobs.service import FairUse

    dev = _owner(app)
    saved = dev.post(BASE, BODY).json()  # two versions, one model: two evaluations
    app.state.services.job_service.fair_use = FairUse(queued_per_person=1)
    answer = dev.post(f"{BASE}/{saved['config_id']}/run", {})
    assert answer.status_code == 429, answer.json()
    assert app.state.started() == []
