"""The model behind each gateway alias (revision 0024, ADR-039): chosen in Nebula, written to the gateway.

Agents call an alias (``small``), so it can move to another model without a change in any agent. Only the model's name
changes: its provider, address and credentials stay in the gateway. The models to choose from are the
connection's offered models (ADR-042), at first the profile's ``gateway.admin.models``.

An alias whose model the profile names (``upstream_model``, the judges) is fixed: evaluations send that name, the
gateway refuses any other, and scores are comparable only while the judge stays the same.
"""

from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from ..exceptions import GatewayAdminError, GatewayAdminOff
from .gateway_admin import GatewayAdmin

TABLE = "gateway_model"


@dataclass(frozen=True)
class GatewayAlias:
    """One route of the gateway that agents and the platform call."""

    route: str
    names: tuple[str, ...]  # the logical model names that use it
    fixed_model: str | None = None  # named by the profile: not changed here


def aliases_of(profile: Any) -> tuple[GatewayAlias, ...]:
    found: dict[str, GatewayAlias] = {}
    for name, model in (getattr(profile, "models", None) or {}).items():
        if model.kind == "gateway" and model.route:
            known = found.get(model.route)
            found[model.route] = GatewayAlias(
                model.route,
                (*(known.names if known else ()), name),
                (known and known.fixed_model) or model.upstream_model,
            )
    return tuple(found.values())


class ModelChangeRefused(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class GatewayModels:
    def __init__(
        self,
        admin: GatewayAdmin,
        aliases: tuple[GatewayAlias, ...] | Callable[[], tuple[GatewayAlias, ...]],
        choices: tuple[str, ...] | Callable[[], tuple[str, ...]],
        query: Callable[[str], list[dict]],
        execute: Callable[[list[str]], Any],
        table: Callable[[], str],
        dialect: Callable[[], Any],
        logger: logging.Logger,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ):
        self.admin = admin
        self._choices = choices if callable(choices) else lambda: choices
        self._aliases = aliases if callable(aliases) else lambda: aliases  # a model added in the app is one more
        self._query, self._execute, self._table, self._dialect = query, execute, table, dialect
        self._logger, self._clock, self._changing = logger, clock, threading.Lock()

    @property
    def aliases(self) -> tuple[GatewayAlias, ...]:
        return self._aliases()

    @property
    def choices(self) -> tuple[str, ...]:
        return self._choices()

    def chosen(self) -> dict[str, dict]:
        """The newest change of each alias."""
        return {
            r["route"]: r
            for r in self._query(
                f"SELECT route, model, previous_model, changed_by, changed_at FROM (SELECT g.*, row_number() OVER "
                f"(PARTITION BY route ORDER BY changed_at DESC, change_id) AS newest FROM {self._table()} g) c WHERE newest = 1"
            )
        }

    def change(self, route: str, model: str, actor: str) -> str:
        """Let the alias use another model: "in_sync", or "failed" when the gateway takes it at a later check."""
        if not self.admin.enabled:
            raise GatewayAdminOff("gateway.admin.kind is none")
        alias = next((a for a in self.aliases if a.route == route), None)
        if alias is None:
            raise ModelChangeRefused("alias_unknown", f"There is no alias {route} in this environment.")
        if alias.fixed_model:
            raise ModelChangeRefused(
                "alias_fixed",
                f"{route} always uses {alias.fixed_model}, because evaluations depend "
                "on it. It is set in Model Management, Catalog.",
            )
        if model not in self.choices:
            raise ModelChangeRefused("model_not_offered", f"{model} is not one of the models this gateway offers.")
        with self._changing:
            before, known = self.admin.model_of(route), self.chosen().get(route)
            if before is None:
                raise ModelChangeRefused(
                    "alias_not_changeable",
                    f"The gateway has no single model behind {route}, so it cannot be changed here.",
                )
            if before == model and (known is None or known["model"] == model):
                return "in_sync"
            q = self._dialect().literal
            values = (str(uuid.uuid4()), route, model, before, actor, self._clock())
            self._execute(
                [
                    f"INSERT INTO {self._table()} (change_id, route, model, previous_model, changed_by, changed_at)\n"
                    f"SELECT {', '.join(q(v) for v in values)}"
                ]
            )
            self._logger.info(
                "gateway_model_changed",
                extra={"model_alias": route, "principal_id": actor, "reason": f"{before} -> {model}"},
            )
            try:
                self.admin.set_model(route, model)
            except GatewayAdminError as exc:  # the choice stands; the regular check tries again
                self._logger.warning("gateway_model_not_written", extra={"model_alias": route, "reason": exc.code})
                return "failed"
            return "in_sync"

    def check(self) -> tuple[int, int]:
        """Give each alias its chosen model back: (corrected, failed). Aliases nobody changed here stay as they are."""
        corrected = failed = 0
        with self._changing:
            free = {a.route for a in self.aliases if not a.fixed_model}
            for route, row in self.chosen().items():
                if route not in free or row["model"] not in self.choices:
                    continue  # fixed or withdrawn since: the gateway keeps what it has
                try:
                    now = self.admin.model_of(route)
                    if now is not None and now != row["model"]:
                        self.admin.set_model(route, row["model"])
                        corrected += 1
                except GatewayAdminError as exc:
                    failed += 1
                    self._logger.warning("gateway_model_not_written", extra={"model_alias": route, "reason": exc.code})
        return corrected, failed

    def listed(self) -> list[dict]:
        """Each alias for the pages. ``model`` is what the gateway has; None when it did not answer."""
        chosen, rows, down = self.chosen(), [], None
        for alias in self.aliases:
            model = None
            if down is None:
                try:
                    model = self.admin.model_of(alias.route)
                except GatewayAdminError as exc:  # one answer is enough to know: no wait per alias
                    down = exc.code
            row = chosen.get(alias.route) if not alias.fixed_model else None
            wanted = row["model"] if row and row["model"] in self.choices else None
            rows.append(
                {
                    "route": alias.route,
                    "names": list(alias.names),
                    "model": model,
                    "wanted": wanted,
                    "status": "failed" if down else "waiting" if wanted and wanted != model else "in_sync",
                    "reason": down,
                    "changeable": not alias.fixed_model and (down is not None or model is not None),
                    "fixed": bool(alias.fixed_model),
                    "changed_at": str(row["changed_at"]) if row else None,
                }
            )
        return rows
