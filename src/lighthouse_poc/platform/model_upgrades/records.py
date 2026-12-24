"""One organization's replacement of a model, and its prompts (MM3, MM-D3).

``Upgrade`` is the row of ``model_upgrade``; ``Item`` one prompt of it (``model_upgrade_item``): what was fixed when it was
evaluated (published version, golden set, scorers, judge), the two evaluation jobs and their runs, and the columns MM5 fills
later (decision, switch, rollback). No prompt or answer text is held here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping

OPEN, DONE, CANCELLED = "open", "done", "cancelled"
STATUSES = (OPEN, DONE, CANCELLED)


@dataclass(frozen=True)
class Upgrade:
    upgrade_id: str
    org_id: str
    model_key: str
    replacement_key: str
    status: str
    started_by: str
    started_at: datetime
    closed_by: str | None = None
    closed_at: datetime | None = None


@dataclass(frozen=True)
class Pin:
    """What is fixed on an item when it is evaluated: both models run on exactly this (MM-D6)."""

    prompt_version: str
    use_case_id: str | None
    dataset_name: str | None  # None: the use case's seed file
    dataset_version: str | None  # digest:<8> of its records
    scorer_version: str | None
    judge_model_key: str | None
    cases: int = 0


@dataclass(frozen=True)
class Item:
    upgrade_id: str
    prompt_name: str
    prompt_version: str
    use_case_id: str | None = None
    dataset_name: str | None = None
    dataset_version: str | None = None
    scorer_version: str | None = None
    judge_model_key: str | None = None
    baseline_job_id: str | None = None
    baseline_run_id: str | None = None
    candidate_job_id: str | None = None
    candidate_run_id: str | None = None
    decision: str | None = None
    decided_by: str | None = None
    decided_at: datetime | None = None
    rationale: str | None = None
    self_approved: bool | None = None
    switched_at: datetime | None = None
    switched_by: str | None = None
    rolled_back_at: datetime | None = None
    rolled_back_by: str | None = None
    agents: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)

    def pin(self) -> Pin:
        return Pin(
            self.prompt_version,
            self.use_case_id,
            self.dataset_name,
            self.dataset_version,
            self.scorer_version,
            self.judge_model_key,
        )


UPGRADE_COLUMNS = "upgrade_id org_id model_key replacement_key status started_by started_at closed_by closed_at".split()
ITEM_COLUMNS = (
    "upgrade_id prompt_name prompt_version use_case_id dataset_name dataset_version scorer_version judge_model_key "
    "baseline_job_id baseline_run_id candidate_job_id candidate_run_id decision decided_by decided_at rationale "
    "self_approved switched_at switched_by rolled_back_at rolled_back_by agents"
).split()


def upgrade_from_row(row: Mapping[str, Any]) -> Upgrade:
    return Upgrade(**{c: row.get(c) for c in UPGRADE_COLUMNS})


def item_from_row(row: Mapping[str, Any]) -> Item:
    values = {c: row.get(c) for c in ITEM_COLUMNS if c != "agents"}
    raw = row.get("agents")
    try:
        agents = tuple(json.loads(raw)) if raw else ()
    except ValueError:
        agents = ()
    return Item(**values, agents=agents)
