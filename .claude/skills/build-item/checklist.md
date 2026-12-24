# Rules checklist (from CLAUDE.md; used by /build-item and /review-pr)

Each line: done, or "does not apply" with the reason.

## Data and migrations
- [ ] Structure changes only in a new Alembic revision with the number reserved on the board; never edit an applied one.
- [ ] Revision in the Databricks SQL subset; `per_dialect(...)` (or `None` + reason) where it does not translate; data migration in the same revision; re-runnable.
- [ ] Upgrade **and** downgrade tested on Postgres (`tests/test_postgres_platform.py`); head pinned in `tests/test_portability.py` and the Postgres test updated.
- [ ] New revision: row in notebook 02's revision table; upgrade steps in notebook 02, notebook 00 step 1 and `docs/deployment-runbook.md`.
- [ ] Platform SQL in named queries (`platform/queries.py`, `platform/access_queries.py`), vendor constructs through `platform/dialect.py`; nothing inline in `api/`.
- [ ] Vendor service touched: coupling map in `docs/portability.md` updated and its version bumped (number from the board).
- [ ] New table holding demo state: `SeedTable` entry in `platform/seed_pack.py`; person fields in `PERSON_FIELDS`.

## API and access
- [ ] Every new route declared in `api/permissions.py` `ROUTES` (permission, resource kind).
- [ ] New permissions in `config/access/roles.yaml`, never role names checked in code.
- [ ] State changes through the service that audits them (`AccessAdmin` for members, roles and orgs); nobody changes their own roles; every org keeps an admin.
- [ ] Another organization's object: not found (404), not "denied".
- [ ] Lists filtered with `scope_of(request)` before paging; new resources claimed with `org_scope.claim`.
- [ ] Every new failure mode: a rule in `api/errors.py` (polite, factual, one next step) and a test; never raw exception text.
- [ ] Input validated (length, characters, uniqueness compared after normalisation); CSRF header on state changes is already enforced: do not bypass it.
- [ ] Logs: structured; never e-mails, tokens, session IDs, prompt or response text.
- [ ] Logging (ADR-057): `get_logger`, fixed event name, named fields that are in `FIELDS`; a new outside call has a span.

## Structure, speed and tests
- [ ] New code in its area's file (`*_routes.py`, `*_service.py`, the page's folder, the agent's folder), not in `app.py`, `services.py` or a page's entry file.
- [ ] A rule about approval or retirement is in `release.py` or `retirement.py`, so the app and the CLI share it.
- [ ] Reader of saved dataset records: `owns` required, passed from the route, tested through the route with another organization's dataset.
- [ ] No call per row; updates only through the job feed or `usePolling`, never `setInterval`; nothing blocking in an `async` path; caches invalidated on write.
- [ ] No test depends on the clock (no time limit or sleep as proof); passes when test files run in parallel.

## Background jobs
From QD-1 and the lessons of the Q6 review (`docs/spec-async-jobs.md`).

- [ ] Work of about a second or more is a job kind; the route answers `202` with the job ID in under a second.
- [ ] Dedupe chosen on purpose: once for everyone, or only while the job waits or runs (`dedupe_while_open`), per organization or per person (`dedupe_per_person`: a developer sees only their own jobs).
- [ ] Limits: `concurrency_limit`, fair use and timeout set, and they hold on every engine (PgQueuer and in-memory); retries only for errors that are safe to repeat (`retryable`).
- [ ] A failed attempt is never kept as a result; a passing failure fails the job with a catalogued notice; nothing that polls or reads starts the work again on its own (the person asks, e.g. *Load again*).
- [ ] A result with text people wrote or a model answered: never in job lists, details or the live stream (`result_view`), read only through a route with the resource's own access check, `keep_result_days`, never in logs.
- [ ] Child processes and threads end on every way out of the handler (`finally`), when the worker stops (`ctx.stopping`, `WorkerStopping`) and when the worker is killed.
- [ ] The kind is registered in every process that lists or runs it (API and worker); a follow-up job raises no finish notice of its own.
- [ ] Tested through the worker (`tests/job_harness.py`) and once for real on the local stack.

## UI
- [ ] Text buttons use `btn` variants; actions on one thing are `IconButton` / `OpenButton` / `MlflowLink` in a column headed **Actions**.
- [ ] Retire, archive, delete, remove, revoke, suspend: `ConfirmDialog` reading `GET .../impact` (or a reasoned entry in `tests/test_brand_rules.py`).
- [ ] Lists paginated with `Pagination` (10/25/50/100); server paging when lists can grow.
- [ ] Colours from tokens only; text ≥ 12 px; WCAG 2.1 AA (labels, keyboard, focus, colour never the only sign).
- [ ] Labels verb-first, sentence case; product says Nebula, never Lighthouse, "demo", "POC" or "synthetic data".
- [ ] `useAccess().can()` hides what the API refuses (the API stays the enforcement point).
- [ ] No column cut off at 1440 px.

## Docs and board
- [ ] KPI added or updated in `docs/metrics.md`.
- [ ] Demo scripts (`docs/demo-script.md`, `docs/demo-usecase-intake-triage.md`) updated when UI wording or flow changed.
- [ ] ADR in `docs/decisions.md` for a major decision (number from the board).
- [ ] Spec status marker for the item updated.
- [ ] New required config: `docs/required-config.md`; new feature flag: `docs/feature-flags.md`; new local setup step: `scripts/setup_local.py` and its readiness check.
- [ ] Agent rules, skills, check scripts or the pull request template changed: the same change in `handover/copilot/` (Copilot kit), or label `no-kit-change`.
- [ ] Board row edited only for this item; Progress log entry as a new file (`python3 scripts/ledger.py log ...`).
- [ ] Docs and demo scripts claim only what is true where they run.

## Safety
- [ ] No secrets, client data, people's names, e-mails, workspace hosts or IDs anywhere in the change.
- [ ] Nothing run on Databricks without the Lead's OK.
- [ ] Use-case neutral wording in shared parts (life and medical insurance; claims only as an example).
