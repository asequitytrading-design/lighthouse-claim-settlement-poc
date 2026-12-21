"""Runs a scorer on its own examples before it can be approved (US4).

Rubric criteria are checked in process. Their pattern was tried out in a separate process with a time limit
when the file was saved (``probe_pattern``): Python's ``re`` cannot be interrupted, and one badly written
pattern would stop the whole app. A judge is asked once per example, on the profile's judge model.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading
from dataclasses import dataclass

from .config import Profile
from .exceptions import ModelInvocationError
from .rubric import JUDGE_PREFIX, RUBRIC_PREFIX, evaluate_criterion
from .scorer_format import Example, ScorerFile, ScorerFormatError

PROBE_SECONDS = 3.0
_PROBE = """
import json, re, sys
job = json.load(sys.stdin)
pattern = re.compile(job["pattern"], re.IGNORECASE)
for text in job["texts"]:
    pattern.search(text)
"""
_JUDGING = threading.Lock()  # the judge's address travels in process-wide environment variables


@dataclass(frozen=True)
class ExampleResult:
    example: int  # 1-based, as the author counts
    expected: str
    actual: str  # pass | fail
    rationale: str  # shown once, never stored

    @property
    def correct(self) -> bool:
        return self.actual == self.expected


def probe_pattern(scorer: ScorerFile) -> None:
    """ScorerFormatError when the pattern needs too long on ordinary or repetitive text."""
    pattern = getattr(scorer.criterion, "pattern", None)
    if not pattern:
        return
    texts = [c * 400 + "!" for c in ("a", "1", " ", "a ", "1,")]
    texts += [json.dumps(e.outputs, ensure_ascii=False) for e in scorer.examples]
    try:
        subprocess.run(
            [sys.executable, "-I", "-c", _PROBE],
            input=json.dumps({"pattern": pattern, "texts": texts}),
            text=True,
            timeout=PROBE_SECONDS,
            check=True,
            capture_output=True,
        )
    except subprocess.TimeoutExpired as exc:
        raise ScorerFormatError(
            ["criterion → pattern: takes too long on long texts; avoid repeats inside repeats, such as (a+)+"]
        ) from exc


def rubric_scorer(scorer: ScorerFile):
    """The MLflow scorer of a rubric file: a score from 0 to 1 with a reason."""
    from mlflow.entities import Feedback
    from mlflow.genai.scorers import scorer as mlflow_scorer

    criterion = scorer.as_criterion()

    def score(inputs, outputs, expectations) -> Feedback:
        result = evaluate_criterion(criterion, inputs, outputs, expectations)
        return Feedback(value=round(result.value, 4), rationale=result.rationale)

    return mlflow_scorer(score, name=f"{RUBRIC_PREFIX}{scorer.name}")


def judge_scorer(scorer: ScorerFile, options: dict):
    """The MLflow judge of a judge file. ``options`` (JudgeBinding.scorer_options) may hold the gateway
    key: pass only ``{"model": ...}`` for a judge that gets registered (MLflow stores it as plain text)."""
    from mlflow.genai.judges import make_judge
    from mlflow.genai.scorers import Guidelines

    name = f"{JUDGE_PREFIX}{scorer.name}"
    if scorer.judge.type == "guidelines":
        return Guidelines(name=name, guidelines=list(scorer.judge.guidelines), **options)
    return make_judge(
        name=name,
        instructions=scorer.judge.instructions,
        description=scorer.description,
        feedback_value_type=bool,
        **options,
    )


def _passed(value) -> bool:
    return value is True or str(getattr(value, "value", value)).lower() in ("yes", "true", "pass")


class ScorerChecker:
    """Judges or scores every example of a file."""

    def __init__(self, profile: Profile, logger: logging.Logger, judge_factory=judge_scorer):
        self._profile, self._logger, self._judge_factory = profile, logger, judge_factory

    @property
    def judge_model(self) -> str:
        return self._profile.default_judge_model

    def run(
        self, scorer: ScorerFile, *, use_case_id: str, org_id: str, kpi: str = "scorer_check_correct"
    ) -> list[ExampleResult]:
        results = self._rubric(scorer) if scorer.kind == "rubric" else self._judge(scorer, use_case_id, org_id)
        self._logger.info(
            "scorer_checked",
            extra={
                "reason": f"{use_case_id}/{scorer.name}",
                "kpi_name": kpi,
                "kpi_value": sum(r.correct for r in results),
            },
        )
        return results

    @staticmethod
    def _rubric(scorer: ScorerFile) -> list[ExampleResult]:
        criterion = scorer.as_criterion()
        out = []
        for number, e in enumerate(scorer.examples, 1):
            score = evaluate_criterion(criterion, e.inputs, e.outputs, e.expectations)
            out.append(ExampleResult(number, e.expected, "pass" if score.value >= 1.0 else "fail", score.rationale))
        return out

    def _judge(self, scorer: ScorerFile, use_case_id: str, org_id: str) -> list[ExampleResult]:
        from .scorers import build_judge_binding
        from .usage import UsageTracker, context_from_profile

        binding = build_judge_binding(self._profile)
        # Not activated: the tracker is process-wide and a chat may be running. Judge calls only need its tags.
        tracker = UsageTracker(
            context_from_profile(self._profile, activity="eval", use_case_id=use_case_id, org_id=org_id)
        )
        judge = self._judge_factory(scorer, binding.scorer_options(tracker.judge_tags(binding.alias)))
        with _JUDGING, binding.activated():
            return [self._ask(judge, number, e) for number, e in enumerate(scorer.examples, 1)]

    def _ask(self, judge, number: int, e: Example) -> ExampleResult:
        arguments = {"inputs": e.inputs, "outputs": e.outputs}
        if e.expectations and "expectations" in _parameters(judge):
            arguments["expectations"] = e.expectations
        try:
            feedback = judge(**arguments)
        except Exception as exc:
            raise ModelInvocationError("the judge model did not answer", "upstream") from exc
        if getattr(feedback, "error", None) is not None or feedback.value is None:
            raise ModelInvocationError("the judge model did not answer", "upstream")
        return ExampleResult(
            number, e.expected, "pass" if _passed(feedback.value) else "fail", feedback.rationale or ""
        )


def _parameters(judge) -> set[str]:
    import inspect

    return set(inspect.signature(type(judge).__call__).parameters)
