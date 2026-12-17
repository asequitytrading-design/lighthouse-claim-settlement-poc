"""Model catalog page (ADR-040, feature model_catalog): every model with its alias, display name and description.

  GET /api/models/catalog                    every model of config/model_catalog.yaml: role, status, route, price
                                             (read-only, from the catalog and rate card) and its alias row (who, when)
  PUT /api/models/catalog/{model_key}        set alias, display name, description (model.alias.edit): a new SCD2
                                             version in <mkt>.model_alias, then config/model_aliases.yaml
  GET /api/models/catalog/{model_key}/history  every version of the row, newest first

Only the alias, display name and description are edited here; the catalog and rate card stay with their files.
"""
from __future__ import annotations

import logging

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi import Path as PathParam

from ..platform.model_aliases import AliasInvalid

MODEL_PATH = PathParam(max_length=100, pattern=r"^[A-Za-z0-9_.\-]+$")
EDIT = "model.alias.edit"


def install_model_catalog(app: FastAPI, services, log: logging.Logger) -> None:
    def store():
        aliases = services.model_aliases
        if aliases is None:
            raise HTTPException(503, "Model aliases are kept in the platform tables, which this environment does not have.")
        return aliases

    def may_edit(request: Request) -> bool:
        """For showing the Edit button only; the route guard enforces the permission (ADR-028)."""
        runtime, ctx = getattr(request.state, "access_runtime", None), getattr(request.state, "access", None)
        if runtime is None or ctx is None:
            return True
        from .auth import resource_for
        from .permissions import ROUTES
        rule = ROUTES[("PUT", "/api/models/catalog/{model_key}")]
        return runtime.authorizer.allows(ctx.principal, rule.permission, resource_for(runtime, ctx, rule, {}))

    def actor(request: Request) -> str | None:
        from .person import person_name        # the person's e-mail, for created_by / updated_by (ADR-040)
        return person_name(request, services.profile)

    def keys() -> set[str]:
        from ..platform.model_catalog import load_model_catalog
        return {e.key for e in load_model_catalog()}

    @app.get("/api/models/catalog")
    def catalog(request: Request):
        from .platform_view import models_view
        rows = models_view(services.profile, services.config)
        try:
            aliases, notice = store().current(), None
        except HTTPException as exc:
            aliases, notice = {}, exc.detail
        except Exception as exc:                     # schema behind 0024 or warehouse down: the models still list
            log.warning("model_aliases_unavailable", extra={"error_type": type(exc).__name__})
            aliases, notice = {}, "The aliases could not be read right now; the models are listed without them."
        fields = ("alias", "display_name", "description", "created_by", "created_at", "updated_by", "updated_at")
        listed = [{**m, **{f: (str(aliases[m["key"]][f]) if aliases.get(m["key"], {}).get(f) is not None else None)
                           for f in fields}} for m in rows]
        return {"models": listed, "can_edit": may_edit(request) and notice is None, "notice": notice}

    @app.put("/api/models/catalog/{model_key}")
    def edit(request: Request, model_key: str = MODEL_PATH, body: dict = Body(...)):
        try:
            row, file_status = store().set(model_key, body, actor(request), keys())
        except AliasInvalid as exc:
            raise HTTPException(422, {"message": "Some fields need attention. Nothing was saved.", "fields": exc.fields}) from None
        return {"model_key": model_key, "row": {k: (str(v) if v is not None else None) for k, v in (row or {}).items()},
                "file": file_status}

    @app.get("/api/models/catalog/{model_key}/history")
    def history(model_key: str = MODEL_PATH):
        if model_key not in keys():
            raise HTTPException(404, f"There is no model {model_key} in the catalog.")
        return {"model_key": model_key,
                "versions": [{k: (str(v) if v is not None else None) for k, v in r.items()} for r in store().history(model_key)]}
