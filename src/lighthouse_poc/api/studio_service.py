"""Drafting scorers and records with a model (X-118, moved from ``services``)."""

from __future__ import annotations
from .org_scope import Owns
from .part import Part

STUDIO_SCORER_PROMPT = "studio_scorer_draft"  # also its evaluation spec
STUDIO_DATASET_PROMPT = "studio_dataset_draft"


class StudioService(Part):
    def studio_prompt(self, prompt_name: str = STUDIO_SCORER_PROMPT):
        """The published version of a studio prompt; StudioNotPublished when no version was approved (ADR-010)."""
        from ..prompts import qualify_prompt_name
        from ..exceptions import StudioNotPublished
        from .registry import PUBLISHED_ALIAS

        name = qualify_prompt_name(self.profile.prompt_name, prompt_name)
        if self.app.registry_service.champion(name) is None:
            raise StudioNotPublished(f"{name}@{PUBLISHED_ALIAS} is not set")
        return self.app.registry_service.published_template(name)[1]

    def start_scorer_draft(
        self, requester, use_case: str, org_id: str, request: str, kind: str, current: str, *, owns: Owns
    ):
        """A ``studio.scorer_draft`` job (Q8), prepared here at once: the studio prompt is published and its agent not
        stopped, or the request is refused before anything waits. Nothing is saved; calls are charged to the
        organization and recorded under the studio's own use case."""
        from .. import studio_jobs
        from ..agents.use_case_studio.scorer_drafter import current_text
        from ..guidance import use_case_context

        prompt = self.studio_prompt()
        self.refuse_stopped(prompt.name.rsplit(".", 1)[-1])
        shape = next((s for s in self.app.catalog.use_case_shapes() if s["name"] == use_case), {})
        built_in = [g.name for g in self.app.eval_configs.base(use_case)[0].hard_gates]
        existing = [r["name"] for r in self.app.scorer_review.repository.list(org_id, use_case)]
        wanted = studio_jobs.ScorerDraftRequest(
            use_case=use_case,
            org_id=org_id,
            prompt=studio_jobs.PromptRef.of(prompt),
            model=self.profile.default_app_model,
            request=request,
            kind=kind,
            described=use_case_context(
                shape.get("label") or use_case.replace("_", " "),
                shape.get("field_meanings") or {},
                self._records_or_none(use_case, owns=owns),
            ),
            output_fields=list(shape.get("output_fields") or ()),
            existing=[*built_in, *existing],
            current=current_text(current) if current.strip() else "",
            changing=bool(current.strip()),
            decision_field=shape.get("decision_field"),
        )
        return self.app.job_service.enqueue(requester, studio_jobs.SCORER_DRAFT, wanted)

    def example_records(self, use_case: str, *, owns: Owns) -> list[dict]:
        """Records that show what kind of value each field holds, for the upload template; also those of a seed
        file no scorer can be tried on. Empty when there is none."""
        from ..exceptions import ConfigurationError
        from ..prompt_eval import load_records
        from ..rubric import load_spec

        found = self._records_or_none(use_case, owns=owns)
        if found or self.app.catalog._app_use_case(use_case) is not None:
            return found
        try:
            return load_records(load_spec(use_case))[0]
        except ConfigurationError:
            return []

    def _records_or_none(self, use_case: str, *, owns: Owns) -> list[dict]:
        """``known_records`` where they only help: without them the studio still works."""
        try:
            return self.app.playgrounds.known_records(use_case, owns=owns)
        except Exception as exc:
            self.logger.warning(
                "known_records_unavailable", extra={"use_case": use_case, "error_type": type(exc).__name__}
            )
            return []

    def scorer_suggestion(self, use_case: str, shape: dict, *, owns: Owns) -> dict | None:
        """The scorer that fits the use case's records, ready to start from; None when nothing speaks for one."""
        from ..guidance import suggest_scorer

        found = suggest_scorer(
            self._records_or_none(use_case, owns=owns), shape.get("output_fields") or [], shape.get("decision_field")
        )
        return {"kind": found.kind, "content": found.content, "explanation": found.explanation} if found else None

    def refuse_stopped(self, prompt_name: str) -> None:
        """A studio agent that is stopped or paused drafts nothing (AG7). It calls with the platform's own key, so the
        gateway cannot tell it apart."""
        if not self.app.gateway_agents.enabled:
            return
        from ..exceptions import AgentStopped

        agent = next(
            (
                e
                for e in self.app.agent_registry.entries()[0]
                if not e.retired and e.version is not None and e.version.prompt_name == prompt_name
            ),
            None,
        )
        if agent is not None and (agent.status == "paused" or self.app.gateway_agents.is_stopped(agent.agent_id)):
            raise AgentStopped(f"agent {agent.agent_id} is stopped or paused")

    def start_records_draft(
        self,
        requester,
        use_case: str,
        org_id: str,
        sample: list[dict],
        drafted: list[dict],
        scenario: str,
        count: int,
        wish: str,
    ):
        """A ``studio.records_draft`` job (US8, Q8): golden records for one scenario, reviewed like an upload when the
        job ends. ``sample``: the upload and the records of the dataset they go into; ``drafted``: proposals not saved
        yet. Prepared here: the published prompt, and a sample with a record the model may see (identifiers are
        refused at once, ``SampleReader.request``). Nothing is saved."""
        from .. import studio_jobs
        from ..agents.use_case_studio.dataset_drafter import SampleReader
        from ..guidance import use_case_context

        prompt = self.studio_prompt(STUDIO_DATASET_PROMPT)
        self.refuse_stopped(prompt.name.rsplit(".", 1)[-1])
        shape = next(s for s in self.app.catalog.use_case_shapes() if s["name"] == use_case)
        variables, fields = shape["input_variables"], shape["output_fields"]
        fixed = {}  # what the gates demand of every output
        for gate in self.app.eval_configs.base(use_case)[0].hard_gates:
            if gate.type == "non_decision" and gate.options.get("required"):
                fixed[gate.options["field"]] = "Not determined"
            elif gate.type == "field_equals":
                fixed[gate.options["field"]] = gate.options["value"]
        described = use_case_context(
            shape.get("label") or use_case.replace("_", " "), shape.get("field_meanings") or {}, []
        )
        SampleReader(sample, variables).request(scenario, count, described, fields, fixed, drafted, wish)  # refuses now
        wanted = studio_jobs.RecordsDraftRequest(
            use_case=use_case,
            org_id=org_id,
            prompt=studio_jobs.PromptRef.of(prompt),
            model=self.profile.default_app_model,
            sample=sample,
            drafted=drafted,
            scenario=scenario,
            count=count,
            wish=wish,
            variables=list(variables),
            output_fields=list(fields),
            fixed=fixed,
            described=described,
            decision_field=shape.get("decision_field"),
        )
        return self.app.job_service.enqueue(requester, studio_jobs.RECORDS_DRAFT, wanted)

    def studio_job(self, requester, kinds: tuple[str, ...], job_id: str, use_case: str) -> dict:
        """One of the person's own Studio or scorer jobs on ``use_case`` (Q8); one on another use case (whose access
        the route did not check) is not found."""
        from ..jobs.errors import JobNotFound

        found = self.app.own_job(requester, kinds, job_id)
        if found.get("resource_id") != use_case:
            raise JobNotFound(f"job {job_id} not found")
        return found
