# 2026-12-15 (Lead: X-20 use cases visible in MLflow)

- Open a use case's experiment in MLflow: **Prompts**, **Datasets** and **Judges** now hold what belongs to it, and the
  description at the top lists every check. Prompts were linked to MLflow's default experiment before.
- Kept up to date by registering a prompt, an evaluation, approving or retiring a scorer, and creating or changing a use
  case. `lighthouse platform experiments sync` fills in existing ones; `scripts/setup_local.py` runs it.
- Rule-based checks are only in the description: registered in MLflow, one of them stops it from listing any judge.
- Databricks: judges are registered with their endpoint name (they were skipped with the shipped profiles), the Prompts
  tab gets its schema, and a shared experiment lists all its use cases. From the documentation and MLflow's code;
  **not run on a workspace yet**, it belongs in AC12.
