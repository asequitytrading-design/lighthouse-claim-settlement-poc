"""Model Management, Register: which models may be used (MM8, docs/spec-model-management.md).

  GET  /api/platform/model-register?q=&status=&provider=&limit=&offset=   the entries, filtered, paged on the server
  GET  /api/platform/model-register/{id}                                  one entry with its history and decisions
  POST /api/platform/model-register                                       propose an entry (model.register.propose in Platform Team)
  PUT  /api/platform/model-register/{id}                                  change it: a new version; the old one is kept
  GET  /api/platform/model-register/template                              the CSV template (MM9)
  GET  /api/platform/model-register/export                                every entry as CSV, importable again (MM9)
  POST /api/platform/model-register/import?check=1                        check a file (check=1) or import it (MM9)

People who may edit the catalog's neighbour here only propose: the council decides (MM11), and what a person edits that is
enforced sends an allowed entry back to *proposed*. The rules live in :mod:`lighthouse_poc.platform.model_register`.
"""

from __future__ import annotations

import logging
import threading

from fastapi import Body, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi import Path as PathParam
from fastapi.responses import PlainTextResponse

from ..platform.model_register import MODES, RegisterEntry, RegisterInvalid, entry_from_form
from ..platform.model_register import csv_import
from ..platform.model_register.council import queue_filter, with_versions
from ..platform.model_register.register import STATUSES, TYPES, USES, USES_OF_TYPE
from .auth import refusal_notice
from .person import person_name
from .platform_scope import allowed_for_all, holds_for_all, record_for_all, require_for_all

PROPOSE = "model.register.propose"
DECIDE = "model.register.decide"
WAITING = "waiting"  # the status filter for everything the council has to look at: proposed and approvals to confirm
ID = PathParam(max_length=40, pattern=r"^[A-Za-z0-9_\-]+$")
UNREADABLE = "The model register could not be read, so nothing was changed. Please try again in a minute."
UNWRITTEN = (
    "The model register could not be written, so nothing was imported. Please import the file again in a minute."
)


# one save at a time, so each version follows the one before it: the form, the file import and the council (MM11)
SAVING = threading.Lock()


def register_of(services):
    found = getattr(services.profile, "register", None)
    if found is None:
        raise HTTPException(
            409, "The model register is kept in the platform tables, which this environment does not have."
        )
    return found


def read_register(services, log: logging.Logger, strict: bool = False) -> dict[str, RegisterEntry]:
    """The entries by ID. A read that fails is a notice, never an empty list: nothing is shown as less than it is."""
    reg = register_of(services)
    try:
        found = (
            reg.refresh(strict=True) if strict else (reg.get() if reg.get() is not None else reg.refresh(strict=True))
        )
    except Exception as exc:  # the cause stays in the log; the person gets one next step
        log.warning("model_register_not_read", extra={"error_type": type(exc).__name__})
        raise HTTPException(503, UNREADABLE) from exc
    if found is None:
        raise HTTPException(503, UNREADABLE)
    return found


