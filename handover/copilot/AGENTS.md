# Agent and developer guide

Read by GitHub Copilot (agent mode, CLI, cloud agent, code review) and by every developer. The skills in
`.github/skills/` walk one backlog item from pick-up to merge using these rules.

## What this is

An agentic platform for **life and medical insurance** (underwriting, policy service, member questions, prior
authorization, claims and others; not auto, home or general insurance). Developers build prompts, golden
datasets, scorers and agents on it, evaluate them, and a human approves before anything is published. Shared parts
(prompts, model names, UI wording, errors) name no single use case; claims are an example only.

The assistant summarises supplied facts, lists evidence, flags missing or conflicting items and drafts a hand-off
for a human examiner. It never decides coverage, eligibility, exclusions, diagnosis, causation, fraud,
entitlement, claim validity or benefit amount; `benefit_determination` is always `Not determined`. A human makes
every decision. No real policyholder or client data in the repository, tests or logs.

## Database

Postgres is the platform's relational database, with **pgvector** (embeddings, semantic cache) and **PgQueuer** (background jobs): Databricks Lakebase in the proof-of-concept phase, Amazon RDS for PostgreSQL once the dev environment is ready (target architecture: AWS + Databricks + Kong). New relational state goes to Postgres through the `postgres` dialect, never to a second database product.

## Working on the backlog

- **`docs/backlog.md` governs the work.** Its table lists every planned item, its owner (a GitHub login) and where
  it stands. Statuses: `open`, `claimed`, `in review #<pr>`, `done #<pr>`, `blocked: <reason>`. Nobody (and no
  agent) starts work that is not in the backlog in their name; if an item is taken or overlaps one that is, stop
  and say who has it.
- **One item, one branch, one pull request** into the default branch: `feat/<item>-<slug>`, `fix/<item>-<slug>`
  or `docs/<slug>`, from an up-to-date default branch. Title `<item>: <what changed>`. Open it as a draft at the
  first push with the row at `in review #<pr>`; the same pull request sets the row to `done #<pr>` before review.
  New work that is not planned yet first gets a row through a small backlog-only pull request (`Backlog: ...`); a
  feature of several items is planned with the skill `plan-work` (spec, plan and rows in one pull request).
- **Edit only your own rows.** Add a progress entry at the top of *Progress* in `docs/backlog.md` (date, item, what
  changed, what was and was not tested, steps after pulling). On a conflict in `docs/backlog.md` keep both sides.
- **Before review:** run `python3 scripts/check_before_pr.py` on the branch (conflict check, ruff and `ruff format --check`, full `pytest`
  including the Postgres platform tests, UI checks including `npm run format:check` when the UI changed) and paste its summary (all ✅) into the
  pull request's *How it was tested*. The check `pr-ready` fails a ready pull request without it or without the
  `done #<pr>` row. Paste the summary of the last code commit, never one with a ❌: a failing test that is not this
  change's is run again on its own and with the script; if it stays red, say so instead of marking ready. Before
  review, also run the change for real (the flow a person uses, twice, and its failure path).
- **Review and merge:** a teammate reviews with the `review-pr` skill (findings: must fix / should fix / notes);
  the author fixes; when nothing must be fixed and CI is green, a maintainer squash-merges. Authors do not merge
  their own pull requests. Protect the default branch so that GitHub enforces this: required checks `test` and
  `pr-ready`, and a code owner's approval (`.github/CODEOWNERS`). Rollback is a revert pull request, never a reset
  or force-push.
- **Shared numbers** (Alembic revision, decision number) are written in the item's *Notes* when claimed; whoever
  merges second renumbers. Never edit a merged revision.
- **Develop and test locally.** Shared cloud workspaces are changed (deploys, migrations, jobs, app starts) only
  with the maintainers' agreement.

## Databricks is the backend

There is no local stack: Unity Catalog, MLflow, Lakebase and a Databricks App run the platform, and until the Kong
gateway is installed the profile `databricks-serving` calls the workspace's serving endpoints. Setting up, upgrading
or checking a workspace follows `docs/databricks-with-copilot.md` (skill `databricks-setup`): the developer signs in,
read-only checks come first, and every step that creates something is confirmed by the developer. Agents never hold
workspace credentials, and the Copilot cloud agent never deploys. Without Docker, run
`python3 scripts/check_before_pr.py --no-postgres`; CI runs the Postgres platform tests.

## Modules

The code is four modules, kept separable so they can later live in their own repositories:

| Module | Folder | Its own instructions | May import |
|---|---|---|---|
| core | `src/lighthouse_poc` (everything except `api/`) | `src/lighthouse_poc/AGENTS.md` | itself; never `lighthouse_poc.api` |
| api | `src/lighthouse_poc/api` | `src/lighthouse_poc/api/AGENTS.md` | core |
| web | `apps/lighthouse_demo/web` | `apps/lighthouse_demo/web/AGENTS.md` | nothing outside its folder; the API only over HTTP |
| worker | `src/lighthouse_worker` | `src/lighthouse_worker/AGENTS.md` | core through `lighthouse_poc.jobs`; never the API or the CLI |

`.github/instructions/<module>.instructions.md` applies to each module's files. The boundaries are checked by
`lint-imports` (contracts in `pyproject.toml`) and `tests/test_module_boundaries.py`: core never imports the API, the
worker never imports the API or the CLI and meets it only through `lighthouse_poc.jobs`,
the committed OpenAPI schema (`apps/lighthouse_demo/web/openapi.json`) is current, and every path the web calls
exists in it. After changing a route or a request model, run `python3 scripts/export_openapi.py` and
`npm run api:types` in `apps/lighthouse_demo/web`, and commit both files.

