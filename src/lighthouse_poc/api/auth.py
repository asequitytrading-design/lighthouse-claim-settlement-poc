"""Sign-in over HTTP: session cookie, CSRF check, /auth and /api/me (ADR-028, item AC3).

  GET  /auth/providers          how to sign in here: provider, dev personas, SSO link
  POST /auth/dev/login          {persona} (identity dev, local profiles only)
  GET  /auth/login              start single sign-on (identity oidc, item AC4)
  GET  /auth/callback           finish single sign-on: verify, sign in, back to the page
  POST /auth/logout             end the session
  GET  /api/me                  who is signed in, orgs, active org, roles, permissions
  GET  /api/bootstrap           what the UI shell needs first, in one call (PF4): /api/me, /auth/providers and the
                                shell's own facts (features, profile) the app passes in
  POST /api/me/org              {org_id}: switch the active organization

Every request passes the middleware: the ``lh_session`` cookie (opaque ID, HttpOnly, SameSite=Lax,
Secure over HTTPS) is resolved to a :class:`SessionContext` on ``request.state.access``. Header
providers (Databricks Apps, ALB OIDC) sign the user in on the first request and set the cookie. A
state-changing ``/api`` request from a signed-in browser must echo the ``lh_csrf`` cookie in the
``X-Lighthouse-CSRF`` header (double submit) once access control is on. That includes the request that starts the
session: it has no token to echo yet, so it is refused, gets the cookies, and the page sends it again (X-75).
"""

from __future__ import annotations

import logging
import secrets
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from ..access.errors import AccessError, NotSignedIn, PermissionDenied
from ..access.model import AccessMode, Decision, Resource
from ..access.providers import DevPersonaProvider, IdentityRejected
from ..access.request_scope import request_scope
from ..access.runtime import AccessRuntime
from ..access.sharing import PromptAccess
from ..access.signin import SessionContext
from .errors import CATALOG, new_reference
from .org_scope import locate
from .permissions import RouteRule, rule_for
from .request_timing import access_timer

SESSION_COOKIE, CSRF_COOKIE, CSRF_HEADER = "lh_session", "lh_csrf", "x-lighthouse-csrf"
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
PUBLIC = ("/auth/",)
PUBLIC_PATHS = frozenset({"/api/health"})  # exact: /api/health/deep needs a signed-in person (PF4)
# The built UI's own files: no person, no data (PF1, ADR-046). Reviewed list; data routes are never on it. A request for
# one skips resolving the session (the statements, and nothing there looks at who asks).
STATIC_PREFIXES = ("/assets/",)
LOOPBACK = {"127.0.0.1", "::1", "localhost", "testclient"}  # testclient: FastAPI's TestClient


class DevLoginRequest(BaseModel):
    persona: str = Field(min_length=1, max_length=60, pattern=r"^[a-z0-9-]+$")


class OrgRequest(BaseModel):
    org_id: str = Field(min_length=1, max_length=63, pattern=r"^[a-z0-9][a-z0-9-]*$")


def _secure(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "") == "https"


def _public(path: str) -> bool:
    return path.startswith(PUBLIC) or path in PUBLIC_PATHS


def set_session_cookies(response, request: Request, token: str, max_age: int) -> None:
    secure = _secure(request)
    response.set_cookie(SESSION_COOKIE, token, max_age=max_age, httponly=True, samesite="lax", secure=secure, path="/")
    response.set_cookie(
        CSRF_COOKIE, secrets.token_urlsafe(24), max_age=max_age, httponly=False, samesite="lax", secure=secure, path="/"
    )


