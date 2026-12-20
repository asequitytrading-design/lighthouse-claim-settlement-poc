# 2026-12-18 (Lead: X-48 icons and Actions headings)

- Every list names its *Actions* column. *Open* is one icon everywhere (`Eye`, `OpenButton`); MLflow links are an icon (`MlflowLink`, "Open in MLflow"); Review & Publish uses icons (review, run evaluation, open, open to publish); Prompt Scorers: the arrow became *Open* plus *Change in Prompt Scorer Studio*.
- Model Management, Catalog: models routed by the environment's settings only (`judge-alt`, `mock`) show *Edit* (adds the model to the catalog, pre-filled) and *Retire* (blocked with the reason); `mock` says it is a test model.
- Observability: the tab *Lakebase* is now *PostgreSQL* (Lakebase on Databricks today, RDS PostgreSQL on AWS); Home's health card too.
- Home: the chart lies on its side, largest first, model names on their own line (long names cut, full name on hover and in the table).
- Rule test: hidden Actions headings, text links to open and to MLflow fail `tests/test_brand_rules.py`. **After pulling:** `python3 scripts/setup_local.py` (UI build), restart the app.
