"""What the decision, the switch and the rollback of a model upgrade (MM5) use of the app: the agents and the release evidence.

``AgentsAdapter`` reads the organization's agents from the registry and writes their new versions through ``AgentWriter``, the
same writer the Agents page uses (an agent is never edited in place: a new version, the previous SCD2 row closed).
``EvidenceAdapter`` runs the evidence checks of a release decision on a run, writing nothing.
"""

from __future__ import annotations

import dataclasses
from typing import Mapping, Sequence

from ..access.model import DEFAULT_ORG_ID
from ..platform.agent_admin import AgentWriter
from ..platform.model_upgrades import AgentRef
from ..platform.runtime import platform_names


def _short(name: str) -> str:
    return name.rsplit(".", 1)[-1]


def _ref(entry) -> AgentRef:
    return AgentRef(
        entry.agent_id,
        entry.display_name,
        entry.version.model_key if entry.version else None,
        int(entry.current_version or 0),
        entry.retired,
        entry.org_id or DEFAULT_ORG_ID,
        entry.owner_principal_id,
    )


class AgentsAdapter:
    def __init__(self, services, default_chat):
        self.services, self.default_chat = services, default_chat

    def _entries(self) -> list:
        entries, registry = self.services.fresh_agents()
        if registry.get("source") != "registry":
            raise RuntimeError("The agent registry cannot be read.")
        return entries

    def running_on(self, org_id: str, prompt_name: str, model_key: str) -> list[AgentRef]:
        default = self.default_chat()
        found = []
        for e in self._entries():
            if e.retired or e.version is None or (e.org_id or DEFAULT_ORG_ID) != org_id:
                continue
            if _short(e.version.prompt_name) != _short(prompt_name):
                continue
            own = e.version.model_key
            if own == model_key or (not own and default == model_key):
                found.append(_ref(e))
        return found

    def get(self, agent_id: str) -> AgentRef | None:
        found = next((e for e in self._entries() if e.agent_id == agent_id), None)
        return _ref(found) if found else None

    def new_versions(
        self, refs: Sequence[AgentRef], models: Mapping[str, str | None], actor: str
    ) -> tuple[list[str], dict[str, int]]:
        names = platform_names(self.services.profile)
        writer = AgentWriter(f"{names.catalog}.{names.marketplace}", self.services.queries.dialect)
        entries = {e.agent_id: e for e in self._entries()}
        statements, made = [], {}
        for ref in refs:
            entry = entries[ref.agent_id]
            number = max(self.services.agent_version_numbers(ref.agent_id), default=0) + 1
            new = dataclasses.replace(
                entry,
                current_version=number,
                version=dataclasses.replace(entry.version, version=number, model_key=models[ref.agent_id]),
            )
            statements += writer.update(new, True, actor)
            made[ref.agent_id] = number
        return statements, made

    def run(self, statements: list[str]) -> None:
        self.services.execute_all(statements)

    def saved(self, agent_ids: Sequence[str], actor: str) -> None:
        entries = {e.agent_id: e for e in self._entries()}
        for agent_id in agent_ids:
            self.services.releases.agent_saved(agent_id, actor)
            if agent_id in entries:
                self.services.gateway_agents.agent_saved(entries[agent_id])


class EvidenceAdapter:
    def __init__(self, services):
        self.services = services

    def check(self, prompt_name: str, version: str, run_id: str, decision: str) -> list[tuple[str, bool, str]]:
        result = self.services.registry_service.review(prompt_name, version, run_id, decision)
        return [(c["name"], bool(c["passed"]), str(c.get("detail", ""))) for c in result["checks"]]
