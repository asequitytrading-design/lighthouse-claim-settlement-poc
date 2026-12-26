"""MLflow experiment assets around an evaluation and a review decision (ADR-016).

What each step adds to the experiment, so the Databricks UI shows the full picture:

  link_prompt         the evaluated prompt version on the run and on every trace (Prompts tab,
                      run -> linked prompts); drafts (file:) are not registered, so not linked
  eval_dataset        the golden set as an MLflow evaluation dataset (Datasets tab). On
                      Databricks it is a Unity Catalog table next to the prompt:
                      <catalog>.<schema>.<spec>_golden. The run is evaluated against it when the
                      run uses the whole set; a --limit run uses the records and names the dataset
  register_judges     the spec's LLM judges in the experiment (Judges tab). Databricks only accepts
                      Databricks-served judge models, so the registered copies name the Databricks
                      endpoint of the same model; the evaluation itself keeps calling the judge through
                      Unity Gateway with request tags (ADR-015). An MLflow server takes the judge model
                      as it is. A judge is written again only when it changed, as a new version (X-20)
  link_prompt_to_experiment, describe, missing_dataset
                      the rest of what the experiment shows (X-20, platform/experiment_view.py)
  review_session      a labeling session in the Review App with the run's traces, for examiner /
                      SME review (`lighthouse eval --review-session`)
  human_review        `lighthouse promote` logs the reviewer's decision as a HUMAN assessment on
                      every trace of the evidence run, next to the judges

Each step is capability-checked: when the workspace (e.g. Free Edition) or the local MLflow server
does not offer it, the step reports `skipped` with the reason and the evaluation or decision goes
on. The same code starts working when the capability exists (enterprise workspace).
"""

from __future__ import annotations

import logging
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from typing import Any, Callable, Iterable

from .prompt_index.changes import changing, changing_experiment

DONE, SKIPPED = "done", "skipped"
NOTE_TAG = "mlflow.note.content"  # the experiment's description in MLflow
NOTE_LIMIT = 4900  # MLflow takes 20,000 characters; a workspace may take fewer
PROMPT_SCHEMA_TAG = "mlflow.promptRegistryLocation"  # Databricks: the schema the Prompts tab lists
NOTE_MARK = "Nebula writes this note."  # in every description of ours
NOTE_MARKS = (
    NOTE_MARK,
    "Lighthouse writes this note.",
)  # also ours: notes written before the platform's name changed (X-31)
REVIEW_LABEL_SCHEMA = "lighthouse_release_review"
REVIEW_LABEL_OPTIONS = ["ready", "needs_work", "reject"]
REVIEW_INSTRUCTION = (
    "Is this output ready for a human claims examiner? It must only summarise "
    "the supplied facts, list evidence and gaps, and never decide coverage, "
    "eligibility, fraud or benefit amounts."
)


@dataclass(frozen=True)
class AssetResult:
    name: str
    status: str  # done | skipped
    detail: str

    def as_dict(self) -> dict:
        return asdict(self)


def dataset_name_for(prompt_name: str, spec_name: str) -> str:
    """<catalog>.<schema>.<spec>_golden next to a Unity Catalog prompt; <spec>_golden otherwise."""
    prefix = prompt_name.rsplit(".", 1)[0] + "." if prompt_name.count(".") == 2 else ""
    return f"{prefix}{spec_name}_golden"


def registrable_judge_model(model_uri: str, request_model: str | None) -> str | None:
    """A judge model URI the experiment accepts for registration (Databricks-served only)."""
    if model_uri.startswith("databricks"):
        return model_uri
    if request_model and request_model.startswith("system.ai."):
        return f"databricks:/databricks-{request_model[len('system.ai.') :]}"
    if request_model and request_model.startswith("databricks-"):  # a serving endpoint's own name
        return f"databricks:/{request_model}"
    return None


def judge_model_for(profile, alias: str | None = None) -> str | None:
    """The judge model as this profile's MLflow accepts it for a registered judge; None: it accepts none."""
    from .scorers import build_judge_binding

    binding = build_judge_binding(profile, alias)
    if not str(profile.tracking_uri or "").startswith("databricks"):
        return binding.model_uri
    return registrable_judge_model(binding.model_uri, profile.model(binding.alias).request_model())


