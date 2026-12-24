"""What may be retired, and retiring it (ADR-037; X-93, moved out of the API's ``create_app``).

The rules read config/lifecycle.yaml through ``Lifecycle``. Every part they look at is handed in, so they need no web
framework: the API turns their refusals into answers.
"""

from __future__ import annotations

from typing import Any, Callable

from .access.sharing import short
from .exceptions import ConfigurationError, LighthouseError
from .impact import Impact
from .lifecycle import Lifecycle


class UseCasesUnavailable(LighthouseError):
    """Use cases cannot be changed without the platform tables."""


class UnknownUseCase(LighthouseError):
    """There is no use case of that name."""


def use_case_retired(experiments: Callable[[], Any], name: str) -> bool:
    """Is the use case retired (ADR-037)? Unknown (no tables, an index without states) counts as not retired."""
    try:
        found = experiments()
        return bool(found is not None and found.is_retired(name))
    except Exception:
        return False


class RetirementService:
    def __init__(
        self,
        lifecycle: Lifecycle,
        *,
        registry: Callable[[], Any],  # the prompt registry service
        list_prompts: Callable[[], list[dict]],
        configs: Callable[[], Any],  # saved evaluation configurations, or None
        experiments: Callable[[], Any],  # use cases, or None
        agent_registry: Callable[[], Any],  # raises ConfigurationError without platform tables
        evaluation_running: Callable[[str, str | None], bool],
        app_prompt: Callable[[], str | None],
    ):
        self.life = lifecycle
        self._registry, self._list_prompts = registry, list_prompts
        self._configs, self._experiments = configs, experiments
        self._agent_registry, self._evaluation_running = agent_registry, evaluation_running
        self._app_prompt = app_prompt

    def _jobs_running(self, prompt: str, number: str | None = None) -> bool:
        return self._evaluation_running(prompt, number)

    def agent_entries(self) -> list:
        """The registered agents, read uncached; only the built-in default agent without platform tables."""
        from .platform.agent_registry import DEFAULT_AGENT

        try:
            registry = self._agent_registry()
        except ConfigurationError:
            return [DEFAULT_AGENT]
        return registry.entries()[0]

    def agents_using(self, prompt: str) -> list[str]:
        """Agents not retired whose current version runs this prompt, read uncached: such an agent must be retired or
        given another prompt before the prompt is retired. Unreadable registry: one line saying so, never empty."""
        from .platform.agent_registry import DEFAULT_AGENT

        try:
            registry = self._agent_registry()
        except ConfigurationError:  # no platform tables: only the built-in default agent exists
            entries, info = [DEFAULT_AGENT], {"source": "built-in"}
        else:
            entries, info = registry.entries()
        if info.get("source") != "registry" and str(info.get("detail", "")).startswith(
            "The agent registry could not be read"
        ):
            return ["the agent registry could not be read to check"]
        return [
            e.display_name
            for e in entries
            if e.version is not None and not e.retired and short(e.version.prompt_name) == short(prompt)
        ]

    def retire_versions(self, name: str, versions: list[str], user: str | None = None, check: bool = False) -> dict:
        configs, life = self._configs(), self.life
        return self._registry().retire_versions(
            name,
            versions,
            user=user,
            check=check,
            pinned_by=configs.pinning
            if configs is not None and life.checks("prompt", "saved_configuration")
            else (lambda prompt, number: []),
            running=self._jobs_running
            if life.checks("prompt", "running_evaluation")
            else (lambda prompt, number: False),
            agents_using=self.agents_using if life.checks("prompt", "live_agent") else (lambda prompt: []),
        )

    def retire_prompt(self, name: str, user: str | None = None, check: bool = False) -> dict:
        configs, life = self._configs(), self.life

        def protected(prompt: str) -> str | None:  # config/lifecycle.yaml retire.protected.prompts
            if short(prompt) == short(self._app_prompt() or ""):
                return "it is the app's own prompt (the default agent and the command line load it)"
            if short(prompt) in life.protected_prompts:
                return "the app needs it (config/lifecycle.yaml)"
            return None

        return self._registry().retire_prompt(
            name,
            user=user,
            protected=protected,
            check=check,
            agents_using=self.agents_using if life.checks("prompt", "live_agent") else (lambda prompt: []),
            configs_using=configs.using
            if configs is not None and life.checks("prompt", "saved_configuration")
            else (lambda prompt: []),
            running=(lambda prompt: self._jobs_running(prompt))
            if life.checks("prompt", "running_evaluation")
            else (lambda prompt: False),
        )

    def use_case_blockers(self, name: str) -> Impact:
        """Why a use case cannot be retired yet: the app needs it, an agent that is not retired serves it, one of its
        prompts is not retired, or an evaluation of them runs."""
        from .rubric import load_spec

        experiments, life = self._experiments(), self.life
        if experiments is None:
            raise UseCasesUnavailable("Use cases cannot be changed here: the platform tables are not available.")
        known = experiments.all_names()
        if name not in known:
            raise UnknownUseCase(f"There is no use case called {name}.")
        found = Impact()
        reasons, steps = found.blockers, found.next
        if experiments.is_retired(name):
            reasons.append("it is already retired")
            steps.append("leave it; retired use cases stay retired")
        if name in life.protected_use_cases:
            reasons.append("the app needs it (config/lifecycle.yaml retire.protected.use_cases)")
            steps.append("keep it")
        agents = (
            [e.display_name for e in self.agent_entries() if not e.retired and e.use_case_id == name]
            if life.checks("use_case", "live_agent")
            else []
        )
        if agents:
            reasons.append(
                f"the agent{'' if len(agents) == 1 else 's'} {', '.join(agents)} serve{'s' if len(agents) == 1 else ''} it"
            )
            steps.append(f"retire {'that agent' if len(agents) == 1 else 'those agents'} first (Agent Registry)")
        shorts = {name} | {load_spec(s).prompt_name for s in experiments.specs_of(name)}
        prompts = [
            p
            for p in self._list_prompts()
            if not p.get("error") and short(p["name"]) in shorts and not p.get("retired")
        ]
        if prompts and life.checks("use_case", "open_prompt"):
            reasons.append(
                f"its prompt{'' if len(prompts) == 1 else 's'} {', '.join(short(p['name']) for p in prompts)} "
                f"{'is' if len(prompts) == 1 else 'are'} not retired"
            )
            steps.append(f"retire its prompt{'' if len(prompts) == 1 else 's'} (Prompt Registry → the prompt → Retire)")
        if life.checks("use_case", "running_evaluation") and any(self._jobs_running(p["name"]) for p in prompts):
            reasons.append("an evaluation of it is queued or running")
            steps.append("wait for it to finish or cancel it")
        return found
