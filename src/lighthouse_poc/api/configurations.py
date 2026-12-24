"""Evaluation configurations of a use case (US5, ADR-030).

    GET  /api/usecases/{name}/configurations                    saved ones with their runs
    GET  /api/usecases/{name}/configurations/options            what can be chosen
    POST /api/usecases/{name}/configurations                    save a selection (never changed afterwards)
    POST /api/usecases/{name}/configurations/{id}/run           one evaluation job per prompt version and model
    POST /api/usecases/{name}/configurations/{id}/archive       no new runs; its runs stop being approval evidence

Only prompts and datasets of the use case's organization are offered, and only what is offered can be saved.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..access.model import DEFAULT_ORG_ID, EDIT, FULL, Resource
from ..access.runtime import AccessRuntime
from ..eval_config import EvalConfig, EvalConfigInvalid, EvalConfigNotFound, EvalConfigOutdated
from ..exceptions import ConfigurationError, PromptRegistryError
from ..platform.eval_configs import Selection
from ..rubric import Scoring
from .auth import _notice
from .errors import CATALOG
from .org_scope import OrgScope, locate, prompt_access, short

RUNS_SHOWN = 24  # per configuration: the newest result of each version and model


class ScorerChoice(BaseModel):
    source: Literal["spec", "custom"]
    kind: Literal["rubric", "judge"]
    name: str = Field(max_length=100)


class ConfigurationRequest(BaseModel):
    name: str = Field(max_length=200)
    prompt_name: str = Field(max_length=300)
    prompts: list[str] = Field(max_length=50)
    models: list[str] = Field(max_length=50)
    dataset_name: str = Field(max_length=300)
    dataset_version: str = Field(max_length=100)
    scorers: list[ScorerChoice] = Field(max_length=100)
    rubric_weight: float = Field(allow_inf_nan=False)
    judge_weight: float = Field(allow_inf_nan=False)
    pass_threshold: float = Field(allow_inf_nan=False)


def install_configurations(app: FastAPI, services, runtime: AccessRuntime) -> None:
    app.add_exception_handler(EvalConfigNotFound, lambda request, exc: _notice(exc, services.logger))

    def with_points(request: Request, exc: EvalConfigInvalid | EvalConfigOutdated):
        """The notice plus what exactly to correct, or what changed."""
        err = CATALOG.classify(exc)
        body = err.body()
        body["detail"]["errors"] = exc.errors
        return JSONResponse(body, status_code=err.status)

    app.add_exception_handler(EvalConfigInvalid, with_points)
    app.add_exception_handler(EvalConfigOutdated, with_points)

    def configs():
        if services.eval_configs is None:
            raise HTTPException(404, "evaluation configurations need a profile with platform tables")
        return services.eval_configs

    def principal(request: Request):
        ctx = getattr(request.state, "access", None)
        return ctx.principal if ctx is not None else None

    def org_of(use_case: str) -> str:
        configs().experiments.require_use_case(use_case)
        return locate(runtime.store, "usecase", use_case)[0] if runtime.store is not None else DEFAULT_ORG_ID

    def may_archive(request: Request, config: EvalConfig) -> bool:
        who = principal(request)
        if not runtime.enforced or (who is not None and config.created_by == who.principal_id):
            return True
        owner = locate(runtime.store, "usecase", config.use_case_id)[1]
        return runtime.authorizer.allows(
            who, "usecase.edit", Resource("usecase", config.use_case_id, org_id=config.org_id, owner_id=owner)
        )

    def works_on(request: Request):
        """Evaluating a prompt adds evidence to it: the person must own it, have it as "can edit", or see every prompt."""
        shared = prompt_access(request) if runtime.enforced else None
        return (lambda name: True) if shared is None else (lambda name: shared.level(name) in (FULL, EDIT))

    def prompts_of(use_case: str, org_id: str, request: Request) -> list[dict]:
        """A use case of config/evals has one prompt, named in its spec. One made in the app may use any
        prompt of its organization; the prompt with the use case's name comes first."""
        spec, _ = configs().base(use_case)
        listed = [p for p in services.registry_service.list_prompts() if not p.get("error") and not p.get("retired")]
        if spec.source != "platform":
            listed = [p for p in listed if short(p["name"]) == short(spec.prompt_name)]
        elif runtime.store is not None:
            scope = OrgScope(runtime.store, org_id)
            listed = [p for p in listed if scope.owns("prompt", p["name"])]
        allowed = works_on(request)
        listed = [p for p in listed if allowed(p["name"])]
        listed.sort(key=lambda p: (short(p["name"]) != use_case, p["name"]))
        return [
            {
                "name": p["name"],
                "published_version": p.get("published_version"),
                "versions": [
                    str(v["version"])
                    for v in services.registry_service.versions(p["name"])
                    if v.get("status") != "retired"
                ],
            }
            for p in listed
        ]  # never offer a retired one

    def golden_of_another(dataset: str, org_id: str) -> bool:
        """With access enforced, a golden set recorded for another organization (unrecorded: Platform Team's),
        as on the dataset routes (X-77). ``golden:<use case>`` is the seed file in the repository, not a saved set."""
        return (
            runtime.enforced
            and not dataset.startswith("golden:")
            and locate(runtime.store, "dataset", dataset)[0] != org_id
        )

    def datasets_of(use_case: str, org_id: str) -> list[dict]:
        """Saved versions that have their own copy of the records."""
        if not services.catalog.datasets_available():
            return []
        store, found = services.catalog.datasets_service, []
        for d in store.list([use_case], strict=True):
            golden = d["name"] == store.golden_name(use_case)
            if golden and golden_of_another(d["name"], org_id):
                continue
            # names only share a prefix: "intake" would also find the sets of "intake_triage"
            if not golden and (
                runtime.store is None
                or locate(runtime.store, "dataset", d["name"])[0] != org_id
                or any(short(d["name"]).startswith(f"{u}_") for u in longer_names(use_case))
            ):
                continue
            versions = [
                {"version": f"v{v['version']}", "records": v.get("records")}
                for v in store.versions(d["name"])
                if v.get("snapshot")
            ]
            if versions:
                found.append(
                    {"name": d["name"], "label": "golden set" if golden else d["short_name"], "versions": versions}
                )
        return found

    def longer_names(use_case: str) -> list[str]:
        return [u for u in configs().experiments.names() if u.startswith(f"{use_case}_")]

    def options_for(use_case: str, org_id: str, request: Request) -> dict:
        return configs().options(org_id, use_case, prompts_of(use_case, org_id, request), datasets_of(use_case, org_id))

    def shown(config: EvalConfig, request: Request, runs: list[dict]) -> dict:
        newest: dict[tuple, dict] = {}
        for r in runs:  # newest first
            if r["config_id"] == config.config_id:
                newest.setdefault((r["prompt_version"], r["model_key"]), r)
        body = {
            k: v
            for k, v in asdict(config).items()
            if k not in ("created_by", "dataset_digest", "base_version", "org_id")
        }
        return {
            **body,
            "scorers": [
                {"kind": s.kind, "source": s.source, "name": s.name, "version": s.version} for s in config.scorers
            ],
            "can_archive": may_archive(request, config),
            "runs": list(newest.values())[:RUNS_SHOWN],
        }

    @app.get("/api/usecases/{name}/configurations")
    def listed(name: str, request: Request):
        found = configs().list(org_of(name), name)
        runs = configs().runs([c.config_id for c in found])
        return {"configurations": [shown(c, request, runs) for c in found]}

    @app.get("/api/usecases/{name}/configurations/options")
    def options(name: str, request: Request):
        return options_for(name, org_of(name), request)

    @app.post("/api/usecases/{name}/configurations")
    def create(name: str, body: ConfigurationRequest, request: Request):
        org_id = org_of(name)
        who = principal(request)
        choice = Selection(
            body.name,
            body.prompt_name,
            tuple(body.prompts),
            tuple(body.models),
            body.dataset_name,
            body.dataset_version,
            tuple((s.source, s.kind, s.name) for s in body.scorers),
            Scoring(body.rubric_weight, body.judge_weight, body.pass_threshold),
        )
        saved = configs().create(
            org_id, name, choice, options_for(name, org_id, request), who.principal_id if who else None
        )
        return shown(saved, request, [])

    @app.post("/api/usecases/{name}/configurations/{config_id}/run")
    def run(name: str, config_id: str, request: Request):
        from ..prompt_eval import check_variables
        from ..prompts import PromptResolver

        saved = configs().get(org_of(name), name, config_id)
        if golden_of_another(saved.dataset_name, saved.org_id):  # before any record is read
            raise EvalConfigInvalid(
                ["golden dataset: it is not available to your organization; save a configuration with one of your own"]
            )
        ready = configs().prepare(saved)
        config = ready.config
        if not works_on(request)(config.prompt_name):
            raise HTTPException(
                403,
                f"The prompt {short(config.prompt_name)} of this configuration is not shared with you as "
                "Can edit, so nothing was started. Please ask its owner to share it.",
            )
        resolver = PromptResolver(services.registry_service.registry, config.prompt_name)
        prompts = {}
        for ref in config.prompts:
            try:
                found = resolver.resolve(ref)
            except PromptRegistryError as exc:
                raise EvalConfigInvalid(
                    [f"prompt: {config.prompt_name} has no {'published version' if ref == '@champion' else ref}"]
                ) from exc
            prompts[found.label] = found
        for prompt in prompts.values():  # before the first job starts
            try:
                check_variables(ready.spec, prompt, ready.records)
            except ConfigurationError as exc:
                raise EvalConfigInvalid([f"prompt and golden dataset: {exc}"]) from exc
        from .job_routes import job_started, requester_of

        who = requester_of(request)
        jobs = services.start_evaluations(  # all of them or none: a waiting limit leaves nothing queued (X-87)
            who,
            [
                {
                    "prompt_name": config.prompt_name,
                    "version": label,
                    "model": model,
                    "judges": True,
                    "dataset": config.dataset_name,
                    "config_id": config.config_id,
                    "config_name": config.name,
                }
                for label in prompts
                for model in config.models
            ],
        )
        return JSONResponse({"jobs": [job_started(services, j) for j in jobs]}, 202)

    @app.post("/api/usecases/{name}/configurations/{config_id}/archive")
    def archive(name: str, config_id: str, request: Request):
        config = configs().get(org_of(name), name, config_id)
        who = principal(request)
        if not may_archive(request, config):
            runtime.authorizer.require(
                who,
                "usecase.edit",
                Resource("usecase", name, org_id=config.org_id, owner_id=locate(runtime.store, "usecase", name)[1]),
            )
        configs().archive(config, who.principal_id if who else None)
        return {"archived": config_id}
