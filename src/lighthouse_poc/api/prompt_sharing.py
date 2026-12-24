"""Share, clone and hand over prompts (ADR-043, X-44).

    GET    /api/prompts/{name}/shares               the owner, who has access, whom it can be shared with
    POST   /api/prompts/{name}/shares               {access, principal_id | email | everyone}: share, or change the access
    DELETE /api/prompts/{name}/shares/{share_id}    stop sharing
    PUT    /api/prompts/{name}/owner                {principal_id}: another owner (organization administrators)
    POST   /api/prompts/{name}/clone                {version, name, label, copy_records}: a copy that is the person's own

A clone is a new use case of the active organization with the prompt as its version 1: a prompt is tested by its use
case, so a copy needs its own to be tried, evaluated and published without touching the original. The rules are in
``access/sharing.py``.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from ..access.model import DEFAULT_ORG_ID, OUTSIDE, Resource
from ..access.sharing import PromptSharing, ShareRefused, short
from ..exceptions import ConfigurationError
from .org_scope import Owns, claim, dataset_owner, locate, prompt_access, scope_of

PRINCIPAL = r"^[A-Za-z0-9_-]{1,64}$"


class ShareRequest(BaseModel):
    access: str = Field(pattern=r"^(view|edit)$")
    principal_id: str | None = Field(default=None, pattern=PRINCIPAL)
    email: str | None = Field(default=None, max_length=320)
    everyone: bool = False


class OwnerRequest(BaseModel):
    principal_id: str = Field(pattern=PRINCIPAL)


class CloneRequest(BaseModel):
    version: str = Field(pattern=r"^\d{1,9}$")
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{2,59}$")
    label: str = Field(default="", max_length=100)
    copy_records: bool = False


class PromptCloner:
    """Builds the copy: use case, prompt, and the records when they may be copied."""

    def __init__(self, services, log: logging.Logger):
        self.services, self.log = services, log

    def shape_of(self, name: str) -> dict:
        """Inputs and outputs of the prompt's use case; none for a prompt without one."""
        shape = next((s for s in self.services.catalog.use_case_shapes() if s["name"] == short(name)), None)
        return shape or {"input_variables": [], "output_fields": []}

    def records_of(self, name: str, *, owns: Owns) -> list[dict]:
        """The use case's golden dataset (its saved one, else the seed file), as new records."""
        keep = ("inputs", "expectations", "tags")
        try:
            return [
                {k: r[k] for k in keep if r.get(k)}
                for r in self.services.playgrounds.known_records(short(name), owns=owns)
                if r.get("inputs")
            ]
        except ConfigurationError:  # a prompt without a use case has no records
            return []

    def source(self, name: str, version: str) -> dict:
        found = next((v for v in self.services.registry_service.versions(name) if v["version"] == version), None)
        if found is None:
            raise HTTPException(404, "That version was not found. Please reload the page.")
        if found.get("status") == "retired":
            raise HTTPException(409, f"Version {version} is retired; please clone a version that is not retired.")
        return found

    def settings(self, name: str, template: str, inside: bool) -> dict[str, Any]:
        """The copy accepts the same inputs, plus any variable the text uses, so the text is valid as it is.
        What the team wrote about its fields stays in the organization, like its records."""
        shape = self.shape_of(name)
        variables = list(dict.fromkeys([*shape["input_variables"], *re.findall(r"{{\s*(\w+)\s*}}", template)]))
        return {
            "variables": variables,
            "output_fields": list(shape.get("output_fields") or []),
            "decision_field": shape.get("decision_field"),
            "field_meanings": (shape.get("field_meanings") or {}) if inside else {},
        }


