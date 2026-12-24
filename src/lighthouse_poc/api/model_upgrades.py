"""Model Management, Upgrade: replace a model, evaluated side by side (MM3, docs/spec-model-management.md, ADR-055).

  POST /api/platform/model-upgrades                                  start: {model_key, replacement_key, prompts} -> 202, eval.run
  GET  /api/platform/model-upgrades?status=&limit=&offset=           the organization's upgrades; eval.view
  GET  /api/platform/model-upgrades/{id}                             one upgrade with its prompts and both runs; eval.view
  POST /api/platform/model-upgrades/{id}/items/{prompt}/evaluate     both models again on the prompt as it is now; eval.run
  POST /api/platform/model-upgrades/{id}/cancel                      stop its open evaluations, keep the runs; eval.run
  GET  /api/platform/model-upgrades/{id}/impact                      what cancelling does; eval.run

An upgrade belongs to the organization of the person asking: another organization's upgrade, prompt or run is a plain 404.
The prompts go through the checks of Run evaluation (the person works on them, the golden set is the use case's and the
organization's); the rules are in :mod:`lighthouse_poc.platform.model_upgrades`.
"""

from __future__ import annotations

import logging
import re
import time
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from ..access.errors import PromptNotShared
from ..access.model import DEFAULT_ORG_ID
from ..exceptions import LighthouseError
from ..eval_config import records_digest
from ..platform.model_admin import catalog_entries
from ..platform.model_register.policy import ModelPolicy
from ..platform.model_upgrades import (
    CatalogFacts,
    Context,
    ModelUpgrades,
    Now,
    Pin,
    UpgradeClosed,
    UpgradeConflict,
    UpgradeInvalid,
    UpgradeNoRoom,
    UpgradeStore,
)
from .auth import refusal_notice
from .job_routes import requester_of
from .org_scope import scope_of
from .model_dependents import model_dependents

PAGE_SIZES = (10, 25, 50, 100)
CURRENT_TTL = 30.0  # seconds a prompt's published version and golden set are kept for the page that polls
_MISSING = re.compile(r"not[ _]found|does not exist|RESOURCE_DOES_NOT_EXIST|alias .*not (found|set)", re.I)


def _missing(exc: BaseException) -> bool:
    """Whether a registry failure says the version or alias is not there (an answer), as opposed to not answering."""
    seen_, text = exc, []
    while seen_ is not None and len(text) < 6:
        text.append(str(seen_))
        seen_ = seen_.__cause__ or seen_.__context__
    return bool(_MISSING.search(" | ".join(text)))


MIN_ID = PathParam(max_length=40, pattern=r"^[A-Za-z0-9_\-]+$")


class UpgradeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_key: str = Field(min_length=1, max_length=100)
    replacement_key: str = Field(min_length=1, max_length=100)
    prompts: list[Annotated[str, StringConstraints(min_length=1, max_length=300)]] = Field(min_length=1, max_length=20)


def install_refusal_handlers(app: FastAPI, log: logging.Logger) -> None:
    """An upgrade that cannot change now (409) answers with its catalogued notice and a warning. A handler of the
    exception's own type is needed: the catch-all handler re-raises, so the server would log an error with a traceback."""
    for refused in (UpgradeConflict, UpgradeClosed, UpgradeNoRoom):
        app.add_exception_handler(refused, lambda request, exc: refusal_notice(exc, log))


