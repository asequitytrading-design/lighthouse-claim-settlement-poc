"""What several route modules share (X-120, moved from ``create_app``)."""

from __future__ import annotations
from fastapi import HTTPException, Request
from ..access.model import OUTSIDE
from ..exceptions import (
    ConfigurationError,
    DatasetStoreUnavailable,
    PromptRegistryError,
)
from ..retirement import RetirementService
from .org_scope import prompt_access, scope_of
from types import SimpleNamespace


def route_helpers(app, services, log, access, life):
    def _case_count(found: dict) -> int | None:
        """How many cases the run scored (its rows are per criterion): a trace load is complete with one each."""
        return len({c.get("case_id") for c in found.get("cases") or []}) or None

    from .identity import identity_for

    identity = identity_for(services.profile)

    def _user(request: Request):
        """Who pressed the button (Identity port, R13): the host's signed-in user (Databricks Apps
        by default; platform.identity), else None = the login name. Recorded as recorded_by next
        to the reviewer the form names. With sign-in (ADR-028) the signed-in principal is the user."""
        ctx = getattr(request.state, "access", None)
        if ctx is not None:
            name = ctx.principal.email or ctx.principal.display_name or ctx.principal.principal_id
            return lambda: name
        return identity.as_callable(request.headers)

    def _registry_call(fn):
        try:
            return fn()
        except DatasetStoreUnavailable:
            raise  # catalogued notice (datasets_unavailable), not raw text
        except ConfigurationError as exc:
            raise HTTPException(400, str(exc)) from exc
        except PromptRegistryError as exc:
            log.warning("prompt_registry_call_failed", extra={"error_type": type(exc).__name__})
            raise HTTPException(502, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    def _may(request: Request, method: str, path: str, name: str) -> bool:
        """Would the signed-in person be allowed this route on this prompt (its org and owner)? For showing a
        button only; the route itself is the enforcement point. Without sign-in every button shows, as before."""
        from .auth import resource_for
        from .permissions import ROUTES

        ctx = getattr(request.state, "access", None)
        runtime = getattr(services, "access_runtime", None)
        if ctx is None or runtime is None or runtime.store is None:
            return True
        rule = ROUTES[(method, path)]
        return runtime.authorizer.allows(
            ctx.principal, rule.permission, resource_for(runtime, ctx, rule, {"name": name})
        )

    def _from_outside(request: Request, name: str) -> bool:
        """Shared with the person from another organization: they get the text and versions only (ADR-043)."""
        shared = prompt_access(request)
        return access.enforced and shared is not None and shared.level(name) == OUTSIDE

    def _agent_registry():
        from ..platform.agent_registry import AgentRegistry

        queries = services.queries
        return AgentRegistry(services.platform_sql()[0], queries, services.logger)

    retirement = RetirementService(
        life,
        registry=lambda: services.registry_service,
        list_prompts=lambda: _registry_call(services.registry_service.list_prompts),
        configs=lambda: services.eval_configs,
        experiments=lambda: services.experiments,
        agent_registry=_agent_registry,
        evaluation_running=lambda prompt, number: services.evaluation_running(prompt, number),
        app_prompt=lambda: services.profile.prompt_name,
    )

    def _actor(request: Request) -> str | None:
        """Who did it, for created_by / retired_by (ADR-040): the person's e-mail, not their sign-in ID."""
        from .person import person_name

        return person_name(request, services.profile)

    def _author(request: Request) -> str | None:
        ctx = getattr(request.state, "access", None)
        return ctx.principal.principal_id if ctx is not None else None

    def _own_prompt(name: str | None, request: Request, works_on: bool = False) -> None:
        """A prompt named in a query or body must be one the person sees in the active organization (ADR-043), and
        ``works_on`` it when the request adds to it (an evaluation is recorded as evidence of that prompt)."""
        from ..access.errors import PromptNotShared, PromptViewOnly
        from ..access.model import Decision

        scope = scope_of(request)
        if not name or scope is None or (scope.works_on_prompt(name) if works_on else scope.sees_prompt(name)):
            return
        level = scope.prompts.level(name)
        seen = scope.sees_prompt(name) or level == OUTSIDE
        raise (PromptViewOnly if seen else PromptNotShared)(
            Decision(
                False,
                "eval.run" if works_on else "registry.view",
                "view_only" if seen else "not_shared",
                "a prompt named in the request",
                scope.prompts.principal.principal_id,
                scope.org_id,
            )
        )

    return SimpleNamespace(
        _user=_user,
        _registry_call=_registry_call,
        _case_count=_case_count,
        _may=_may,
        _from_outside=_from_outside,
        _actor=_actor,
        _author=_author,
        _own_prompt=_own_prompt,
        retirement=retirement,
    )
