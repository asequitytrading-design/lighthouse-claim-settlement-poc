"""The index in the operational Postgres (ops revision ops_0005, PF12): all its SQL is here.

Three rules the SQL keeps (ADR-063):

- **A row is replaced only by a read that started later** (``read_at`` is when the read started, by the database's
  clock): two readers at once end with the newer one, whichever writes last.
- **A prompt's rows change together:** the prompt row, its versions and the removal of versions MLflow no longer has go in
  one request (one implicit transaction), so a page never reads half a prompt.
- **A removal is remembered** (``index_state`` kind ``gone``, ``gone_experiment``: the name and the time): a read that started
  before it is refused, so an old read that is still on its way never brings a deleted prompt, version or experiment back;
  and a prompt's versions are written only when the prompt's own row accepted that read.
- **No prompt text:** a version row has no template column; ``variables`` are names.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Callable

from ..platform.dialect import PostgresDialect
from .port import ExperimentRow, PromptSnapshot

_D = PostgresDialect()


def _t(value: Any) -> str:
    return "NULL::text" if value is None else _D.string(str(value))


def _json(value: Any) -> str:
    return (
        "NULL::jsonb" if value is None else _D.string(json.dumps(value, sort_keys=True, ensure_ascii=False)) + "::jsonb"
    )


def _array(items) -> str:
    return "ARRAY[" + ", ".join(_t(i) for i in items) + "]::text[]"


def _ms(value: int | None) -> str:
    return "NULL::timestamptz" if value is None else f"to_timestamp({int(value)} / 1000.0)"


def _at(value: datetime) -> str:
    return _D.string(value.isoformat()) + "::timestamptz"


def _bool(value: bool) -> str:
    return "TRUE" if value else "FALSE"


class PostgresPromptIndex:
    enabled = True

    def __init__(self, query: Callable[[str], list[dict]], execute: Callable[[str], Any], schema: str):
        self._query, self._execute, self.s = query, execute, schema

    def now(self) -> datetime:
        return self._query("SELECT clock_timestamp() AS t")[0]["t"]

    # ------------------------------------------------------------------ marks
    def mark(self, name: str) -> None:
        self._execute(
            f"INSERT INTO {self.s}.index_state (kind, key, marked_at) VALUES ('mark', {_t(name)}, clock_timestamp()) "
            "ON CONFLICT (kind, key) DO UPDATE SET marked_at = clock_timestamp()"
        )

    def clear_mark(self, name: str, started: datetime) -> None:
        self._execute(
            f"DELETE FROM {self.s}.index_state WHERE kind = 'mark' AND key = {_t(name)} AND marked_at <= {_at(started)}"
        )

    def marks(self) -> dict[str, datetime]:
        return {
            r["key"]: r["marked_at"]
            for r in self._query(f"SELECT key, marked_at FROM {self.s}.index_state WHERE kind = 'mark'")
        }

    # ------------------------------------------------------------------ the pass of a check
    def pass_started(self) -> datetime | None:
        rows = self._query(f"SELECT marked_at FROM {self.s}.index_state WHERE kind = 'pass' AND key = 'prompts'")
        return rows[0]["marked_at"] if rows else None

    def start_pass(self, started: datetime) -> None:
        self._execute(
            f"INSERT INTO {self.s}.index_state (kind, key, marked_at) VALUES ('pass', 'prompts', {_at(started)}) "
            "ON CONFLICT (kind, key) DO UPDATE SET marked_at = EXCLUDED.marked_at"
        )

    def end_pass(self) -> None:
        self._execute(f"DELETE FROM {self.s}.index_state WHERE kind = 'pass' AND key = 'prompts'")

    # ------------------------------------------------------------------ writes
    def replace_prompt(self, snapshot: PromptSnapshot, started: datetime) -> None:
        name, summary, at, s = snapshot.name, snapshot.summary, _at(started), self.s
        accepted = f"EXISTS (SELECT 1 FROM {s}.prompt_index WHERE name = {_t(name)} AND read_at = {at})"
        statements = [
            # refused when this prompt was removed after the read started, or a later read wrote it
            f"INSERT INTO {s}.prompt_index (name, short_name, tags, created_by, versions, latest_version, "
            "published_version, updated_at, retired, digest, read_at) "
            f"SELECT {_t(name)}, {_t(summary['short_name'])}, {_json(snapshot.tags)}, {_t(summary.get('created_by'))}, "
            f"{int(summary['versions'])}, {_t(summary['latest_version'])}, {_t(summary['published_version'])}, "
            f"{_ms(summary['updated_ms'])}, {_bool(summary['retired'])}, {_t(snapshot.digest)}, {at} "
            f"WHERE NOT EXISTS (SELECT 1 FROM {s}.index_state g WHERE g.kind = 'gone' AND g.key = {_t(name)} "
            f"AND g.marked_at > {at}) "
            "ON CONFLICT (name) DO UPDATE SET short_name = EXCLUDED.short_name, tags = EXCLUDED.tags, "
            "created_by = EXCLUDED.created_by, versions = EXCLUDED.versions, latest_version = EXCLUDED.latest_version, "
            "published_version = EXCLUDED.published_version, updated_at = EXCLUDED.updated_at, "
            "retired = EXCLUDED.retired, digest = EXCLUDED.digest, read_at = EXCLUDED.read_at "
            f"WHERE {s}.prompt_index.read_at <= EXCLUDED.read_at"
        ]
        if snapshot.versions:
            values = ", ".join(
                f"({_t(name)}, {_t(v['version'])}, {_t(v['status'])}, {_array(v['aliases'])}, {_json(v['tags'])}, "
                f"{_t(v['commit_message'])}, {_t((v['tags'] or {}).get('lighthouse_registered_by'))}, {_json(v['review'])}, "
                f"{_json(v['retired'])}, {_array(v['variables'])}, {_bool(v['is_chat'])}, {_ms(v['created_ms'])}, {at})"
                for v in snapshot.versions
            )
            statements.append(  # only when the prompt row took this read: an older read never brings a version back
                f"INSERT INTO {s}.prompt_version_index (name, version, status, aliases, tags, change_note, author, "
                f"review, retired, variables, is_chat, created_at, read_at) SELECT * FROM (VALUES {values}) AS v "
                "(name, version, status, aliases, tags, change_note, author, review, retired, variables, is_chat, "
                f"created_at, read_at) WHERE {accepted} "
                "ON CONFLICT (name, version) DO UPDATE SET status = EXCLUDED.status, aliases = EXCLUDED.aliases, "
                "tags = EXCLUDED.tags, change_note = EXCLUDED.change_note, author = EXCLUDED.author, "
                "review = EXCLUDED.review, retired = EXCLUDED.retired, variables = EXCLUDED.variables, "
                "is_chat = EXCLUDED.is_chat, created_at = EXCLUDED.created_at, read_at = EXCLUDED.read_at "
                f"WHERE {s}.prompt_version_index.read_at <= EXCLUDED.read_at"
            )
        keep = _array(v["version"] for v in snapshot.versions)
        statements.append(
            f"DELETE FROM {s}.prompt_version_index WHERE name = {_t(name)} AND read_at <= {at} "
            f"AND version <> ALL ({keep}) AND {accepted}"
        )
        statements.append(  # the prompt exists again: an older removal no longer matters
            f"DELETE FROM {s}.index_state WHERE kind = 'gone' AND key = {_t(name)} AND marked_at <= {at} AND {accepted}"
        )
        self._execute(";\n".join(statements))

    def remove_prompt(self, name: str, started: datetime) -> None:
        at, s = _at(started), self.s
        self._execute(
            f"DELETE FROM {s}.prompt_version_index WHERE name = {_t(name)} AND read_at <= {at};\n"
            f"DELETE FROM {s}.prompt_index WHERE name = {_t(name)} AND read_at <= {at};\n"
            f"INSERT INTO {s}.index_state (kind, key, marked_at) VALUES ('gone', {_t(name)}, {at}) "
            f"ON CONFLICT (kind, key) DO UPDATE SET marked_at = GREATEST({s}.index_state.marked_at, EXCLUDED.marked_at);\n"
            f"DELETE FROM {s}.index_state WHERE kind IN ('gone', 'gone_experiment') AND marked_at < {at} - interval '1 day'"
        )

    def replace_experiments(self, rows: list[ExperimentRow], started: datetime, complete: bool) -> None:
        at, s, statements = _at(started), self.s, []
        if rows:
            values = ", ".join(
                f"({_t(r.experiment_id)}, {_t(r.name)}, {_json(r.tags)}, {_ms(r.updated_ms)}, {at})" for r in rows
            )
            statements.append(
                f"INSERT INTO {s}.experiment_index (experiment_id, name, tags, updated_at, read_at) "
                f"SELECT * FROM (VALUES {values}) AS v (experiment_id, name, tags, updated_at, read_at) "
                f"WHERE NOT EXISTS (SELECT 1 FROM {s}.index_state g WHERE g.kind = 'gone_experiment' "
                f"AND g.key = v.experiment_id AND g.marked_at > {at}) "
                "ON CONFLICT (experiment_id) DO UPDATE SET name = EXCLUDED.name, tags = EXCLUDED.tags, "
                f"updated_at = EXCLUDED.updated_at, read_at = EXCLUDED.read_at "
                f"WHERE {s}.experiment_index.read_at <= EXCLUDED.read_at"
            )
            statements.append(
                f"DELETE FROM {s}.index_state g USING {s}.experiment_index e WHERE g.kind = 'gone_experiment' "
                f"AND g.key = e.experiment_id AND g.marked_at <= {at} AND e.read_at = {at}"
            )
        if complete:
            keep = _array(r.experiment_id for r in rows)
            gone = f"read_at <= {at} AND experiment_id <> ALL ({keep})"
            statements.append(
                f"INSERT INTO {s}.index_state (kind, key, marked_at) SELECT 'gone_experiment', experiment_id, {at} "
                f"FROM {s}.experiment_index WHERE {gone} "
                f"ON CONFLICT (kind, key) DO UPDATE SET marked_at = GREATEST({s}.index_state.marked_at, EXCLUDED.marked_at)"
            )
            statements.append(f"DELETE FROM {s}.experiment_index WHERE {gone}")
        if statements:
            self._execute(";\n".join(statements))

    def record_check(
        self, kind: str, result: str, error_type: str | None = None, complete_at: datetime | None = None
    ) -> None:
        """``checked_at`` is the start of the last *complete* pass and moves only with ``complete_at``: a failure, a round
        outside a pass or one that did not finish keeps it and says what happened since."""
        moved = complete_at is not None
        self._execute(
            f"INSERT INTO {self.s}.index_state (kind, key, checked_at, result, error_type) VALUES "
            f"({_t(kind)}, '', {_at(complete_at) if moved else 'NULL'}, {_t(result)}, {_t(error_type)}) "
            "ON CONFLICT (kind, key) DO UPDATE SET result = EXCLUDED.result, error_type = EXCLUDED.error_type, "
            f"checked_at = {'EXCLUDED.checked_at' if moved else self.s + '.index_state.checked_at'}"
        )

    # ------------------------------------------------------------------ reads
    def read_times(self) -> dict[str, datetime]:
        return {r["name"]: r["read_at"] for r in self._query(f"SELECT name, read_at FROM {self.s}.prompt_index")}

    def digests(self) -> dict[str, str]:
        return {r["name"]: r["digest"] for r in self._query(f"SELECT name, digest FROM {self.s}.prompt_index")}

    def prompts(self) -> list[dict]:
        """The rows ``prompt_summary`` gives for the same MLflow content, newest change first is the page's choice."""
        ms = "(EXTRACT(EPOCH FROM {c}) * 1000)::bigint"
        rows = self._query(
            f"SELECT p.name, p.short_name, p.tags, p.created_by, p.versions, p.latest_version, p.published_version, "
            f"p.retired, {ms.format(c='p.updated_at')} AS updated_ms, p.read_at, "
            f"COALESCE((SELECT array_agg(v.version ORDER BY length(v.version) DESC, v.version DESC) "
            f"FROM {self.s}.prompt_version_index v WHERE v.name = p.name AND v.status IN ('published', 'approved')), '{{}}') "
            "AS approved_versions, "
            f"COALESCE((SELECT array_agg(v.version ORDER BY length(v.version) DESC, v.version DESC) "
            f"FROM {self.s}.prompt_version_index v WHERE v.name = p.name AND v.status = 'pending review'), '{{}}') "
            "AS pending_versions, "
            f"(SELECT v.retired FROM {self.s}.prompt_version_index v WHERE v.name = p.name AND v.version = p.latest_version) "
            "AS latest_retired "
            f"FROM {self.s}.prompt_index p ORDER BY p.name"
        )
        for row in rows:
            row["retired_info"] = row.pop("latest_retired") if row["retired"] else None
            row["approved_versions"], row["pending_versions"] = (
                list(row["approved_versions"]),
                list(row["pending_versions"]),
            )
        return rows

    def prompt_versions(self, name: str) -> list[dict]:
        return self._query(
            "SELECT version, status, aliases, tags, change_note, author, review, retired, variables, is_chat, "
            f"(EXTRACT(EPOCH FROM created_at) * 1000)::bigint AS created_ms, read_at FROM {self.s}.prompt_version_index "
            f"WHERE name = {_t(name)} ORDER BY length(version) DESC, version DESC"
        )

    def experiments(self) -> list[dict]:
        return self._query(
            "SELECT experiment_id, name, tags, (EXTRACT(EPOCH FROM updated_at) * 1000)::bigint AS updated_ms, read_at "
            f"FROM {self.s}.experiment_index ORDER BY name"
        )

    def state(self) -> dict[str, Any]:
        checks, marks = {}, []
        for r in self._query(f"SELECT kind, key, checked_at, result, error_type, marked_at FROM {self.s}.index_state"):
            if r["kind"] == "mark":
                marks.append(r["key"])
            elif r["kind"] in ("prompts", "experiments"):  # not the passes and the remembered removals
                checks[r["kind"]] = {
                    "checked_at": r["checked_at"],
                    "result": r["result"],
                    "error_type": r["error_type"],
                }
        return {"checks": checks, "marks": sorted(marks)}