def install_model_upgrades(app: FastAPI, services, log: logging.Logger) -> None:
    install_refusal_handlers(app, log)

    class JobsAdapter:
        def room(self, requester, kind):
            return services.job_service.room(requester, kind)

        def start(self, requester, payloads):
            return [(e.job.job_id, e.created) for e in services.start_evaluations(requester, payloads)]

        def states(self, ids):
            return services.job_service.states(ids)

        def stop(self, job_id):
            services.job_service.stop_started_for(job_id)

    def store() -> UpgradeStore:
        return UpgradeStore(
            services.sql.read,
            lambda sql: services.execute_all([sql]),
            lambda name: f"{services._mkt()}.{name}",
            services.queries.dialect,
        )

    def notices() -> dict:
        live = getattr(services.profile, "notices", None)
        try:
            return (live.get() if live is not None else None) or {}
        except Exception:  # unreadable notices do not stop a read; a start asks again below
            return {}

    def notices_now() -> dict:
        """The notices read now, for a start: a read that fails stops it, so a model that ends is never chosen because its
        notice could not be read (as MM1 does)."""
        live = getattr(services.profile, "notices", None)
        if live is None:
            return {}
        try:
            return live.refresh(strict=True) or {}
        except Exception as exc:
            log.warning("model_notices_not_read", extra={"error_type": type(exc).__name__})
            raise LighthouseError("The model notices could not be read, so nothing was started.") from exc

    def catalog() -> CatalogFacts:
        return CatalogFacts({e.key: (e.task, e.status, e.family) for e in catalog_entries(services.profile)})

    def judge_family() -> str | None:
        found = catalog().get(services.profile.default_judge_model or "")
        return found[2] if found else None

    seen: dict[
        tuple[str, str | None], tuple[float, Now]
    ] = {}  # a page that is polled does not read the registry each time

    def forget(prompt_name: str) -> None:
        """Drop what is kept of a prompt (all its golden sets): it was just read afresh for a new pin."""
        for key in [k for k in seen if k[0] == prompt_name]:
            seen.pop(key, None)

    def current(prompt_name: str, dataset: str | None) -> Now:
        """The published version, the golden set's digest and its cases as they are now. What cannot be read is said so
        (``readable`` False): it is not "unpublished" and not "the golden set changed"."""
        key = (prompt_name, dataset)
        found = seen.get(key)
        if found is not None and time.monotonic() - found[0] < CURRENT_TTL:
            return found[1]
        try:
            version: str | None = services.registry_service.published_template(prompt_name)[0]
        except Exception as exc:
            if not _missing(exc):
                return Now(readable=False)
            version = None
        try:
            _, records = services.catalog.eval_records(prompt_name, dataset)
            now = Now(version, "digest:" + records_digest(records)[:8], len(records))
        except Exception:
            now = Now(version, readable=False)
        seen[key] = (time.monotonic(), now)
        return now

    def agents_of(org_id: str):
        def read(model_key: str, use_case: str | None) -> list[dict]:
            try:
                rows = model_dependents(services, log).of(model_key).rows
            except Exception:
                return []
            return [
                {"agent_id": r.id, "name": r.name, "model_key": model_key}
                for r in rows
                if r.kind == "agent" and r.org_id in (org_id, None) and (use_case is None or r.use_case_id == use_case)
            ]

        return read

    def build(org_id: str) -> ModelUpgrades:
        policy = ModelPolicy(services.profile)
        context = Context(
            catalog=catalog,
            has_notice=lambda key: key in notices(),
            cutoff_on=lambda key: notices().get(key).cutoff_on if notices().get(key) else None,
            offered=lambda key: policy.offered(key, "app"),
            judge_key=lambda: services.profile.default_judge_model or None,
            judge_family=judge_family,
            current=current,
            agents=agents_of(org_id),
        )
        return ModelUpgrades(store(), JobsAdapter(), context, log)

    lock = _Lock()

    def upgrades(org_id: str) -> ModelUpgrades:
        return lock.get(org_id, build)

    def org_of(request: Request) -> str:
        who = requester_of(request)
        return who.org_id or DEFAULT_ORG_ID

    def not_found(what: str = "upgrade") -> HTTPException:
        return HTTPException(404, f"There is no {what} here.")

    # ------------------------------------------------------------ pins
    def pin_for(request: Request, prompt_name: str) -> Pin:
        """What an evaluation of this prompt is fixed on now: its published version, the golden set and its digest, the
        scorers and the judge. The person must work on the prompt, as for Run evaluation."""
        own, check = app.state.own_prompt, app.state.checked_golden_set
        try:
            own(prompt_name, request, works_on=True)
        except PromptNotShared:
            raise not_found("prompt") from None  # another organization's prompt: no hint that it exists
        try:
            version = services.registry_service.published_template(prompt_name)[0]
        except Exception as exc:
            if not _missing(exc):
                raise  # the registry did not answer: that is its own notice, not "nothing is published"
            raise UpgradeInvalid({"prompts": f"{_short(prompt_name)} has no published version to evaluate."}) from None
        dataset, cases = check(prompt_name, version, None, request)
        if not cases:
            raise UpgradeInvalid({"prompts": f"{_short(prompt_name)} has no golden set with cases."})
        _, records = services.catalog.eval_records(prompt_name, dataset)
        spec = services.catalog.eval_options(prompt_name)["spec"]
        return Pin(
            version,
            spec.get("name"),
            dataset,
            "digest:" + records_digest(records)[:8],
            spec.get("scorer_version"),
            services.profile.default_judge_model or None,
            cases,
        )

    def refused(exc: UpgradeInvalid) -> HTTPException:
        return HTTPException(422, {"message": "Some fields need attention. Nothing was started.", "fields": exc.fields})

    # ------------------------------------------------------------ routes
    @app.post("/api/platform/model-upgrades", status_code=202)
    def start(request: Request, body: UpgradeRequest):
        who, org_id = requester_of(request), org_of(request)
        names = list(dict.fromkeys(body.prompts))  # a prompt named twice is one
        notices_now()  # strict read first: the rules below then ask the answer it just got
        try:
            pins = {name: pin_for(request, name) for name in names}
            upgrade, items = upgrades(org_id).start(who, org_id, body.model_key, body.replacement_key, pins)
        except UpgradeInvalid as exc:
            raise refused(exc) from None
        _audit(request, org_id, upgrade.upgrade_id, f"started {body.model_key} -> {body.replacement_key}")
        return JSONResponse(
            {
                "upgrade_id": upgrade.upgrade_id,
                "status": upgrade.status,
                "jobs": [
                    {
                        "prompt_name": i.prompt_name,
                        "baseline_job_id": i.baseline_job_id,
                        "candidate_job_id": i.candidate_job_id,
                    }
                    for i in items
                ],
            },
            status_code=202,
        )

    @app.get("/api/platform/model-upgrades")
    def listed(
        request: Request,
        status: str | None = Query(None, pattern="^(open|done|cancelled)$"),
        limit: int = Query(10),
        offset: int = Query(0, ge=0),
    ):
        if limit not in PAGE_SIZES:
            raise HTTPException(422, f"limit must be one of {', '.join(map(str, PAGE_SIZES))}")
        org_id = org_of(request)
        service_ = upgrades(org_id)
        rows, total = service_.listed(org_id, status, limit, offset)
        counts = service_.counts(org_id, rows)  # the list does not know "outdated": the page of an upgrade does
        return {
            "upgrades": [
                {
                    "upgrade_id": u.upgrade_id,
                    "model_key": u.model_key,
                    "replacement_key": u.replacement_key,
                    "status": u.status,
                    "started_at": u.started_at.isoformat() if u.started_at else None,
                    "prompts": counts[u.upgrade_id],
                }
                for u in rows
            ],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    @app.get("/api/platform/model-upgrades/{upgrade_id}")
    def one(request: Request, upgrade_id: str = MIN_ID):
        org_id = org_of(request)
        try:
            return _shown(upgrades(org_id).read(org_id, upgrade_id), request)
        except Exception as exc:
            raise _http(exc) from None

    @app.post("/api/platform/model-upgrades/{upgrade_id}/items/{prompt}/evaluate")
    def evaluate(request: Request, upgrade_id: str = MIN_ID, prompt: str = PathParam(max_length=300)):
        who, org_id = requester_of(request), org_of(request)
        try:
            found = upgrades(org_id).read(
                org_id, upgrade_id
            )  # 404 for another organization's upgrade, before anything else
            if not any(i["prompt_name"] == prompt for i in found["items"]):
                raise not_found("prompt in this upgrade")
            pin = pin_for(request, prompt)
            upgrades(org_id).evaluate_again(who, org_id, upgrade_id, prompt, pin)
            forget(prompt)  # the page must not compare the new pin with a published version read before it
        except Exception as exc:
            raise _http(exc) from None
        _audit(request, org_id, upgrade_id, f"evaluated again {_short(prompt)}")
        return JSONResponse(_shown(upgrades(org_id).read(org_id, upgrade_id), request), status_code=202)

    @app.get("/api/platform/model-upgrades/{upgrade_id}/impact")
    def impact(request: Request, upgrade_id: str = MIN_ID):
        org_id = org_of(request)
        try:
            return upgrades(org_id).impact(org_id, upgrade_id).as_dict()
        except Exception as exc:
            raise _http(exc) from None

    @app.post("/api/platform/model-upgrades/{upgrade_id}/cancel")
    def cancel(request: Request, upgrade_id: str = MIN_ID):
        who, org_id = requester_of(request), org_of(request)
        try:
            done = upgrades(org_id).cancel(org_id, upgrade_id, who.principal_id or "")
        except Exception as exc:
            raise _http(exc) from None
        _audit(request, org_id, upgrade_id, "cancelled")
        return {"upgrade_id": done.upgrade_id, "status": done.status}

    def _http(exc: Exception) -> Exception:
        from ..platform.model_upgrades import UpgradeNotFound

        if isinstance(exc, UpgradeNotFound):
            return not_found()
        if isinstance(exc, UpgradeInvalid):
            return refused(exc)
        return exc

    def _shown(answer: dict, request: Request) -> dict:
        """What the person may see of the answer: the person who started it by name, and no prompt that is not shared with
        them (ADR-043): the item stays, so the count is honest, but nothing names the prompt or leads to it."""
        scope = scope_of(request)
        if scope is not None:
            answer = {
                **answer,
                "items": [
                    item
                    if scope.sees_prompt(item["prompt_name"])
                    else {
                        "prompt_hidden": True,
                        "prompt_name": "",
                        "prompt_version": None,
                        "use_case_id": None,
                        "state": item["state"],
                        "dataset": None,
                        "scorer_version": None,
                        "judge_model_key": None,
                        "baseline": None,
                        "candidate": None,
                        "cases": None,
                        "decision": None,
                        "agents": [],
                        "unread": False,
                        "can": {"evaluate": False, "decide": False, "switch": False, "rollback": False},
                    }
                    for item in answer["items"]
                ],
            }
        answer["items"] = [{"prompt_hidden": False, **i} if "prompt_hidden" not in i else i for i in answer["items"]]
        if (
            scope is not None
        ):  # a person who may only read a prompt is not offered its evaluation (the route would refuse)
            for item in answer["items"]:
                if not item["prompt_hidden"] and not scope.works_on_prompt(item["prompt_name"]):
                    item["can"] = {**item["can"], "evaluate": False}
        return _named(answer, request)

    def _named(shown: dict, request: Request) -> dict:
        """The person who started it, by display name (never an e-mail); the ID when the name cannot be found."""
        runtime = getattr(request.state, "access_runtime", None)
        store_ = getattr(runtime, "store", None)
        try:
            found = store_.get_principal(shown["started_by"]) if store_ is not None else None
            if found is not None and found.display_name:
                return {**shown, "started_by": found.display_name}
        except Exception:  # a name is a nicety
            pass
        return shown

    def _audit(request: Request, org_id: str, upgrade_id: str, change: str) -> None:
        """The organization's audit: who started, evaluated again or cancelled which upgrade."""
        runtime = getattr(request.state, "access_runtime", None)
        ctx = getattr(request.state, "access", None)
        if runtime is not None and runtime.store is not None:
            runtime.store.record_event(
                "eval.run",
                ctx.principal.principal_id if ctx else None,
                org_id,
                "model_upgrade",
                upgrade_id,
                "allow",
                change,
            )


class _Lock:
    """One service per organization, kept for the app, so the lock of a start is the same for every request."""

    def __init__(self):
        import threading

        self._made: dict[str, ModelUpgrades] = {}
        self._guard = threading.Lock()

    def get(self, org_id: str, build) -> ModelUpgrades:
        with self._guard:
            if org_id not in self._made:
                self._made[org_id] = build(org_id)
            return self._made[org_id]


def _short(prompt_name: str) -> str:
    return prompt_name.rsplit(".", 1)[-1]
