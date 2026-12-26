"""Use cases, datasets and evaluation options (X-118, moved from ``services``)."""

from __future__ import annotations
import re
from typing import Callable
from .part import Part
from ..prompt_index.changes import changing_experiment


class UseCaseService(Part):
    def eval_options(self, prompt_name: str | None = None) -> dict:
        """What the Run evaluation dialog offers: models, judge, the spec and its golden set."""
        from ..config import PROJECT_ROOT
        from ..rubric import load_spec
        from ..exceptions import ConfigurationError

        name = prompt_name or self.profile.prompt_name or ""
        short = name.rsplit(".", 1)[-1]
        spec_info: dict = {"name": short, "available": False}
        try:
            spec = load_spec(short)
            cases = None
            if spec.dataset_path and spec.dataset_path.exists():
                cases = sum(1 for line in spec.dataset_path.read_text(encoding="utf-8").splitlines() if line.strip())
            spec_info = {
                "name": spec.name,
                "available": True,
                "scorer_version": spec.scorer_version,
                "dataset": str(spec.dataset_path.relative_to(PROJECT_ROOT))
                if spec.dataset_path
                else f"mlflow:{spec.dataset_name}",
                "dataset_version": getattr(spec, "dataset_version", None),
                "cases": cases,
                "hard_gates": [c.name for c in spec.hard_gates],
                "rubric": [c.name for c in spec.rubric],
                "judges": spec.judge_kinds(),
                "pass_threshold": spec.scoring.pass_threshold,
            }
        except ConfigurationError as exc:
            spec_info["reason"] = f"no evaluation spec config/evals/{short}.yaml ({exc})"
            if self._app_use_case(short) is not None:  # evaluated with what its configuration fixes
                spec_info["configurations"] = short
        models = self.app.models()
        default = self.profile.default_app_model
        if default in self.profile.models and default not in {m["key"] for m in models}:
            models.insert(
                0,
                {
                    "key": default,
                    "model_service": self.profile.models[default].request_model() or default,
                    "status": "profile default",
                    "default": False,
                },
            )
        datasets = []
        if spec_info.get("available") and self.datasets_available():
            datasets = [d for d in self.datasets_service.list([spec_info["name"]]) if not d.get("golden")]
            spec_info["golden"] = self.datasets_service.golden_status(spec_info["name"])
        return {
            "prompt_name": name,
            "spec": spec_info,
            "models": models,
            "default_model": default,
            "judge_model": self.profile.default_judge_model,
            "profile": self.app.settings.profile,
            "datasets": datasets,
        }

    @property
    def datasets_service(self):
        """The dataset store, built like the worker's (``dataset_service.build_dataset_store``, Q9)."""
        if getattr(self, "_datasets_service", None) is None:
            from ..dataset_service import build_dataset_store
            from ..platform.saved_datasets import keeps_datasets

            query, execute = self.app.platform_sql()  # own tables: uncached reads; MLflow datasets: a 5 s cache
            self._datasets_service = build_dataset_store(
                self.profile,
                self.logger,
                query if keeps_datasets(self.profile) else (lambda sql: self.app.sql.query(sql, 5)),
                execute,
                lambda use_case: self.app.experiments.experiment_id_of(use_case),
                self._org_of_use_case,
                self._experiment_id,
                lambda: self.app.queries,
            )
        return self._datasets_service

    def _org_of_use_case(self, use_case: str) -> str:
        from ..access.model import DEFAULT_ORG_ID
        from .org_scope import locate

        store = getattr(getattr(self.app, "access_runtime", None), "store", None)
        return locate(store, "usecase", use_case)[0] if store is not None else DEFAULT_ORG_ID

    def use_case_shapes(self, cases: list[dict] | None = None) -> list[dict]:
        """Every use case with what a dataset record must fit: its input variables and output fields."""
        if cases is None:
            cases = [u for u in self.use_cases() if not u.get("error")]
        return [self._spec_shape(u) for u in cases] + self._app_shapes()

    @staticmethod
    def _spec_shape(u: dict) -> dict:
        return {
            "name": u["name"],
            "use_case": u.get("use_case") or u["name"],
            "label": None,
            "input_variables": u["dataset"]["input_variables"],
            "output_fields": u.get("output_fields") or [],
            "seed": True,
        }

    def _app_shapes(self) -> list[dict]:
        return [
            {
                "name": u["name"],
                "use_case": u["name"],
                "label": u["label"],
                "input_variables": u["variables"],
                "output_fields": u["output_fields"],
                "seed": False,
                "decision_field": u["decision_field"],
                "field_meanings": u.get("field_meanings") or {},
            }
            for u in (self.app.experiments.in_app() if self.app.experiments is not None else [])
        ]

    def _app_use_case(self, name: str) -> dict | None:
        return next((u for u in self._app_shapes() if u["name"] == name), None)

    def prompt_use_cases(self, owns: Callable[[str, str], bool] | None = None) -> tuple[list[dict], dict | None]:
        """(use cases a prompt can belong to, notice): what its text must use and contain, and whether
        the use case has its prompt. ``owns(resource_type, name)``: only the organization's. The notice says
        that the use cases made in the app could not be read."""
        from ..builtin_gates import GateSettings, builtin_gates
        from ..prompts import qualify_prompt_name
        from .errors import CATALOG

        mine = owns or (lambda kind, name: True)
        found = [
            {
                **self._spec_shape(u),
                "adapter": u["adapter"],
                "prompt_name": u["prompt_name"],
                "versions": u["prompt"]["versions"],
                "registered": u["prompt"]["registered"],
                "gates": [g["name"] for g in u["hard_gates"]],
                "decision_field": None,
            }
            for u in self.use_cases()
            if not u.get("error") and mine("usecase", u["name"])
        ]
        try:
            in_app, notice = [u for u in self._app_shapes() if mine("usecase", u["name"])], None
        except Exception as exc:  # the platform tables: the specs still list, and the page says so
            err = CATALOG.classify(exc)
            self.logger.warning(
                "prompt_use_cases_incomplete", extra={"reference": err.reference, "error_type": type(exc).__name__}
            )
            in_app, notice = [], err.body()["detail"]
        registered = {p["name"]: p for p in self.app.registry_service.list_prompts()} if in_app else {}
        for u in in_app:
            name = qualify_prompt_name(self.profile.prompt_name, u["name"])
            gates = builtin_gates(GateSettings(tuple(u["output_fields"]), u["decision_field"]))
            found.append(
                {
                    **u,
                    "adapter": "chat_prompt",
                    "prompt_name": name,
                    "registered": name in registered,
                    "versions": registered.get(name, {}).get("versions") or 0,
                    "gates": [g.name for g in gates],
                }
            )
        try:
            states = self.app.experiments.states() if self.app.experiments is not None else {}
        except Exception:  # an index without states (or the tables behind 0021): none retired
            states = {}
        for u in found:  # a prompt of this name that another organization owns
            u["name_taken"] = u["registered"] and not mine("prompt", u["prompt_name"])
            group = u.get("use_case") or u["name"]
            u["retired"] = any((states.get(n) or {}).get("status") == "retired" for n in {u["name"], group})  # ADR-037
        return found, notice

    def check_template(self, use_case: str, template: str) -> bool:
        """False: no such use case. ValueError when the template needs a variable the use case does not
        provide, or still has starter text; a use case made in the app without declared inputs is not checked."""
        from ..guidance import starter_text_left

        left = starter_text_left(template)
        if left:
            raise ValueError(f"Replace the starter text that is still in the prompt: {', '.join(left)}")
        spec = next((u for u in self.use_cases() if u["name"] == use_case and not u.get("error")), None)
        if spec is not None and spec["adapter"] != "chat_prompt":
            return True
        shape = self._spec_shape(spec) if spec else self._app_use_case(use_case)
        if shape is None:
            return False
        provided = shape["input_variables"]
        unknown = sorted(set(re.findall(r"{{\s*(\w+)\s*}}", template)) - set(provided))
        if unknown and (provided or shape["seed"]):
            raise ValueError(f"variables {unknown} are not inputs of {use_case} ({', '.join(provided)})")
        return True

    def dataset_use_case(self, name: str) -> dict | None:
        """The use case a saved dataset belongs to."""
        shapes = {s["name"]: s for s in self.use_case_shapes()}
        return shapes.get(self.datasets_service.use_case_of(name, list(shapes)) or "")

    def datasets_available(self) -> bool:
        """False where evaluation datasets have no store (local profiles on open-source MLflow)."""
        from ..exceptions import DatasetStoreUnavailable

        try:
            _ = self.datasets_service
        except DatasetStoreUnavailable:
            return False
        return True

    def _experiment_id(self) -> str:
        import mlflow

        name = self.profile.experiment
        found = mlflow.get_experiment_by_name(name)
        if found:
            return found.experiment_id
        with changing_experiment():
            return mlflow.create_experiment(name)

    def datasets(self) -> list[dict]:
        """Every dataset an evaluation can use: each use case's golden set + UC datasets."""
        return self.datasets_listing()["datasets"]

    def datasets_listing(self) -> dict:
        """datasets() plus the use cases a dataset can be made for, and a user-facing ``notice`` when the
        saved ones could not be read: the seed files are still listed, and the page says the rest is missing."""
        from .errors import CATALOG

        cases = [u for u in self.use_cases() if not u.get("error")]
        notice, shapes = None, []
        try:
            shapes = self.use_case_shapes(cases)  # loading them again cost every listing a second round
            uc_sets = self.datasets_service.list([s["name"] for s in shapes], strict=True)
        except Exception as exc:
            err = CATALOG.classify(exc)
            self.logger.warning(
                "datasets_listing_incomplete",
                extra={"reference": err.reference, "error_code": err.code, "error_type": type(exc).__name__},
            )
            if err.code == "datasets_unavailable":  # expected on local profiles: nothing failed
                notice = {
                    **err.body()["detail"],
                    "severity": "info",
                    "message": "The golden-set seed files from the code are listed below. " + err.message,
                }
            else:
                notice = {
                    **err.body()["detail"],
                    "title": f"{err.title}: saved golden datasets are not shown",
                    "message": "Only the golden-set seed files from the code are listed below; the "
                    "saved golden datasets could not be loaded. " + err.message,
                }
            uc_sets = []
        adopted = {d["use_case"] for d in uc_sets if d.get("golden") and d.get("adopted")}
        seeds = [
            {
                "name": f"golden:{u['name']}",
                "short_name": f"{u['name']} seed file",
                "use_case": u["name"],
                "source": "golden_set",
                "records": u["dataset"]["cases"],
                "version": u["dataset"]["version"],
                "path": u["dataset"]["source"],
            }
            for u in cases
            if u["name"] not in adopted
        ]
        return {"datasets": seeds + uc_sets, "use_cases": shapes, "notice": notice}

    def golden_source(self, use_case_name: str) -> dict:
        """What adopting the golden set writes: the reviewed seed file's records, where they come from, the inputs."""
        use_case = self._use_case(use_case_name)
        return {
            "records": self.dataset(use_case_name)["records"],
            "source": use_case["dataset"]["source"],
            "input_variables": use_case["dataset"]["input_variables"],
        }

    def adopt_golden(self, use_case_name: str, user: str | None = None) -> dict:
        found = self.golden_source(use_case_name)
        return self.datasets_service.adopt_golden(
            use_case_name, found["records"], found["source"], found["input_variables"], user
        )

    def default_dataset(self, use_case_name: str) -> str | None:
        """The run's dataset when none is chosen: the owned golden set once adopted, else the seed file."""
        status = self.datasets_service.golden_status(use_case_name)
        return status["name"] if status["adopted"] else None

    def dataset_records(self, name: str) -> dict:
        if name.startswith("golden:"):
            return self.dataset(name[len("golden:") :])
        records = self.datasets_service.records(name)
        from ..prompt_eval import case_id as record_case_id

        log = self.datasets_service.change_log(name)
        current = f"v{int(log[-1]['dataset_version'])}" if log else "unversioned"
        return {
            "spec": None,
            "label": f"mlflow:{name}",
            "version": current,
            "records": [{"case_id": record_case_id(r, i), **r} for i, r in enumerate(records)],
        }

    def dataset_version_label(self, dataset: str | None, version: str | None) -> str | None:
        """digest:<8> recorded on a run -> "v3" when the change log knows that digest."""
        if not (dataset and version and str(version).startswith("digest:") and str(dataset).startswith("mlflow:")):
            return None
        try:
            rows = self.app.sql.query(
                self.app.queries.dataset_version_for_digest(dataset[len("mlflow:") :], version[len("digest:") :]),
                ttl=60,
            )
        except Exception:
            return None
        return f"v{int(rows[0]['dataset_version'])}" if rows else None

    def _use_case(self, name: str) -> dict:
        found = next((u for u in self.use_cases() if u["name"] == name and not u.get("error")), None)
        if found is None:
            raise ValueError(f"unknown use case {name}")
        return found

    def scorer_pass_rates(self, use_cases: list[str]) -> list[dict]:
        return self.app.sql.query(self.app.queries.latest_scorer_results(use_cases), 30)

    def _latest_runs(self) -> dict[str, dict]:
        """Latest evaluation run per prompt (one query)."""
        try:
            rows = self.app.sql.query(self.app.queries.latest_run_per_prompt(), ttl=30)
        except Exception as exc:
            self.logger.warning("latest_runs_unavailable", extra={"error_type": type(exc).__name__})
            return {}
        return {r["prompt_name"]: r for r in rows}

    def eval_records(self, prompt_name: str, dataset: str | None) -> tuple[str | None, list[dict]]:
        """The dataset a run of this prompt uses (the chosen one, else the owned golden set, else the seed file) and its
        records: what an evaluation reads, so a version of it can be compared (MM3)."""
        use_case = self._use_case(prompt_name.rsplit(".", 1)[-1])
        dataset = dataset or self.default_dataset(use_case["name"])
        records = self.dataset(use_case["name"])["records"] if not dataset else self.datasets_service.records(dataset)
        return dataset, records

    def eval_check(self, prompt_name: str, version: str | None, dataset: str | None) -> dict:
        """Before a run: does the dataset (golden set or UC dataset) fit this prompt version?"""
        from ..prompts import PromptResolver
        from .datasets import compatibility

        use_case = self._use_case(prompt_name.rsplit(".", 1)[-1])
        prompt = (
            PromptResolver(self.app.registry_service.registry, prompt_name).resolve(str(version)) if version else None
        )
        variables = sorted(prompt.variables) if prompt is not None else use_case["dataset"]["input_variables"]
        if use_case["adapter"] == "claim_settlement":  # the assistant builds its own user message
            variables = use_case["dataset"]["input_variables"]
        dataset, records = self.eval_records(prompt_name, dataset)
        result = compatibility(variables, records, use_case["output_fields"])
        if prompt is not None and use_case["adapter"] == "chat_prompt" and not prompt.variables:
            result["warnings"].append(
                "this prompt version has no {{variables}}: each record's inputs are sent as JSON in the user message"
            )
        return {**result, "dataset": dataset or f"golden:{use_case['name']}", "version": version}

    def use_cases(self) -> list[dict]:
        """Evaluation specs (config/evals/*.yaml) as use cases: how each is scored and its golden
        set, plus whether a prompt is registered for it. Specs are reviewed config, read-only here."""
        from ..prompts import qualify_prompt_name
        from ..config import PROJECT_ROOT
        from ..exceptions import ConfigurationError
        from ..prompt_eval import load_records
        from ..rubric import SPEC_DIR, load_spec

        registered = {p["name"]: p for p in self.app.registry_service.list_prompts()}
        specs = sorted(SPEC_DIR.glob("*.yaml"))
        # one query each for every use case's golden set and latest run (not one per use case);
        # where datasets have no store (local profiles), use cases are listed without them
        datasets_ok = self.datasets_available()
        uc_sets = self.datasets_service.list([p.stem for p in specs]) if datasets_ok else []
        golden = {d["use_case"]: d for d in uc_sets if d.get("golden")}
        latest = self._latest_runs()
        out = []
        for path in specs:
            try:
                spec = load_spec(path.stem)
            except ConfigurationError as exc:
                out.append({"name": path.stem, "error": str(exc)})
                continue
            try:
                records, label = load_records(spec)
            except ConfigurationError as exc:
                records, label = [], f"unavailable ({exc})"
            name = qualify_prompt_name(self.profile.prompt_name, spec.prompt_name)
            input_keys = sorted({k for r in records for k in r.get("inputs", {})})
            output_fields = next(
                (list(c.options.get("fields", [])) for c in spec.hard_gates if c.type == "required_fields"), []
            )
            prompt = registered.get(name)
            out.append(
                {
                    "name": spec.name,
                    "use_case": spec.use_case,
                    "adapter": spec.adapter,
                    "prompt_name": name,
                    "scorer_version": spec.scorer_version,
                    "source": str(path.relative_to(PROJECT_ROOT)),
                    "prompt": {
                        "registered": bool(prompt),
                        "versions": prompt.get("versions") if prompt else 0,
                        "published_version": prompt.get("published_version") if prompt else None,
                    },
                    "golden": {
                        "available": datasets_ok,
                        "name": self.datasets_service.golden_name(spec.name) if datasets_ok else None,
                        "exists": spec.name in golden,
                        "adopted": bool(golden.get(spec.name, {}).get("adopted")),
                        "version": golden.get(spec.name, {}).get("version"),
                        "records": golden.get(spec.name, {}).get("records"),
                    },
                    "latest_run": latest.get(name),
                    "latest_version": prompt.get("latest_version") if prompt else None,
                    "dataset": {
                        "label": label,
                        "version": spec.dataset_version,
                        "cases": len(records),
                        "source": str(spec.dataset_path.relative_to(PROJECT_ROOT))
                        if spec.dataset_path
                        else f"mlflow:{spec.dataset_name}",
                        "input_variables": input_keys,
                        "expectation_keys": sorted({k for r in records for k in (r.get("expectations") or {})}),
                    },
                    "output_fields": output_fields,
                    "hard_gates": [{"name": c.name, "type": c.type, **c.options} for c in spec.hard_gates],
                    "rubric": [{"name": c.name, "type": c.type, "weight": c.weight, **c.options} for c in spec.rubric],
                    "judges": {k: v for k, v in spec.judges.items() if v},
                    "scoring": {
                        "rubric_weight": spec.scoring.rubric_weight,
                        "judge_weight": spec.scoring.judge_weight,
                        "pass_threshold": spec.scoring.pass_threshold,
                    },
                }
            )
        return out

    def dataset(self, spec_name: str) -> dict:
        """One golden set's records (synthetic data only)."""
        from ..prompt_eval import case_id as record_case_id, load_records
        from ..rubric import load_spec

        spec = load_spec(spec_name)
        records, label = load_records(spec)
        return {
            "spec": spec.name,
            "label": label,
            "version": spec.dataset_version,
            "records": [
                {
                    "case_id": record_case_id(r, i),
                    "inputs": r.get("inputs", {}),
                    "expectations": r.get("expectations") or {},
                    "tags": r.get("tags") or {},
                }
                for i, r in enumerate(records)
            ],
        }
