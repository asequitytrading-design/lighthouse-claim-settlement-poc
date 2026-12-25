"""Every route declares what it needs (ADR-028, item AC5).

``ROUTES`` maps (method, route path) to a :class:`RouteRule`. The guard in ``api/auth.py`` matches
the request to its route, builds the resource (the active organization, or the prompt, dataset or
use case named in the path, with its organization and owner from ``org_resource``) and asks the
authorizer. A route missing from the map is refused (deny by default) and a test walks every route
of the app, so a new route cannot ship without a permission.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RouteRule:
    permission: str | None  # None: no permission (public, or any signed-in person)
    resource: str | None = None  # prompt | dataset | usecase: named by the path parameter ``name``
    signed_in: bool = True  # False: public (sign-in pages, health, the single-page app)


PUBLIC = RouteRule(None, signed_in=False)
SIGNED_IN = RouteRule(None)


def _r(permission: str, resource: str | None = None) -> RouteRule:
    return RouteRule(permission, resource)


ROUTES: dict[tuple[str, str], RouteRule] = {
    # background jobs (Q4): JobService scopes them (own; the org's with job.view.all) and checks job.cancel per job
    ("GET", "/api/jobs"): _r("job.view"),
    ("GET", "/api/jobs/summary"): _r("job.view"),  # Activity's score cards (Q5); scoped in JobService
    ("GET", "/api/jobs/stream"): _r("job.view"),
    ("GET", "/api/jobs/{job_id}"): _r("job.view"),
    ("GET", "/api/jobs/{job_id}/impact"): _r("job.view"),
    ("POST", "/api/jobs/{job_id}/cancel"): _r("job.view"),
    # sign-in and the app shell
    ("GET", "/auth/providers"): PUBLIC,
    ("POST", "/auth/dev/login"): PUBLIC,
    ("GET", "/auth/login"): PUBLIC,
    ("GET", "/auth/callback"): PUBLIC,
    ("POST", "/auth/logout"): PUBLIC,
    ("GET", "/api/me"): PUBLIC,  # answers "not signed in" itself
    ("POST", "/api/me/org"): SIGNED_IN,  # membership checked by the sign-in service
    ("GET", "/api/bootstrap"): PUBLIC,  # the shell's first call (PF4): answers "not signed in" itself, like /api/me
    ("GET", "/api/health"): PUBLIC,  # liveness only (PF4)
    ("GET", "/api/health/deep"): SIGNED_IN,  # configuration, connection and store state
    ("GET", "/{path:path}"): PUBLIC,  # the built UI (its API calls are checked)
    ("GET", "/assets"): PUBLIC,  # the built UI's scripts and styles (static mount)
    # admin error details (AC7): the endpoint checks error.details.view in the failed request's org
    ("GET", "/api/errors/{reference}"): SIGNED_IN,
    # access administration (AC6): signed in here; AccessAdmin and the endpoint check the org rules
    ("GET", "/api/access/roles"): SIGNED_IN,
    ("GET", "/api/access/orgs"): SIGNED_IN,
    ("POST", "/api/access/orgs"): SIGNED_IN,
    ("GET", "/api/access/orgs/{org_id}/impact"): SIGNED_IN,
    ("GET", "/api/access/bindings/{binding_id}/impact"): SIGNED_IN,
    ("POST", "/api/access/orgs/{org_id}/name"): SIGNED_IN,
    ("POST", "/api/access/orgs/{org_id}/status"): SIGNED_IN,
    ("POST", "/api/access/orgs/{org_id}/settings"): SIGNED_IN,
    ("GET", "/api/access/orgs/{org_id}/members"): SIGNED_IN,
    # people (UM2): AccessAdmin checks who manages whom (UM-D6); another org's person or org answers "not found"
    ("GET", "/api/access/orgs/{org_id}/people"): SIGNED_IN,
    ("POST", "/api/access/orgs/{org_id}/people"): SIGNED_IN,
    ("POST", "/api/access/orgs/{org_id}/people/import"): SIGNED_IN,  # UM3: AccessAdmin checks every row
    ("GET", "/api/access/orgs/{org_id}/people/import/{job_id}"): SIGNED_IN,  # Q9: the admin's own import job
    ("GET", "/api/access/people/template.csv"): SIGNED_IN,
    ("POST", "/api/access/orgs/{org_id}/people/{principal_id}"): SIGNED_IN,
    ("POST", "/api/access/orgs/{org_id}/people/{principal_id}/status"): SIGNED_IN,
    ("GET", "/api/access/orgs/{org_id}/people/{principal_id}/impact"): SIGNED_IN,
    ("DELETE", "/api/access/orgs/{org_id}/people/{principal_id}"): SIGNED_IN,
    ("GET", "/api/access/platform/people"): _r("access.grant.any"),  # superadmins only
    ("POST", "/api/access/platform/people"): _r("access.grant.any"),
    ("GET", "/api/access/people/{principal_id}/move/impact"): _r("access.grant.any"),  # UM4: superadmins only
    ("POST", "/api/access/people/{principal_id}/move"): _r("access.grant.any"),
    ("DELETE", "/api/access/bindings/{binding_id}"): SIGNED_IN,
    ("GET", "/api/access/orgs/{org_id}/mappings"): SIGNED_IN,
    ("POST", "/api/access/orgs/{org_id}/mappings"): SIGNED_IN,
    ("DELETE", "/api/access/orgs/{org_id}/mappings/{mapping_id}"): SIGNED_IN,
    ("GET", "/api/access/audit"): SIGNED_IN,
    # agents and conversations (conversation ownership: AC10)
    ("POST", "/api/warmup"): _r("agent.invoke"),
    ("POST", "/api/chat"): _r("agent.invoke"),
    ("GET", "/api/sessions"): _r("agent.invoke"),
    ("GET", "/api/sessions/{session_id}"): _r("agent.invoke"),
    ("GET", "/api/sessions/{session_id}/turns/{turn_id}"): _r("agent.invoke"),  # Q11: the person's own turn
    ("DELETE", "/api/sessions/{session_id}"): _r("agent.invoke"),
    ("GET", "/api/agents"): _r("agent.view"),
    ("GET", "/api/agents/marketplace"): _r("agent.view"),  # active organization's agents only
    ("GET", "/api/agents/marketplace/{agent_id}/prompt"): _r("agent.view"),
    ("GET", "/api/agents/marketplace/options"): _r("agent.view"),
    ("POST", "/api/agents/marketplace"): _r("agent.create"),  # in the active organization
    # edit / delete: the endpoint checks agent.edit on the agent (its org and owner: developers own theirs)
    ("PUT", "/api/agents/marketplace/{agent_id}"): SIGNED_IN,
    ("GET", "/api/agents/marketplace/{agent_id}/impact"): SIGNED_IN,
    ("POST", "/api/agents/marketplace/{agent_id}/retire"): SIGNED_IN,
    # the agent's key in the AI gateway (ADR-039): the endpoint checks agent.edit on the agent
    ("POST", "/api/agents/marketplace/{agent_id}/gateway-key"): SIGNED_IN,
    ("DELETE", "/api/agents/marketplace/{agent_id}/gateway-key"): SIGNED_IN,
    ("PUT", "/api/agents/marketplace/{agent_id}/gateway-models"): SIGNED_IN,
    ("POST", "/api/agents/marketplace/{agent_id}/gateway-stop"): _r(
        "org.settings.manage"
    ),  # active organization's agents
    ("POST", "/api/agents/marketplace/{agent_id}/gateway-resume"): _r("org.settings.manage"),
    # models, playground
    ("GET", "/api/models"): _r("registry.view"),
    ("POST", "/api/playground"): _r("playground.run"),
    ("POST", "/api/playground/run"): _r("playground.run"),
    ("GET", "/api/playground/history"): _r("playground.run"),  # the person's own runs only (Q7)
    ("GET", "/api/playground/history/{job_id}"): _r("playground.run"),
    ("GET", "/api/playground/prompts"): _r("registry.view"),  # the published prompts: a read (Home lists them too)
    ("GET", "/api/playground/cases"): _r("playground.run"),
    # observability
    ("GET", "/api/usage/summary"): _r("dashboard.view"),
    ("GET", "/api/usage/recent"): _r("dashboard.view"),
    ("GET", "/api/cache"): _r("dashboard.view"),
    ("DELETE", "/api/cache"): _r("org.settings.manage"),
    ("GET", "/api/traces/recent"): _r("trace.view"),
    ("GET", "/api/dashboard"): _r("dashboard.view"),
    ("GET", "/api/dashboard/calls"): _r("dashboard.view"),
    # platform pages
    ("GET", "/api/platform/models"): _r("registry.view"),
    ("POST", "/api/platform/models"): SIGNED_IN,  # the endpoint checks model.catalog.edit in Platform Team
    ("PUT", "/api/platform/models/{key}"): SIGNED_IN,
    ("GET", "/api/platform/models/{key}/impact"): SIGNED_IN,
    ("POST", "/api/platform/models/{key}/retire"): SIGNED_IN,
    ("GET", "/api/platform/model-register"): _r("registry.view"),  # MM8
    ("GET", "/api/platform/model-register/{register_id}"): _r("registry.view"),
    ("POST", "/api/platform/model-register"): SIGNED_IN,  # the endpoint checks model.register.propose in Platform Team
    ("PUT", "/api/platform/model-register/{register_id}"): SIGNED_IN,
    ("POST", "/api/platform/model-upgrades"): _r("eval.run"),  # MM3: an upgrade belongs to the person's organization
    ("GET", "/api/platform/model-upgrades"): _r("eval.view"),
    ("GET", "/api/platform/model-upgrades/{upgrade_id}"): _r("eval.view"),
    ("POST", "/api/platform/model-upgrades/{upgrade_id}/items/{prompt}/evaluate"): _r("eval.run"),
    ("POST", "/api/platform/model-upgrades/{upgrade_id}/cancel"): _r("eval.run"),
    ("GET", "/api/platform/model-upgrades/{upgrade_id}/impact"): _r("eval.run"),
    # MM5: the decision is checked on the prompt version, the switch and the rollback on each agent, in the route (SIGNED_IN here)
    ("POST", "/api/platform/model-upgrades/{upgrade_id}/items/{prompt}/decision"): SIGNED_IN,
    ("GET", "/api/platform/model-upgrades/{upgrade_id}/items/{prompt}/switch/impact"): _r("eval.view"),
    ("POST", "/api/platform/model-upgrades/{upgrade_id}/items/{prompt}/switch"): SIGNED_IN,
    ("GET", "/api/platform/model-upgrades/{upgrade_id}/items/{prompt}/rollback/impact"): _r("eval.view"),
    ("POST", "/api/platform/model-upgrades/{upgrade_id}/items/{prompt}/rollback"): SIGNED_IN,
    ("GET", "/api/platform/model-parameters"): _r("registry.view"),  # MM10
    ("POST", "/api/platform/model-parameters"): SIGNED_IN,
    ("PUT", "/api/platform/model-parameters/{key}"): SIGNED_IN,  # the endpoint checks model.parameter.manage
    ("GET", "/api/platform/model-assessments"): _r("registry.view"),
    ("GET", "/api/platform/model-assessments/{assessment_id}"): _r("registry.view"),
    ("POST", "/api/platform/model-assessments/estimate"): SIGNED_IN,  # the endpoints check model.assess
    ("POST", "/api/platform/model-assessments"): SIGNED_IN,
    ("POST", "/api/platform/model-assessments/{assessment_id}/cancel"): SIGNED_IN,
    ("PUT", "/api/platform/model-assessments/{assessment_id}/facts"): SIGNED_IN,
    ("GET", "/api/platform/model-register/template"): _r("registry.view"),  # MM9
    ("GET", "/api/platform/model-register/export"): _r("registry.view"),
    ("GET", "/api/platform/model-register/decisions/export"): _r("registry.view"),  # MM11: the council's records
    ("POST", "/api/platform/model-register/confirm"): SIGNED_IN,  # the endpoints check model.register.decide
    ("POST", "/api/platform/model-register/{register_id}/decision"): SIGNED_IN,
    ("GET", "/api/platform/model-register/{register_id}/impact"): SIGNED_IN,
    (
        "POST",
        "/api/platform/model-register/import",
    ): SIGNED_IN,  # the endpoint checks model.register.propose in Platform Team
    ("PUT", "/api/platform/models/{key}/notice"): SIGNED_IN,  # the endpoint checks model.catalog.edit in Platform Team
    ("DELETE", "/api/platform/models/{key}/notice"): SIGNED_IN,
    ("GET", "/api/platform/models/{key}/notice/impact"): SIGNED_IN,
    ("GET", "/api/platform/models/{key}/dependents"): _r("registry.view"),  # rows filtered by organization (MM2)
    ("GET", "/api/platform/gateway"): _r("dashboard.view"),
    (
        "GET",
        "/api/platform/gateway/connection",
    ): SIGNED_IN,  # the endpoints check gateway.connection.manage in Platform Team
    ("POST", "/api/platform/gateway/connection/test"): SIGNED_IN,
    ("GET", "/api/platform/job-limits"): SIGNED_IN,  # the endpoints check jobs.limits.manage in Platform Team (X-68)
    ("PUT", "/api/platform/job-limits/{kind}"): SIGNED_IN,
    ("PUT", "/api/platform/gateway/connection"): SIGNED_IN,
    ("DELETE", "/api/platform/gateway/connection"): SIGNED_IN,
    ("GET", "/api/platform/gateway/agents"): _r("agent.view"),  # active organization's agents only
    ("GET", "/api/platform/gateway/models"): _r("dashboard.view"),
    ("PUT", "/api/platform/gateway/models/{route}"): _r("gateway.model.manage"),  # for every organization
    ("POST", "/api/platform/gateway/check"): _r("org.settings.manage"),
    ("GET", "/api/platform/doctor"): _r("doctor.run"),
    ("POST", "/api/platform/doctor/run"): _r("doctor.run"),
    ("GET", "/api/cli/context"): _r("registry.view"),
    # prompt registry and review (separation of duties on the version: AC8)
    ("GET", "/api/prompts"): _r("registry.view"),
    ("POST", "/api/prompts"): _r("prompt.create"),
    ("GET", "/api/prompts/usecases"): _r("registry.view"),
    ("GET", "/api/review/queue"): _r("registry.view"),
    ("GET", "/api/prompts/{name}/versions"): _r("registry.view", "prompt"),
    ("POST", "/api/prompts/{name}/versions"): _r("prompt.edit", "prompt"),
    ("GET", "/api/prompts/{name}/versions/{version}"): _r("registry.view", "prompt"),
    ("GET", "/api/prompts/{name}/impact"): _r("prompt.version.retire", "prompt"),  # asked before retiring (X-46)
    ("POST", "/api/prompts/{name}/versions/retire"): _r("prompt.version.retire", "prompt"),
    ("POST", "/api/prompts/{name}/retire"): _r("prompt.retire", "prompt"),
    # sharing (ADR-043); clone: reading the source here, the endpoint also checks prompt.create in the active organization
    ("GET", "/api/prompts/{name}/shares"): _r("prompt.share", "prompt"),
    ("POST", "/api/prompts/{name}/shares"): _r("prompt.share", "prompt"),
    ("DELETE", "/api/prompts/{name}/shares/{share_id}"): _r("prompt.share", "prompt"),
    ("PUT", "/api/prompts/{name}/owner"): _r("prompt.owner.assign", "prompt"),
    ("GET", "/api/prompts/{name}/clone"): _r("registry.view", "prompt"),
    ("POST", "/api/prompts/{name}/clone"): _r("registry.view", "prompt"),
    ("POST", "/api/prompts/{name}/versions/{version}/review"): _r("prompt.version.review", "prompt"),
    ("POST", "/api/prompts/{name}/versions/{version}/decision"): _r("prompt.version.approve", "prompt"),
    ("POST", "/api/prompts/{name}/versions/{version}/publish"): _r("prompt.version.publish", "prompt"),
    # evaluations
    ("GET", "/api/evals/runs"): _r("eval.view"),
    ("GET", "/api/evals/runs/{run_id}"): _r("eval.view"),
    ("GET", "/api/evals/runs/{run_id}/traces"): _r("eval.view"),
    ("POST", "/api/evals/runs/{run_id}/traces/reload"): _r("eval.view"),
    ("GET", "/api/evals/options"): _r("eval.view"),
    ("GET", "/api/evals/check"): _r("eval.run"),
    ("POST", "/api/evals/jobs"): _r("eval.run"),
    # experiments: the endpoint checks usecase.experiment.assign in Platform Team, whatever org is active (US2)
    ("GET", "/api/experiments"): SIGNED_IN,
    ("POST", "/api/experiments/{experiment_id}/label"): SIGNED_IN,
    ("POST", "/api/experiments/{experiment_id}/assign"): SIGNED_IN,
    ("POST", "/api/experiments/{experiment_id}/unassign"): SIGNED_IN,
    # datasets and use cases
    ("GET", "/api/datasets"): _r("dataset.view"),
    ("POST", "/api/datasets"): _r("dataset.create"),
    ("POST", "/api/datasets/preview"): _r("dataset.create"),  # use case and dataset of the body: checked in the route
    ("GET", "/api/datasets/jobs/{job_id}"): SIGNED_IN,  # Q9: the person's own dataset jobs only
    ("GET", "/api/datasets/{name}"): _r("dataset.view", "dataset"),
    ("POST", "/api/datasets/{name}/records"): _r("dataset.record.edit", "dataset"),
    ("POST", "/api/datasets/{name}/changes"): _r("dataset.record.edit", "dataset"),
    ("GET", "/api/datasets/{name}/versions"): _r("dataset.view", "dataset"),
    ("GET", "/api/datasets/{name}/diff"): _r("dataset.view", "dataset"),
    ("GET", "/api/usecases"): _r("usecase.view"),
    ("POST", "/api/usecases"): _r("usecase.create"),
    ("POST", "/api/usecases/{name}/settings"): _r("usecase.edit", "usecase"),
    ("GET", "/api/usecases/{name}/impact"): _r("usecase.retire", "usecase"),
    ("POST", "/api/usecases/{name}/retire"): _r("usecase.retire", "usecase"),  # ADR-037
    # scorers: the endpoints also check scorer.edit on an existing scorer, and who may approve (US4)
    ("GET", "/api/scorer-library"): _r("usecase.view"),  # filtered to the active organization
    ("GET", "/api/scorers/format"): _r("usecase.view"),
    ("POST", "/api/scorers/validate"): _r("scorer.create"),
    ("GET", "/api/usecases/{name}/scorers"): _r("usecase.view", "usecase"),
    ("POST", "/api/usecases/{name}/scorers"): _r("scorer.create", "usecase"),
    ("POST", "/api/usecases/{name}/scorers/trial"): _r("eval.run", "usecase"),
    ("GET", "/api/usecases/{name}/scorers/jobs/{job_id}"): _r("eval.run", "usecase"),  # own trials, checks (Q8)
    ("GET", "/api/usecases/{name}/scorers/{scorer}"): _r("usecase.view", "usecase"),
    ("GET", "/api/usecases/{name}/scorers/{scorer}/versions/{version}"): _r("usecase.view", "usecase"),
    ("POST", "/api/usecases/{name}/scorers/{scorer}/versions/{version}/check"): _r("eval.run", "usecase"),
    ("GET", "/api/usecases/{name}/scorers/{scorer}/versions/{version}/impact"): _r("usecase.view", "usecase"),
    ("POST", "/api/usecases/{name}/scorers/{scorer}/versions/{version}/decision"): _r(
        "scorer.version.reject", "usecase"
    ),
    # evaluation configurations: saving one chooses what counts as a test, like starting an evaluation (US5);
    # the endpoint lets only its author or someone with usecase.edit archive it
    ("GET", "/api/usecases/{name}/studio"): _r("studio.use", "usecase"),
    ("POST", "/api/usecases/{name}/studio/scorers"): _r("studio.use", "usecase"),
    ("GET", "/api/usecases/{name}/studio/jobs/{job_id}"): _r("studio.use", "usecase"),  # own drafts (Q8)
    ("POST", "/api/usecases/{name}/studio/records"): _r(
        "studio.use", "usecase"
    ),  # a dataset of the body: checked in the route
    ("GET", "/api/usecases/{name}/configurations"): _r("usecase.view", "usecase"),
    ("GET", "/api/usecases/{name}/configurations/options"): _r("eval.run", "usecase"),
    ("POST", "/api/usecases/{name}/configurations"): _r("eval.run", "usecase"),
    ("POST", "/api/usecases/{name}/configurations/{config_id}/run"): _r("eval.run", "usecase"),
    ("POST", "/api/usecases/{name}/configurations/{config_id}/archive"): _r("eval.run", "usecase"),
    ("GET", "/api/usecases/{name}/dataset"): _r("usecase.view", "usecase"),
    ("GET", "/api/usecases/{name}/dataset-template"): _r("usecase.view", "usecase"),
    ("POST", "/api/usecases/{name}/golden/adopt"): _r("usecase.edit", "usecase"),
}


def rule_for(method: str, path: str) -> RouteRule | None:
    if method == "HEAD":
        method = "GET"
    return ROUTES.get((method, path))
