"""The index's port (PF12): what the indexer and the pages need from where the index lives.

Two implementations: ``PostgresPromptIndex`` (the operational store) and ``NullPromptIndex`` (no operational store, or
the index switched off: every write is dropped and ``enabled`` is false, so pages read MLflow as before).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol


@dataclass(frozen=True)
class PromptSnapshot:
    """One prompt as MLflow answered it at one moment: its summary, its own tags and the rows of its versions."""

    name: str
    summary: dict
    tags: dict = field(default_factory=dict)
    versions: tuple[dict, ...] = ()

    @property
    def digest(self) -> str:
        """A hash of what a read derived, without any template: equal digests mean the index already says this."""
        body = {
            "summary": {k: v for k, v in self.summary.items() if k != "approved_versions" and k != "pending_versions"},
            "tags": self.tags,
            "versions": [{k: v for k, v in row.items() if k != "template"} for row in self.versions],
        }
        return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


@dataclass(frozen=True)
class ExperimentRow:
    experiment_id: str
    name: str
    tags: dict
    updated_ms: int | None


class PromptIndex(Protocol):
    enabled: bool

    def now(self) -> datetime:
        """The database's clock. Marks and reads are ordered by it, never by the clock of the process."""

    # ------------------------------------------------------------------ marks
    def mark(self, name: str) -> None:
        """A change to this prompt is being made in MLflow (or was not read back): the next check reads it again."""

    def clear_mark(self, name: str, started: datetime) -> None:
        """Only a read that started after the mark clears it."""

    def marks(self) -> dict[str, datetime]: ...

    # ------------------------------------------------------------------ the pass of a check
    def pass_started(self) -> datetime | None:
        """When the unfinished pass of the prompt check started (None: no pass is open)."""

    def start_pass(self, started: datetime) -> None: ...

    def end_pass(self) -> None: ...

    # ------------------------------------------------------------------ writes
    def replace_prompt(self, snapshot: PromptSnapshot, started: datetime) -> None:
        """Replace the prompt's rows with a read that started at ``started``. A read is refused (nothing of it is written,
        not its versions either) when a later read wrote the prompt, or when it was removed after this read started."""

    def remove_prompt(self, name: str, started: datetime) -> None:
        """The prompt is gone from MLflow: remove it, unless a later read wrote it again, and remember the removal with
        its time, so that an older read that is still on its way cannot bring it back."""

    def replace_experiments(self, rows: list[ExperimentRow], started: datetime, complete: bool) -> None:
        """Replace the experiments read at ``started``; with ``complete`` those not in ``rows`` are removed, and the
        removal is remembered with its time like a prompt's."""

    def record_check(
        self, kind: str, result: str, error_type: str | None = None, complete_at: datetime | None = None
    ) -> None:
        """What the last round of ``prompts`` or ``experiments`` said (``ok``, ``partial``, ``failed``; the error's type
        only). ``checked_at`` moves only with ``complete_at``: the time a complete pass *started*, which is how old its
        oldest row can be. A round outside a pass, or one that failed, never moves it."""

    # ------------------------------------------------------------------ reads
    def read_times(self) -> dict[str, datetime]:
        """When each indexed prompt was read, for reading the oldest first."""

    def digests(self) -> dict[str, str]:
        """The digest of each indexed prompt's last read (``PromptSnapshot.digest``)."""

    def prompts(self) -> list[dict]: ...

    def prompt_versions(self, name: str) -> list[dict]: ...

    def experiments(self) -> list[dict]: ...

    def state(self) -> dict[str, Any]:
        """Per kind: ``checked_at``, ``result``, ``error_type``; and the names that carry a mark."""


class NullPromptIndex:
    """No index: nothing is kept and nothing is read from it."""

    enabled = False

    def now(self) -> datetime:
        from datetime import timezone

        return datetime.now(timezone.utc)

    def mark(self, name: str) -> None: ...

    def clear_mark(self, name: str, started: datetime) -> None: ...

    def marks(self) -> dict[str, datetime]:
        return {}

    def pass_started(self) -> datetime | None:
        return None

    def start_pass(self, started: datetime) -> None: ...

    def end_pass(self) -> None: ...

    def replace_prompt(self, snapshot: PromptSnapshot, started: datetime) -> None: ...

    def remove_prompt(self, name: str, started: datetime) -> None: ...

    def replace_experiments(self, rows: list[ExperimentRow], started: datetime, complete: bool) -> None: ...

    def record_check(
        self, kind: str, result: str, error_type: str | None = None, complete_at: datetime | None = None
    ) -> None: ...

    def read_times(self) -> dict[str, datetime]:
        return {}

    def digests(self) -> dict[str, str]:
        return {}

    def prompts(self) -> list[dict]:
        return []

    def prompt_versions(self, name: str) -> list[dict]:
        return []

    def experiments(self) -> list[dict]:
        return []

    def state(self) -> dict[str, Any]:
        return {"checks": {}, "marks": []}
