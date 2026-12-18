---
name: databricks-setup
description: Set up, upgrade or check the platform on a Databricks workspace (Unity Catalog, MLflow, Lakebase, Databricks App, serving endpoints, no Kong yet) step by step, read-only checks first and asking before every step that creates something. Use when a developer asks to deploy, install, upgrade, start, stop or check the platform on Databricks.
---

# Databricks setup

Follow `docs/databricks-with-copilot.md` (order, commands, what the agent may do alone) and, for details,
`docs/deployment-runbook.md`.

1. **Signed in?** `databricks current-user me` with the developer's profile (`DATABRICKS_CONFIG_PROFILE`). If not,
   ask the developer to run `databricks auth login --host https://<workspace-host> --profile <name>` themselves.
   Never handle, store or ask for a token.
2. **Settings.** Agree catalog, SQL warehouse and the personal prefix `dev_<user>_` with the developer. Refuse a
   workspace, catalog or target whose name says `prod` or `production` unless the maintainers asked in writing.
3. **Read-only checks.** Python environment, then the doctor and the access check. While anything is `MISSING`,
   stop and give the developer the *Ask the workspace administrator* list. Do not work around it.
4. **Plan.** Show which steps of the guide's table are still needed (a re-run is safe; for an upgrade: new
   revisions first, then the deploy) and what each creates.
5. **One step at a time.** For every step marked *ask first*: say what it creates, wait for the developer's yes,
   run it, show the result (`PASSED` / `SKIPPED` with a reason / `FAIL`). Stop at the first `FAIL` and show it.
6. **Models.** Without Kong, the profile is `databricks-serving`: serving endpoint names go in
   `config/workspace.yaml` (`model_routes`) or `--var *_serving_endpoint=` at deploy, never in code.
7. **Finish.** Show the app URL and the checks (step 12). Say what was created and what is still running; offer
   to stop the app and Lakebase when the developer is done.

## Never

- Commit `doctor-out/`, `.databricks/`, `config/environments/*.local.yaml` or anything holding a host, ID or secret.
- Run a write step without the developer's yes, deploy a target other than `dev`, or try another route after a
  refused permission.
- Use the Copilot cloud agent for any of this: it has no workspace access and gets none.