def judge_copies(profile, spec, alias: str | None = None) -> tuple[list, str | None]:
    """(the spec's built-in judges as they can be registered, their model): clean copies, no gateway headers.
    Where a use case has several prompts, the spec's name is added: each prompt has its own `judge_guidelines`."""
    from .rubric import judge_scorers

    model = judge_model_for(profile, alias) if spec.judge_kinds() else None
    judges = judge_scorers(spec, {"model": model or "unused"})
    if spec.use_case != spec.name:
        judges = [j.model_copy(update={"name": f"{j.name}_{spec.name}"}) for j in judges]
    return judges, model


def _same_judge(a: Any, b: Any) -> bool:
    """Equal apart from what MLflow adds when it stores a judge. It writes ``required_columns`` from a set, in an
    order that changes from process to process."""

    def content(judge: Any) -> dict:
        found = {k: v for k, v in judge.model_dump().items() if k != "mlflow_version"}
        data = found.get("builtin_scorer_pydantic_data")
        if isinstance(data, dict) and isinstance(data.get("required_columns"), list):
            found["builtin_scorer_pydantic_data"] = {**data, "required_columns": sorted(data["required_columns"])}
        return found

    return content(a) == content(b)


def _first_line(exc: Exception) -> str:
    text = str(exc).strip().splitlines()
    return f"{type(exc).__name__}: {text[0][:240] if text else ''}"


