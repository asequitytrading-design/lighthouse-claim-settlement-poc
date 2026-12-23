"""Model Management, Catalog: lifecycle notices of models (MM1).

  PUT    /api/platform/models/{key}/notice          record or change the notice (model.catalog.edit in Platform Team)
  GET    /api/platform/models/{key}/notice/impact   what withdrawing it changes
  DELETE /api/platform/models/{key}/notice          withdraw it; the history stays

The notice of each model is part of ``GET /api/platform/models`` (``notice``). A notice is information: nothing here
retires a model. The rules live in :mod:`lighthouse_poc.platform.model_notices`.
"""

from __future__ import annotations

import logging
import threading

from fastapi import Body, FastAPI, HTTPException, Request

from ..impact import Impact
from ..platform.model_admin import RETIRED, ModelInvalid, catalog_entries
from ..platform.model_notices import notice_from_form
from .models_admin import EDIT, KEY
from .person import person_name
from .platform_scope import record_for_all, require_for_all

SAME = ("kind", "cutoff_on", "replacement_key", "source", "note")


def install_model_notices(app: FastAPI, services, log: logging.Logger) -> None:
    saving = threading.Lock()  # one save at a time, so each version follows the one before it

    def ready():
        profile = services.profile
        if profile.catalog is None or profile.notices is None:
            raise HTTPException(409, "Models are kept in the platform tables, which this environment does not have.")
        return profile

    def read():
        """The notices in force, read now. A read that fails is a notice, never "nothing there": an old answer must not
        decide that a notice is absent (withdraw) or unchanged (save)."""
        try:
            return services.profile.notices.refresh(strict=True)
        except Exception as exc:  # the cause stays in the log; the person gets one next step
            log.warning("model_notices_not_read", extra={"error_type": type(exc).__name__})
            raise HTTPException(
                503, "The notices could not be read, so nothing was changed. Please try again in a minute."
            ) from exc

    def logged(key: str, change: str) -> None:
        retired = [e.key for e in catalog_entries(services.profile) if e.status == RETIRED]
        log.info(
            "model_notice_saved",
            extra={
                "model_key": key,
                "reason": change,
                "kpi_name": "model_notices_in_force",
                "kpi_value": services.profile.notices.in_force(retired),
            },
        )

    @app.put("/api/platform/models/{key}/notice")
    def record(request: Request, key: str = KEY, body: dict = Body(...)):
        require_for_all(request, EDIT)
        profile = ready()
        with saving:
            profile.catalog.refresh()
            current = read()
            entries = catalog_entries(profile)
            if key not in {e.key for e in entries}:
                raise HTTPException(404, f"There is no model {key} in the catalog.")
            try:
                notice = notice_from_form(body, key, entries, current, profile.default_judge_model)
            except ModelInvalid as exc:
                raise HTTPException(
                    422, {"message": "Some fields need attention. Nothing was saved.", "fields": exc.fields}
                ) from None
            before = current.get(key)
            if before is not None and all(getattr(before, f) == getattr(notice, f) for f in SAME):
                return {"key": key, "notice": before.as_dict()}  # nothing changed: no new version
            services.execute_all(profile.notices.statements(notice, person_name(request, profile) or "lighthouse-app"))
            saved = profile.notices.refresh().get(key)
        change = "recorded" if before is None else "edited"
        record_for_all(request, EDIT, "model_notice", key, change)
        logged(key, change)
        return {"key": key, "notice": saved.as_dict() if saved else None}

    @app.get("/api/platform/models/{key}/notice/impact")
    def impact(request: Request, key: str = KEY):
        """What withdrawing the notice changes."""
        require_for_all(request, EDIT)
        found = Impact()
        ready()
        if read().get(key) is not None:
            found.effects.append(
                "Everyone who sees the catalog stops seeing the notice. Its history is kept, and the model stays as it is."
            )
        return found.as_dict()

    @app.delete("/api/platform/models/{key}/notice")
    def withdraw(request: Request, key: str = KEY):
        require_for_all(request, EDIT)
        profile = ready()
        with saving:
            if read().get(key) is None:
                return {"key": key}  # already done, for example in another window: known from a read just now
            services.execute_all(profile.notices.withdraw_statements(key))
            profile.notices.refresh()
        record_for_all(request, EDIT, "model_notice", key, "withdrawn")
        logged(key, "withdrawn")
        return {"key": key}