## Engineering rules

- **Tests do not rely on the clock.** Never prove behaviour with a time limit or a `sleep`: hold the slow work with an event, or wait for what the test needs with a generous limit that only ends a broken run. Install fakes before a worker starts. Test files run in parallel, so a test restores any process-wide state it changes (loggers, settings, patched modules). A check that protects data is tested through the route that uses it.
- **Keep requests cheap.** No registry, warehouse or database call per row of a list: read in one query and filter before paging. Reuse the cached reads and invalidate on write. The page follows work only through the job feed or `usePolling`, never `setInterval`; work of about a second or more is a background job.
- **Logging (ADR-057).** Log only through `lighthouse_poc.logging_config.get_logger`, with a fixed event name and named fields: `LOG.info("job_queued", extra={"job_id": job_id})`; never `print`, a formatted message, `logging.getLogger`/`basicConfig` or an `opentelemetry` import (only `telemetry.py`). A new field is added to `FIELDS` in `logging_config.py` (OpenTelemetry name in `SEMANTIC` where one exists). Never logged, neither as a field nor in a span: prompt or answer text, SQL text, e-mail addresses, tokens, session IDs. An outside call gets a span (`telemetry.span`). `ruff` and `tests/test_logging_rule.py` fail a change that breaks this.
- **Structure:** reusable logic lives in `src/lighthouse_poc` (OOP, SOLID, focused classes, dependency injection,
  provider adapters); notebooks are thin entry points; developers use the `lighthouse` CLI. Python 3.12 with type
  hints, typed exceptions, structured logging; preserve causal chains, never swallow errors or fake success.
- **Configuration:** environment differences only in `config/profiles/*.yaml`; per-workspace values only in
  `config/workspace.yaml` (placeholders in the repository; real identifiers in git-ignored
  `config/environments/<env>.local.yaml`). Code refers to logical model names; every chat and embedding call goes
  through the gateway client (`GatewayChatClient`) with request tags from the usage tracker
  (`lighthouse_poc.usage`, `tracked_run(...)`), never hand-built.
- **Vendor portability:** reach vendor services only through the ports in `src/lighthouse_poc/platform/`; platform
  SQL lives in named queries (`platform/queries.py`, `platform/access_queries.py`) with vendor constructs in
  `platform/dialect.py`, never inline in `api/`.
- **Migrations:** structure changes only through a new Alembic revision in
  `src/lighthouse_poc/platform/alembic/versions` (Databricks SQL subset, `per_dialect(...)` where it does not
  translate, data migration in the same revision, re-runnable). Test upgrade **and** downgrade with
  `tests/test_postgres_platform.py`; keep notebook 02's revision table and `docs/deployment-runbook.md` current.
  Apply revisions with or before the code that needs them.
- **Prompts and evaluation:** prompt references are `<version>`, `@<alias>`, `latest` or `file:<path>`; drafts are
  never approved directly. An evaluation's verdict is evidence for a human reviewer, never an approval;
  `lighthouse promote` records the decision and only then moves `@champion`. Scorers are declarative (rubric + LLM
  judge): users never upload Python code. Never approve or publish prompts or scorers on someone's behalf.
- **Access control:** every new API route is declared in `src/lighthouse_poc/api/permissions.py` `ROUTES`; new
  permissions go into `config/access/roles.yaml`, never role names checked in code. Changes to members, roles and
  organizations go through `AccessAdmin` (audited; nobody changes their own roles, except the superadmin's own org
  roles; every organization keeps an admin). The superadmin holds every permission (`["*"]` with `access.override`):
  a new permission needs no change to that role. Another organization's object answers "not found". Lists filter with `scope_of(request)` before paging.
  Every state-changing `/api` call carries the CSRF header. The UI hides what `useAccess().can()` denies; the API
  enforces.
- **Errors people see:** only catalogued notices (`api/errors.py` rules → `ErrorNotice`): polite, factual, one next
  step, never raw exception text. A new failure mode adds a rule and a test.
- **Logs and data:** never e-mails, tokens, session IDs, prompt or response text, claim narratives or health
  details in logs or observability tables. Never commit credentials or client data.
- **UI** (`apps/lighthouse_demo/web`): text buttons use the shared `btn` variants; actions on one thing (open,
  edit, share, retire, delete, ...) are `IconButton`s in a column headed **Actions**; whatever retires, archives,
  deletes, removes or revokes asks first with `ConfirmDialog`, reading `GET <thing>/impact`. Lists are paginated
  (10/25/50/100). Colours from the tokens in `apps/lighthouse_demo/web/src/index.css` only; WCAG 2.1 AA (labels, keyboard, visible focus,
  colour never the only sign). Labels verb-first, sentence case. People read the product name **Nebula**; the UI
  never says "demo" or "POC". No table column cut off at 1440 px. `tests/test_brand_rules.py` enforces much of this.
- **KPIs and decisions:** each feature or fix adds or updates its KPI in `docs/kpis.md` (name, definition, unit,
  collection point, target, owner); a major decision gets an entry in `docs/decision-log.md`.

## For the Copilot cloud agent

When an issue is assigned to you: the issue title starts with the backlog item (`UM5: ...`); work only on that
item, on your branch, following the rules above and `.github/skills/build-item/checklist.md`. Before you finish,
run `python3 scripts/check_before_pr.py` (Postgres is available on 127.0.0.1:5434 through
`.github/workflows/copilot-setup-steps.yml`), put its summary into the pull request description, set the item's
row in `docs/backlog.md` to `done #<pr>` (or leave `in review` if you do not know the number), and add the progress
entry. Never merge.
