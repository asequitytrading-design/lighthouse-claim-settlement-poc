"""Prompt Registry service (core; the API and the CLI use it): list, inspect, review, approve/reject and publish prompts.

Mirrors the MLflow Prompt Registry view (prompts, versions, aliases, template, tags) and adds
the Lighthouse review gate (ADR-009) so the UI drives the same flow as ``lighthouse promote``:

  review   evidence checks of one version against one ``lighthouse eval`` run (nothing written)
  decide   approval or rejection record bound to that run; approval may publish at once
  publish  move ``@champion`` to a version whose latest decision is an approval

Version status shown in the UI:
  published       ``@champion`` points at it (what the copilot, try and the Playground load)
  approved        latest decision is an approval, not (or no longer) published
  rejected        latest decision is a rejection
  pending review  no decision yet

The Playground lists published prompts only: per prompt, the ``@champion`` version (one
version per prompt, the one currently released). Decisions are prompt release evidence,
never claim decisions.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import asdict
from typing import Any, Callable

from .access.sod import AUTHOR_TAG
from .approval import APPROVE, PUBLISHED_ALIAS, REJECT, RETIRED_TAG, TAG, ApprovalService, record_decision
from .config import Profile
from .exceptions import ConfigurationError, PromptRegistryError, PromptRetireRefused, PromptVersionNotFound
from .model_names import current_model_name
from .release import ReleaseDecisionService
from .prompts import PromptResolver, ResolvedPrompt, chat_template, from_prompt_version

PUBLISHED, APPROVED, REJECTED, PENDING, RETIRED = "published", "approved", "rejected", "pending review", "retired"
DELETED_TAG = "lighthouse_deleted_v"  # prompt tag per deleted version: who and when (the history stays)


def _record(value: str | None) -> dict | None:
    """A {by, at} tag value (retired, deleted); a value that is not JSON still counts as set."""
    if value is None:
        return None
    try:
        record = json.loads(value)
    except ValueError:
        return {"by": None, "at": None}
    return record if isinstance(record, dict) else {"by": None, "at": None}


def _millis(timestamp) -> int | None:
    """Epoch milliseconds (MLflow server) or protobuf Timestamp (Unity Catalog) -> ms."""
    if timestamp in (None, 0):
        return None
    if hasattr(timestamp, "seconds"):
        return int(timestamp.seconds * 1000 + getattr(timestamp, "nanos", 0) / 1e6) or None
    return int(timestamp)


def short_name(name: str) -> str:
    return name.rsplit(".", 1)[-1]


PROMPT_READS = 4  # prompts read at the same time for a list


class PromptRegistryService:
    """Registry reads are cached briefly (each version needs its own lookup on Unity Catalog);
    every write invalidates the cache."""

    def __init__(
        self,
        profile: Profile,
        logger: logging.Logger,
        registry=None,
        client=None,
        approvals: Callable[[Callable[[], str]], ApprovalService] | None = None,
        eval_runs: Callable[[str, str | None], list[dict]] | None = None,
        recorder: Callable[..., dict] | None = None,
        ttl: float = 300.0,
        evidence: Callable[[Any], str | None] | None = None,
        eval_configs: Callable[[], Any] = lambda: None,
        registered: Callable[[str], Any] = lambda name: None,
    ):
        self.profile, self.logger = profile, logger
        self._registered = registered  # shows a new prompt in its use case's experiment (X-20)
        self._eval_configs = eval_configs  # for evidence from a run of a configuration (US5)
        if registry is None:
            from .prompt_registry import MLflowPromptRegistry

            registry = MLflowPromptRegistry(logger)
        self.registry = registry
        self._client = client
        self._approvals = approvals
        self._eval_runs = eval_runs or (lambda name, version: [])
        self._recorder = recorder or record_decision
        self._ttl, self._cache = ttl, {}
        self._refresh_lock, self._refreshing, self._generation = threading.Lock(), False, 0
        self._evidence = evidence  # enqueues an approval's evidence as a job (Q10); None: recorded inline
        self.last_recording: dict = {}

    # ------------------------------------------------------------ clients
    @property
    def client(self):
        if self._client is None:
            import mlflow

            self._client = mlflow.MlflowClient()
        return self._client

    def approval_service(self, user: Callable[[], str] | None = None) -> ApprovalService:
        if self._approvals is not None:
            return self._approvals(user)
        return ApprovalService(self.logger, self.registry, self.client, user=user)

    def _cached(self, key: str, fn: Callable[[], Any]) -> Any:
        hit = self._cache.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        generation = self._generation
        value = fn()
        with self._refresh_lock:
            if generation == self._generation:  # something changed while it was read: answer it, do not keep it
                self._cache[key] = (time.monotonic() + self._ttl, value)
        return value

    def invalidate(self, name: str | None = None) -> None:
        """Drop what a change made old: everything, or only the changed prompt and the list it is part of."""
        with self._refresh_lock:
            self._generation += 1
            if name is None:
                self._cache.clear()
                return
            for key in (f"versions:{name}", f"deleted:{name}", "prompts"):
                self._cache.pop(key, None)

    # ------------------------------------------------------------ reads
    def prompt_names(self) -> list[str]:
        """Prompts in the profile's registry location (UC: the prompt's catalog.schema),
        always including the profile's own prompt."""
        names: list[str] = []
        configured = self.profile.prompt_name
        parts = (configured or "").split(".")
        uc = len(parts) == 3 and (self.profile.registry_uri or "").startswith("databricks-uc")
        filter_string = f"catalog = '{parts[0]}' AND schema = '{parts[1]}'" if uc else None
        try:
            token = None
            while True:
                page = self.client.search_prompts(filter_string=filter_string, page_token=token)
                names += [p.name for p in page]
                token = getattr(page, "token", None)
                if not token:
                    break
        except Exception as exc:  # listing is a convenience; the profile prompt still shows
            self.logger.warning("prompt_search_failed", extra={"error_type": type(exc).__name__})
        if configured and configured not in names:
            names.insert(0, configured)
        return sorted(set(names), key=lambda n: (n != configured, n))

    def champion(self, name: str) -> str | None:
        try:
            return str(self.registry.load_alias(name, PUBLISHED_ALIAS).version)
        except PromptRegistryError:
            return None

    def versions(self, name: str) -> list[dict]:
        return self._cached(f"versions:{name}", lambda: self._versions(name))

    def _versions(self, name: str) -> list[dict]:
        found = self.registry.versions(name)
        champion = next((str(v.version) for v in found if PUBLISHED_ALIAS in (getattr(v, "aliases", None) or [])), None)
        if champion is None:  # not published, or a registry whose list carries no aliases
            champion = self.champion(name) if found and not getattr(self.registry, "lists_aliases", False) else None
        rows = []
        for v in found:
            version = str(v.version)
            tags = dict(getattr(v, "tags", None) or {})
            review = {k[len(TAG) :]: val for k, val in tags.items() if k.startswith(TAG)}
            decision = review.get("decision")
            retired = _record(tags.get(RETIRED_TAG))
            status = (
                RETIRED
                if retired is not None
                else PUBLISHED
                if version == champion
                else APPROVED
                if decision == APPROVE
                else REJECTED
                if decision == REJECT
                else PENDING
            )
            aliases = set(getattr(v, "aliases", None) or []) | ({PUBLISHED_ALIAS} if version == champion else set())
            resolved = from_prompt_version(v, name, version)
            rows.append(
                {
                    "version": version,
                    "status": status,
                    "aliases": sorted(aliases),
                    "created_ms": _millis(getattr(v, "creation_timestamp", None)),
                    "commit_message": getattr(v, "commit_message", None),
                    "template": resolved.text,
                    "is_chat": resolved.is_chat,
                    "variables": sorted(resolved.variables),
                    "tags": {k: val for k, val in tags.items() if not k.startswith(("mlflow.", TAG))},
                    "review": review or None,
                    "retired": retired,
                }
            )
        if rows:
            rows[0]["latest"] = True
        return rows

    def list_prompts(self) -> list[dict]:
        """An expired list is shown once more while it is read again in the background (X-111). After a change
        there is no old list to show (``invalidate`` dropped it), so what a person just did is always there."""
        hit = self._cache.get("prompts")
        if hit is None:
            return self._cached("prompts", self._list_prompts)
        if hit[0] <= time.monotonic():
            self._refresh_list()
        return hit[1]

    def _refresh_list(self) -> None:
        with self._refresh_lock:
            if self._refreshing:
                return
            self._refreshing, generation = True, self._generation

        def refresh() -> None:
            try:
                listed = self._list_prompts()
                with self._refresh_lock:
                    if generation == self._generation:  # nothing changed while it was read
                        self._cache["prompts"] = (time.monotonic() + self._ttl, listed)
            except Exception as exc:  # the old list stays; the next request tries again
                self.logger.warning("background_refresh_failed", extra={"error_type": type(exc).__name__})
            finally:
                self._refreshing = False

        threading.Thread(target=refresh, name="prompt-list-refresh", daemon=True).start()

    def _list_prompts(self) -> list[dict]:
        listed = []
        for name, versions, error in self._versions_of(self.prompt_names()):
            if error is not None:
                listed.append({"name": name, "short_name": short_name(name), "error": error})
                continue
            published = next((v for v in versions if v["status"] == PUBLISHED), None)
            approved = [v["version"] for v in versions if v["status"] in (PUBLISHED, APPROVED)]
            listed.append(
                {
                    "name": name,
                    "short_name": short_name(name),
                    "versions": len(versions),
                    "latest_version": versions[0]["version"] if versions else None,
                    "updated_ms": versions[0]["created_ms"] if versions else None,
                    "published_version": published["version"] if published else None,
                    "approved_versions": approved,
                    "pending_versions": [v["version"] for v in versions if v["status"] == PENDING],
                    "retired": bool(versions) and all(v["status"] == RETIRED for v in versions),
                    "retired_info": versions[0]["retired"]
                    if versions and all(v["status"] == RETIRED for v in versions)
                    else None,
                    "configured": name == self.profile.prompt_name,
                }
            )
        return listed

    def _versions_of(self, names: list[str]) -> list[tuple[str, list[dict], str | None]]:
        """``(name, versions, error)`` of each prompt, a few prompts read at a time."""

        def read(name: str) -> tuple[str, list[dict], str | None]:
            try:
                return name, self.versions(name), None
            except PromptRegistryError as exc:
                return name, [], str(exc)

        if len(names) < 2:
            return [read(name) for name in names]
        with ThreadPoolExecutor(max_workers=PROMPT_READS) as pool:
            # each thread keeps the request's context: its trace and its timing
            return [done.result() for done in [pool.submit(copy_context().run, read, name) for name in names]]

    def review_queue(self, recent: int = 20) -> dict:
        """Review & publish page (spec-workspace-v2 A3): across every prompt, the versions waiting
        for a decision (oldest first) with their latest evaluation run as evidence, the approved
        versions not yet published, and the most recent decisions. A prompt whose versions cannot
        be read, or whose evaluation records are unavailable, is reported instead of hidden."""
        pending, approved, decided, unavailable = [], [], [], []
        for name in self.prompt_names():
            try:
                versions = self.versions(name)
            except PromptRegistryError as exc:
                unavailable.append({"name": name, "short_name": short_name(name), "detail": str(exc)})
                continue
            open_versions = [v for v in versions if v["status"] in (PENDING, APPROVED)]
            runs: list[dict] = []
            evidence_error = None
            if open_versions:
                try:
                    runs = self._eval_runs(name, None)
                except Exception as exc:  # platform store behind or unreachable: show the queue without evidence
                    self.logger.warning(
                        "review_queue_eval_runs_unavailable",
                        extra={"prompt_name": name, "error_type": type(exc).__name__},
                    )
                    evidence_error = "Evaluation records are unavailable right now."
            for v in versions:
                entry = {
                    "name": name,
                    "short_name": short_name(name),
                    "version": v["version"],
                    "status": v["status"],
                    "created_ms": v["created_ms"],
                    "commit_message": v["commit_message"],
                    "review": v["review"],
                    "author_principal_id": (v.get("tags") or {}).get(AUTHOR_TAG),
                }
                if v["status"] in (PENDING, APPROVED):
                    mine = [r for r in runs if str(r.get("prompt_version")) == v["version"]]
                    bound = (v["review"] or {}).get("run_id")
                    evidence = next((r for r in mine if r.get("run_id") == bound), None) or (mine[0] if mine else None)
                    entry.update(evidence=evidence, runs=len(mine), evidence_error=evidence_error)
                    (pending if v["status"] == PENDING else approved).append(entry)
                elif (v["review"] or {}).get("decided_at"):
                    decided.append(entry)
        by_age = lambda e: (e["created_ms"] is None, e["created_ms"] or 0)
        pending.sort(key=by_age)
        approved.sort(key=by_age)
        decided.sort(key=lambda e: str((e["review"] or {}).get("decided_at") or ""), reverse=True)
        return {"pending": pending, "approved": approved, "decided": decided[:recent], "unavailable": unavailable}

    def version_detail(self, name: str, version: str) -> dict:
        found = next((v for v in self.versions(name) if v["version"] == str(version)), None)
        if found is None:
            raise ConfigurationError(f"{name} has no version {version}")
        return {**found, "name": name, "eval_runs": self._eval_runs(name, str(version))}

    def published_prompts(self) -> list[dict]:
        """Playground choices: one entry per prompt, its published (@champion) version."""
        items = []
        for prompt in self.list_prompts():
            version = prompt.get("published_version")
            if not version:
                continue
            detail = next(v for v in self.versions(prompt["name"]) if v["version"] == version)
            items.append(
                {
                    "name": prompt["name"],
                    "short_name": prompt["short_name"],
                    "version": version,
                    "commit_message": detail["commit_message"],
                    "variables": detail["variables"],
                    "is_chat": detail["is_chat"],
                    "approved_by": (detail["review"] or {}).get("reviewer"),
                }
            )
        return items

    def development_prompts(self) -> list[dict]:
        """Playground choices for authors: registered versions that are not published (pending
        review, approved but not published). Rejected versions are left out."""
        items = []
        for prompt in self.list_prompts():
            for v in self.versions(prompt["name"]) if not prompt.get("error") else []:
                if v["status"] in (PENDING, APPROVED):
                    items.append(
                        {
                            "name": prompt["name"],
                            "short_name": prompt["short_name"],
                            "version": v["version"],
                            "status": v["status"],
                            "commit_message": v["commit_message"],
                            "variables": v["variables"],
                            "is_chat": v["is_chat"],
                            "latest": bool(v.get("latest")),
                        }
                    )
        return items

    def create_prompt(
        self,
        short: str,
        template: str,
        change_note: str,
        user: str | None = None,
        author_principal: str | None = None,
        chat: bool = False,
    ) -> dict:
        """First version of a new prompt for a use case (an evaluation spec without a prompt yet).
        The name is qualified like the profile's prompt (catalog.schema.<spec prompt_name>), so
        `lighthouse eval` finds its spec."""
        from .prompts import qualify_prompt_name

        name = qualify_prompt_name(self.profile.prompt_name, short)
        if self.prompt_exists(name):
            raise ConfigurationError(f"{name} already exists; create a new version of it instead")
        result = self.register(name, template, change_note, None, user, author_principal, chat)
        self.logger.info(
            "prompt_created_from_app",
            extra={"prompt_name": name, "kpi_name": "prompts_created_from_app", "kpi_value": 1},
        )
        return result

    def published_template(self, name: str) -> tuple[str, Any]:
        """(version, template) of ``name@champion``; fails closed when unset (ADR-010)."""
        prompt = PromptResolver(self.registry, name).resolve(f"@{PUBLISHED_ALIAS}")
        return prompt.label, prompt

    # ------------------------------------------------------------ new versions
    def register(
        self,
        name: str,
        template: str,
        change_note: str,
        base_version: str | None = None,
        user: str | None = None,
        author_principal: str | None = None,
        chat: bool = False,
    ) -> dict:
        """Register edited text as the next version (immutable). Refuses empty text, a missing
        change note and text identical to an existing version (that version can be evaluated
        as it is). A version made from a chat prompt stays one: its text is the JSON list of messages."""
        template = (template or "").replace("\r\n", "\n")
        if not template.strip():
            raise ConfigurationError("The template is empty")
        if len((change_note or "").strip()) < 5:
            raise ConfigurationError("Describe the change (at least 5 characters); it is the version's commit message")
        if len(template) > 50000:
            raise ConfigurationError("The template is longer than 50,000 characters")
        existing = self.versions(name) if self.prompt_exists(name) else []
        if existing and all(v["status"] == RETIRED for v in existing):
            raise ConfigurationError(
                f"{short_name(name)} is retired, and retired prompts stay retired; create a new prompt instead"
            )
        base = next((v for v in existing if v["version"] == str(base_version)), existing[0] if existing else {})
        content: str | list = template
        if chat or base.get("is_chat"):
            content = chat_template(template, "This prompt is a list of chat messages. Its text")
            template = ResolvedPrompt(name, "", content, "registry", "").text  # written the one way, to compare
        same = next((v for v in existing if v["template"] == template), None)
        if same:
            raise ConfigurationError(
                f"The text is identical to version {same['version']}; evaluate that version instead"
            )
        tags = {"lighthouse_source": "demo-app"}
        if base_version:
            tags["lighthouse_base_version"] = str(base_version)
        if user:
            tags["lighthouse_registered_by"] = user[:200]
        from .access.sod import author_tags

        tags.update(author_tags(author_principal))  # separation of duties (ADR-028, AC8)
        ref = self.registry.register(name, content, change_note.strip(), tags)
        self.invalidate(name)
        self._registered(name)
        self.logger.info(
            "prompt_registered_from_app",
            extra={
                "prompt_name": name,
                "prompt_version": ref.version,
                "base_version": base_version,
                "kpi_name": "prompt_versions_registered_from_app",
                "kpi_value": 1,
            },
        )
        return {"name": name, "version": ref.version, "uri": ref.uri, "base_version": base_version}

    # ------------------------------------------------------------ retire versions or the whole prompt (ADR-037)
    def deleted_versions(self, name: str) -> list[dict]:
        """Versions deleted from the app before prompts were retired instead (ADR-034), newest first: {version, by, at}.
        Their evaluation runs, release decisions and usage rows stay as history; pages mark them as deleted."""

        def read() -> list[dict]:
            tags = self.registry.prompt_tags(name) if hasattr(self.registry, "prompt_tags") else {}
            found = []
            for key, value in tags.items():
                if not key.startswith(DELETED_TAG):
                    continue
                try:
                    record = json.loads(value)
                except ValueError:
                    record = {}
                found.append({"version": key[len(DELETED_TAG) :], "by": record.get("by"), "at": record.get("at")})
            return sorted(found, key=lambda d: int(d["version"]) if d["version"].isdigit() else 0, reverse=True)

        return self._cached(f"deleted:{name}", read)

    @staticmethod
    def _refuse(what: str, reasons: list[str], steps: list[str]) -> None:
        if reasons:
            raise PromptRetireRefused(
                f"{what} not retired because {'; '.join(reasons)}. Nothing was changed. Please {', and '.join(steps)}.",
                reasons,
                steps,
            )

    def _mark_retired(self, name: str, versions: list[str], user: str | None) -> None:
        record = json.dumps(
            {"by": (user or "")[:200] or None, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        )
        for version in versions:
            self.client.set_prompt_version_tag(name, version, RETIRED_TAG, record)

    def retire_versions(
        self,
        name: str,
        versions: list[str],
        user: str | None = None,
        pinned_by: Callable[[str, str], list[str]] = lambda name, version: [],
        running: Callable[[str, str], bool] = lambda name, version: False,
        agents_using: Callable[[str], list[str]] = lambda name: [],
        check: bool = False,
    ) -> dict:
        """Retire some of a prompt's versions, all or none (ADR-037): they stay in the registry with status retired
        and are never offered again. Refused (``PromptRetireRefused``, nothing changed) for a version already retired,
        one a saved configuration pins, one with an evaluation queued or running, and the published version while an
        agent runs the prompt. Retiring the published version otherwise unpublishes the prompt (its alias goes).
        Every remaining version at once is ``retire_prompt``. ``check``: only whether it would be refused."""
        wanted = list(dict.fromkeys(str(v) for v in versions))
        rows = self._versions(name)  # fresh: never decide on a cached list
        by_number = {r["version"]: r for r in rows}
        missing = [v for v in wanted if v not in by_number]
        if not wanted or missing:
            raise PromptVersionNotFound(f"{name} has no version {', '.join(missing) or '(none chosen)'}")
        short = name.rsplit(".", 1)[-1]
        label = (
            f"Version {wanted[0]} of {short} was"
            if len(wanted) == 1
            else f"Versions {', '.join(wanted)} of {short} were"
        )
        active = [r["version"] for r in rows if r["status"] != RETIRED]
        if active and set(active) <= set(wanted):
            self._refuse(
                label, ["that would be every remaining version of the prompt"], ["retire the whole prompt instead"]
            )
        reasons, steps = [], []
        done = [v for v in wanted if by_number[v]["status"] == RETIRED]
        if done:
            reasons.append(f"version {', '.join(done)} {'is' if len(done) == 1 else 'are'} already retired")
            steps.append("choose versions that are not retired")
        published = [v for v in wanted if by_number[v]["aliases"]]
        agents = agents_using(name) if published else []
        if agents:
            reasons.append(
                f"version {', '.join(published)} is published and the agent{'' if len(agents) == 1 else 's'} "
                f"{', '.join(agents)} run{'s' if len(agents) == 1 else ''} it"
            )
            steps.append(
                "retire that agent or move it to another prompt first (Agent Registry), or publish another version"
            )
        pinned = {v: pinned_by(name, v) for v in wanted}
        if any(pinned.values()):
            reasons.append(
                "; ".join(f"saved configurations use version {v} ({', '.join(c)})" for v, c in pinned.items() if c)
            )
            steps.append("archive those configurations first")
        busy = [v for v in wanted if running(name, v)]
        if busy:
            reasons.append(f"an evaluation of version {', '.join(busy)} is queued or running")
            steps.append("wait for it to finish or cancel it")
        if reasons and not check:
            self.logger.info("prompt_version_retire_refused", extra={"prompt_name": name, "reasons": len(reasons)})
        self._refuse(label, reasons, steps)
        if check:
            return {"name": name, "versions": wanted, "unpublished": bool(published)}
        try:
            for version in published:  # retired is never published
                for alias in by_number[version]["aliases"]:
                    self.registry.delete_alias(name, alias)
            self._mark_retired(name, wanted, user)
        finally:
            self.invalidate(name)  # also after a partial failure: show what is left
        for version in wanted:
            self.logger.info(
                "prompt_version_retired_from_app",
                extra={
                    "prompt_name": name,
                    "prompt_version": version,
                    "status": by_number[version]["status"],
                    "kpi_name": "prompt_versions_retired_from_app",
                    "kpi_value": 1,
                },
            )
        return {"name": name, "versions": wanted, "retired": True, "unpublished": bool(published)}

    def retire_prompt(
        self,
        name: str,
        user: str | None = None,
        protected: Callable[[str], str | None] = lambda name: None,
        agents_using: Callable[[str], list[str]] = lambda name: [],
        configs_using: Callable[[str], list[str]] = lambda name: [],
        running: Callable[[str], bool] = lambda name: False,
        check: bool = False,
    ) -> dict:
        """Retire the whole prompt, also its only or published version (ADR-037): every version gets status retired,
        its aliases go (so it is no longer published) and nothing is deleted. Refused (nothing changed) when it is
        retired already, the app itself needs it (``protected`` says why), an agent runs it, a saved configuration uses
        it or an evaluation of it is queued or running. The caller records the retirement in the prompt's main row.
        ``check``: only whether it would be refused."""
        rows = self._versions(name)
        if not rows:
            raise PromptVersionNotFound(f"{name} has no versions")
        reasons, steps = [], []
        if all(r["status"] == RETIRED for r in rows):
            reasons.append("it is already retired")
            steps.append("leave it; retired prompts stay retired")
        why = protected(name)
        if why:
            reasons.append(why)
            steps.append("keep it; retire single versions instead")
        agents = agents_using(name)
        if agents:
            one = len(agents) == 1
            reasons.append(f"it is attached to the agent{'' if one else 's'} {', '.join(agents)}")
            steps.append(
                f"retire {'that agent' if one else 'those agents'} or move {'it' if one else 'them'} to another "
                "prompt first (Agent Registry → the agent → Retire, or Edit → choose another prompt); only then "
                "can the prompt be retired"
            )
        configs = configs_using(name)
        if configs:
            reasons.append(f"saved configurations use it ({', '.join(configs)})")
            steps.append("archive those configurations first")
        if running(name):
            reasons.append("an evaluation of it is queued or running")
            steps.append("wait for it to finish or cancel it")
        if reasons and not check:
            self.logger.info("prompt_retire_refused", extra={"prompt_name": name, "reasons": len(reasons)})
        self._refuse(f"The prompt {name.rsplit('.', 1)[-1]} was", reasons, steps)
        if check:
            return {
                "name": name,
                "versions": [r["version"] for r in rows if r["status"] != RETIRED],
                "unpublished": any(r["aliases"] for r in rows),
            }
        try:
            for alias in sorted({a for r in rows for a in r["aliases"]}):
                self.registry.delete_alias(name, alias)
            self._mark_retired(name, [r["version"] for r in rows if r["status"] != RETIRED], user)
        finally:
            self.invalidate(name)
        self.logger.info(
            "prompt_retired_from_app",
            extra={"prompt_name": name, "versions": len(rows), "kpi_name": "prompts_retired_from_app", "kpi_value": 1},
        )
        return {
            "name": name,
            "versions": [r["version"] for r in rows],
            "retired": True,
            "by": (user or "")[:200] or None,
        }

    def created_by(self, name: str) -> str | None:
        """Who registered the prompt's first version, as recorded on it (``lighthouse_registered_by``)."""
        rows = self.versions(name)
        return (rows[-1].get("tags") or {}).get("lighthouse_registered_by") if rows else None

    def prompt_exists(self, name: str) -> bool:
        try:
            return bool(self.versions(name))
        except PromptRegistryError:
            return False

    # ------------------------------------------------------------ review gate
    def release_decisions(self, user: Callable[[], str] | None = None) -> ReleaseDecisionService:
        """The release gate the app and ``lighthouse promote`` share (X-91), with the app's way to record evidence."""
        return ReleaseDecisionService(
            self.approval_service(user),
            lambda name, reference: PromptResolver(self.registry, name).resolve(reference),
            self._eval_configs,
            evidence=self._record_evidence,
            written=lambda record: self.invalidate(record.prompt_name),
        )

    def review(self, name: str, version: str, run_id: str, decision: str = APPROVE) -> dict:
        """Evidence checks for a decision; writes nothing."""
        assessment = self.release_decisions().assess(str(version), run_id, decision, name=name)
        run, checks, current = assessment.run, assessment.checks, assessment.current_scorer_version
        params, metrics, tags = run.data.params, run.data.metrics, run.data.tags
        return {
            "decision": decision,
            "allowed": all(c.passed for c in checks),
            "checks": [asdict(c) for c in checks],
            "evidence": {
                "run_id": run.info.run_id,
                "verdict": tags.get("lighthouse.verdict"),
                "combined_score": metrics.get("lighthouse/combined_score"),
                "hard_gate_pass_rate": metrics.get("lighthouse/hard_gate_pass_rate"),
                "model_service": current_model_name(params.get("model_service")),
                "judge_model": current_model_name(params.get("judge_model")),
                "dataset": params.get("dataset"),
                "dataset_version": params.get("dataset_version"),
                "eval_config": params.get("eval_config_name"),
                "scorers": params.get("scorers"),
                "pass_threshold": params.get("pass_threshold"),
                "scorer_version": params.get("scorer_version"),
                "current_scorer_version": current,
            },
            "current_champion": self.champion(name),
        }

    def version_tags(self, name: str, version: str) -> dict:
        """The version's own tags (author principal, registered by), {} when unknown."""
        found = next((v for v in self.versions(name) if str(v["version"]) == str(version)), None)
        return dict((found or {}).get("tags") or {})

    def decide(
        self,
        name: str,
        version: str,
        run_id: str,
        decision: str,
        reviewer: str,
        rationale: str,
        publish: bool,
        user: Callable[[], str] | None = None,
        principals: dict | None = None,
    ) -> dict:
        service = self.release_decisions(user)
        assessment = service.assess(str(version), run_id, decision, name=name)
        proposal = service.prepare(
            assessment, reviewer, rationale, PUBLISHED_ALIAS if publish else None, authorize=lambda _: principals
        )
        record, checks = proposal.record, assessment.checks
        if not assessment.allowed:
            return {
                "recorded": False,
                "checks": [asdict(c) for c in checks],
                "message": "The evidence does not support this decision. Nothing was written.",
            }
        evidence = service.commit(proposal)
        return {
            "recorded": True,
            "record_id": record.record_id,
            "decision": record.decision,
            "reviewer": record.reviewer,
            "decided_at": record.decided_at,
            "published": record.alias is not None,
            "previous_version": record.previous_alias_version,
            "checks": [asdict(c) for c in checks],
            **evidence,
        }

    def publish(self, name: str, version: str, user: Callable[[], str] | None = None) -> dict:
        result = self.approval_service(user).publish(name, str(version))
        self.invalidate(name)
        return result

    def _record_evidence(self, record, run) -> dict:
        """Human assessment on the run's traces + release_decision row; returns the response's ``recording`` and
        ``evidence_job``. Trace search takes tens of seconds on Unity Catalog storage, so the app hands it to the
        worker as a job (``release.record``, Q10); without a queue (CLI, notebooks) it runs here. The approval is
        already written when this runs, so nothing here may fail the approval: when the job cannot be queued
        (operational store unreachable, waiting limit), the evidence is recorded here instead and the failure logged.
        """
        if self._evidence is not None:
            try:
                job_id = self._evidence(record)
            except Exception as exc:  # the approval record itself is already written
                self.logger.warning(
                    "release_evidence_not_queued",
                    extra={
                        "prompt_name": record.prompt_name,
                        "prompt_version": record.prompt_version,
                        "run_id": record.run_id,
                        "error_type": type(exc).__name__,
                    },
                )
            else:
                self.last_recording = {"job_id": job_id}
                return {"recording": "queued", "evidence_job": job_id}
        self._record_inline(record, run)
        return {"recording": self.last_recording, "evidence_job": None}

    def _record_inline(self, record, run) -> None:
        try:
            self.last_recording = self._recorder(self.profile, self.logger, record, run)
        except Exception as exc:  # the approval record itself is already written
            self.logger.exception(
                "release_decision_recording_failed",
                extra={
                    "prompt_name": record.prompt_name,
                    "prompt_version": record.prompt_version,
                    "run_id": record.run_id,
                    "error_type": type(exc).__name__,
                },
            )
            self.last_recording = {"error": {"status": "failed", "detail": type(exc).__name__}}
            return
        self.logger.info(
            "release_decision_recorded",
            extra={
                "prompt_name": record.prompt_name,
                "prompt_version": record.prompt_version,
                "run_id": record.run_id,
                "recording": {k: v.get("status") for k, v in self.last_recording.items()},
            },
        )
