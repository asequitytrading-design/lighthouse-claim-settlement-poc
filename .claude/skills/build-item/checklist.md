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

## Safety
- [ ] No secrets, client data, people's names, e-mails, workspace hosts or IDs anywhere in the change.
- [ ] Nothing run on Databricks without the Lead's OK.
- [ ] Use-case neutral wording in shared parts (life and medical insurance; claims only as an example).
