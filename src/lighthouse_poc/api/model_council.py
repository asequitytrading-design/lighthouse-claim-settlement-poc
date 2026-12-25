"""Model Management, Council: the model council's decisions (MM11, docs/spec-model-management.md).

  POST /api/platform/model-register/{id}/decision        allow, reject or withdraw an entry, with a reason
  POST /api/platform/model-register/confirm              confirm many imported approvals at once (MG-D7)
  GET  /api/platform/model-register/{id}/impact          what uses the entry's models, before rejecting or withdrawing
  GET  /api/platform/model-register/decisions/export     every decision as CSV, for the council's records

Deciding needs ``model.register.decide`` in Platform Team; nobody decides on their own proposal (MG-D6) unless they hold
the superadmin's override (ADR-045), which is audited. The rules live in
:mod:`lighthouse_poc.platform.model_register.council`.
"""

from __future__ import annotations

import logging

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse

from ..impact import Impact, count, named
from ..platform.model_admin import RETIRED, catalog_entries
from ..platform.model_dependents import (
    AGENT,
    AGENTS,
    CONFIGURATION,
    CONFIGURATIONS,
    PUBLISHED_PROMPT,
    PUBLISHED_PROMPTS,
)
from ..platform.model_register import csv_import
from ..platform.model_register.council import (
    CONFIRMED,
    MAX_CONFIRM,
    DecisionInvalid,
    DecisionRefused,
    confirmations,
    decision_from_form,
    decisions_csv,
    with_versions,
)
from ..platform.model_register.register import _control
from ..platform.scd2 import change_time
from .model_dependents import model_dependents
from .model_register import DECIDE, ID, SAVING, UNREADABLE, read_register, register_of
from .person import person_name
from .platform_scope import holds_for_all, record_for_all, require_for_all

OVERRIDE = "access.override"  # the superadmin's override (ADR-045)
UNWRITTEN = "The model register could not be written, so nothing was decided. Please try again in a minute."


