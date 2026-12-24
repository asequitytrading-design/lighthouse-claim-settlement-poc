# Databricks notebook source
# MAGIC %md
# MAGIC # Lighthouse prompt registry and synthetic claim settlement evaluation
# MAGIC Synthetic records only. Select an approved Unity Gateway model service in this workspace.
# MAGIC
# MAGIC > **Superseded by `05_prompt_experiments_guide`**, which runs the same flow through the
# MAGIC > application's own commands (`lighthouse try / eval / promote`) with hard gates, rubric and
# MAGIC > judges. This notebook is kept for reference; its model calls are tagged and recorded as
# MAGIC > activity `notebook` (ADR-013).

# COMMAND ----------
import json
import os
import sys
from pathlib import Path

PROJECT = Path.cwd().parent  # notebooks run with cwd = the notebook folder
sys.path.insert(0, str(PROJECT / "src"))
import mlflow
from lighthouse_poc.agent import ClaimSettlementAssistant
from lighthouse_poc.gateway import build_chat_model
from lighthouse_poc.evaluation import MLflowEvaluationService
from lighthouse_poc.prompt_registry import MLflowPromptRegistry
from lighthouse_poc.prompts import PromptResolver
from lighthouse_poc.logging_config import configure_logging
from lighthouse_poc.scorers import build_scorers
from lighthouse_poc.platform.usage_recorder import tracked_run
from lighthouse_poc.notebook_support import live_notebook_profile

logger = configure_logging()
from databricks.sdk import WorkspaceClient

os.environ.setdefault("DATABRICKS_HOST", WorkspaceClient().config.host)
profile = live_notebook_profile()  # follows the models and the model register saved in the app (MM8)  # databricks-serving: direct serving endpoints, no gateway (ADR-027)
dbutils.widgets.text("prompt_name", profile.prompt_name)  # <catalog>.<schema>.claim_settlement_review, same as the app
dbutils.widgets.text("model_alias", "medium")
dbutils.widgets.dropdown("judge_alias", "judge", ["judge", "databricks-managed-judge"])
dbutils.widgets.text("experiment_name", profile.experiment)  # config/workspace.yaml experiment
dbutils.widgets.text("application_version", "0.1.0")
dbutils.widgets.text("prompt_version", "@champion")  # <version> | @<alias> | latest
dbutils.widgets.text("register_new_prompt", "false")
name = dbutils.widgets.get("prompt_name").strip()
model_service = dbutils.widgets.get("model_alias").strip()
mlflow.set_experiment(dbutils.widgets.get("experiment_name").strip())
registry = MLflowPromptRegistry(logger)

# COMMAND ----------
# To create a version, set register_new_prompt=true and supply a change note below.
# Otherwise the evaluation loads the selected reference (default @champion, the approved
# version) and will not create a new one.
if dbutils.widgets.get("register_new_prompt").strip().lower() == "true":
    template = (PROJECT / "prompts" / "claim_settlement_v1.txt").read_text(encoding="utf-8")
    prompt = registry.register(
        name,
        template,
        "Synthetic claim settlement preparation prompt",
        {"use_case": "claim_settlement_preparation", "non_decisional": "true"},
    )
    prompt_version = prompt.version
else:
    prompt_version = dbutils.widgets.get("prompt_version").strip()
resolved = PromptResolver(registry, name).resolve(str(prompt_version))
prompt_version = resolved.label
print({"prompt_name": name, "prompt_reference": resolved.reference, "prompt_version": prompt_version})

# COMMAND ----------
with (PROJECT / "data" / "golden_eval_dataset.jsonl").open(encoding="utf-8") as f:
    records = [json.loads(line) for line in f if line.strip()]
model = build_chat_model(profile, model_service, logger)
assistant = ClaimSettlementAssistant(
    registry, model, logger, name, prompt_version, dbutils.widgets.get("application_version"), prompt=resolved
)


def predict_fn(
    case_id: str, product_segment: str, claim_narrative: str, submitted_documents: list, policy_or_benefit_context: str
):
    return assistant.predict(case_id, product_segment, claim_narrative, submitted_documents, policy_or_benefit_context)


scorers, judge, scorer_manifest = build_scorers(profile, "llm-judges", dbutils.widgets.get("judge_alias"), logger)
manifest = {
    "application_version": dbutils.widgets.get("application_version"),
    "prompt_name": name,
    "prompt_version": prompt_version,
    "model_service": model_service,
    "dataset_version": "1.1.0",
    **scorer_manifest,
}
# tagged + recorded: every app call (model_invocation) and the judge calls (gateway request tags)
with (
    tracked_run(profile, logger, "notebook", prompt_name=name, prompt_version=prompt_version) as tracker,
    judge.activated(),
    mlflow.start_run(run_name=f"notebook01-{model_service}-p{prompt_version}") as run,
):
    tracker.update(run_id=run.info.run_id)
    scorers = scorers[: -len(judge.scorers())] + judge.scorers(tracker.judge_tags(judge.alias))
    result = MLflowEvaluationService(logger).run(records, predict_fn, scorers, manifest)
display(result.tables)
print("Review all cases and traces. This notebook never auto-publishes a prompt alias.")
