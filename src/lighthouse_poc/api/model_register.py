"""Model Management, Register: which models may be used (MM8, docs/spec-model-management.md).

  GET  /api/platform/model-register?q=&status=&provider=&limit=&offset=   the entries, filtered, paged on the server
  GET  /api/platform/model-register/{id}                                  one entry with its history and decisions
  POST /api/platform/model-register                                       propose an entry (model.register.propose in Platform Team)
  PUT  /api/platform/model-register/{id}                                  change it: a new version; the old one is kept

People who may edit the catalog's neighbour here only propose: the council decides (MM11), and what a person edits that is
enforced sends an allowed entry back to *proposed*. The rules live in :mod:`lighthouse_poc.platform.model_register`.
"""

from __future__ import annotations

import logging
import threading

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam

from ..platform.model_register import MODES, RegisterEntry, RegisterInvalid, entry_from_form
from ..platform.model_register.register import STATUSES, TYPES, USES, USES_OF_TYPE
from .person import person_name
from .platform_scope import allowed_for_all, record_for_all, require_for_all

PROPOSE = "model.register.propose"
ID = PathParam(max_length=40, pattern=r"^[A-Za-z0-9_\-]+$")
UNREADABLE = "The model register could not be read, so nothing was changed. Please try again in a minute."


def install_model_register(app: FastAPI, services, log: logging.Logger) -> None:
    saving = threading.Lock()  # one save at a time, so each version follows the one before it

    def register():
        found = getattr(services.profile, "register", None)
        if found is None:
            raise HTTPException(
                409, "The model register is kept in the platform tables, which this environment does not have."
            )
        return found

    def read(strict: bool = False):
        """The entries by ID. A read that fails is a notice, never an empty list: nothing is shown as less than it is."""
        reg = register()
        try:
            found = (
                reg.refresh(strict=True)
                if strict
                else (reg.get() if reg.get() is not None else reg.refresh(strict=True))
            )
        except Exception as exc:  # the cause stays in the log; the person gets one next step
            log.warning("model_register_not_read", extra={"error_type": type(exc).__name__})
            raise HTTPException(503, UNREADABLE) from exc
        if found is None:
            raise HTTPException(503, UNREADABLE)
        return found

    def listed(request: Request, entries: list[RegisterEntry], total: int, limit: int, offset: int) -> dict:
        return {
            "entries": [e.as_dict() for e in entries],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    @app.get("/api/platform/model-register")
    def entries(
        request: Request,
        q: str = Query("", max_length=100),
        status: str = Query("", max_length=20),
        provider: str = Query("", max_length=60),
        limit: int = Query(25, ge=1, le=100),
        offset: int = Query(0, ge=0),
    ):
        found = read()
        everyone = sorted(
            found.values(), key=lambda e: (e.provider.casefold(), e.model.casefold(), e.rule.low, e.versions)
        )
        needle = " ".join(q.split()).casefold()
        wanted = [
            e
            for e in everyone
            if (not status or e.status == status)
            and (not provider or e.provider.casefold() == provider.casefold())
            and (
                not needle
                or needle in " ".join([e.provider, e.model, e.versions, e.reference or "", e.note or ""]).casefold()
            )
        ]
        counts = {s: sum(1 for e in everyone if e.status == s) for s in STATUSES}
        overdue = sum(1 for e in everyone if e.as_dict()["review_overdue"])
        return {
            **listed(request, wanted[offset : offset + limit], len(wanted), limit, offset),
            "counts": {**counts, "all": len(everyone), "review_overdue": overdue},
            "providers": sorted({e.provider for e in everyone}, key=str.casefold),
            "mode": services.profile.model_register.mode,
            "can_edit": allowed_for_all(request, PROPOSE),
            "form": {
                "types": list(TYPES),
                "uses": list(USES),
                "uses_of_type": {k: list(v) for k, v in USES_OF_TYPE.items()},
                "statuses": list(STATUSES),
                "modes": list(MODES),
            },
        }

    @app.get("/api/platform/model-register/{register_id}")
    def one(request: Request, register_id: str = ID):
        entry = read().get(register_id)
        if entry is None:
            raise HTTPException(404, f"There is no register entry {register_id}.")
        try:
            history, decisions = register().history(register_id), register().decisions(register_id)
        except Exception as exc:
            log.warning("model_register_not_read", extra={"error_type": type(exc).__name__, "register_id": register_id})
            raise HTTPException(503, UNREADABLE) from exc
        return {
            "entry": entry.as_dict(),
            "history": history,
            "decisions": decisions,
            "can_edit": allowed_for_all(request, PROPOSE),
        }

    def save(request: Request, body: dict, register_id: str | None) -> dict:
        require_for_all(request, PROPOSE)
        reg = register()
        with saving:
            found = read(strict=True)
            current = found.get(register_id) if register_id else None
            if register_id and current is None:
                raise HTTPException(404, f"There is no register entry {register_id}.")
            try:
                entry = entry_from_form(body, current, found.values())
            except RegisterInvalid as exc:
                raise HTTPException(
                    422, {"message": "Some fields need attention. Nothing was saved.", "fields": exc.fields}
                ) from None
            if current is not None and _same(current, entry) == current:  # nothing the person wrote differs
                return {"register_id": entry.register_id, "status": current.status, "changed": False, "reset": False}
            services.execute_all(reg.statements(entry, person_name(request, services.profile) or "lighthouse-app"))
            reg.refresh()
        reset = bool(current and current.status != entry.status)
        change = "proposed" if current is None else "edited"
        record_for_all(request, PROPOSE, "model_register", entry.register_id, change)
        log.info(
            "model_register_saved",
            extra={
                "register_id": entry.register_id,
                "reason": change + (", back to proposed" if reset else ""),
                "kpi_name": "model_register_saves",
                "kpi_value": 1,
            },
        )
        return {"register_id": entry.register_id, "status": entry.status, "changed": True, "reset": reset}

    @app.post("/api/platform/model-register", status_code=201)
    def propose(request: Request, body: dict = Body(...)):
        return save(request, body, None)

    @app.put("/api/platform/model-register/{register_id}")
    def edit(request: Request, register_id: str = ID, body: dict = Body(...)):
        return save(request, body, register_id)


def _same(current: RegisterEntry, entry: RegisterEntry) -> RegisterEntry:
    """``entry`` with what the person did not write (who saved it, since when) taken from ``current``: equal to ``current``
    exactly when the form changed nothing."""
    from dataclasses import replace

    return replace(entry, proposed_by=current.proposed_by, valid_from=current.valid_from)