def install_prompt_sharing(app: FastAPI, services, log: logging.Logger, call: Callable, user, author) -> None:
    cloner = PromptCloner(services, log)

    def sharing() -> PromptSharing:
        runtime = getattr(services, "access_runtime", None)
        if runtime is None or runtime.store is None:
            raise HTTPException(404, "Sharing needs sign-in, which is not set up in this environment.")
        return PromptSharing(runtime.store, runtime.authorizer)

    def person(request: Request):
        ctx = getattr(request.state, "access", None)
        return ctx.principal if ctx is not None else None

    def known(name: str) -> None:
        if not call(lambda: services.registry_service.versions(name)):
            raise HTTPException(404, "That prompt was not found. Please reload the page.")

    def refused(fn):
        try:
            return fn()
        except ShareRefused as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/prompts/{name}/shares")
    def shares(name: str, request: Request):
        return sharing().listing(person(request), name)

    @app.post("/api/prompts/{name}/shares")
    def share(name: str, body: ShareRequest, request: Request):
        if sum((body.everyone, bool(body.principal_id), bool((body.email or "").strip()))) != 1:
            raise HTTPException(422, "Choose one person, or everyone in the organization.")
        known(name)
        versions = services.registry_service.versions(name)
        if all(v.get("status") == "retired" for v in versions):
            raise HTTPException(
                409, "This prompt is retired, so it cannot be shared any more. Existing access stays as it is."
            )
        refused(
            lambda: sharing().share(person(request), name, body.access, body.principal_id, body.email, body.everyone)
        )
        log.info("prompt_shared", extra={"prompt_name": name, "kpi_name": "prompts_shared", "kpi_value": 1})
        return sharing().listing(person(request), name)

    @app.delete("/api/prompts/{name}/shares/{share_id}")
    def stop(name: str, share_id: str, request: Request):
        sharing().stop(person(request), name, share_id)
        return sharing().listing(person(request), name)

    @app.put("/api/prompts/{name}/owner")
    def owner(name: str, body: OwnerRequest, request: Request):
        known(name)
        refused(lambda: sharing().set_owner(person(request), name, body.principal_id))
        return sharing().listing(person(request), name)

    @app.get("/api/prompts/{name}/clone")
    def clone_options(name: str, request: Request):
        """What the clone dialog needs to know: whether the test records can come along."""
        return {
            "records": len(cloner.records_of(name, owns=dataset_owner(request)))
            if may_copy_records(name, request)
            else 0
        }

    def may_copy_records(name: str, request: Request) -> bool:
        """Records are the organization's: they never leave it with a clone, and need the right to see datasets."""
        if not services.catalog.datasets_available() or not stays_inside(name, request):
            return False
        scope, runtime = scope_of(request), getattr(services, "access_runtime", None)
        return (
            scope is None
            or runtime is None
            or runtime.authorizer.allows(person(request), "dataset.view", Resource.org(scope.org_id))
        )

    def stays_inside(name: str, request: Request) -> bool:
        """The copy is made in the organization the prompt and its use case belong to."""
        scope, shared, runtime = scope_of(request), prompt_access(request), getattr(services, "access_runtime", None)
        if scope is None or shared is None:
            return True
        here = (
            shared.names.get(name)[0] == scope.org_id
            and locate(runtime.store, "usecase", short(name))[0] == scope.org_id
        )
        return here and shared.level(name) != OUTSIDE

    @app.post("/api/prompts/{name}/clone")
    def clone(name: str, body: CloneRequest, request: Request):
        """The route needs the right to read the prompt; creating the copy needs the right to build in the active
        organization (a viewer or reviewer reads a shared prompt but makes no copy)."""
        from ..prompts import qualify_prompt_name

        runtime, ctx = getattr(services, "access_runtime", None), getattr(request.state, "access", None)
        if runtime is not None and ctx is not None:
            here = (
                Resource.org(ctx.active_org.org_id, ctx.active_org.active)
                if ctx.active_org is not None
                else Resource.platform()
            )
            for permission in ("usecase.create", "prompt.create"):
                runtime.authorizer.require(ctx.principal, permission, here)
        if services.experiments is None:
            raise HTTPException(404, "Cloning needs the platform tables, which this environment does not have.")
        found = call(lambda: cloner.source(name, body.version))
        copy = qualify_prompt_name(services.profile.prompt_name, body.name)
        if call(lambda: services.registry_service.prompt_exists(copy)):
            raise HTTPException(409, f"The name {body.name} is already in use. Please choose another one.")
        records = (
            call(lambda: cloner.records_of(name, owns=dataset_owner(request)))
            if body.copy_records and may_copy_records(name, request)
            else []
        )
        org_id = (ctx.org_id if ctx is not None else None) or DEFAULT_ORG_ID
        who = person(request)

        def claimed(use_case_id: str) -> None:
            if runtime is not None and runtime.store is not None:
                runtime.store.assign_resource("usecase", use_case_id, org_id, who.principal_id if who else None)

        settings = cloner.settings(name, found["template"], stays_inside(name, request))
        services.experiments.create(body.name, body.label or body.name, org_id, claimed, settings=settings)
        name_of_user = user(request)
        by = name_of_user() if name_of_user else None
        note = f"Cloned from {short(name)} version {body.version}"
        try:
            created = services.registry_service.create_prompt(
                body.name,
                found["template"],
                note,
                user=by,
                author_principal=author(request),
                chat=bool(found.get("is_chat")),
            )
        except Exception as exc:
            log.error(
                "prompt_clone_incomplete", exc_info=exc, extra={"prompt_name": copy, "error_type": type(exc).__name__}
            )
            raise HTTPException(
                409,
                f"The use case {body.name} was created, but the prompt could not be saved in it. Please open "
                f"the use case and create its prompt there, or clone again under another name.",
            ) from exc
        claim(request, "prompt", created["name"], new=True)
        result = {
            "name": created["name"],
            "version": str(created["version"]),
            "use_case": body.name,
            "records": 0,
            "records_note": None,
        }
        if records:
            try:
                saved = services.catalog.datasets_service.create(
                    body.name,
                    "golden",
                    records,
                    settings["variables"],
                    by,
                    note=f"Copied with {short(name)}: {len(records)} records",
                )
                claim(request, "dataset", saved["name"])
                result["records"] = len(records)
            except Exception as exc:  # the prompt is there; say what is missing
                log.warning(
                    "prompt_clone_records_failed", extra={"prompt_name": copy, "error_type": type(exc).__name__}
                )
                result["records_note"] = (
                    "The prompt was cloned, but its test records could not be copied. You can upload a sample on the use case's page."
                )
        try:
            services.experiment_view.checks_changed(body.name)
        except Exception as exc:  # what MLflow shows about the use case is a help, not the copy
            log.warning("prompt_clone_view_failed", extra={"prompt_name": copy, "error_type": type(exc).__name__})
        log.info("prompt_cloned", extra={"prompt_name": copy, "kpi_name": "prompts_cloned", "kpi_value": 1})
        return result