def install_model_council(app: FastAPI, services, log: logging.Logger) -> None:
    def actor(request: Request) -> str:
        return person_name(request, services.profile) or "lighthouse-app"

    def savers(register_ids: list[str]) -> dict[str, set[str]]:
        """Everybody who saved each entry since the council last decided on it, read now in one read."""
        try:
            found = register_of(services).histories(register_ids)
        except HTTPException:
            raise
        except Exception as exc:
            log.warning("model_register_not_read", extra={"error_type": type(exc).__name__})
            raise HTTPException(503, UNREADABLE) from exc
        return {i: csv_import.savers_since_decision(found.get(i, [])) for i in register_ids}

    def write(statements: list[str]) -> None:
        try:
            services.execute_all(statements)
        except Exception as exc:  # the decision's record is written first, the entry's switch last
            log.warning("model_decision_not_written", extra={"error_type": type(exc).__name__})
            raise HTTPException(503, UNWRITTEN) from exc
        register_of(services).refresh()

    # two segments: never taken for ``model-register/{register_id}``
    @app.get("/api/platform/model-register/decisions/export")
    def export_decisions():
        reg = register_of(services)
        try:
            found = reg.decisions()
            histories = reg.histories({str(d["register_id"]) for d in found})  # one read for every entry decided on
        except Exception as exc:
            log.warning("model_register_not_read", extra={"error_type": type(exc).__name__})
            raise HTTPException(503, UNREADABLE) from exc
        log.info("model_decisions_exported", extra={"rows": len(found)})
        return PlainTextResponse(
            decisions_csv(with_versions(found, histories)),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="model-council-decisions.csv"'},
        )

    @app.post("/api/platform/model-register/confirm")
    def confirm(request: Request, body: dict = Body(...)):
        """Confirm approvals imported by someone who is not on the council (MG-D7), many at a time, with one reason."""
        require_for_all(request, DECIDE)
        listed = body.get("entries")
        rationale = str(body.get("rationale") or "").strip()
        valid = isinstance(listed, list) and all(
            isinstance(i, dict)
            and isinstance(i.get("register_id"), str)
            and isinstance(i.get("version", ""), (str, type(None)))
            for i in listed
        )
        if not valid or not listed:
            raise HTTPException(
                422,
                {
                    "message": "Choose the approvals to confirm. Nothing was confirmed.",
                    "fields": {"entries": "each needs its register ID and the version shown"},
                },
            )
        if len(listed) > MAX_CONFIRM:
            raise HTTPException(
                422,
                {
                    "message": f"At most {MAX_CONFIRM} approvals can be confirmed at once. Nothing was confirmed.",
                    "fields": {"entries": f"at most {MAX_CONFIRM}"},
                },
            )
        if not rationale or len(rationale) > 1000 or _control(rationale):
            raise HTTPException(
                422,
                {
                    "message": "Please say why. Nothing was confirmed.",
                    "fields": {
                        "rationale": "is required: the record says why (at most 1000 characters, without control characters)"
                    },
                },
            )
        shown = {}
        for item in listed:
            shown.setdefault(item["register_id"], str(item.get("version") or ""))
        who, override = actor(request), holds_for_all(request, OVERRIDE)
        reg = register_of(services)
        with SAVING:
            entries = read_register(services, log, strict=True)
            waiting = [i for i in shown if i in entries and entries[i].status == "to_confirm"]
            saved = savers(waiting)
            outcome = confirmations(shown, entries, who, lambda e: saved.get(e.register_id, set()), override)
            done = [c for c in outcome if c.outcome == CONFIRMED and c.entry is not None]
            chosen = [c.entry for c in done if c.entry is not None]
            if chosen:
                at = change_time()  # the record and the version it wrote share one time (the printed record reads it)
                write(
                    [
                        reg.decisions_statement(chosen, "allowed", rationale, "app", who, at),
                        *reg.batch_statements(chosen, who, at),
                    ]
                )
        for c in done:
            change = "confirmed an imported approval" + (" (own proposal, superadmin override)" if c.overridden else "")
            record_for_all(request, DECIDE, "model_register", c.register_id, change)
        overrides = sum(c.overridden for c in done)
        log.info(
            "model_register_decided",
            extra={
                "reason": "confirmed" + (f", {overrides} on the superadmin override" if overrides else ""),
                "count": len(chosen),
                "rows": len(outcome),
                "kpi_name": "model_council_decisions",
                "kpi_value": len(chosen),
            },
        )
        return {"confirmed": len(chosen), "results": [c.as_dict() for c in outcome]}

    @app.post("/api/platform/model-register/{register_id}/decision")
    def decide(request: Request, register_id: str = ID, body: dict = Body(...)):
        require_for_all(request, DECIDE)
        who, override = actor(request), holds_for_all(request, OVERRIDE)
        reg = register_of(services)
        with SAVING:
            current = read_register(services, log, strict=True).get(register_id)
            if current is None:
                raise HTTPException(404, f"There is no register entry {register_id}.")
            try:
                made = decision_from_form(body, current, who, lambda: savers([register_id])[register_id], override)
            except DecisionInvalid as exc:
                raise HTTPException(
                    422, {"message": "Some fields need attention. Nothing was decided.", "fields": exc.fields}
                ) from None
            except DecisionRefused as exc:
                log.info("model_decision_refused", extra={"register_id": register_id, "reason": exc.reason})
                raise HTTPException(409, str(exc)) from None
            at = change_time()  # the record and the version it wrote share one time (the printed record reads it)
            write(
                [
                    reg.decisions_statement([made.entry], made.status, made.rationale, "app", who, at),
                    *reg.batch_statements([made.entry], who, at),
                ]
            )
        change = made.status + (" (own proposal, superadmin override)" if made.overridden else "")
        record_for_all(request, DECIDE, "model_register", register_id, change)
        log.info(
            "model_register_decided",
            extra={
                "register_id": register_id,
                "reason": change,
                "count": 1,
                "kpi_name": "model_council_decisions",
                "kpi_value": 1,
            },
        )
        return {"register_id": register_id, "status": made.status, "overridden": made.overridden}

    @app.get("/api/platform/model-register/{register_id}/impact")
    def impact(request: Request, register_id: str = ID):
        """What rejecting or withdrawing the entry changes: the catalog models that name it stop being allowed, with
        what uses each (MM2). Withdrawing a model in use is possible after this warning: start an upgrade first (MM3)."""
        require_for_all(request, DECIDE)
        entry = read_register(services, log).get(register_id)
        if entry is None:
            raise HTTPException(404, f"There is no register entry {register_id}.")
        found = Impact()
        models = [m for m in catalog_entries(services.profile) if m.register_id == register_id and m.status != RETIRED]
        if not models:
            found.effects.append("No model of the catalog names this entry, so nothing that runs now is affected.")
            return {**found.as_dict(), "models": []}
        service = model_dependents(services, log, fresh=True)
        listed = []
        for m in models:
            uses = service.of(m.key)
            counts = uses.counts()
            listed.append(
                {
                    "key": m.key,
                    "agents": counts[AGENT],
                    "configurations": counts[CONFIGURATION],
                    "published_prompts": counts[PUBLISHED_PROMPT],
                    "unreadable": list(uses.missing),
                }
            )
            in_use = counts[AGENT] + counts[CONFIGURATION] + counts[PUBLISHED_PROMPT]
            if AGENTS in uses.missing:
                found.effects.append(f"What uses {m.key} could not be read: agents may use it and stop working.")
            else:
                unread = [w for part, w in ((CONFIGURATIONS, "saved configurations"), (PUBLISHED_PROMPTS, "published prompts"))
                          if part in uses.missing]  # fmt: skip
                if unread:  # a partial answer says what is missing (ADR-023)
                    found.effects.append(
                        f"The {' and the '.join(unread)} that use {m.key} could not be read: some may use it."
                    )
            if AGENTS not in uses.missing and in_use:
                parts = [
                    count(counts[AGENT], "agent"),
                    count(counts[CONFIGURATION], "saved configuration"),
                    count(counts[PUBLISHED_PROMPT], "published prompt"),
                ]
                found.effects.append(
                    f"{m.key} is used by {', '.join(p for p in parts if not p.startswith('0 '))}; "
                    "in enforce they can no longer call it."
                )
        if any(m["agents"] or m["published_prompts"] for m in listed):
            found.next.append(
                "Start an upgrade of "
                + named(m["key"] for m in listed if m["agents"] or m["published_prompts"])
                + " first, so its prompts move to another model."
            )
        log.info("model_register_impact_read", extra={"register_id": register_id, "count": len(listed)})
        return {**found.as_dict(), "models": listed}
