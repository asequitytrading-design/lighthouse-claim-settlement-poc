"""Use case, dataset and evaluation job routes (X-122, moved from ``create_app``)."""

from __future__ import annotations
from typing import Callable
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from ..access.model import DEFAULT_ORG_ID
from ..impact import Impact, count, named
from ..retirement import UnknownUseCase, UseCasesUnavailable
from .dataset_routes import is_dataset_of
from .job_routes import job_started, requester_of
from .org_scope import locate, scope_of, short
from .experiments import experiments_of_use_cases


class EvalJobRequest(BaseModel):
    prompt_name: str = Field(min_length=1, max_length=300)
    version: str = Field(min_length=1, max_length=20)
    model: str | None = Field(default=None, max_length=100)
    judges: bool = True
    limit: int | None = Field(default=None, ge=1, le=1000)
    dataset: str | None = Field(default=None, max_length=300)  # None = the use case's golden set


def install_use_cases(web):
    _actor = web._actor
    _may = web._may
    _own_prompt = web._own_prompt
    _registry_call = web._registry_call
    _user = web._user
    access = web.access
    app = web.app
    life = web.life
    log = web.log
    retirement = web.retirement
    services = web.services

    @app.get("/api/evals/options")
    def eval_options(request: Request, prompt_name: str | None = None):
        prompt_name = prompt_name or services.profile.prompt_name  # checked like a named one (X-125)
        _own_prompt(prompt_name, request)
        options = services.catalog.eval_options(prompt_name)
        scope = scope_of(request)
        if scope is None:
            return options
        spec = options["spec"]
        golden = spec.get("golden")
        if golden and golden["exists"] and not scope.owns("dataset", golden["name"]):
            # left out, and said so: the dialog must not call it "not adopted yet" (X-126)
            spec = {**{k: v for k, v in spec.items() if k != "golden"}, "golden_unavailable": True}
        return {**options, "spec": spec, "datasets": scope.keep("dataset", options["datasets"])}

    def _run_dataset(prompt_name: str, dataset: str | None, request: Request) -> str | None:
        """The dataset a run of this prompt uses: the chosen one, else the use case's owned golden set (None: the
        seed file). It must be the use case's and the active organization's, as on the dataset routes (X-77)."""
        use_case = short(prompt_name)
        used = dataset or _registry_call(lambda: services.catalog.default_dataset(use_case))
        if used and not _registry_call(lambda: is_dataset_of(services, use_case, used, request)):
            raise HTTPException(
                400,
                f"choose one of {use_case}'s golden datasets"
                if dataset
                else f"The {use_case} golden set is not available to your organization. Choose one of your own "
                "golden datasets, or create one.",
            )
        return used

    def checked_golden_set(
        prompt_name: str,
        version: str | None,
        dataset: str | None,
        request: Request,
        between: Callable[[], None] | None = None,
    ) -> tuple[str | None, int]:
        """Everything Run evaluation checks of a prompt, a version and a golden set, in one place so every way of starting an
        evaluation asks the same: the prompt is one the person works on in the active organization, it has an evaluation
        spec, the version is not retired, the dataset is the use case's and the organization's, and it fits the version.
        Returns the dataset to run (None: the seed file) and how many cases it has; ``between`` runs after the prompt check
        (a model check)."""
        _own_prompt(prompt_name, request, works_on=True)
        if between is not None:
            between()
        if not services.catalog.eval_options(prompt_name)["spec"]["available"]:
            raise HTTPException(400, f"no evaluation spec for {prompt_name}")
        if version and str(version).isdigit():  # retired is final (ADR-037): never evaluated again
            listed = _registry_call(lambda: services.registry_service.versions(prompt_name))
            if any(v["version"] == str(version) and v.get("status") == "retired" for v in listed):
                raise HTTPException(
                    400,
                    f"Version {version} of {short(prompt_name)} is retired; choose a version that is not retired.",
                )
        used = _run_dataset(prompt_name, dataset, request)  # pinned by digest on the run
        check = _registry_call(lambda: services.catalog.eval_check(prompt_name, version, used))
        if not check["ok"]:
            raise HTTPException(
                400, "The golden dataset does not fit this prompt version: " + "; ".join(check["errors"])
            )
        if not str(version or "").isdigit():
            raise HTTPException(400, "only registered versions can be evaluated from the app; register the draft first")
        return used, int(check.get("cases") or 0)

    app.state.checked_golden_set = checked_golden_set  # model assessments choose golden sets the same way (MM10)
    app.state.own_prompt = _own_prompt  # model upgrades ask the same of every prompt they take (MM3)

    @app.post("/api/evals/jobs")
    def eval_job_start(body: EvalJobRequest, request: Request):
        def known_model() -> None:
            if body.model and body.model not in services.offered_models:
                raise HTTPException(400, f"unknown model: {body.model}")

        body.dataset, _ = checked_golden_set(body.prompt_name, body.version, body.dataset, request, between=known_model)
        started = services.start_evaluation(
            requester_of(request),
            {
                "prompt_name": body.prompt_name,
                "version": str(body.version),
                "model": body.model,
                "judges": body.judges,
                "limit": body.limit,
                "dataset": body.dataset,
            },
        )
        return JSONResponse(job_started(services, started), 202)

    @app.get("/api/evals/check")
    def eval_check(request: Request, prompt_name: str, version: str | None = None, dataset: str | None = None):
        _own_prompt(prompt_name, request)
        dataset = _run_dataset(prompt_name, dataset, request)
        return _registry_call(lambda: services.catalog.eval_check(prompt_name, version, dataset))

    from .dataset_routes import install_datasets

    install_datasets(app, services, _registry_call, _user)  # versioned evaluation datasets (US6)

    from .studio import install_studio

    install_studio(app, services, access, _registry_call)  # drafts scorers and golden records for review (US7, US8)

    @app.get("/api/usecases")
    def use_cases(request: Request):
        listed = _registry_call(services.catalog.use_cases)
        scope = scope_of(request)
        if scope:  # the use case is the organization's; its prompt and the prompt's results follow the sharing
            listed = [
                u
                if not u.get("prompt_name") or scope.sees_prompt(u["prompt_name"])
                else {
                    **u,
                    "prompt_hidden": bool((u.get("prompt") or {}).get("registered")),
                    "latest_run": None,
                    "latest_version": None,
                }
                for u in listed
            ]
            listed = [{**u, "can_evaluate": scope.works_on_prompt(u.get("prompt_name"))} for u in listed]
        body = {
            "use_cases": scope.keep("usecase", listed) if scope else listed,
            **experiments_of_use_cases(services, access, request, scope),
        }
        if scope and body["managed"]:  # one made in the app has the prompt of its own name
            hidden = {
                short(p["name"])
                for p in _registry_call(services.registry_service.list_prompts)
                if not scope.sees_prompt(p["name"])
            }
            body["managed"] = [{**e, "prompt_hidden": e.get("use_case_id") in hidden} for e in body["managed"]]
        names = {u.get("use_case") or u["name"] for u in body["use_cases"] if not u.get("error")} | {
            e["use_case_id"] for e in body.get("managed") or [] if e.get("use_case_id")
        }
        return {
            **body,
            "filters": life.filters["use_cases"].as_dict(),
            **life.display(),
            "lifecycle": _use_case_lifecycle(
                request, sorted(names), {e["use_case_id"] for e in body.get("managed") or []}
            ),
        }

    def _use_case_lifecycle(request: Request, names: list[str], made_here: set[str]) -> dict[str, dict]:
        """Status and the Edit / Retire buttons of each use case for the signed-in person (ADR-037): the same rules
        as the routes. A use case of config/evals is edited in its file, never here."""
        try:
            states = services.experiments.states() if services.experiments is not None else {}
        except Exception:  # the buttons still show; nothing is retired that we know of
            states = {}
        out = {}
        for name in names:
            state = states.get(name) or {"status": "active", "retired_at": None, "retired_by": None}
            retired = state["status"] == "retired"
            out[name] = {
                **state,
                "retired_at": str(state["retired_at"]) if state.get("retired_at") else None,
                "can_edit": not retired
                and name in made_here
                and _may(request, "POST", "/api/usecases/{name}/settings", name),
                "edit_note": None if name in made_here else "Defined in config/evals; change it in its file",
                "can_retire": not retired
                and name not in life.protected_use_cases
                and _may(request, "POST", "/api/usecases/{name}/retire", name),
                "retire_note": "The app needs it (config/lifecycle.yaml)" if name in life.protected_use_cases else None,
            }
        return out

    def _use_case_blockers(name: str) -> Impact:
        try:
            return retirement.use_case_blockers(name)
        except UseCasesUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except UnknownUseCase as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/api/usecases/{name}/impact")
    def use_case_impact(name: str):
        """What retiring the use case needs first and what becomes read-only with it."""
        found = _use_case_blockers(name)
        configs = services.eval_configs
        runtime = getattr(services, "access_runtime", None)
        if not found.blockers and configs is not None:
            org_id = (
                locate(runtime.store, "usecase", name)[0]
                if runtime is not None and runtime.store is not None
                else DEFAULT_ORG_ID
            )
            saved = configs.list(org_id, name)
            if saved:
                found.effects.append(
                    f"{count(len(saved), 'saved configuration')} can no longer run: {named(c.name for c in saved)}."
                )
            scorers = services.scorer_review.repository.list(org_id, name) if services.scorer_review is not None else []
            if scorers:
                found.effects.append(
                    f"{count(len(scorers), 'prompt scorer')} can no longer change: {named(s['name'] for s in scorers)}."
                )
        return found.as_dict()

    @app.post("/api/usecases/{name}/retire")
    def use_case_retire(name: str, request: Request):
        """Retire a use case (ADR-037): never deleted, its main row keeps SCD2 history; refused while something relies on it."""
        found, experiments = _use_case_blockers(name), services.experiments
        reasons, steps = found.blockers, found.next
        if reasons:
            log.info("use_case_retire_refused", extra={"use_case_id": name, "reasons": len(reasons)})
            raise HTTPException(
                409,
                f"The use case {name} was not retired because {'; '.join(reasons)}. Nothing was "
                f"changed. Please {', and '.join(steps)}.",
            )
        actor = _actor(request)
        experiments.retire(name, actor)
        runtime = getattr(services, "access_runtime", None)
        if runtime is not None and runtime.store is not None:
            try:
                runtime.store.retire_resource("usecase", name, actor)  # its organization row, like a prompt's
            except Exception as exc:
                log.warning(
                    "use_case_retire_not_recorded", extra={"use_case_id": name, "error_type": type(exc).__name__}
                )
        return {"name": name, "retired": True}

    @app.get("/api/usecases/{name}/dataset")
    def use_case_dataset(name: str):
        return _registry_call(lambda: services.catalog.dataset(name))

    @app.get("/api/prompts/usecases")
    def prompt_use_cases(request: Request):
        """What a prompt of each use case must use and contain, and whether it has one (X-16)."""
        scope = scope_of(request)
        found, notice = _registry_call(lambda: services.catalog.prompt_use_cases(scope.owns if scope else None))
        if scope:
            found = [
                {**u, "prompt_hidden": bool(u.get("registered")) and not scope.sees_prompt(u["prompt_name"])}
                for u in found
            ]
        return {"use_cases": found, "notice": notice}
