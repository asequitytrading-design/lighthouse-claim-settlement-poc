# 2026-12-18 (Lead: X-54 Copilot on Databricks, hand-over v5)

- The client runs the platform on Databricks without a local stack and without Kong for now. The kit adds `docs/databricks-with-copilot.md` and the skill `databricks-setup` (steps of the runbook in order, what an agent may do alone, serving endpoints without Kong). Finding: a Kong connection entered on *AI Gateway* applies only to a profile whose gateway is Kong (`platform/live.py`); Kong on Databricks needs a new profile (a planned item when their Kong is ready).
- `check_before_pr.py --no-postgres` for machines without Docker (marked ⏭️; CI runs the Postgres tests). Hand-over zip v5 in `handover/releases/`.
