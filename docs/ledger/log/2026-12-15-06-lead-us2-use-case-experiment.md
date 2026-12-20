# 2026-12-15 (Lead: US2 use case = experiment)

- Each use case of `config/evals` logs its evaluations to its own MLflow experiment; on by default locally,
  off on Databricks until tested there. Earlier runs stay in the shared experiment.
- Use cases page: experiment link per use case; assigned experiments list as use cases of their
  organization. New tab *All experiments* for superadmins and AgenticPlatform org admins (search, label,
  assign, unassign; audited). Permission `usecase.experiment.assign`, checked in AgenticPlatform.
- Revision 0012 (columns on `use_case`, no data step); linked experiments never enter a seed pack.
- Creating a use case in the app moved to US4 (it needs scorers to be evaluated).
- Checked on the local stack (Postgres, MLflow, Kong + Ollama, Chrome as four roles); not run on Databricks.
  After the pull: `python3 scripts/setup_local.py` (applies 0012, rebuilds the UI).
