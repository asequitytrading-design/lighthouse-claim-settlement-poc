"""Prompt, version and review routes (X-120, moved from ``create_app``)."""

from __future__ import annotations
from fastapi import HTTPException, Query, Request
from pydantic import BaseModel, Field
from ..access.model import EDIT, FULL, OUTSIDE
from ..exceptions import (
    PromptRetireRefused,
    PromptVersionNotFound,
)
from ..impact import Impact, count, named
from ..retirement import use_case_retired
from .job_routes import requester_of
from .org_scope import claim, prompt_access, resource_names, scope_of


class NewPromptRequest(BaseModel):
    use_case: str = Field(min_length=1, max_length=100)
    template: str = Field(min_length=1, max_length=50000)
    change_note: str = Field(min_length=1, max_length=1000)


class RetireVersionsRequest(BaseModel):
    versions: list[str] = Field(min_length=1, max_length=500)


class RegisterRequest(BaseModel):
    template: str = Field(min_length=1, max_length=50000)
    change_note: str = Field(min_length=1, max_length=1000)
    base_version: str | None = Field(default=None, max_length=20)


class ReviewRequest(BaseModel):
    run_id: str = Field(min_length=1, max_length=64)
    decision: str = "approved"


class DecisionRequest(ReviewRequest):
    reviewer: str = Field(min_length=1, max_length=200)
    rationale: str = Field(min_length=1, max_length=4000)
    publish: bool = True


