# Rules checklist (from AGENTS.md; used by build-item and review-pr)

Each line: done, or "does not apply" with the reason.

## Data and migrations
- [ ] Structure changes only in a new Alembic revision with the number reserved in the backlog; never edit a merged one.
- [ ] Logging (ADR-057): `get_logger`, fixed event name, named fields that are in `FIELDS`; a new outside call has a span.
- [ ] Revision in the Databricks SQL subset; `per_dialect(...)` (or `None` + reason) where it does not translate; data migration in the same revision; re-runnable.
- [ ] Upgrade **and** downgrade tested on Postgres (`tests/test_postgres_platform.py`); the head pinned in `tests/test_portability.py` updated.
- [ ] New revision: row in notebook 02's revision table; upgrade steps in notebook 02, notebook 00 step 1 and `docs/deployment-runbook.md`.
- [ ] Platform SQL in named queries (`platform/queries.py`, `platform/access_queries.py`), vendor constructs through `platform/dialect.py`; nothing inline in `api/`.
- [ ] New table holding demo state: `SeedTable` entry in `platform/seed_pack.py`; person fields in `PERSON_FIELDS`.

## API and access
- [ ] Every new route declared in `api/permissions.py` `ROUTES` (permission, resource kind).
- [ ] New permissions in `config/access/roles.yaml`, never role names checked in code.
- [ ] State changes through the service that audits them (`AccessAdmin` for members, roles and organizations); nobody changes their own roles; every organization keeps an admin.
- [ ] Another organization's object: not found (404), not "denied".
- [ ] Lists filtered with `scope_of(request)` before paging; new resources claimed with `org_scope.claim`.
- [ ] Every new failure mode: a rule in `api/errors.py` (polite, factual, one next step) and a test; never raw exception text.
- [ ] Input validated (length, characters, uniqueness compared after normalisation); the CSRF header stays enforced.
- [ ] Logs structured; never e-mails, tokens, session IDs, prompt or response text.

## Structure, speed and tests
- [ ] New code in its area's file (`*_routes.py`, `*_service.py`, the page's folder, the agent's folder), not in `app.py`, `services.py` or a page's entry file.
- [ ] A rule about approval or retirement is in `release.py` or `retirement.py`, so the app and the CLI share it.
- [ ] Reader of saved dataset records: `owns` required, passed from the route, tested through the route with another organization's dataset.
- [ ] No call per row; updates only through the job feed or `usePolling`, never `setInterval`; nothing blocking in an `async` path; caches invalidated on write.
- [ ] No test depends on the clock (no time limit or sleep as proof); passes when test files run in parallel.

## Background jobs
- [ ] Work of about a second or more is a job kind; the route answers `202` with the job ID in under a second.
- [ ] Dedupe chosen on purpose: once for everyone, or only while the job waits or runs; per organization or per person (a developer sees only their own jobs).
- [ ] Limits (`concurrency_limit`, fair use, timeout) hold on every engine; retries only for errors safe to repeat.
- [ ] A failed attempt is never kept as a result; nothing that polls or reads starts the work again on its own.
- [ ] A result with text people wrote or a model answered: never in job lists, details or the live stream, read only through a route with the resource's own access check, cleared after its retention, never in logs.
- [ ] Child processes and threads end on every way out of the handler, when the worker stops and when it is killed.
- [ ] The kind is registered in every process that lists or runs it; a follow-up job raises no finish notice of its own.
- [ ] Tested through the worker and once for real on the local stack.

## UI
- [ ] Text buttons use `btn` variants; actions on one thing are `IconButton` / `OpenButton` / `MlflowLink` in a column headed **Actions**.
- [ ] Retire, archive, delete, remove, revoke, suspend: `ConfirmDialog` reading `GET .../impact` (or a reasoned entry in `tests/test_brand_rules.py`).
- [ ] Lists paginated with `Pagination` (10/25/50/100); server paging when lists can grow.
- [ ] Colours from tokens only; text ≥ 12 px; WCAG 2.1 AA (labels, keyboard, focus, colour never the only sign).
- [ ] Labels verb-first, sentence case; the product says Nebula, never "demo" or "POC".
- [ ] `useAccess().can()` hides what the API refuses (the API stays the enforcement point).
- [ ] No column cut off at 1440 px.

## Docs and backlog
- [ ] KPI added or updated in `docs/kpis.md`.
- [ ] Entry in `docs/decision-log.md` for a major decision (number from the backlog).
- [ ] `docs/deployment-runbook.md` updated for a new setup or upgrade step.
- [ ] Backlog row edited only for this item; *Progress* entry at the top with date, item, tested / not tested, steps after pulling.
- [ ] Docs claim only what is true where they run.

## Safety
- [ ] No credentials, client data, e-mail addresses or workspace identifiers anywhere in the change.
- [ ] No shared cloud workspace changed without the maintainers' agreement.
- [ ] Use-case neutral wording in shared parts (life and medical insurance; claims only as an example).
