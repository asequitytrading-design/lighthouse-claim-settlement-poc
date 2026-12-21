# 2026-12-15 (US planned: use cases, scorers, datasets, Use case studio; Lead)

- Brainstormed with the Lead. A use case is an MLflow experiment. Experiments not created through the
  platform are shown only to superadmins and AgenticPlatform org admins, who can label and assign them.
  Custom scorers are declarative (rubric + LLM judge); no Python upload; Python scorers written by the
  studio come in the next phase. Scorer files sit in a file store (local, S3, Unity Catalog volume) with
  references in platform tables, and are reviewed like prompts. Golden datasets are v1 then next versions.
  Evaluations run only a saved selection. The studio is an agent on the platform (`claims-medium`
  locally; a small finalisation run on Databricks models with the Lead's OK). Agent Registry
  integration waits for the Agent Registry work in progress.
- Spec `docs/spec-use-case-studio.md`, ADR-030, board rows US0-US12. Numbers claimed: revisions
  0012-0014, coupling map 1.10.0.
