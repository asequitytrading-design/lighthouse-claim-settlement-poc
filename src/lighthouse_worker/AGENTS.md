# Module: worker (`src/lighthouse_worker`)

Runs the background jobs that the API and other callers enqueue (`docs/spec-async-jobs.md` Q3, ADR-048): PgQueuer on
the operational store, or the in-memory queue where there is none. The same code runs as its own service
(`python -m lighthouse_worker`), embedded in the API's process (`main.build_embedded`, with an idle stop) or under
PgQueuer's runner (`pgq run lighthouse_worker.main:factory`).

The project rules in the rules file at the repository root apply here in full. Particular to this module:

- **Never import the API or the CLI** (import contract `worker-never-imports-api`). The worker meets the API only
  through `lighthouse_poc.jobs`: job kinds, `JobService`, `JobContext`. Work itself lives in core, in the module that
  owns it, which registers its `JobKind` with a handler; the worker holds no business logic.
- **Every job goes through `JobRunner`**: skip finished ones, check access again as the person who asked, claim
  (fair use and start in one locked step), run the handler with progress, cancel checks and the usage scope of the
  job's organization and person, then succeed, retry or fail with a notice code. Never write a job's row another way.
- **Handlers are idempotent** (a job picked again after a lost worker runs once more) and report progress with counts
  and stages, never prompt or response text. Logs carry job ID, kind, organization and durations, never payloads.
- **Core loads the embedded worker by name** (`lighthouse_poc.jobs.EMBEDDED_WORKER`, `importlib`), because the API may
  not import the worker; `lint-imports` does not see that edge. Core must keep working without this package installed
  (the `ImportError` path logs once and jobs wait for a worker service); Q13's split publishes core without it.
- **A handler that saved part of its work** raises `JobIncomplete` (`job_incomplete`, never retried), so the job does
  not show as succeeded and nothing is written twice.
- **Schedules** (`scheduler.py`) claim a round in the store before running it, so one worker of many runs it; a round
  records `ok` or the error's type, never its text.
- **Never block the event loop**: the job service is synchronous, so the runner calls it in a thread; PgQueuer's
  heartbeats share the loop.

Checks for a change here: `ruff check .`, `ruff format --check .`, `lint-imports`, `pytest` (with the Postgres tests:
`tests/test_worker.py`, `tests/test_postgres_worker.py`).