def install_model_register(app: FastAPI, services, log: logging.Logger) -> None:
    saving = SAVING
    # a refused file is a catalogued notice that says which row (ADR-023), never a 500
    app.add_exception_handler(csv_import.RegisterFileInvalid, lambda request, exc: refusal_notice(exc, log))

    def register():
        return register_of(services)

    def read(strict: bool = False):
        return read_register(services, log, strict)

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
        status: str = Query(
            "", max_length=20
        ),  # a status, or a view of the council: waiting, review_overdue, ending_soon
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
            if (not status or e.status == status or queue_filter(e, status))
            and (not provider or e.provider.casefold() == provider.casefold())
            and (
                not needle
                or needle in " ".join([e.provider, e.model, e.versions, e.reference or "", e.note or ""]).casefold()
            )
        ]
        counts = {s: sum(1 for e in everyone if e.status == s) for s in STATUSES}
        overdue = sum(1 for e in everyone if queue_filter(e, "review_overdue"))
        ending = sum(1 for e in everyone if queue_filter(e, "ending_soon"))
        return {
            **listed(request, wanted[offset : offset + limit], len(wanted), limit, offset),
            "counts": {**counts, "all": len(everyone), "review_overdue": overdue, "ending_soon": ending},
            "providers": sorted({e.provider for e in everyone}, key=str.casefold),
            "mode": services.profile.model_register.mode,
            "can_edit": allowed_for_all(request, PROPOSE),
            "can_decide": allowed_for_all(request, DECIDE),  # the council (MM11)
            "form": {
                "types": list(TYPES),
                "uses": list(USES),
                "uses_of_type": {k: list(v) for k, v in USES_OF_TYPE.items()},
                "statuses": list(STATUSES),
                "modes": list(MODES),
            },
        }

    def csv_file(text: str, name: str) -> PlainTextResponse:
        return PlainTextResponse(
            text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    # registered before ``model-register/{register_id}``, which would take "template" or "export" for an ID
    @app.get("/api/platform/model-register/template")
    def template():
        return csv_file(csv_import.template_csv(), "model-register-template.csv")

    @app.get("/api/platform/model-register/export")
    def export():
        found = read()
        everyone = sorted(
            found.values(), key=lambda e: (e.provider.casefold(), e.model.casefold(), e.rule.low, e.versions)
        )
        log.info("model_register_exported", extra={"rows": len(everyone)})
        return csv_file(csv_import.export_csv(everyone), "model-register.csv")

    @app.post("/api/platform/model-register/import")
    def import_file(request: Request, file: UploadFile = File(...), check: int = Query(default=0, ge=0, le=1)):
        """Check a file (``check=1``: nothing is written) or import it: every row without a fault in one step. A plain
        function, so it runs in a worker thread and a large file holds nobody else up (X-86)."""
        require_for_all(request, PROPOSE)
        reg = register()
        actor = person_name(request, services.profile) or "lighthouse-app"
        council = holds_for_all(request, DECIDE)
        try:
            declared = int(request.headers.get("content-length") or 0)
            if declared > csv_import.MAX_BYTES + 16 * 1024:  # the file plus the multipart framing
                raise csv_import.RegisterFileInvalid(
                    f"The file is larger than {csv_import.MAX_BYTES // 1024} KB.", "too_large"
                )
            rows = csv_import.read_register_file(file.file.read(csv_import.MAX_BYTES + 1))
        except csv_import.RegisterFileInvalid as exc:
            record_for_all(request, PROPOSE, "model_register", "file", f"refused: {exc.reason}")
            log.info("model_register_file_refused", extra={"reason": exc.reason})
            raise

        def savers(entry: RegisterEntry) -> set[str]:
            """Everybody who saved the entry since the council last decided on it (MG-D6), read now; asked only for a
            council member's approval of an entry already in the register."""
            try:
                return csv_import.savers_since_decision(reg.history(entry.register_id))
            except Exception as exc:
                log.warning("model_register_not_read", extra={"error_type": type(exc).__name__})
                raise HTTPException(503, UNREADABLE) from exc

        if check:
            results = csv_import.RegisterImport(read().values(), actor, council, savers=savers).check(rows)
        else:
            with saving:  # the same lock as the form: each version follows the one before it
                plan = csv_import.RegisterImport(read(strict=True).values(), actor, council, savers=savers)
                results = plan.check(rows)
                statements = plan.statements(reg, results)
                if statements:
                    try:
                        services.execute_all(statements)
                    except Exception as exc:  # the new versions are switched on by the last statement only
                        log.warning("model_register_not_written", extra={"error_type": type(exc).__name__})
                        raise HTTPException(503, UNWRITTEN) from exc
                    reg.refresh()
            csv_import.mark_applied(results)
            summary = csv_import.summarize(results)
            for r in results:
                if r.decision:  # an approval recorded for the council member who imported it (MG-D7)
                    record_for_all(request, DECIDE, "model_register", r.register_id or "", "allowed from a file")
            record_for_all(
                request,
                PROPOSE,
                "model_register",
                "file",
                " ".join(f"{k}={v}" for k, v in summary.items()),
            )
            log.info(
                "model_register_imported",
                extra={
                    "rows": summary["rows"],
                    "added": summary["add"],
                    "count": summary["update"] + summary["to_confirm"],
                    "faults": summary["faults"],
                    "kpi_name": "model_register_import_rows",
                    "kpi_value": summary["rows"],
                },
            )
        return {
            "checked": bool(check),
            "council": council,
            "summary": csv_import.summarize(results),
            "rows": [r.as_dict() for r in results],
            "csv": csv_import.result_csv(results),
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
            "decisions": with_versions(decisions, {register_id: history}),  # each as it was decided (review of #279)
            "can_edit": allowed_for_all(request, PROPOSE),
            "can_decide": allowed_for_all(request, DECIDE),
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
