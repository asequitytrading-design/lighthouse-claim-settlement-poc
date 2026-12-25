"""What an upgrade may start from (MM-D3, MM-D7, MM-D9) and the state of one item (derived, never stored).

The state of an item is read from its jobs, its runs and what is current now, so it cannot disagree with them:
``evaluating`` (a job is open), ``failed`` (a job failed or was cancelled, or a run is missing), ``outdated`` (the published
version or the golden set is no longer the one evaluated), then what the people decided: ``rejected``, ``approved``,
``switched``, ``rolled_back``; ``to_review`` when both runs are there and nobody has decided.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from ...exceptions import LighthouseError
from .records import Item

EVALUATING, FAILED, OUTDATED, TO_REVIEW = "evaluating", "failed", "outdated", "to_review"
REJECTED, APPROVED, SWITCHED, ROLLED_BACK = "rejected", "approved", "switched", "rolled_back"
REPLACEMENT_STATUSES = ("approved", "candidate")
MAX_PROMPTS = 20


class UpgradeInvalid(LighthouseError):
    """The request cannot start an upgrade; ``fields`` says what to correct, per field."""

    def __init__(self, fields: Mapping[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in fields.items()))
        self.fields = dict(fields)


class UpgradeConflict(LighthouseError):
    """Something else stands in the way: an open upgrade of the model, a prompt that is in another one."""


class UpgradeNoRoom(LighthouseError):
    """Too many evaluations would wait: ``fits`` is how many prompts can be started now (all or none)."""

    def __init__(self, fits: int, wanted: int):
        super().__init__(f"only {fits} of {wanted} prompts fit now")
        self.fits, self.wanted = fits, wanted
        # the notice says the number (api/errors.py reads this for the expected refusals of this package)
        self.notice_message = (
            f"Only {fits} of {wanted} prompts fit now: each takes two evaluations, and evaluations of yours are still "
            "waiting. Nothing was started."
        )


class UpgradeNotReady(LighthouseError):
    """A decision, a switch or a rollback that cannot be made now, with the reason in words for the person."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.notice_message = reason  # api/errors.py shows it for the expected refusals of this package


class EvidenceRefused(LighthouseError):
    """The evidence of the candidate run does not support approving: ``failed`` names the checks that did not pass."""

    def __init__(self, failed: list[str]):
        super().__init__("the evidence does not support this decision: " + "; ".join(failed))
        self.failed = failed
        self.notice_message = "The evidence of the evaluation does not support approving this model: " + "; ".join(
            failed
        )


class UpgradeNotFound(LighthouseError):
    """No such upgrade or item in this organization (another organization's is the same answer)."""


class UpgradeClosed(LighthouseError):
    """The upgrade is no longer open."""


@dataclass(frozen=True)
class CatalogFacts:
    """What the rules need to know of the catalog's models: ``key -> (task, status, family)``."""

    models: Mapping[str, tuple[str, str, str | None]]

    def get(self, key: str) -> tuple[str, str, str | None] | None:
        return self.models.get(key)


def replacement_problems(
    model_key: str,
    replacement_key: str,
    catalog: CatalogFacts,
    has_notice: Callable[[str], bool],
    offered: Callable[[str], bool],
    judge_family: str | None,
) -> dict[str, str]:
    """MM-D7 and MM-D9: only app chat models, and a replacement that is a fair one to move to. Empty: fine."""
    problems: dict[str, str] = {}
    current, new = catalog.get(model_key), catalog.get(replacement_key)
    if current is None:
        problems["model_key"] = f"{model_key} is not in the catalog."
    elif current[0] != "chat":
        problems["model_key"] = (
            "Only models that answer (chat models) are replaced here; a judge or an embeddings model is not."
        )
    if new is None:
        problems["replacement_key"] = f"{replacement_key} is not in the catalog."
    elif replacement_key == model_key:
        problems["replacement_key"] = "Choose another model than the one that is replaced."
    elif new[0] != "chat":
        problems["replacement_key"] = "The replacement must be a chat model."
    elif new[1] not in REPLACEMENT_STATUSES:
        problems["replacement_key"] = f"{replacement_key} is {new[1]}; choose a model that is approved or a candidate."
    elif has_notice(replacement_key):
        problems["replacement_key"] = f"{replacement_key} has an end-of-life notice of its own; choose another model."
    elif not offered(replacement_key):
        problems["replacement_key"] = f"The model register does not allow {replacement_key} yet."
    elif judge_family and new[2] and _same(new[2], judge_family):
        problems["replacement_key"] = (
            "The replacement is of the same family as the judge that scores the evaluations; a judge must be of another family."
        )
    return problems


def _same(a: str, b: str) -> bool:
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


def _run_of(job: Any | None, run_id: str | None) -> str | None:
    """The run of one side: the one kept on the item, else the finished job's."""
    if run_id:
        return run_id
    if job is not None and job.status.value == "succeeded":
        return job.result_ref or ((job.result or {}).get("run_id"))
    return None


def item_state(item: Item, baseline: Any | None, candidate: Any | None, outdated: bool) -> str:
    """The state of one item, from its jobs and runs (``baseline`` and ``candidate`` are the jobs, None when unknown)."""
    if item.rolled_back_at:
        return ROLLED_BACK
    if item.switched_at:
        return SWITCHED
    jobs = (baseline, candidate)
    if any(j is not None and j.status.open for j in jobs):
        return EVALUATING
    have = (_run_of(baseline, item.baseline_run_id), _run_of(candidate, item.candidate_run_id))
    if not all(have):
        return FAILED
    if outdated:
        return OUTDATED
    return {"approved": APPROVED, "rejected": REJECTED}.get(item.decision or "", TO_REVIEW)
