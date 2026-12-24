"""A use case's experiment in MLflow shows everything that belongs to it (ADR-030, X-20).

  Prompts tab    the use case's prompts, linked when it is registered or evaluated
  Datasets tab   the golden set; added only where the experiment has none, never merged over an edited one
  Judges tab     the LLM judges; an approved scorer of kind judge is added when it is approved
  description    the banner on every page: every check by name with what it looks at. MLflow cannot show the
                 rule-based ones on the Judges tab: it would store them as Python code, which a server
                 refuses to read back, and then lists no judge at all

The same on an MLflow server and on Databricks. Where use cases share one experiment (the default of the
Databricks profiles) its description has a line per use case, and its judges are those of the last evaluation:
the built-in judges have the same names in every use case.
A use case can have several prompts, each with its own evaluation spec (`use_case:`, ADR-033). Its experiment shows
them all: the description has a line per prompt, and the judges carry the name of their spec.

This is a copy for people who look at MLflow; our files and tables stay the source. A step that does not work
is reported as skipped with its reason and never stops a registration, a decision or an evaluation.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from ..builtin_gates import BUILTIN_JUDGES, DESCRIPTIONS, GateSettings, builtin_gates
from ..config import Profile
from ..experiment_assets import (
    NOTE_LIMIT,
    NOTE_MARK,
    SKIPPED,
    AssetResult,
    ExperimentAssets,
    dataset_name_for,
    judge_copies,
)
from ..rubric import JUDGE_KINDS, Criterion, EvalSpec, load_spec
from ..scorer_format import parse

_TYPES = {
    "json_object": DESCRIPTIONS["json_object"],
    "required_fields": "The output has the required fields",
    "non_decision": "The output decides nothing",
    "field_equals": "A field has a fixed value",
    "field_type": "A field has the right type",
    "expected_fields": "Fields match the expected values of the record",
    "regex_absent": "The output does not contain a forbidden pattern",
    "regex_present": "The output contains a required pattern",
    "no_input_identifier_echo": "The output does not repeat identifiers from the input",
    "scorer_draft": "The drafted scorer can be used, or the refusal gives a reason",
    "dataset_draft": "The drafted records can be used, or the refusal gives a reason",
}
_JUDGES = {
    "safety": DESCRIPTIONS["safety"],
    "correctness": "The output agrees with the expected answer of the record",
    "guidelines": "The output follows the use case's guidelines",
    "expectations_guidelines": "The output follows the guidelines of the record",
}


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|").replace("<", "&lt;")


def _criterion_text(criterion: Criterion) -> str:
    fields = criterion.options.get("fields") or ([criterion.options["field"]] if criterion.options.get("field") else [])
    shown = f" ({', '.join(map(str, fields))})" if fields else ""
    return f"{_TYPES.get(criterion.type, criterion.type).rstrip('.')}{shown}"


_FOOTER = [
    "",
    "Prompt: **Prompts** tab. Golden set: **Datasets** tab. LLM judges: **Judges** (or Scorers) tab. "
    "Results: **Evaluation runs** tab.",
    "",
    f"{NOTE_MARK} Change scorers in Nebula, not here.",
]


def _fitted(head: list[str], rows: list[str], more: str) -> str:
    """As many rows as MLflow accepts in a description."""
    for count in range(len(rows), -1, -1):
        left = len(rows) - count
        text = "\n".join([*head, *rows[:count], *([more.format(left)] if left else []), *_FOOTER])
        if len(text.encode("utf-8")) <= NOTE_LIMIT:
            break
    return text


def shared_description(use_cases: list[tuple], title: str = "") -> str:
    """One line per use case, or per prompt of one: (name, gates, rubric, judges, approved scorers)."""
    rows = []
    for name, gates, rubric, judges, approved in use_cases:
        parts = [
            ("gates", [c.name for c in gates]),
            ("rubric", [c.name for c in rubric]),
            ("LLM judges", list(judges)),
            ("approved scorers", [f"{s['name']} v{s['version']}" for s in approved]),
        ]
        rows.append(
            f"- **{_cell(name)}**: " + "; ".join(f"{label} {', '.join(names)}" for label, names in parts if names)
        )
    title = title or f"**Checks of {len(use_cases)} use cases** that share this experiment"
    return _fitted([f"{title}. Open this note for the list.", ""], rows, "- and {} more in Nebula")


def description(use_case: str, gates, rubric, judges, approved: list[dict]) -> str:
    """Markdown for the experiment's description. Its first line is what MLflow shows when folded."""
    rows = (
        [(c.name, "gate, must pass", _criterion_text(c)) for c in gates]
        + [(c.name, "rubric", _criterion_text(c)) for c in rubric]
        + [(f"judge_{j}", "LLM judge", _JUDGES.get(j, j).rstrip(".")) for j in judges]
        + [
            (
                f"{'judge_' if s['kind'] == 'judge' else ''}{s['name']} v{s['version']}",
                "approved scorer, LLM judge" if s["kind"] == "judge" else "approved scorer, rubric",
                s["description"],
            )
            for s in approved
        ]
    )
    head = [
        f"**Checks of use case {_cell(use_case)}**: {len(rows)} in total. Open this note for the list.",
        "",
        "| Check | Kind | What it looks at |",
        "|---|---|---|",
    ]
    return _fitted(
        head, [f"| {_cell(n)} | {_cell(k)} | {_cell(d)} |" for n, k, d in rows], "| and {} more | | listed in Nebula |"
    )


