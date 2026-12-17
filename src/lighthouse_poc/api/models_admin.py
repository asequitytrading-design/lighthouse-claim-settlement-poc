"""Model Management, Catalog: list, add and edit models (ADR-041).

  GET  /api/platform/models          every model with its route and price here; what the form offers, and whether to show it
  POST /api/platform/models          add a model (model.catalog.edit in Platform Team)
  PUT  /api/platform/models/{key}    change a model: a new version of its row; an earlier version is never rewritten

The rules live in :mod:`lighthouse_poc.platform.model_admin`.
"""
from __future__ import annotations

import logging
import threading

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi import Path as PathParam

from ..platform.model_admin import ModelInvalid, catalog_entries, model_from_form
from ..platform.model_catalog import STATUSES, TASKS
from ..platform.pricing import PRICE_SOURCES
from .person import person_name
from .platform_scope import allowed_for_all, record_for_all, require_for_all
from .platform_view import models_view

EDIT = "model.catalog.edit"
KEY = PathParam(max_length=100, pattern=r"^[A-Za-z0-9_.\-]+$")


def install_models_admin(app: FastAPI, services, log: logging.Logger) -> None:
    saving = threading.Lock()                    # one save at a time, so each version follows the one before it

    @app.get("/api/platform/models")
    def platform_models(request: Request):
        services.refresh_config(background=True)
        return {"models": models_view(services.profile, services.config),
                "can_edit": services.profile.catalog is not None and allowed_for_all(request, EDIT),
                "form": {"gateway": services.profile.gateway.kind, "tasks": sorted(TASKS), "statuses": sorted(STATUSES),
                         "price_sources": sorted(PRICE_SOURCES)}}

    def save(request: Request, body: dict, key: str | None) -> dict:
        require_for_all(request, EDIT)
        profile = services.profile
        if profile.catalog is None:
            raise HTTPException(409, "Models are kept in the platform tables, which this environment does not have.")
        with saving:
            profile.catalog.refresh()
            if key is not None and key not in {e.key for e in catalog_entries(profile)}:
                raise HTTPException(404, f"There is no model {key} in the catalog.")
            try:
                entry, price = model_from_form(body, profile, key,
                                               (services.config.default_model, profile.default_app_model, profile.default_judge_model))
            except ModelInvalid as exc:
                raise HTTPException(422, {"message": "Some fields need attention. Nothing was saved.", "fields": exc.fields}) from None
            services.execute_all(profile.catalog.statements(entry, price, person_name(request, profile) or "lighthouse-app"))
            profile.catalog.refresh()
        record_for_all(request, EDIT, "model", entry.key, "edited" if key else "added")
        log.info("model_saved", extra={"model_key": entry.key, "reason": "edited" if key else "added",
                                       "kpi_name": "model_catalog_saves", "kpi_value": 1})
        return {"key": entry.key}

    @app.post("/api/platform/models", status_code=201)
    def add(request: Request, body: dict = Body(...)):
        return save(request, body, None)

    @app.put("/api/platform/models/{key}")
    def edit(request: Request, key: str = KEY, body: dict = Body(...)):
        return save(request, body, key)