def clear_session_cookies(response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


def refusal_notice(exc: BaseException, logger: logging.Logger) -> JSONResponse:
    """A refused request as its catalogued notice (ADR-023), with a log reference; for other API modules too."""
    return _notice(exc, logger)


def _notice(exc: BaseException, logger: logging.Logger) -> JSONResponse:
    err = CATALOG.classify(exc, reference=new_reference())
    logger.warning(
        "api_request_refused",
        extra={"reference": err.reference, "error_code": err.code, "error_type": type(exc).__name__},
    )
    return JSONResponse(err.body(), status_code=err.status)


def current(request: Request) -> SessionContext | None:
    return getattr(request.state, "access", None)


def match_route(app: FastAPI, scope) -> tuple[Any, dict]:
    """The route a request will reach and its path parameters (None: no route)."""
    from starlette.routing import Match

    for route in app.router.routes:
        found, child = route.matches(scope)
        if found is Match.FULL:
            return route, child.get("path_params", {})
    return None, {}


def resource_for(runtime: AccessRuntime, ctx: SessionContext, rule: RouteRule, params: dict) -> Resource:
    """The prompt, dataset or use case named in the path (its org and owner), else the active org."""
    store = runtime.store
    if rule.resource == "prompt" and params.get("name"):
        return PromptAccess(store, runtime.authorizer, ctx.principal).resource(str(params["name"]))
    if rule.resource and params.get("name"):
        org_id, owner = locate(store, rule.resource, str(params["name"]))
        org = store.get_org(org_id)
        return Resource(
            rule.resource, str(params["name"]), org_id=org_id, owner_id=owner, org_active=org.active if org else True
        )
    if ctx.active_org is not None:
        return Resource.org(ctx.active_org.org_id, ctx.active_org.active)
    return Resource.platform()


def install_access(
    app: FastAPI,
    runtime: AccessRuntime,
    logger: logging.Logger,
    shell: Callable[[], dict[str, Any]] | None = None,
) -> None:
    """``shell``: what ``/api/bootstrap`` adds besides the person and the sign-in options (the app's features and
    profile); it must not read a database or call a workspace, because the UI waits for it before anything else."""
    max_age = int((runtime.signin.lifetime.total_seconds()) if runtime.signin else 0)
    on = runtime.mode is not AccessMode.OFF
    enforce = runtime.mode is AccessMode.ENFORCE

    def guard(request: Request) -> None:
        """Every matched route needs its declared permission (deny by default, ADR-028)."""
        route, params = match_route(app, request.scope)
        if route is None:
            return  # no such route: FastAPI answers 404 / 405
        rule = rule_for(request.method, route.path)
        ctx = current(request)
        if rule is None:
            logger.warning("route_without_permission", extra={"path": route.path, "access_mode": runtime.mode.value})
            if enforce:
                raise PermissionDenied(
                    Decision(
                        False,
                        "undeclared",
                        "undeclared_route",
                        f"{request.method} {route.path} declares no permission",
                        ctx.principal.principal_id if ctx else None,
                        ctx.org_id if ctx else None,
                    )
                )
            return
        if not rule.signed_in:
            return
        if ctx is None:
            if enforce:
                raise NotSignedIn("sign in to continue")
            return  # audit: nobody to attribute; nothing recorded
        if rule.permission is None:
            return
        request.state.access_decision = runtime.authorizer.require(
            ctx.principal, rule.permission, resource_for(runtime, ctx, rule, params)
        )

    @app.exception_handler(AccessError)
    async def access_refused(request: Request, exc: AccessError):
        return _notice(exc, logger)

    @app.middleware("http")
    async def access_session(request: Request, call_next):
        request.state.access = None
        request.state.access_runtime = runtime
        if request.method in ("GET", "HEAD") and request.url.path.startswith(STATIC_PREFIXES):
            return await call_next(request)
        with request_scope():  # what the access layer reads is reused until this request's handler has returned
            return await _handle(request, call_next)

    async def _handle(request: Request, call_next):
        new_token = None
        if runtime.signin is not None:
            token = request.cookies.get(SESSION_COOKIE)

            def resolve():
                found = runtime.signin.resolve(token)
                # header providers sign in on the first request, only once access control is on
                if found is None and on and runtime.provider is not None and not runtime.provider.interactive:
                    identity = runtime.provider.from_headers(request.headers)
                    if identity is not None:
                        return runtime.signin.sign_in(identity)
                return None, found

            try:
                with access_timer():
                    new_token, ctx = await run_in_threadpool(resolve)
            except Exception as exc:  # rejected identity, refused sign-in, store unavailable
                # enforce: refuse with a notice; audit: carry on unsigned (audit mode never blocks)
                if enforce and request.url.path.startswith("/api") and not _public(request.url.path):
                    return _notice(exc, logger)
                logger.warning("access_session_unresolved", extra={"error_type": type(exc).__name__})
                ctx = None
            request.state.access = ctx
            if (
                on
                and ctx is not None
                and request.method in UNSAFE
                and request.url.path.startswith("/api")
                and not _public(request.url.path)
            ):
                sent = request.headers.get(CSRF_HEADER) or ""
                expected = request.cookies.get(CSRF_COOKIE) or ""
                # a session started by this request has had no token yet: whatever it sent is not ours (X-75)
                if new_token is not None or not expected or not secrets.compare_digest(sent, expected):
                    refused = JSONResponse(
                        {
                            "detail": {
                                "code": "csrf_failed",
                                "status": 403,
                                "title": "Please reload the page",
                                "message": "This change did not carry the page's security token, so nothing was changed.",
                                "action": "Please reload the page and try again.",
                                "retryable": True,
                                "reference": new_reference(),
                            }
                        },
                        status_code=403,
                    )
                    if new_token is not None:
                        set_session_cookies(refused, request, new_token, max_age)
                    return refused
        if on:
            try:
                with access_timer():
                    await run_in_threadpool(guard, request)
            except AccessError as exc:
                return _notice(exc, logger)
        ctx = current(request)
        from ..usage import org_scope as usage_org_scope

        with usage_org_scope(ctx.org_id if ctx else None, ctx.principal.principal_id if ctx else None):
            response = await call_next(request)  # model calls are charged to the active org
        if new_token is not None:
            set_session_cookies(response, request, new_token, max_age)
        return response

    def providers_body() -> dict[str, Any]:
        provider = runtime.provider
        body = {
            "access_mode": runtime.mode.value,
            "provider": provider.key if provider else None,
            "available": runtime.available,
            "personas": [],
            "sso": False,
        }
        if isinstance(provider, DevPersonaProvider):
            body["personas"] = [
                {"key": p.key, "name": p.name, "title": p.title} for p in provider.directory.personas if not p.hidden
            ]
        elif provider is not None and provider.key == "oidc":
            body["sso"] = True
        return body

    def me_body(request: Request) -> dict[str, Any]:
        if runtime.signin is None:
            return {"signed_in": False, "access_mode": runtime.mode.value}
        return runtime.signin.me(current(request), runtime.mode.value)

    @app.get("/auth/providers")
    def providers():
        return providers_body()

    @app.post("/auth/dev/login")
    def dev_login(body: DevLoginRequest, request: Request):
        if not isinstance(runtime.provider, DevPersonaProvider) or runtime.signin is None:
            raise HTTPException(404, "dev sign-in is not enabled on this profile")
        client = request.client.host if request.client else ""
        if client not in LOOPBACK or request.headers.get("x-forwarded-for"):
            raise HTTPException(404, "dev sign-in is only available on this computer")
        runtime.ensure_directory()
        try:
            identity = runtime.provider.identify(body.persona)
        except IdentityRejected as exc:
            raise HTTPException(400, "unknown persona") from exc
        token, ctx = runtime.signin.sign_in(identity, request.headers.get("x-request-id"))
        response = JSONResponse(runtime.signin.me(ctx, runtime.mode.value))
        set_session_cookies(response, request, token, max_age)
        return response

    @app.get("/auth/login")
    def sso_login(request: Request, next: str = "/"):
        provider = runtime.provider
        if provider is None or provider.key != "oidc" or runtime.signin is None:
            raise HTTPException(404, "single sign-on is not configured on this profile")
        url, cookie = provider.authorization_url(next)  # item AC4
        response = RedirectResponse(url, status_code=302)
        response.set_cookie(
            provider.STATE_COOKIE,
            cookie,
            max_age=600,
            httponly=True,
            samesite="lax",
            secure=_secure(request),
            path="/auth/",
        )
        return response

    @app.get("/auth/callback")
    def sso_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
        provider = runtime.provider
        if provider is None or provider.key != "oidc" or runtime.signin is None:
            raise HTTPException(404, "single sign-on is not configured on this profile")
        try:
            if error:
                raise IdentityRejected(f"the identity provider ended the sign-in ({error[:40]})")
            runtime.ensure_directory()
            identity, next_path = provider.complete(code, state, request.cookies.get(provider.STATE_COOKIE))
            token, _ = runtime.signin.sign_in(identity, request.headers.get("x-request-id"))
        except AccessError as exc:
            err = CATALOG.classify(exc, reference=new_reference())
            logger.warning(
                "sign_in_failed",
                extra={"reference": err.reference, "error_code": err.code, "error_type": type(exc).__name__},
            )
            response = RedirectResponse(f"/signin?error={err.code}&reference={err.reference}", status_code=302)
            response.delete_cookie(provider.STATE_COOKIE, path="/auth/")
            return response
        response = RedirectResponse(next_path, status_code=302)
        response.delete_cookie(provider.STATE_COOKIE, path="/auth/")
        set_session_cookies(response, request, token, max_age)
        return response

    @app.post("/auth/logout")
    def logout(request: Request):
        if runtime.signin is not None:
            runtime.signin.sign_out(request.cookies.get(SESSION_COOKIE))
        response = JSONResponse({"signed_in": False})
        clear_session_cookies(response)
        return response

    @app.get("/api/me")
    def me(request: Request):
        return me_body(request)

    @app.get("/api/bootstrap")
    def bootstrap(request: Request):
        """The UI's first and only call before the shell shows (PF4): the person (as /api/me), the sign-in options (as
        /auth/providers) and the shell's facts. The session was resolved once by the middleware (PF1)."""
        return {**(shell() if shell else {}), "me": me_body(request), "providers": providers_body()}

    @app.post("/api/me/org")
    def switch_org(body: OrgRequest, request: Request):
        if runtime.signin is None:
            raise HTTPException(404, "access control is not available on this profile")
        ctx = runtime.signin.require(current(request))
        ctx = runtime.signin.switch_org(ctx, body.org_id)
        request.state.access = ctx
        return runtime.signin.me(ctx, runtime.mode.value)