class ExperimentView:
    """``experiments``: UseCaseExperiments; ``load_scorer(org, use case, name, version)``: a scorer file's text."""

    def __init__(
        self,
        profile: Profile,
        logger: logging.Logger,
        experiments,
        query: Callable[[str], list[dict]],
        queries: Callable[[], Any],
        load_scorer: Callable[[str, str, str, int], str],
        assets: ExperimentAssets | None = None,
        spec: Callable[[str], EvalSpec] = load_spec,
    ):
        self._profile, self._logger, self._experiments = profile, logger, experiments
        self._query, self._queries, self._load_scorer = query, queries, load_scorer
        self._made_assets, self._spec = assets, spec

    @property
    def _assets(self) -> ExperimentAssets:
        if self._made_assets is None:
            self._made_assets = ExperimentAssets(self._logger)
        return self._made_assets

    # ------------------------------------------------------------ one thing changed
    def prompt_registered(self, prompt_name: str) -> AssetResult:
        return self._guard("experiment_prompt", lambda: self._link(self._use_case_of(prompt_name), prompt_name))

    def checks_changed(self, use_case: str) -> AssetResult:
        return self._guard("experiment_note", lambda: self._describe(use_case))

    # ------------------------------------------------------------ everything
    def refresh(self, use_case: str, records: Callable[[EvalSpec], list[dict]] | None = None) -> list[AssetResult]:
        from ..prompts import qualify_prompt_name

        spec = self._spec_of(use_case)
        prompt = qualify_prompt_name(self._profile.prompt_name, spec.prompt_name if spec else use_case)
        done = [self._guard("experiment_prompt", lambda: self._link(use_case, prompt))]
        experiment = self._experiments.experiment_id_of(use_case)
        done.append(self._guard("experiment_note", lambda: self._describe(use_case)))
        if experiment is None:
            return done
        done.append(self._guard("judge_registration", lambda: self._judges(spec, experiment)))
        if spec is not None and records is not None:
            done.append(
                self._guard(
                    "eval_dataset",
                    lambda: self._assets.missing_dataset(
                        dataset_name_for(prompt, spec.name),
                        experiment,
                        lambda: records(spec),
                        {"dataset_version": spec.dataset_version, "eval_spec": spec.name},
                    ),
                )
            )
        return done

    # ------------------------------------------------------------ parts
    def _guard(self, name: str, fn: Callable[[], AssetResult]) -> AssetResult:
        try:
            return fn()
        except Exception as exc:  # the caller's work is done: this is only the copy
            self._logger.warning("experiment_view_skipped", extra={"asset": name, "error_type": type(exc).__name__})
            return AssetResult(name, SKIPPED, f"not available here ({type(exc).__name__})")

    def _spec_of(self, use_case: str) -> EvalSpec | None:
        return self._spec(use_case) if use_case in self._experiments.spec_names() else None

    def _prompts_with(self, spec: EvalSpec) -> list[str]:
        """The specs of the same use case, one per prompt."""
        return [n for n in self._experiments.spec_names() if self._spec(n).use_case == spec.use_case]

    def _use_case_of(self, prompt_name: str) -> str:
        short = prompt_name.rsplit(".", 1)[-1]
        return next((n for n in self._experiments.spec_names() if self._spec(n).prompt_name == short), short)

    def _link(self, use_case: str, prompt_name: str) -> AssetResult:
        experiment = self._experiments.experiment_id_of(use_case)
        if experiment is None:
            return AssetResult("experiment_prompt", SKIPPED, "the use case has no experiment yet")
        return self._assets.link_prompt_to_experiment(prompt_name, experiment)

    def _describe(self, use_case: str) -> AssetResult:
        experiment = self._experiments.experiment_id_of(use_case)
        if experiment is None:
            return AssetResult("experiment_note", SKIPPED, "the use case has no experiment yet")
        if self._experiments.is_shared(experiment):
            return self._assets.describe(
                experiment, shared_description([self._checks(n) for n in self._experiments.spec_names()])
            )
        spec = self._spec_of(use_case)
        prompts = self._prompts_with(spec) if spec is not None else []
        if len(prompts) > 1:
            title = f"**Checks of use case {_cell(spec.use_case)}**, one line for each of its {len(prompts)} prompts"
            return self._assets.describe(experiment, shared_description([self._checks(n) for n in prompts], title))
        return self._assets.describe(experiment, description(*self._checks(use_case)))

    def _checks(self, use_case: str) -> tuple:
        """(name, gates, rubric, built-in judges, approved scorers)"""
        spec = self._spec_of(use_case)
        if spec is not None:
            gates, rubric, judges = spec.hard_gates, spec.rubric, spec.judge_kinds()
        else:
            row = self._experiments.use_case_row(use_case) or {}
            gates = builtin_gates(GateSettings(tuple(row.get("output_fields") or ()), row.get("decision_field")))
            rubric, judges = (), BUILTIN_JUDGES
        return use_case, gates, rubric, judges, self._approved(use_case)

    def _approved(self, use_case: str) -> list[dict]:
        found = []
        for row in self._query(self._queries().approved_scorers_of_use_case(use_case)):
            version = int(row["version"])
            text = parse(self._load_scorer(row["org_id"], use_case, row["name"], version)).description
            found.append({"name": row["name"], "kind": row["kind"], "version": version, "description": text})
        return found

    def _judges(self, spec: EvalSpec | None, experiment: str) -> AssetResult:
        if spec is None:
            return AssetResult("judge_registration", SKIPPED, "added when a judge is approved or an evaluation runs")
        if self._experiments.is_shared(experiment):
            return AssetResult("judge_registration", SKIPPED, "shared experiment: an evaluation adds the judges it ran")
        judges, model = judge_copies(self._profile, spec)
        if spec.use_case != spec.name:  # registered before the spec joined the use case, without its name
            self._assets.remove_judges(experiment, [f"judge_{k}" for k in JUDGE_KINDS])
        return self._assets.register_judges(experiment, judges, model)
