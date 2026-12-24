"""The Playground: runs, history and cases (X-117, moved from ``services``)."""

from __future__ import annotations
from typing import Any
from .part import Part

PLAYGROUND_CASES = 200  # saved records offered as test cases
_RUN_FIELDS = (
    "job_id",
    "status",
    "notice_code",
    "queued_at",
    "started_at",
    "finished_at",
)  # a Playground run, as listed


class PlaygroundService(Part):
    def __init__(self, app, cases):
        super().__init__(app)
        self._cases = cases

    # ------------------------------------------------------------ playground
    # ------------------------------------------------------------ playground (Q7: playground.run jobs)
    def start_playground(self, requester, models: list[str], prompt: str, system: str | None = None):
        """A ``playground.run`` job: the person's text to each model, as it is (no prompt of the platform)."""
        from .. import playground_jobs

        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        run = playground_jobs.PlaygroundRun(
            mode="text",
            calls=[playground_jobs.PlaygroundCall(model=key, messages=messages) for key in models],
            input=prompt,
            use_case=self.app.settings.use_case,
        )
        return self.app.job_service.enqueue(requester, playground_jobs.PLAYGROUND_RUN, run)

    def start_playground_prompt(
        self,
        requester,
        model: str,
        prompt_name: str,
        case_id: str | None = None,
        user_input: str | None = None,
        variables: dict | None = None,
        version: str | None = None,
    ):
        """A ``playground.run`` job for one prompt version on one model, exactly as its evaluation would send it.

        Prepared here, at once (a wrong request is refused before anything waits): ``version`` None means the
        published version (@champion, fails closed when unset), a number a registered version in development; the
        template is always resolved here, never taken from the client. The use case's hard gates are applied when
        the result is opened (``playground_item``)."""
        from .. import playground_jobs
        from ..agent import case_user_message
        from ..prompt_eval import chat_messages
        from ..prompts import PromptResolver

        if version:
            prompt = PromptResolver(self.app.registry_service.registry, prompt_name).resolve(str(version))
            label = prompt.label
        else:
            label, prompt = self.app.registry_service.published_template(prompt_name)
        spec = self._spec_for(prompt_name)
        adapter = spec.adapter if spec else "chat_prompt"
        case = self._case(prompt_name, case_id) if case_id else None
        if adapter == "claim_settlement":
            if case:
                user_input = case_user_message(
                    case["case_id"],
                    case["product_segment"],
                    case["claim_narrative"],
                    case["submitted_documents"],
                    case["policy_or_benefit_context"],
                )
            if not (user_input or "").strip():
                raise ValueError("choose a synthetic case or enter an input")
            rendered = prompt.format(**(variables or {}))
            messages = (list(rendered) if isinstance(rendered, list) else [{"role": "system", "content": rendered}]) + [
                {"role": "user", "content": user_input}
            ]
        else:
            inputs = dict(case["inputs"]) if case else dict(variables or {})
            missing = sorted(prompt.variables - set(inputs))
            if missing:
                raise ValueError(f"fill in the prompt variables: {', '.join(missing)}")
            if not prompt.variables:
                if not (user_input or "").strip() and not case:
                    raise ValueError("choose a golden case or enter an input")
                inputs = inputs or {"input": user_input}
            messages = chat_messages(prompt, inputs)
            user_input = messages[-1]["content"]
        run = playground_jobs.PlaygroundRun(
            mode="prompt",
            calls=[playground_jobs.PlaygroundCall(model=model, messages=messages)],
            input=user_input,
            prompt_name=prompt_name,
            prompt_version=label,
            published=not version,
            case_id=case_id,
            use_case=self.app.settings.use_case,
        )
        return self.app.job_service.enqueue(requester, playground_jobs.PLAYGROUND_RUN, run)

    def playground_history(self, requester, limit: int, offset: int) -> dict:
        """The person's own Playground runs, newest first, without text (their summaries)."""
        from .. import playground_jobs

        page = self.app.job_service.list(
            requester, kind=playground_jobs.PLAYGROUND_RUN, limit=limit, offset=offset, mine=True
        )
        return {
            "runs": [
                {
                    **{k: v for k, v in job.as_dict().items() if k in _RUN_FIELDS},
                    "summary": job.result,  # the kind's summary_view: models and statuses, no text
                }
                for job in page.items
            ],
            "total": page.total,
            "limit": page.limit,
            "offset": page.offset,
        }

    def playground_item(self, requester, job_id: str) -> dict:
        """One of the person's own runs with what each model answered, and for a prompt run the use case's hard gates
        on each answer (the gates in force now)."""
        from .. import playground_jobs

        job = self.app.job_service.own(requester, playground_jobs.PLAYGROUND_RUN, job_id)
        item: dict[str, Any] = {k: v for k, v in job.as_dict().items() if k in _RUN_FIELDS}
        result = job.result
        if result is None:  # waiting, running, failed, or cleared after KEEP_DAYS
            return {**item, "result": None, "kept_days": playground_jobs.KEEP_DAYS}
        if result.get("mode") == "prompt" and result.get("prompt_name"):
            spec = self._spec_for(result["prompt_name"])
            try:
                case = self._case(result["prompt_name"], result["case_id"]) if result.get("case_id") else None
            except ValueError:  # the case left the golden set since: the gates run without it
                case = None
            answers = []
            for answer in result.get("results") or []:
                if answer.get("status") == "ok":
                    output = answer.get("output")
                    answer = {
                        **answer,
                        "validation": (
                            {"json": False, "issues": ["Output is not a JSON object"]}
                            if output is None
                            else self._gate_check(spec, case, output)
                        ),
                    }
                answers.append(answer)
            result = {**result, "results": answers}
        return {**item, "result": result}

    def _spec_for(self, prompt_name: str):
        """The rules of the prompt's use case: its evaluation spec, or for a use case made in the app its
        gates (scorers belong to its configurations). None: the prompt belongs to no use case."""
        from ..exceptions import ConfigurationError
        from ..platform.use_cases import UseCaseNotFound
        from ..rubric import load_spec

        name = prompt_name.rsplit(".", 1)[-1]
        try:
            return load_spec(name)
        except ConfigurationError:
            pass
        try:
            return self.app.eval_configs.base(name, prompt_name)[0] if self.app.eval_configs is not None else None
        except (UseCaseNotFound, ConfigurationError):
            return None

    def _gate_check(self, spec, case: dict | None, output: dict) -> dict:
        """The use case's hard gates on one output (what the evaluation would block on)."""
        from ..agent import output_issues
        from ..rubric import evaluate_criterion

        if spec is None:
            return {"json": True, "gates": [], "issues": [], "claim_contract": False}
        if spec.adapter == "claim_settlement":  # the assistant's own contract (+ claim ID and segment)
            issues = (
                output_issues(output, case and case["case_id"], case and case["product_segment"])
                if ("benefit_determination" in output or "claim_id" in output)
                else []
            )
        else:
            issues = []
        gates = []
        for criterion in spec.hard_gates:
            score = evaluate_criterion(
                criterion, (case or {}).get("inputs", {}), output, (case or {}).get("expectations", {})
            )
            gates.append({"name": criterion.name, "passed": score.value >= 1.0, "detail": score.rationale})
            if score.value < 1.0 and spec.adapter != "claim_settlement":
                issues.append(f"{criterion.name}: {score.rationale}")
        return {
            "json": True,
            "gates": gates,
            "issues": issues,
            "claim_contract": spec.adapter == "claim_settlement",
            "benefit_determination": output.get("benefit_determination"),
            "spec": spec.name,
        }

    def _case(self, prompt_name: str, case_id: str) -> dict:
        found = next((c for c in self.cases(prompt_name) if c["case_id"] == case_id), None)
        if found is None:
            raise ValueError(f"unknown case {case_id}")
        return found

    def cases(self, prompt_name: str | None = None) -> list[dict]:
        """Cases for the Playground: the claims assistant uses the 40 synthetic claim files; any
        other use case uses its golden set (inputs = the prompt variables)."""
        spec = self._spec_for(prompt_name) if prompt_name else None
        if spec is not None and spec.adapter != "claim_settlement":
            from ..prompt_eval import case_id as record_case_id, load_records

            records = self._saved_cases(spec.name) if spec.source == "platform" else load_records(spec)[0]
            return [
                {
                    "case_id": record_case_id(r, i),
                    "inputs": r["inputs"],
                    "expectations": r.get("expectations") or {},
                    "label": next((str(v)[:70] for v in r["inputs"].values() if isinstance(v, str)), ""),
                }
                for i, r in enumerate(records)
            ]
        return self._claim_cases()

    def _saved_cases(self, use_case: str) -> list[dict]:
        """Records of the golden set of a use case made in the app, else of its first dataset."""
        if not self.app.catalog.datasets_available():
            return []
        saved = sorted(self.app.catalog.datasets_service.list([use_case]), key=lambda d: not d.get("golden"))
        return self.app.catalog.datasets_service.records(saved[0]["name"])[:PLAYGROUND_CASES] if saved else []

    def known_records(self, use_case: str) -> list[dict]:
        """Records a scorer can be tried on: the use case's saved golden set, else its first dataset, else its seed
        file. Empty when there is none; the claims assistant's seed cases have no expected outputs."""
        from ..exceptions import ConfigurationError
        from ..prompt_eval import load_records
        from ..rubric import load_spec

        saved = self._saved_cases(use_case)
        if saved or self.app.catalog._app_use_case(use_case) is not None:
            return saved
        try:
            spec = load_spec(use_case)
        except ConfigurationError:  # a use case with several prompts has no file of its own name
            return []
        return load_records(spec)[0] if spec.adapter == "chat_prompt" else []

    def _claim_cases(self) -> list[dict]:
        """Synthetic claim cases (data/synthetic_claim_cases.jsonl) for the Playground."""
        if self._cases is None:
            import json
            from ..config import PROJECT_ROOT

            path = PROJECT_ROOT / "data" / "synthetic_claim_cases.jsonl"
            self._cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return self._cases
