"""Scorers and their versions: rows in ``scorer`` / ``scorer_version`` (revision 0013), files in the
ScorerStore (US3, ADR-030). What a file may say is ``scorer_format.py``; check and review ``scorer_review.py``.

Saving writes the file first, then the row. The file is created only when its number is free, which also
settles two people saving at once: the second one gets the next number. If the row cannot be written,
an unused file stays behind and that number is skipped; a recorded version always has its file. Reading
compares the file with the recorded SHA-256: a file changed behind the platform's back is never used.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from typing import Any, Callable

from ..exceptions import LighthouseError
from ..scorer_format import FORMAT_V1
from .scorer_store import ScorerFileExists, ScorerStore, scorer_key

KINDS = ("rubric", "judge")
DRAFT = "draft"  # then approved | rejected | retired (US4)
MAX_BYTES = 64 * 1024
_TRIES = 20  # numbers taken by unused files or by others saving at the same moment


class ScorerNotFound(LighthouseError):
    """No such scorer version in this organization and use case."""


class ScorerFileChanged(LighthouseError):
    """The file differs from what was saved."""


@dataclass(frozen=True)
class ScorerVersion:
    scorer_id: str
    version: int
    status: str
    storage_key: str
    sha256: str
    format_version: str
    author_principal_id: str | None = None
    ai_drafted: bool = False
    change_note: str | None = None
    created_at: Any = None
    check_status: str | None = None  # passed | failed | None: not checked (0014)
    check_summary: str | None = None
    check_model: str | None = None
    checked_at: Any = None
    decided_by: str | None = None
    decided_at: Any = None
    self_approved: bool | None = None
    decision_note: str | None = None
    mlflow_scorer_name: str | None = None
    mlflow_scorer_version: int | None = None


def version_dict(v: ScorerVersion) -> dict:
    """A version as the API shows it: no storage key or internal ID (shared by the API and the ``scorer.check`` job)."""
    return {k: value for k, value in asdict(v).items() if k not in ("storage_key", "scorer_id")}


class ScorerRepository:
    def __init__(
        self,
        store: ScorerStore,
        query: Callable[[str], list[dict]],
        execute: Callable[[str], Any],
        queries: Callable[[], Any],
        logger: logging.Logger,
    ):
        self._store, self._query, self._execute = store, query, execute
        self._queries, self._logger = queries, logger

    @staticmethod
    def scorer_id(org_id: str, use_case_id: str, name: str) -> str:
        """The natural key, so the primary key also keeps names unique per use case. ValueError for a
        name that could not be a file, before it reaches a query."""
        scorer_key(org_id, use_case_id, name, 1)
        return f"{org_id}/{use_case_id}/{name}"

    def list(self, org_id: str, use_case_id: str | None = None) -> list[dict]:
        """Scorers of one use case, or of the whole organization."""
        scorer_key(org_id, use_case_id or "any", "any", 1)  # the same check for the two identifiers
        return self._query(self._queries().scorers(org_id, use_case_id))

    def versions(self, org_id: str, use_case_id: str, name: str) -> list[ScorerVersion]:
        """Newest first; empty when there is no such scorer."""
        rows = self._query(self._queries().scorer_versions(self.scorer_id(org_id, use_case_id, name)))
        return [ScorerVersion(**{f.name: r.get(f.name) for f in fields(ScorerVersion)}) for r in rows]

    def update(
        self, org_id: str, use_case_id: str, name: str, version: int, status: str, changes: dict[str, Any]
    ) -> None:
        """Change a version that still has ``status`` (check result, decision, MLflow copy); never its file."""
        self._execute(
            self._queries().update_scorer_version(
                self.scorer_id(org_id, use_case_id, name), int(version), status, changes
            )
        )

    def save(
        self,
        org_id: str,
        use_case_id: str,
        name: str,
        kind: str,
        content: str,
        *,
        author_principal_id: str | None = None,
        ai_drafted: bool = False,
        change_note: str | None = None,
        format_version: str = FORMAT_V1,
    ) -> ScorerVersion:
        """The next version, as a draft."""
        data = content.encode("utf-8")
        if kind not in KINDS:
            raise ValueError(f"a scorer is one of {KINDS}")
        if not data.strip() or len(data) > MAX_BYTES:
            raise ValueError(f"a scorer file has 1 to {MAX_BYTES} bytes")
        scorer_id = self.scorer_id(org_id, use_case_id, name)
        existing = self._query(self._queries().scorer(scorer_id))
        if existing and existing[0]["kind"] != kind:
            raise ValueError(f"this scorer is a {existing[0]['kind']}; choose another name for a {kind}")
        version, key = self._write(org_id, use_case_id, name, data)
        now = datetime.now(timezone.utc)
        saved = ScorerVersion(
            scorer_id,
            version,
            DRAFT,
            key,
            hashlib.sha256(data).hexdigest(),
            format_version,
            author_principal_id,
            ai_drafted,
            change_note,
            now,
        )
        try:
            if not existing:
                self._execute(
                    self._queries().insert_row(
                        "scorer",
                        {
                            "scorer_id": scorer_id,
                            "org_id": org_id,
                            "use_case_id": use_case_id,
                            "name": name,
                            "kind": kind,
                            "owner_principal_id": author_principal_id,
                            "created_at": now,
                        },
                    )
                )
            self._execute(
                self._queries().insert_row(
                    "scorer_version", {**{k: v for k, v in saved.__dict__.items() if v is not None}, "org_id": org_id}
                )
            )
        except Exception as exc:
            self._logger.error(
                "scorer_version_not_recorded", extra={"error_type": type(exc).__name__, "reason": f"unused file {key}"}
            )
            raise
        self._logger.info("scorer_version_saved", extra={"reason": key})
        return saved

    def _write(self, org_id: str, use_case_id: str, name: str, data: bytes) -> tuple[int, str]:
        recorded = self.versions(org_id, use_case_id, name)
        first = recorded[0].version + 1 if recorded else 1
        for version in range(first, first + _TRIES):
            key = scorer_key(org_id, use_case_id, name, version)
            try:
                self._store.create(key, data)
                return version, key
            except ScorerFileExists:
                continue
        raise ScorerFileExists(f"no free version number from v{first}")

    def load(self, org_id: str, use_case_id: str, name: str, version: int) -> str:
        """The file's text, exactly as saved."""
        found = next((v for v in self.versions(org_id, use_case_id, name) if v.version == int(version)), None)
        if found is None:
            raise ScorerNotFound(f"{name} v{version}")
        data = self._store.read(found.storage_key)
        if hashlib.sha256(data).hexdigest() != found.sha256:
            raise ScorerFileChanged(found.storage_key)
        return data.decode("utf-8")