def install_prompts(web):
    _actor = web._actor
    _author = web._author
    _case_count = web._case_count
    _from_outside = web._from_outside
    _registry_call = web._registry_call
    _user = web._user
    access = web.access
    app = web.app
    life = web.life
    log = web.log
    retirement = web.retirement
    services = web.services

    def _prompt_buttons(request: Request, names: list[str]) -> dict[str, dict]:
        """What the signed-in person may do with each prompt: the same rules as the routes, with owners, shares and roles
        read once. ``access``: owner | all | edit | view | outside (None without sign-in, when every button shows)."""
        from .permissions import ROUTES

        ctx, shared = getattr(request.state, "access", None), prompt_access(request)
        if shared is None:
            return {
                n: {
                    "can_edit": True,
                    "can_retire": True,
                    "can_retire_prompt": True,
                    "can_share": False,
                    "access": None,
                    "from_org": None,
                    "owner": None,
                }
                for n in names
            }
        routes = {
            "can_edit": "/api/prompts/{name}/versions",
            "can_retire": "/api/prompts/{name}/versions/retire",
            "can_retire_prompt": "/api/prompts/{name}/retire",
            "can_share": "/api/prompts/{name}/shares",
        }
        resources = {n: shared.resource(n) for n in names}
        allowed = iter(
            access.authorizer.allows_many(
                ctx.principal,
                [(ROUTES[("POST", path)].permission, resources[n]) for n in names for path in routes.values()],
            )
        )
        found = {}
        for n in names:
            level, org = resources[n].level, shared.org(resources[n].org_id)
            if not access.enforced:  # audit mode records what it would refuse and hides nothing
                found[n] = {
                    **{button: next(allowed) for button in routes},
                    "access": None,
                    "from_org": None,
                    "owner": _person(resources[n].owner_id),
                }
                continue
            found[n] = {
                **{button: next(allowed) for button in routes},
                "access": "owner" if shared.is_owner(n) else "all" if level == FULL else level,
                "from_org": (org.name if org else None) if level == OUTSIDE else None,
                "owner": _person(resources[n].owner_id),
            }
        return found

    def _person(principal_id: str | None) -> str | None:
        """A person's name for a list; a name is a help, so a store that cannot answer leaves it out."""
        runtime = getattr(services, "access_runtime", None)
        if not principal_id or runtime is None or runtime.store is None:
            return None
        try:
            found = runtime.store.get_principal(principal_id)
        except Exception:
            return None
        return (found.display_name or found.email) if found else None

    def _creators(request: Request, names: list[str]) -> dict[str, str | None]:
        """Who created each prompt: its owner in the organization (the person who created it in the app), else
        the name recorded on its first version, else None (made by a script or before sign-in existed)."""
        runtime = getattr(services, "access_runtime", None)
        owners = resource_names(runtime.store, "prompt") if runtime is not None and runtime.store is not None else None
        people: dict[str, str | None] = {}
        found = {}
        for name in names:
            owner = owners.get(name)[1] if owners is not None else None
            if owner and owner not in people:
                people[owner] = _person(owner)
            if _from_outside(request, name):  # the owner's name only, never who registered a version
                found[name] = people.get(owner)
                continue
            try:
                found[name] = (people.get(owner) if owner else None) or services.registry_service.created_by(name)
            except Exception:
                found[name] = None
        return found

    def _sees_all_prompts(request: Request) -> bool:
        ctx = getattr(request.state, "access", None)
        return (
            scope_of(request) is None
            or "prompt.view.all" in access.authorizer.permissions(ctx.principal, ctx.org_id).all
        )

    @app.get("/api/prompts")
    def prompts(request: Request):
        services.ask_prompt_index_check(requester_of(request))  # PF12: the index is checked when a list is opened
        listed = _registry_call(services.registry_service.list_prompts)
        scope = scope_of(request)
        listed = [p for p in listed if scope.opens_prompt(p["name"])] if scope else listed
        names = [p["name"] for p in listed if not p.get("error")]
        buttons, creators = _prompt_buttons(request, names), _creators(request, names)
        return {
            "prompts": [
                p
                if p.get("error")
                else {
                    **p,
                    **{
                        k: v and not p.get("retired") if k.startswith("can_") else v
                        for k, v in buttons[p["name"]].items()
                    },
                    **({"retired_info": None} if buttons[p["name"]]["access"] == OUTSIDE else {}),
                    "created_by": creators[p["name"]],
                }
                for p in listed
            ],
            "sees_all": _sees_all_prompts(request),
            "filters": life.filters["prompts"].as_dict(),
        }

    @app.get("/api/review/queue")
    def review_queue(request: Request):
        queue = _registry_call(services.registry_service.review_queue)
        scope = scope_of(request)
        if scope and isinstance(queue, dict):
            queue = {k: scope.keep("prompt", v) if isinstance(v, list) else v for k, v in queue.items()}
        if isinstance(queue, dict):
            _mark_decidable(request, queue)
        return queue

    def _mark_decidable(request: Request, queue: dict) -> None:
        """Mark what the signed-in person may act on (AC13): ``can_decide`` (approve a pending version,
        publish an approved one) and ``yours`` (they wrote it). Without a signed-in person every item
        stays decidable, as before access control."""
        from ..access.sod import AUTHOR_TAG, store_version_resource

        ctx = getattr(request.state, "access", None)
        runtime = getattr(services, "access_runtime", None)
        me = ctx.principal.principal_id if ctx is not None else None
        shared = prompt_access(request)
        for key, permission in (("pending", "prompt.version.approve"), ("approved", "prompt.version.publish")):
            for entry in queue.get(key) or []:
                author = entry.get("author_principal_id")
                entry["yours"] = bool(me and author == me)
                entry["can_evaluate"] = (
                    shared is None or not access.enforced or shared.level(entry["name"]) in (FULL, EDIT)
                )
                if shared is None:
                    entry["can_decide"] = True
                    continue
                org_id, owner = shared.names.get(entry["name"])
                resource = store_version_resource(
                    runtime.store,
                    entry["name"],
                    entry["version"],
                    {AUTHOR_TAG: author} if author else {},
                    org_id,
                    owner,
                    shared.level(entry["name"]),
                )
                entry["can_decide"] = runtime.authorizer.allows(ctx.principal, permission, resource)

    def _outside_version(v: dict) -> dict:
        """A version without what the prompt's organization recorded about it: people, reviews and run IDs."""
        return {
            **v,
            "tags": {},
            "review": None,
            "retired": {"by": None, "at": (v.get("retired") or {}).get("at")} if v.get("retired") else None,
        }

    @app.get("/api/prompts/{name}/versions")
    def prompt_versions(name: str, request: Request):
        versions = _registry_call(lambda: services.registry_service.versions(name))
        retired = bool(versions) and all(v.get("status") == "retired" for v in versions)
        buttons = {
            k: v and not retired if k.startswith("can_") else v
            for k, v in _prompt_buttons(request, [name])[name].items()
        }
        if _from_outside(request, name):
            return {
                "name": name,
                "versions": [_outside_version(v) for v in versions],
                "retired": retired,
                "eval_runs": [],
                "deleted_versions": [],
                "created_by": _creators(request, [name])[name],
                "used_by_agents": [],
                **buttons,
            }
        return {
            "name": name,
            "versions": versions,
            "retired": retired,
            "eval_runs": _registry_call(lambda: services.evaluations.runs_for_version(name, None)),
            "deleted_versions": _registry_call(lambda: services.registry_service.deleted_versions(name)),
            "created_by": _creators(request, [name])[name],
            "used_by_agents": retirement.agents_using(name),
            **buttons,
        }

    def _refused(fn):
        try:
            return _registry_call(fn)
        except PromptVersionNotFound as exc:
            raise HTTPException(404, "That prompt or version was not found. Please reload the page.") from exc
        except PromptRetireRefused as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/prompts/{name}/impact")
    def prompt_impact(name: str, versions: str | None = Query(default=None, max_length=2000, pattern=r"^\d+(,\d+)*$")):
        """What retiring these versions (``versions=1,2``), or the whole prompt, needs first and changes."""
        found = Impact()
        try:
            would = _registry_call(
                lambda: (
                    retirement.retire_prompt(name, check=True)
                    if versions is None
                    else retirement.retire_versions(name, versions.split(","), check=True)
                )
            )
        except PromptVersionNotFound as exc:
            raise HTTPException(404, "That prompt or version was not found. Please reload the page.") from exc
        except PromptRetireRefused as exc:
            return Impact(exc.reasons, exc.steps).as_dict()
        configs = services.eval_configs
        if versions is not None and would["unpublished"] and configs is not None:
            waiting = configs.pinning(name, "@champion")
            if waiting:
                found.effects.append(
                    "Saved configurations that run the published version cannot start until another version is "
                    f"published: {named(waiting)}."
                )
        runtime = getattr(services, "access_runtime", None)
        if versions is None and runtime is not None and runtime.store is not None:
            shares = runtime.store.shares_of("prompt", resource_names(runtime.store, "prompt").key(name) or name)
            if shares:
                everyone = any(s.grantee_type == "org" for s in shares)
                found.effects.append(
                    f"It is shared with {'everyone in the organization' if everyone else count(len(shares), 'person', 'people')}; "
                    "they can no longer use it either."
                )
        return found.as_dict()

    @app.post("/api/prompts/{name}/versions/retire")
    def prompt_versions_retire(name: str, body: RetireVersionsRequest, request: Request):
        """Retire the chosen versions (not every remaining one: that is retiring the prompt). Nothing is deleted."""
        who = _user(request)
        result = _refused(lambda: retirement.retire_versions(name, body.versions, who() if who else None))
        if result.get("unpublished"):
            services.prompt_published()  # the published version went: the copilot reloads
            result["release"] = services.releases.prompt_retired(name, _actor(request))
        return result

    def _record_retired(name: str, request: Request) -> str:
        """The prompt's main row (org_resource, SCD2) gets its retired version (ADR-037). Without platform tables the
        registry tags are the only record, and the answer says so."""
        runtime = getattr(services, "access_runtime", None)
        if runtime is None or runtime.store is None:
            log.warning("prompt_retire_not_recorded", extra={"prompt_name": name, "reason": "no access store"})
            return "skipped"
        try:
            runtime.store.retire_resource("prompt", name, _actor(request))
        except Exception as exc:  # the registry already shows it retired; say what is missing
            log.error("prompt_retire_not_recorded", extra={"prompt_name": name, "error_type": type(exc).__name__})
            return "failed"
        return "recorded"

    @app.post("/api/prompts/{name}/retire")
    def prompt_retire(name: str, request: Request):
        """Retire the whole prompt, also its only or published version, unless the app, a live agent, a saved
        configuration or a running evaluation needs it. Nothing is deleted; retired is final."""
        who = _user(request)
        result = _refused(lambda: retirement.retire_prompt(name, who() if who else None))
        services.prompt_published()  # the copilot reloads prompts on its next turn
        return {
            **result,
            "record": _record_retired(name, request),
            "release": services.releases.prompt_retired(name, _actor(request)),
        }

    @app.get("/api/prompts/{name}/versions/{version}")
    def prompt_version(name: str, version: str, request: Request):
        found = _registry_call(lambda: services.registry_service.version_detail(name, version))
        return {**_outside_version(found), "eval_runs": []} if _from_outside(request, name) else found

    @app.post("/api/prompts/{name}/versions/{version}/review")
    def prompt_review(name: str, version: str, body: ReviewRequest):
        return _registry_call(lambda: services.registry_service.review(name, version, body.run_id, body.decision))

    @app.post("/api/prompts/{name}/versions/{version}/decision")
    def prompt_decision(name: str, version: str, body: DecisionRequest, request: Request):
        principals = _separation_of_duties(request, name, version, body.decision, body.publish)
        result = _registry_call(
            lambda: services.registry_service.decide(
                name,
                version,
                body.run_id,
                body.decision,
                body.reviewer,
                body.rationale,
                body.publish,
                user=_user(request),
                principals=principals,
            )
        )
        if not result.get("recorded"):
            raise HTTPException(409, result)
        _reload_traces(request, body.run_id, name)
        if result.get("published"):
            services.prompt_published()
            result["release"] = services.releases.published(name, _actor(request))
        return result

    @app.post("/api/prompts/{name}/versions/{version}/publish")
    def prompt_publish(name: str, version: str, request: Request):
        _separation_of_duties(request, name, version, "approved", publish=True, approve=False)
        result = _registry_call(lambda: services.registry_service.publish(name, version, user=_user(request)))
        services.prompt_published()
        return {**result, "release": services.releases.published(name, _actor(request))}

    def _reload_traces(request: Request, run_id: str, prompt_name: str) -> None:
        """A decision adds the reviewer's assessment to the run's traces (ADR-016): their kept copy is loaded again,
        so the results page shows it. Never fails the decision, which is already recorded."""
        try:
            found = services.dashboards.eval_run(run_id) or {}
            services.load_run_traces(requester_of(request), run_id, prompt_name, cases=_case_count(found))
        except Exception as exc:  # noqa: BLE001 - the page loads them on its next open after the copy ages out
            services.logger.warning(
                "eval_traces_reload_not_queued", extra={"run_id": run_id, "error_type": type(exc).__name__}
            )

    def _separation_of_duties(
        request: Request, name: str, version: str, decision: str, publish: bool, approve: bool = True
    ) -> dict | None:
        """The version's author approves or publishes it only where the organization allows
        self-approval (ADR-028 rule 2 AC8, ADR-029 AC13). Returns the org, author and reviewer principal
        IDs and whether it is a self-approval, for the release decision (None: nobody signed in)."""
        from ..access.sod import decision_principals, require_decision, store_version_resource

        ctx = getattr(request.state, "access", None)
        runtime = getattr(services, "access_runtime", None)
        if ctx is None or runtime is None or runtime.store is None:
            return None
        shared = prompt_access(request)
        org_id, owner = resource_names(runtime.store, "prompt").get(name)
        tags = _registry_call(lambda: services.registry_service.version_tags(name, version))
        resource = store_version_resource(
            runtime.store, name, version, tags, org_id, owner, shared.level(name) if shared else None
        )
        if approve:
            require_decision(runtime.authorizer, ctx.principal, decision, resource, publish=publish)
        else:
            runtime.authorizer.require(ctx.principal, "prompt.version.publish", resource)
        return decision_principals(resource, ctx.principal.principal_id, decision)

    from .prompt_sharing import install_prompt_sharing

    install_prompt_sharing(app, services, log, _registry_call, _user, _author)  # share, clone, owner (ADR-043)

    @app.post("/api/prompts/{name}/versions")
    def prompt_register(name: str, body: RegisterRequest, request: Request):
        _registry_call(lambda: services.catalog.check_template(name.rsplit(".", 1)[-1], body.template))
        who = _user(request)
        return _registry_call(
            lambda: services.registry_service.register(
                name,
                body.template,
                body.change_note,
                body.base_version,
                user=who() if who else None,
                author_principal=_author(request),
            )
        )

    @app.post("/api/prompts")
    def prompt_create(body: NewPromptRequest, request: Request):
        scope = scope_of(request)
        if use_case_retired(lambda: services.experiments, body.use_case):
            raise HTTPException(
                409, f"The use case {body.use_case} is retired; create the prompt for another use case."
            )
        if (scope and not scope.owns("usecase", body.use_case)) or not _registry_call(
            lambda: services.catalog.check_template(body.use_case, body.template)
        ):
            raise HTTPException(400, f"unknown use case {body.use_case}")
        who = _user(request)
        created = _registry_call(
            lambda: services.registry_service.create_prompt(
                body.use_case,
                body.template,
                body.change_note,
                user=who() if who else None,
                author_principal=_author(request),
            )
        )
        claim(request, "prompt", (created or {}).get("name") if isinstance(created, dict) else None, new=True)
        return created
