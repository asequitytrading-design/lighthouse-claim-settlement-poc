"""The decision on a prompt's model, the switch of its agents and the way back (MM5, MM-D4, MM-D5, MM-D8).

``UpgradeDecisions`` works on one item of an upgrade (MM3). The decision is the item's own: it is stored on the item and never
on the prompt version, so a rejected model leaves the prompt's decision and ``@champion`` as they were. It rests on the same
evidence checks as a release (X-91, X-80), run on the candidate run. Switching gives every agent of the prompt in this
organization that runs on the old model a new version with the replacement (nothing is edited in place); rolling back gives
them the previous value again, as one more version each.

Who may decide and who may edit an agent is the caller's to say: it hands in the checks. What is written for the agents and for
the item is one list of statements, so a failure changes no agent (as far as the store can promise it: on Postgres one
transaction).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Mapping, Protocol, Sequence

from ...impact import Impact, count, named
from .records import OPEN
from .rules import (
    APPROVED,
    EVALUATING,
    FAILED,
    OUTDATED,
    REJECTED,
    ROLLED_BACK,
    SWITCHED,
    TO_REVIEW,
    EvidenceRefused,
    UpgradeClosed,
    UpgradeInvalid,
    UpgradeNotReady,
)
from .service import ItemView, ModelUpgrades
from .store import UpgradeStore

DECISIONS = ("approved", "rejected")
RATIONALE_MIN, RATIONALE_MAX = 5, 1000
WHY_NOT = {
    EVALUATING: "An evaluation of this prompt is still running.",
    FAILED: "An evaluation of this prompt failed or has no run; evaluate it again first.",
    OUTDATED: "The published version or the golden set is no longer the one evaluated; evaluate it again first.",
    SWITCHED: "The agents of this prompt already use the replacement; roll back first.",
    ROLLED_BACK: "The agents of this prompt were switched and rolled back; this upgrade is finished with it.",
}


@dataclass(frozen=True)
class AgentRef:
    """An agent as the switch needs it."""

    agent_id: str
    name: str
    model_key: str | None  # its own model; None: it follows the app's default
    version: int
    retired: bool = False
    org_id: str | None = None
    owner_principal_id: str | None = None


class Agents(Protocol):
    def running_on(self, org_id: str, prompt_name: str, model_key: str) -> list[AgentRef]:
        """The organization's agents that are not retired, run the prompt, and run on the model (or follow a default
        that is the model)."""

    def get(self, agent_id: str) -> AgentRef | None: ...

    def default_model(self) -> str | None:
        """The model the agents without a model of their own follow now (the app's default chat model)."""

    def new_versions(
        self, refs: Sequence[AgentRef], models: Mapping[str, str | None], actor: str
    ) -> tuple[list[str], dict[str, int]]:
        """The statements that give each agent a new version with its model from ``models`` (a model key, or None to follow
        the app's default), and the number of each new version."""

    def run(self, statements: list[str]) -> None:
        """All of them or, where the store cannot promise it, in a safe order."""

    def saved(self, agent_ids: Sequence[str], actor: str) -> None:
        """What follows an edited agent (prompt releases, the gateway); never fails the switch."""


class Evidence(Protocol):
    def check(self, prompt_name: str, version: str, run_id: str, decision: str) -> list[tuple[str, bool, str]]:
        """The evidence checks of a release decision on one run: (name, passed, detail); writes nothing."""


Authorize = Callable[[AgentRef], None]


class UpgradeDecisions:
    def __init__(
        self,
        upgrades: ModelUpgrades,
        store: UpgradeStore,
        agents: Agents,
        evidence: Evidence,
        retired: Callable[[str], bool],
        logger: logging.Logger,
    ):
        self._upgrades, self._store, self._agents, self._evidence = upgrades, store, agents, evidence
        self._retired, self.logger = retired, logger
        self._changing = upgrades.changing  # shared with evaluate again and cancel: each reads the item first

    # ------------------------------------------------------------ decide
    def decide(
        self, org_id: str, upgrade_id: str, prompt: str, decision: str, rationale: str, by: str, self_approved: bool
    ) -> ItemView:
        """Approve or reject the replacement for one prompt. The caller has checked that the person may (MM-D4)."""
        errors: dict[str, str] = {}
        if decision not in DECISIONS:
            errors["decision"] = "Choose approved or rejected."
        reason = " ".join((rationale or "").split())
        if not RATIONALE_MIN <= len(reason) <= RATIONALE_MAX:
            errors["rationale"] = f"Say why, in {RATIONALE_MIN} to {RATIONALE_MAX} characters."
        if errors:
            raise UpgradeInvalid(errors)
        with self._changing:
            view = self._ready(org_id, upgrade_id, prompt, (TO_REVIEW, APPROVED, REJECTED))
            if decision == "approved":
                self._replacement_ok(view)
            failed = [
                f"{name}: {detail}"
                for name, passed, detail in self._evidence.check(
                    prompt,
                    view.item.prompt_version,
                    view.candidate_run or "",
                    decision,
                )
                if not passed
            ]
            if failed:
                raise EvidenceRefused(failed)
            self._store.set_decision(
                upgrade_id, prompt, decision, by, reason, self_approved, expect_candidate_job=view.item.candidate_job_id
            )
            written = self._upgrades.item_view(org_id, upgrade_id, prompt).item
            if written.candidate_job_id != view.item.candidate_job_id or written.decision != decision:
                raise UpgradeNotReady(  # another process evaluated it again while the evidence was checked
                    "The prompt was evaluated again while this was being decided, so nothing was decided. "
                    "Look at the new evaluation and decide again."
                )
            self._upgrades.settle(org_id, upgrade_id, by)
        self.logger.info(
            "model_upgrade_decided",
            extra={
                "upgrade_id": upgrade_id,
                "model_key": view.upgrade.replacement_key,
                "reason": decision,
                "kpi_name": "model_upgrade_decisions",
                "kpi_value": 1,
            },
        )
        return self._upgrades.item_view(org_id, upgrade_id, prompt)

    # ------------------------------------------------------------ switch
    def switch_impact(self, org_id: str, upgrade_id: str, prompt: str) -> Impact:
        """What a switch does, asked before it is done: the same checks as ``switch``, nothing written."""
        impact = Impact()
        view = self._upgrades.item_view(org_id, upgrade_id, prompt)
        problem = self._switch_problem(view)
        if problem:
            impact.block(problem, "Nothing to switch.")
            return impact
        up = view.upgrade
        agents = self._agents.running_on(org_id, prompt, up.model_key)
        if not agents:
            impact.effects.append(
                f"No agent of this prompt runs on {up.model_key}. The switch only records that the replacement is in use."
            )
        else:
            impact.effects.append(
                f"{count(len(agents), 'agent')} {'gets' if len(agents) == 1 else 'get'} a new version with {up.replacement_key} as its model: {named(a.name for a in agents)}."
            )
            impact.effects.append(
                f"Their chat answers with {up.replacement_key} at once. A rollback gives them {up.model_key} again, "
                "as one more version each, until that model is retired or one of them is changed by hand."
            )
        return impact

    def switch(self, org_id: str, upgrade_id: str, prompt: str, by: str, may_edit: Authorize) -> list[AgentRef]:
        """Give the prompt's agents the replacement. ``may_edit`` raises for an agent the person may not edit: then no agent
        changes at all."""
        with self._changing:
            view = self._upgrades.item_view(org_id, upgrade_id, prompt)
            problem = self._switch_problem(view)
            if problem:
                raise UpgradeNotReady(problem)
            up = view.upgrade
            agents = self._agents.running_on(org_id, prompt, up.model_key)
            for agent in agents:
                may_edit(agent)
            statements, made = self._agents.new_versions(agents, {a.agent_id: up.replacement_key for a in agents}, by)
            record = [
                {
                    "agent_id": a.agent_id,
                    "name": a.name,
                    "previous_model": a.model_key,
                    "from_version": a.version,
                    "version": made[a.agent_id],
                }
                for a in agents
            ]
            self._agents.run(
                [*statements, self._store.switched(upgrade_id, prompt, record, by, datetime.now(timezone.utc))]
            )
            self._after([a.agent_id for a in agents], by)
            self._upgrades.settle(org_id, upgrade_id, by)
        self.logger.info(
            "model_upgrade_switched",
            extra={
                "upgrade_id": upgrade_id,
                "model_key": up.replacement_key,
                "count": len(agents),
                "kpi_name": "model_upgrade_switches",
                "kpi_value": 1,
            },
        )
        return agents

    def _switch_problem(self, view: ItemView) -> str | None:
        """Why the agents cannot be switched now, or None: the one question ``switch`` and its impact both ask."""
        if view.upgrade.status != OPEN:
            return f"This upgrade is {view.upgrade.status}."
        if view.state != APPROVED:
            return WHY_NOT.get(view.state) or "The replacement is not approved for this prompt yet: decide first."
        try:
            self._readable(view)
            self._replacement_ok(view)
        except UpgradeNotReady as exc:
            return str(exc)
        return None

    # ------------------------------------------------------------ rollback
    def rollback_impact(self, org_id: str, upgrade_id: str, prompt: str) -> Impact:
        impact = Impact()
        view = self._upgrades.item_view(org_id, upgrade_id, prompt)
        try:
            agents, skipped = self._rollback_plan(view)
        except UpgradeNotReady as exc:
            impact.block(str(exc), "Nothing to roll back.")
            return impact
        up = view.upgrade
        if agents:
            impact.effects.append(
                f"{count(len(agents), 'agent')} {'gets' if len(agents) == 1 else 'get'} {up.model_key} again, as one more "
                f"version each: {named(a.name for a in agents)}."
            )
            models, recorded = self._rollback_models(view, agents), {r["agent_id"]: r for r in view.item.agents}
            pinned = [a.name for a in agents if recorded[a.agent_id]["previous_model"] is None and models[a.agent_id]]
            if pinned:
                impact.effects.append(
                    f"The app's default model is no longer {up.model_key}, so {named(pinned)} "
                    f"{'is' if len(pinned) == 1 else 'are'} set to {up.model_key} as their own model (they followed the "
                    "default before the switch)."
                )
        else:
            impact.effects.append("No agent is left to change; the rollback only records that it was done.")
        if skipped:
            impact.effects.append(f"Not changed, as they are retired or gone: {named(skipped)}.")
        return impact

    def _rollback_plan(self, view: ItemView) -> tuple[list[AgentRef], list[str]]:
        """The agents a rollback gives the previous model back, and the names of those it skips (retired or gone); or
        UpgradeNotReady with the reason. The one question ``rollback`` and its impact both ask."""
        problem = self._rollback_problem(view)
        if problem:
            raise UpgradeNotReady(problem)
        up, recorded = view.upgrade, {r["agent_id"]: r for r in view.item.agents}
        agents: list[AgentRef] = []
        skipped: list[str] = []
        for agent_id, record in recorded.items():
            now = self._agents.get(agent_id)
            if now is None or now.retired:
                skipped.append(record.get("name") or agent_id)
                continue
            if now.version != record["version"] or now.model_key != up.replacement_key:
                raise UpgradeNotReady(
                    f"{now.name} was changed after the switch (it is at version {now.version}, the switch made version "
                    f"{record['version']}), so nothing was rolled back. Change it back by hand."
                )
            agents.append(now)
        return agents, skipped

    def _rollback_models(self, view: ItemView, agents: Sequence[AgentRef]) -> dict[str, str | None]:
        """The model each agent gets back. An agent that had a model of its own gets that one. One that followed the
        app's default gets "follow the default" again only while the default still is the old model; once the default
        was moved (a natural step of the same upgrade) the old model is written as its own, so the rollback really
        gives the old model back."""
        up, recorded = view.upgrade, {r["agent_id"]: r for r in view.item.agents}
        default = self._agents.default_model()
        models: dict[str, str | None] = {}
        for agent in agents:
            before = recorded[agent.agent_id]["previous_model"]
            models[agent.agent_id] = before if before is not None or default == up.model_key else up.model_key
        return models

    def rollback(self, org_id: str, upgrade_id: str, prompt: str, by: str, may_edit: Authorize) -> list[AgentRef]:
        """Give the agents the model they had before the switch (a version each). Refused, with the reason, once the old
        model is retired or an agent was changed by hand since the switch."""
        with self._changing:
            view = self._upgrades.item_view(org_id, upgrade_id, prompt)
            agents, _ = self._rollback_plan(view)
            up = view.upgrade
            for agent in agents:
                may_edit(agent)
            statements, _ = self._agents.new_versions(agents, self._rollback_models(view, agents), by)
            self._agents.run([*statements, self._store.rolled_back(upgrade_id, prompt, by, datetime.now(timezone.utc))])
            self._after([a.agent_id for a in agents], by)
        self.logger.info(
            "model_upgrade_rolled_back",
            extra={
                "upgrade_id": upgrade_id,
                "model_key": up.model_key,
                "count": len(agents),
                "kpi_name": "model_upgrade_rollbacks",
                "kpi_value": 1,
            },
        )
        return agents

    def _rollback_problem(self, view: ItemView) -> str | None:
        if view.state == ROLLED_BACK:
            return "This prompt was already rolled back."
        if view.state != SWITCHED:
            return "The agents of this prompt were not switched, so there is nothing to roll back."
        if self._retired(view.upgrade.model_key):
            return f"{view.upgrade.model_key} is retired, so the agents cannot go back to it."
        return None

    # ------------------------------------------------------------ shared
    def _ready(self, org_id: str, upgrade_id: str, prompt: str, states: tuple[str, ...]) -> ItemView:
        view = self._upgrades.item_view(org_id, upgrade_id, prompt)
        if view.upgrade.status != OPEN:
            raise UpgradeClosed(f"This upgrade is {view.upgrade.status}.")
        if view.state not in states:
            raise UpgradeNotReady(WHY_NOT.get(view.state, "This prompt cannot be decided now."))
        self._readable(view)
        return view

    @staticmethod
    def _readable(view: ItemView) -> None:
        """What cannot be read is not a fact: a page may show the item as it was, a change is not made on it."""
        if not view.readable:
            raise UpgradeNotReady(
                "The published version or the golden set of this prompt could not be read, so nothing was changed. Try again."
            )

    def _replacement_ok(self, view: ItemView) -> None:
        problem = self._upgrades.replacement_problem(view.upgrade)
        if problem:
            raise UpgradeNotReady(f"The replacement can no longer be used: {problem}")

    def _after(self, agent_ids: list[str], by: str) -> None:
        try:
            self._agents.saved(agent_ids, by)
        except (
            Exception
        ) as exc:  # the agents are changed; what follows is retried by the next change, never undone here
            self.logger.warning(
                "model_upgrade_agents_not_released", extra={"error_type": type(exc).__name__, "count": len(agent_ids)}
            )


__all__ = ["AgentRef", "Agents", "Evidence", "UpgradeDecisions"]
