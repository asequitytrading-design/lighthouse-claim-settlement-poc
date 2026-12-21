"""AI Gateway, connection to Kong (ADR-042).

  GET    /api/platform/gateway/connection        the settings in force, and whether each secret is there (never its value)
  POST   /api/platform/gateway/connection/test   check an entered connection; nothing is saved
  PUT    /api/platform/gateway/connection        check it again, save it, and write the agents into the gateway
  DELETE /api/platform/gateway/connection        back to the deployment's own settings

All of them need gateway.connection.manage in Platform Team, because every organization uses the same gateway.
"""

from __future__ import annotations

import logging
import threading

from fastapi import Body, FastAPI, HTTPException, Request

from ..exceptions import LighthouseError
from ..platform.gateway_connection import ConnectionInvalid, Draft, origin
from ..platform.gateway_probe import GatewayProbe, as_rows, routes_of
from .person import person_name
from .platform_scope import allowed_for_all, record_for_all, require_for_all
from .platform_view import safe_url

MANAGE = "gateway.connection.manage"


def can_configure(request: Request, services) -> bool:
    return getattr(services.profile, "connection", None) is not None and allowed_for_all(request, MANAGE)


def _secret_state(stored: bool, readable: bool, named: str | None, present: bool) -> str:
    if stored:
        return "stored" if readable else "unreadable"
    return "none" if not named else "deployment" if present else "missing"


def install_gateway_connection(app: FastAPI, services, log: logging.Logger, probe=GatewayProbe) -> None:
    saving = threading.Lock()

    def connection(request: Request):
        require_for_all(request, MANAGE)
        live = getattr(services.profile, "connection", None)
        if live is None:
            raise HTTPException(
                409, "This environment's gateway is set up by its deployment, so there is no connection to enter."
            )
        return live

    def agents_in_gateway() -> int:
        try:
            return len(services.gateway_agents.rows())
        except Exception as exc:
            log.warning("gateway_rows_not_read", extra={"error_type": type(exc).__name__})
            return 0

    def view(live) -> dict:
        import os

        now, row = live.get(), live.row
        auth, admin = now.auth, now.admin
        return {
            "source": "app" if row else "deployment",
            "updated_by": row["updated_by"] if row else None,
            "updated_at": str(row["updated_at"]) if row else None,
            "base_url": safe_url(now.base_url),
            "key_header": auth.header or "apikey",
            "managed": admin.kind == "kong",
            "admin_url": safe_url(admin.url),
            "workspace": admin.workspace,
            "environment": admin.environment,
            "models": list(admin.models),
            "agents": agents_in_gateway(),
            "can_store_secrets": live.box.ready,
            "key_state": _secret_state(
                auth.type == "stored", bool(auth.value), auth.env, bool(os.environ.get(auth.env or ""))
            ),
            "token_state": _secret_state(
                admin.token_stored, bool(admin.token), admin.token_env, bool(os.environ.get(admin.token_env or ""))
            ),
        }

    def entered(live, body: dict) -> tuple[Draft, GatewayProbe]:
        live.refresh()
        try:
            draft = live.draft(body)
        except ConnectionInvalid as exc:
            raise HTTPException(
                422, {"message": "Some fields need attention. Nothing was changed.", "fields": exc.fields}
            ) from None
        old, new = live.get().admin, draft.config.admin
        same_place = old.kind == "kong" and (origin(old.url), old.workspace) == (origin(new.url), new.workspace)
        if same_place and new.kind == "kong" and new.environment != old.environment and (n := agents_in_gateway()):
            raise HTTPException(
                422,
                {
                    "message": "Some fields need attention. Nothing was changed.",
                    "fields": {
                        "environment": f"cannot change here: {n} agents are in this Kong under {old.environment}, and their keys would be "
                        "left behind"
                    },
                },
            )
        known = None
        if new.kind == "kong":
            entries, registry = services.agent_registry.entries()
            known = {e.agent_id for e in entries} if registry.get("source") == "registry" else set()
        moved = not same_place or new.environment != old.environment
        return draft, probe(draft.config, routes_of(services.profile), log, known_agents=known, new_target=moved)

    @app.get("/api/platform/gateway/connection")
    def show(request: Request):
        return view(connection(request))

    @app.post("/api/platform/gateway/connection/test")
    def test(request: Request, body: dict = Body(...)):
        _, check = entered(connection(request), body)
        rows = as_rows(check.run())
        return {"passed": check.passed, "checks": rows}

    @app.put("/api/platform/gateway/connection")
    def save(request: Request, body: dict = Body(...)):
        live = connection(request)
        with saving:
            draft, check = entered(live, body)
            rows = as_rows(check.run())
            if not check.passed:
                raise HTTPException(
                    422, {"message": "The connection does not work yet. Nothing was changed.", "checks": rows}
                )
            services.execute_all(live.statements(draft, person_name(request, services.profile) or "lighthouse-app"))
            live.refresh()
        record_for_all(request, MANAGE, "gateway", "connection", "saved")
        log.info(
            "gateway_connection_saved",
            extra={"reason": draft.config.admin.kind, "kpi_name": "gateway_connection_saves", "kpi_value": 1},
        )
        return {**view(live), "checks": rows, "written": write_agents()}

    @app.delete("/api/platform/gateway/connection")
    def reset(request: Request):
        live = connection(request)
        with saving:
            services.execute_all(live.remove_statements())
            live.refresh()
        record_for_all(request, MANAGE, "gateway", "connection", "reset")
        log.info("gateway_connection_reset")
        return {**view(live), "written": write_agents()}

    def write_agents() -> dict | None:
        """The agents go into the gateway now; what fails is tried again by the regular check."""
        gateway = services.gateway_agents
        if not gateway.enabled:
            return None
        try:
            result = gateway.check()
        except LighthouseError:  # logged by the check
            return {"agents": 0, "failed": None}
        return {"agents": result.agents, "failed": result.failed}
