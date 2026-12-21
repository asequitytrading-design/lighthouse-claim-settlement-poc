# 2026-12-15 (Lead: US1 MLflow spike)

- MLflow 3.18, local only (findings table in `docs/spec-use-case-studio.md`). Judges and built-in
  deterministic scorers register per experiment with versions. Code scorers (our rubric engine) are
  refused outside Databricks, so rubric criteria run in process. A registered judge stores its
  `extra_headers` in plain text, so definitions are registered without credentials and the gateway is
  bound at run time; this was proven end to end on the local server with `claims-judge`. Open-source
  datasets keep records but no versions (Databricks only), so our version store stays. The local judge
  passed a reply that promises an amount: US4 adds a judge check before approval.
- Spec decisions US-D6 and US-D8 and item US4 updated; `tests/test_mlflow_scorer_capabilities.py` (5
  tests, offline) pins the behaviours. Nothing run on Databricks.
