"""Model Management, Upgrade readiness: who depends on a model (MM2).

  GET /api/platform/models/{key}/dependents?kind=&limit=&offset=   what uses the model, paged; registry.view

A person sees their own organization's agents, configurations and published prompts, and the platform's defaults;
people who may edit the catalog in Platform Team also get how many each organization has. The Catalog's retire refusal
and its ``/impact`` read the same rows (:func:`model_dependents`), so the page and the refusal always agree. The rules
live in :mod:`lighthouse_poc.platform.model_dependents`.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request

from ..access.model import DEFAULT_ORG_ID
from ..platform.model_admin import catalog_entries
from ..platform.model_dependents import DEFAULT, KINDS, PUBLISHED_PROMPT, Defaults, Dependent, ModelDependents
from .models_admin import EDIT, KEY
from .org_scope import scope_of
from .platform_scope import allowed_for_all

PAGE_SIZES = (10, 25, 50, 100)


def platform_defaults(services) -> Defaults:
    profile = services.profile
    platform = getattr(profile, "platform", None)
    return Defaults(
        chat=getattr(services.config, "default_model", None),
        app=profile.default_app_model,
        judge=profile.default_judge_model or None,
        embeddings=getattr(platform, "embedding_model", None) if platform is not None else None,
    )


def model_dependents(services, log: logging.Logger, fresh: bool = False) -> ModelDependents:
    """The service, wired to this app. ``fresh``: read now (before a change such as retiring); else a page may use
    reads up to half a minute old."""
    if services.profile.platform is None:
        query = None
    elif fresh:
        query = services.sql.read
    else:
        query = lambda sql: services.sql.query(sql, ttl=30)  # noqa: E731
    agents = services.fresh_agents if fresh else services.agent_registry.entries
    return ModelDependents(query, services.queries, agents, lambda: platform_defaults(services), log)


def _store(request: Request):
    runtime = getattr(request.state, "access_runtime", None)
    return getattr(runtime, "store", None)


class _Names:
    """Display names of owners and organizations, looked up once per request; never an e-mail."""

    def __init__(self, store):
        self.store, self._people, self._orgs = store, {}, {}

    def person(self, principal_id: str | None) -> str | None:
        if not principal_id or self.store is None:
            return None
        if principal_id not in self._people:
            try:
                found = self.store.get_principal(principal_id)
            except Exception:  # a name is a nicety: the row stays
                found = None
            self._people[principal_id] = (found.display_name or None) if found is not None else None
        return self._people[principal_id]

    def org(self, org_id: str | None) -> str | None:
        if org_id is None:
            return None
        if org_id not in self._orgs:
            try:
                found = self.store.get_org(org_id) if self.store is not None else None
            except Exception:
                found = None
            self._orgs[org_id] = found.name if found is not None else org_id
        return self._orgs[org_id]


def _org_of(row: Dependent) -> str | None:
    return None if row.kind == DEFAULT else row.org_id or DEFAULT_ORG_ID


def install_model_dependents(app: FastAPI, services, log: logging.Logger) -> None:
    @app.get("/api/platform/models/{key}/dependents")
    def dependents(
        request: Request,
        key: str = KEY,
        kind: str | None = Query(None, max_length=40),
        limit: int = Query(10, ge=1, le=100),
        offset: int = Query(0, ge=0),
    ):
        if kind and kind not in KINDS:
            raise HTTPException(422, f"Choose one of: {', '.join(KINDS)}.")
        if key not in {e.key for e in catalog_entries(services.profile)}:
            raise HTTPException(404, f"There is no model {key} in the catalog.")
        found = model_dependents(services, log).of(key)
        scope = scope_of(request)
        mine = [r for r in found.rows if scope is None or _org_of(r) in (None, scope.org_id)]
        listed = [r for r in mine if not kind or r.kind == kind]
        page = listed[offset : offset + limit]
        names = _Names(_store(request))
        by_org = None
        if allowed_for_all(request, EDIT):  # the catalog's editors see how far a model reaches
            counted: dict[str, int] = {}
            for r in found.rows:
                if (org := _org_of(r)) is not None:
                    counted[org] = counted.get(org, 0) + 1
            by_org = [{"org_id": o, "name": names.org(o), "count": n} for o, n in sorted(counted.items())]
        log.info(
            "model_dependents_listed",
            extra={
                "model_key": key,
                "count": len(listed),
                "returned": len(page),
                "unreadable": ",".join(found.missing) or None,
            },
        )
        return {
            "model_key": key,
            "rows": [_row(r, names, scope, offset + i) for i, r in enumerate(page)],
            "total": len(listed),
            "limit": limit,
            "offset": offset,
            "counts": {k: sum(r.kind == k for r in mine) for k in KINDS},
            "blocks_retire": sum(r.blocks_retire for r in mine),
            "missing": found.missing,
            "by_org": by_org,
        }


def _row(r: Dependent, names: _Names, scope=None, position: int = 0) -> dict[str, Any]:
    body = r.as_dict()
    body.pop("owner_id"), body.pop("owner_team")
    org = _org_of(r)
    body |= {"org_id": org, "org_name": names.org(org), "owner": names.person(r.owner_id) or r.owner_team}
    if r.kind == PUBLISHED_PROMPT:
        # a prompt is seen by its owner, the people it is shared with and prompt.view.all (ADR-043): the row stays, so the
        # count is honest, but nothing that names the prompt or leads to it
        hidden = scope is not None and not scope.sees_prompt(r.name)
        body["prompt_hidden"] = hidden
        if hidden:
            body |= {"id": f"hidden-{position}", "name": "", "version": None, "agent_id": None, "owner": None}
    return body
