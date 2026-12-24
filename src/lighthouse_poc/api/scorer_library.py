"""Every scorer of the active organization on one page (X-27).

    GET /api/scorer-library    scorers of all use cases with type, status and latest pass rate

Three sources: ``custom`` (made in the app, versioned and approved), ``configured`` (an evaluation spec of this
platform) and ``built_in`` (always on for a use case made in the app). Creating and changing stay under
``/api/usecases/{name}/scorers`` (``scorers.py``).
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request

from ..access.model import DEFAULT_ORG_ID
from ..builtin_gates import BUILTIN_JUDGES, GateSettings, builtin_gates
from .errors import CATALOG
from .org_scope import scope_of


def scorer_rows(
    specs: list[dict], in_app: list[dict], custom: list[dict], results: list[dict], principal_id: str | None = None
) -> list[dict[str, Any]]:
    """One row per scorer and use case; the organization's own scorers first. ``results``: latest pass rates."""
    latest = {(r["use_case"], r["kind"], r["criterion"]): r for r in results}
    labels = {**{u["name"]: u["name"] for u in specs}, **{u["name"]: u.get("label") or u["name"] for u in in_app}}

    def row(use_case: str, kind: str, name: str, source: str, **more) -> dict:
        found = latest.get((use_case, kind, name)) or {}
        return {
            "use_case": use_case,
            "use_case_label": labels[use_case],
            "kind": kind,
            "name": name,
            "source": source,
            "status": "active",
            "latest_version": None,
            "approved_version": None,
            "own": False,
            **more,
            "pass_rate": found.get("pass_rate"),
            "cases": found.get("cases"),
            "run_id": found.get("run_id"),
            "run_at": found.get("finished_at"),
        }

    rows = [
        row(
            c["use_case_id"],
            c["kind"],
            c["name"],
            "custom",
            status=c["latest_status"],
            latest_version=c["latest_version"],
            approved_version=c["approved_version"],
            own=principal_id is not None and c.get("owner_principal_id") == principal_id,
        )
        for c in custom
        if c["use_case_id"] in labels
    ]
    for u in specs:
        parts = (
            [("gate", g["name"]) for g in u["hard_gates"]]
            + [("rubric", r["name"]) for r in u["rubric"]]
            + [("judge", j) for j in u["judges"]]
        )
        rows += [row(u["name"], kind, name, "configured") for kind, name in parts]
    for u in in_app:
        gates = [g.name for g in builtin_gates(GateSettings(tuple(u["output_fields"]), u["decision_field"]))]
        rows += [
            row(u["name"], kind, name, "built_in")
            for kind, name in [*(("gate", g) for g in gates), *(("judge", j) for j in BUILTIN_JUDGES)]
        ]
    order = {"custom": 0, "configured": 1, "built_in": 2}
    return sorted(rows, key=lambda r: (order[r["source"]], r["use_case_label"].lower(), r["kind"], r["name"]))


def install_scorer_library(app: FastAPI, services) -> None:
    @app.get("/api/scorer-library")
    def scorer_library(request: Request):
        scope = scope_of(request)
        mine = scope.owns if scope else (lambda kind, name: True)
        ctx = getattr(request.state, "access", None)
        org_id = scope.org_id if scope else (ctx.org_id if ctx else None) or DEFAULT_ORG_ID
        notice = None

        def part(read) -> list[dict]:
            """One source that cannot be read leaves the others on the page, with a notice that some are missing."""
            nonlocal notice
            try:
                return read()
            except Exception as exc:
                found = CATALOG.classify(exc)
                services.logger.warning(
                    "scorer_library_incomplete", extra={"reference": found.reference, "error_type": type(exc).__name__}
                )
                notice = notice or found.body()["detail"]
                return []

        specs = [u for u in part(services.catalog.use_cases) if not u.get("error") and mine("usecase", u["name"])]
        stored = services.scorer_review is not None and services.experiments is not None
        in_app = [u for u in part(services.experiments.in_app) if mine("usecase", u["name"])] if stored else []
        custom = part(lambda: services.scorer_review.repository.list(org_id)) if stored else []
        names = [u["name"] for u in [*specs, *in_app]]
        results = part(lambda: services.catalog.scorer_pass_rates(names)) if names else []
        return {
            "scorers": scorer_rows(specs, in_app, custom, results, ctx.principal.principal_id if ctx else None),
            "notice": notice,
            "use_cases": sorted(
                ({"name": u["name"], "label": u.get("label") or u["name"]} for u in [*in_app, *specs]),
                key=lambda u: u["label"].lower(),
            )
            if stored
            else [],
        }
