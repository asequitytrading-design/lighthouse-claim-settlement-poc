"""Job limits (X-68, ADR-051): superadmins change background-job limits in the app.

  GET /api/platform/job-limits           every kind with its limits in force, the deployment's and the saved ones
  PUT /api/platform/job-limits/{kind}    save one kind's values (``*``: every kind); empty values go back to the deployment's

Both need jobs.limits.manage in Platform Team (superadmins), because the limits are the same for every organization.
A save applies in the API at once and in every worker within the tables' time to live; ``max_concurrent`` (row ``*``)
when a worker next starts.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import replace

from fastapi import Body, FastAPI, HTTPException, Request

from ..platform.job_limits import ALL, LimitsInvalid, parse_limit
from .person import person_name
from .platform_scope import record_for_all, require_for_all

MANAGE = "jobs.limits.manage"


def install_job_limits(app: FastAPI, services, log: logging.Logger) -> None:
    saving = threading.Lock()

    def kinds() -> list:
        # a process's own variant of a kind (``chat.turn.local.p<id>``, Q11) takes the kind's limits: not listed
        return sorted((k for k in services.job_service.kinds.all() if ".local." not in k.name), key=lambda k: k.name)

    def view() -> dict:
        service, profile = services.job_service, services.profile
        fair, source = service.fair_use, service.fair_use.source
        deployment = replace(fair, overrides=None)  # what the profile and the code give, without the app's values
        saved = source.get() if source is not None else {}
        rows = source.rows if source is not None else {}

        def stamp(kind: str) -> dict:
            row = rows.get(kind)
            return {"updated_by": row["updated_by"], "updated_at": str(row["updated_at"])} if row else {}

        every = saved.get(ALL)
        out = [
            {
                "kind": ALL,
                "label": "Every job type",
                "saved": every.as_dict() if every else {},
                "deployment": {
                    "per_person": fair.per_person,
                    "per_org": fair.per_org,
                    "queued_per_person": fair.queued_per_person,
                    "max_concurrent": profile.worker.max_concurrent,
                },
                **stamp(ALL),
            }
        ]
        for kind in kinds():
            own = saved.get(kind.name)
            person, org = deployment.limits(kind)
            now_person, now_org = fair.limits(kind)
            out.append(
                {
                    "kind": kind.name,
                    "label": kind.label or kind.name,
                    "saved": own.as_dict() if own else {},
                    "deployment": {"per_person": person, "per_org": org, "queued_per_person": deployment.queued(kind)},
                    "in_force": {"per_person": now_person, "per_org": now_org, "queued_per_person": fair.queued(kind)},
                    **stamp(kind.name),
                }
            )
        return {"editable": source is not None, "kinds": out}

    @app.get("/api/platform/job-limits")
    def show(request: Request):
        require_for_all(request, MANAGE)
        source = services.job_service.fair_use.source
        if source is not None:
            source.refresh()  # the page shows the table as it is (jobs read it in the background)
        return view()

    @app.put("/api/platform/job-limits/{kind}")
    def save(kind: str, request: Request, body: dict = Body(...)):
        require_for_all(request, MANAGE)
        source = services.job_service.fair_use.source
        if source is None:
            raise HTTPException(
                409, "This environment has no platform tables, so its job limits come from its deployment only."
            )
        if kind != ALL and kind not in {k.name for k in kinds()}:
            raise HTTPException(404, "There is no job kind with this name.")
        try:
            limit = parse_limit(kind, body)
        except LimitsInvalid as exc:
            raise HTTPException(
                422, {"message": "Some fields need attention. Nothing was changed.", "fields": exc.fields}
            ) from None
        with saving:
            services.execute_all(
                source.statements(kind, limit, person_name(request, services.profile) or "lighthouse-app")
            )
            source.refresh()
        record_for_all(request, MANAGE, "job_limit", kind, "reset" if limit.empty else "saved")
        log.info(
            "job_limits_saved",
            extra={
                "job_kind": kind,
                "reason": "reset" if limit.empty else "saved",
                "kpi_name": "job_limit_saves",
                "kpi_value": 1,
            },
        )
        return view()
