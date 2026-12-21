# 2026-12-17 (SDE3: X-36 retire instead of delete, prompt releases)

- *Delete* is *Retire* on the Agent Registry, the Prompt Registry (versions or the whole prompt) and Use cases; retired is final, nothing is deleted. Refused while something relies on it (agent → prompt → use case); nothing under a retired use case changes. Use cases get *Edit* (made in the app) and *Retire*, a Status column and a status filter; every list has one.
- `agent`, `org_resource` (a prompt's row) and `use_case` keep SCD2 history (`is_active`, `retired_at`, `retired_by`, `valid_from`, `valid_to`, `is_current`). New table `prompt_release`: the published prompt each agent runs and the one before it, written on publish and agent changes, filled by `lighthouse platform releases sync` (local setup and notebook 02 run it).
- Rules, filters, status labels and colours, release slots and actors are in `config/lifecycle.yaml`.
- **After pulling:** `python3 scripts/setup_local.py` (revisions 0019-0021).
- Checked on the local stack and Postgres. Not checked: Databricks.