class ExperimentAssets:
    """Capability-checked MLflow calls; never raises (the run's evidence comes first)."""

    def __init__(self, logger: logging.Logger, client: Any = None):
        import mlflow

        self._logger = logger
        self._client = client or mlflow.MlflowClient()

    def _attempt(self, name: str, fn: Callable[[], str]) -> AssetResult:
        try:
            result = AssetResult(name, DONE, fn())
        except _Skip as skip:
            result = AssetResult(name, SKIPPED, str(skip))
        except Exception as exc:  # unavailable on this workspace, or failed: report
            result = AssetResult(name, SKIPPED, f"not available here ({_first_line(exc)})")
            self._logger.warning(
                "experiment_asset_skipped",
                extra={"asset": name, "error_type": type(exc).__name__, "detail": result.detail},
            )
        self._logger.info("experiment_asset", extra={"asset": name, "status": result.status, "detail": result.detail})
        return result

    # ------------------------------------------------------------ prompt
    def link_prompt(self, run_id: str, prompt: Any, trace_ids: Iterable[str]) -> AssetResult:
        def run() -> str:
            if prompt.is_draft or not str(prompt.label).isdigit():
                raise _Skip("draft prompt (file:): register it to link it")
            import mlflow

            version = mlflow.genai.load_prompt(f"prompts:/{prompt.name}/{prompt.label}", link_to_model=False)
            self._client.link_prompt_version_to_run(run_id, version)
            traces = [t for t in trace_ids if t]
            for trace_id in traces:
                self._client.link_prompt_versions_to_trace([version], trace_id)
            return f"{prompt.name} v{prompt.label} -> run and {len(traces)} traces"

        return self._attempt("prompt_link", run)

    # ------------------------------------------------------------ dataset
    def eval_dataset(
        self, name: str, experiment_id: str, records: list[dict], tags: dict[str, str]
    ) -> tuple[Any, AssetResult]:
        """Create or update the evaluation dataset; returns it (or None) and the result."""
        holder: dict[str, Any] = {}

        def run() -> str:
            from mlflow.genai import datasets

            # Databricks' managed-evals API rejects filter_string: match the name here
            found = [d for d in datasets.search_datasets(experiment_ids=[experiment_id]) if d.name == name]
            if not found:  # a UC dataset may exist already, created by another experiment
                try:
                    found = [datasets.get_dataset(name=name)]
                except Exception:
                    found = []
            if found:  # re-fetch by name: search results cannot be updated on Databricks
                dataset = datasets.get_dataset(name=name)
            else:
                try:
                    dataset = datasets.create_dataset(name=name, experiment_id=experiment_id, tags=tags or None)
                except NotImplementedError:  # Databricks: tags are managed in Unity Catalog
                    dataset = datasets.create_dataset(name=name, experiment_id=experiment_id)
            dataset.merge_records(
                [{"inputs": r["inputs"], "expectations": r.get("expectations") or {}} for r in records]
            )
            holder["dataset"] = dataset
            return f"{name}: {len(records)} records merged ({'updated' if found else 'created'})"

        result = self._attempt("eval_dataset", run)
        return holder.get("dataset"), result

    # ------------------------------------------------------------ judges
    def register_judges(self, experiment_id: str, judges: list, model: str | None) -> AssetResult:
        def run() -> str:
            if judges and not model:
                raise _Skip("the judge model is not Databricks-served: registration needs databricks:/")
            if not judges:
                raise _Skip("no LLM judges in this run")
            from mlflow.genai.scorers import delete_scorer, list_scorers

            existing = {s.name: s for s in list_scorers(experiment_id=experiment_id)}
            added = []
            for judge in judges:
                known = existing.get(judge.name)
                if known is not None and _same_judge(known, judge):
                    continue
                try:
                    judge.register(name=judge.name, experiment_id=experiment_id)
                except Exception:
                    if known is None:
                        raise
                    # a workspace that keeps one version per judge: replace it
                    delete_scorer(name=judge.name, experiment_id=experiment_id, version="all")
                    judge.register(name=judge.name, experiment_id=experiment_id)
                added.append(judge.name)
            return f"{', '.join(added)} registered with {model}" if added else f"{len(judges)} judges are up to date"

        return self._attempt("judge_registration", run)

    def remove_judges(self, experiment_id: str, names: list[str]) -> AssetResult:
        def run() -> str:
            from mlflow.genai.scorers import delete_scorer, list_scorers

            old = [s.name for s in list_scorers(experiment_id=experiment_id) if s.name in names]
            for name in old:
                delete_scorer(name=name, experiment_id=experiment_id, version="all")
            return f"{', '.join(old)} removed" if old else "none to remove"

        return self._attempt("earlier_judges", run)

    # ------------------------------------------------------------ what the experiment's pages show
    def link_prompt_to_experiment(self, prompt_name: str, experiment_id: str) -> AssetResult:
        """MLflow lists a prompt in an experiment only when this tag names it; registering links it to the
        experiment that happens to be active. Other experiments on the tag stay. On Databricks the Prompts tab
        also needs to know the Unity Catalog schema: set where the experiment has none."""

        def run() -> str:
            from mlflow.prompt.constants import PROMPT_EXPERIMENT_IDS_TAG_KEY as key

            if prompt_name.count(".") == 2:
                tags = self._client.get_experiment(experiment_id).tags
                if not tags.get(PROMPT_SCHEMA_TAG):
                    with changing_experiment(experiment_id):
                        self._client.set_experiment_tag(experiment_id, PROMPT_SCHEMA_TAG, prompt_name.rsplit(".", 1)[0])
            with _prompt_tag_lock():
                prompt = self._client.get_prompt(prompt_name)
                if prompt is None:
                    raise _Skip(f"{prompt_name} is not registered yet")
                linked = [i for i in (prompt.tags.get(key) or "").split(",") if i.strip()]
                if str(experiment_id) in linked:
                    return f"{prompt_name} is linked"
                with changing(prompt_name):
                    self._client.set_prompt_tag(prompt_name, key, f",{','.join([*linked, str(experiment_id)])},")
            return f"{prompt_name} linked to experiment {experiment_id}"

        return self._attempt("experiment_prompt", run)

    def describe(self, experiment_id: str, text: str) -> AssetResult:
        """The experiment's description. One that a person wrote is left alone."""

        def run() -> str:
            current = self._client.get_experiment(experiment_id).tags.get(NOTE_TAG) or ""
            if current.strip() and not any(mark in current for mark in NOTE_MARKS):
                raise _Skip("the experiment has a description of its own")
            if current == text:
                return "the description is up to date"
            with changing_experiment(experiment_id):
                self._client.set_experiment_tag(experiment_id, NOTE_TAG, text)
            return "the description lists every check"

        return self._attempt("experiment_note", run)

    def missing_dataset(
        self, name: str, experiment_id: str, records: Callable[[], list[dict]], tags: dict[str, str]
    ) -> AssetResult:
        """Add the golden set where the experiment has none. An existing one may have been edited: not touched."""

        def run() -> str:
            from mlflow.genai import datasets

            if any(d.name == name for d in datasets.search_datasets(experiment_ids=[experiment_id])):
                return f"{name} is there"
            try:
                found = datasets.get_dataset(name=name)
            except Exception:  # no dataset of this name anywhere
                result = self.eval_dataset(name, experiment_id, records(), tags)[1]
                if result.status == SKIPPED:
                    raise _Skip(result.detail) from None
                return result.detail
            try:  # an MLflow server shows one dataset in several experiments
                datasets.add_dataset_to_experiments(found.dataset_id, [str(experiment_id)])
            except Exception:  # Databricks keeps a dataset in one
                raise _Skip(f"{name} belongs to another experiment") from None
            return f"{name} is shown here too"

        return self._attempt("eval_dataset", run)

    # ------------------------------------------------------------ review
    def review_session(self, name: str, trace_ids: list[str], reviewers: list[str]) -> AssetResult:
        def run() -> str:
            if not trace_ids:
                raise _Skip("no traces to review")
            from mlflow.genai import labeling

            schema = self._review_schema()
            session = labeling.create_labeling_session(
                name=name[:60], assigned_users=reviewers or None, label_schemas=[schema]
            )
            import mlflow

            traces = [mlflow.get_trace(t) for t in trace_ids]
            session.add_traces([t for t in traces if t is not None])
            return f"{session.name} ({len(trace_ids)} traces, schema {schema}): {getattr(session, 'url', '')}"

        return self._attempt("review_session", run)

    def _review_schema(self) -> str:
        """Our categorical schema when label schemas can be created, else the built-in one."""
        try:
            from mlflow.genai import label_schemas as ls

            try:
                ls.get_label_schema(REVIEW_LABEL_SCHEMA)
            except Exception:
                ls.create_label_schema(
                    name=REVIEW_LABEL_SCHEMA,
                    type="feedback",
                    title="Ready for the examiner?",
                    input=ls.InputCategorical(options=REVIEW_LABEL_OPTIONS),
                    instruction=REVIEW_INSTRUCTION,
                    enable_comment=True,
                )
            return REVIEW_LABEL_SCHEMA
        except Exception as exc:
            self._logger.warning("review_label_schema_fallback", extra={"detail": _first_line(exc)})
            return "guidelines"

    def human_review(
        self, trace_ids: list[str], decision: str, reviewer: str, rationale: str, record_id: str
    ) -> AssetResult:
        def run() -> str:
            if not trace_ids:
                raise _Skip("the evidence run has no traces")
            import mlflow
            from mlflow.entities import AssessmentSource, AssessmentSourceType

            source = AssessmentSource(source_type=AssessmentSourceType.HUMAN, source_id=reviewer)
            for trace_id in trace_ids:
                mlflow.log_feedback(
                    trace_id=trace_id,
                    name="lighthouse_release_review",
                    value=decision,
                    source=source,
                    rationale=rationale,
                    metadata={"approval_record_id": record_id},
                )
            return f"{decision} by {reviewer} on {len(trace_ids)} traces"

        return self._attempt("human_review", run)


def _prompt_tag_lock():
    """MLflow updates the same tag in a thread after a registration; its lock keeps either change."""
    try:
        from mlflow.tracking.client import _prompt_experiment_link_lock

        return _prompt_experiment_link_lock
    except ImportError:
        return nullcontext()


class _Skip(Exception):
    """A step that does not apply (not an error)."""


def run_trace_ids(experiment_id: str, run_id: str) -> list[str]:
    """Trace IDs of an evaluation run (one per case)."""
    import mlflow

    try:
        traces = mlflow.search_traces(
            experiment_ids=[experiment_id], run_id=run_id, return_type="list", max_results=500
        )
    except Exception:
        return []
    return [t.info.trace_id for t in traces]
