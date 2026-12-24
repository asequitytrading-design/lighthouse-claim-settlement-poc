"""Model Management, Catalog: list, add and edit models (ADR-041).

  GET  /api/platform/models          every model with its route and price here; what the form offers, and whether to show it
  POST /api/platform/models          add a model (model.catalog.edit in Platform Team)
  PUT  /api/platform/models/{key}    change a model: a new version of its row; an earlier version is never rewritten
  POST /api/platform/models/{key}/retire    no longer offered; refused for a default, while an agent uses it and while
                                            the knowledge index uses it (X-124)

The rules live in :mod:`lighthouse_poc.platform.model_admin`.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import replace

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi import Path as PathParam

from ..impact import Impact, count
from ..platform.model_admin import RETIRED, ModelInvalid, catalog_entries, model_from_form, why_not_retire
from ..platform.model_catalog import STATUSES, TASKS
from ..platform.model_dependents import (
    AGENTS,
    CONFIGURATION,
    CONFIGURATIONS,
    KNOWLEDGE_INDEX,
    PUBLISHED_PROMPTS,
    Found,
    retire_refusal,
)
from ..platform.pricing import PRICE_SOURCES
from .person import person_name
from .platform_scope import allowed_for_all, record_for_all, require_for_all
from .platform_view import models_view

EDIT = "model.catalog.edit"
KEY = PathParam(max_length=100, pattern=r"^[A-Za-z0-9_.\-]+$")


def install_models_admin(app: FastAPI, services, log: logging.Logger) -> None:
    from .model_dependents import model_dependents, platform_defaults  # that module uses this one's EDIT and KEY

    saving = threading.Lock()  # one save at a time, so each version follows the one before it

    @app.get("/api/platform/models")
    def platform_models(request: Request):
        services.live_config.refresh_config(background=True)
        can_edit = services.profile.catalog is not None and allowed_for_all(request, EDIT)
        listed = models_view(services.profile, services.config)
        agents = services.agent_registry.entries()[0] if can_edit else ()
        in_index = embeddings_in_index() if can_edit else None
        for row in listed:  # shown in the question before retiring; checked again when it is done
            row["retire_note"] = why_not_retire(row["key"], defaults(), agents, in_index) if can_edit else None
            if row.get("notice") and not can_edit:
                row["notice"]["edited_by"] = None  # who saved it is for the people who may edit (as in the dialog)
        return {
            "models": listed,
            "can_edit": can_edit,
            "form": {
                "gateway": services.profile.gateway.kind,
                "tasks": sorted(TASKS),
                "statuses": sorted(STATUSES),
                "price_sources": sorted(PRICE_SOURCES),
                "register": register_choices(),  # MM8: the entries a model may name
                "register_mode": services.profile.model_register.mode,
            },
        }

    def register_choices() -> list[dict]:
        found = services.profile.register.get() if getattr(services.profile, "register", None) is not None else None
        return [
            {
                "register_id": e.register_id,
                "label": e.label(),
                "provider": e.provider,
                "type": e.type,
                "status": e.status,
                "versions": e.versions,
                "platforms": list(e.platforms),
            }
            for e in sorted((found or {}).values(), key=lambda e: e.label().casefold())
        ]

    def defaults() -> tuple[str, ...]:
        return services.config.default_model, services.profile.default_app_model, services.profile.default_judge_model

    def embeddings_in_index() -> str | None:
        """The embeddings model the knowledge index uses (X-124), or None; a read that fails says nothing here, the
        retire itself reads again and refuses."""
        key = platform_defaults(services).embeddings
        return key if key and model_dependents(services, log).index_uses(key) else None

    def refuse_in_use(key: str) -> Found:
        """What uses the model, read now; refused for exactly the rows *Who depends on it* marks (MM2)."""
        found = model_dependents(services, log, fresh=True).of(key)
        if AGENTS in found.missing:
            raise HTTPException(
                503,
                "The agents that use this model could not be read, so it was not retired. Please try again in a minute.",
            )
        if KNOWLEDGE_INDEX in found.missing:
            raise HTTPException(
                503,
                "The knowledge index could not be read, so this model was not retired. Please try again in a minute.",
            )
        if reason := retire_refusal(key, found.rows):
            raise HTTPException(409, reason)
        return found

    def save(request: Request, body: dict | None, key: str | None) -> dict:
        """``body`` None: retire the model and keep everything else."""
        require_for_all(request, EDIT)
        profile = services.profile
        if profile.catalog is None:
            raise HTTPException(409, "Models are kept in the platform tables, which this environment does not have.")
        with saving:
            profile.catalog.refresh()
            old = next((e for e in catalog_entries(profile) if e.key == key), None)
            if key is not None and old is None:
                raise HTTPException(404, f"There is no model {key} in the catalog.")
            if body is None and old.status == RETIRED:
                return {"key": key}  # already done, for example in another window
            try:
                entry, price = (
                    (replace(old, status=RETIRED), None)
                    if body is None
                    else model_from_form(body, profile, key, defaults())
                )
            except ModelInvalid as exc:
                raise HTTPException(
                    422, {"message": "Some fields need attention. Nothing was saved.", "fields": exc.fields}
                ) from None
            if old is not None and entry.status == RETIRED != old.status:
                refuse_in_use(key)
            services.execute_all(
                profile.catalog.statements(entry, price, person_name(request, profile) or "lighthouse-app")
            )
            profile.catalog.refresh()
        change = "retired" if body is None else "edited" if key else "added"
        record_for_all(request, EDIT, "model", entry.key, change)
        log.info(
            "model_saved",
            extra={"model_key": entry.key, "reason": change, "kpi_name": "model_catalog_saves", "kpi_value": 1},
        )
        return {"key": entry.key}

    @app.post("/api/platform/models", status_code=201)
    def add(request: Request, body: dict = Body(...)):
        return save(request, body, None)

    @app.put("/api/platform/models/{key}")
    def edit(request: Request, key: str = KEY, body: dict = Body(...)):
        return save(request, body, key)

    @app.get("/api/platform/models/{key}/impact")
    def impact(request: Request, key: str = KEY):
        """What retiring the model needs first; how many saved configurations it would stop."""
        require_for_all(request, EDIT)
        found = Impact()
        try:
            uses = refuse_in_use(key)
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            found.blockers.append(f"The model {exc.detail}".rstrip("."))
            return found.as_dict()
        if CONFIGURATIONS in uses.missing:
            found.effects.append("The saved configurations could not be read: some may use it and stop running.")
        elif used := uses.counts()[CONFIGURATION]:
            found.effects.append(
                f"{count(used, 'saved configuration')} use{'s' if used == 1 else ''} it and can no longer run."
            )
        if PUBLISHED_PROMPTS in uses.missing:  # said, as the page says it (MM2 review)
            found.effects.append("The published prompts could not be read: some may have been approved on this model.")
        return found.as_dict()

    @app.post("/api/platform/models/{key}/retire")
    def retire(request: Request, key: str = KEY):
        return save(request, None, key)
