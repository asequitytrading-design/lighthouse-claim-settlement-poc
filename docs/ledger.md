# Project ledger

Running record of progress, environment state and open actions. Update it at the end of each
session; newest entries first. Synthetic data only.

## Work board (who has what; rules in CLAUDE.md → Team workflow)

Read from `dev`: pull `dev` before branching. Items are planned here (with their owner) in a
pull request into `dev`; each item is then one branch and one pull request, which sets its row to
`in review #<pr>` when opened (as a draft) and `done #<pr>` before merge. Taking someone else's
item or adding unplanned work (`X-<n>`) is a board-only pull request first. Owners are roles.
Statuses: `open`, `claimed`, `in review #<pr>`, `done #<pr>`, `blocked: <reason>`. Shared numbers
(ADR, Alembic revision, coupling-map version) go in *Notes* when claimed. Next free: ADR-045, revision 0036, coupling map 1.23.0 (ADR-044 and 0035 claimed by UM2, 0034 by UM1; ADR-043, 0033 by X-44; 0032 by X-43; ADR-041, 0029 by X-40; ADR-042, 0030, 1.22.0 by X-41; 0028 by X-39; ADR-039, 0022-0025, 0031, 1.18.0-1.20.0 claimed by AG and B3; ADR-040, 0027, 1.21.0 by X-37).

| Item | What | Owner | Status | Branch | Updated | Notes |
|---|---|---|---|---|---|---|
| A1-A6 | Track A: navigation, review queue, Home, Agents/Models/Gateway, Traces | Lead | done #18-#22 (on `main` #23) | – | 2026-12-01 | Local stack only; not yet run on Databricks |
| S1 | Spike: App → ngrok → local Kong | TL | open | – | 2026-12-01 | Needs the Lead's OK to use the workspace |
| S2 | Spike: MLflow on Databricks without UC | SDE3 | open | – | 2026-12-01 | Needs the Lead's OK to use the workspace |
| S3 | Send the three access requests; record answers | Lead | open | – | 2026-12-01 | Sheet in the Lead's Downloads |
| B1 | Kong on every profile; `system.ai` as Kong upstreams | TL | open | – | 2026-12-01 | After S1; C1 waits for it |
| B2 | `scripts/tunnel.py` (ngrok) | TL | open | – | 2026-12-01 | After S1 |
| B3 | Kong logs → `gateway_usage` with agent and prompt version; usage collect/push | Lead | done #117 | `feat/b3-kong-usage` | 2026-12-17 | Taken over from the TL (not started), the Lead's decision; now part of `docs/spec-ai-gateway.md`; revision 0023, coupling map 1.19.0; after AG2 |
| C1 | `config/workspace.yaml` (D-7) | SDE3 | done #25 | – | 2026-12-01 | ADR-025 used; databricks gateway URL and routes follow B1 |
| C2 | `platform doctor` + notebook 00 step 0a, notebook 07, Doctor page | SDE3 | done #25 | – | 2026-12-01 | Doctor page rendering not yet checked in a browser |
| B10 | Access check for the three requests | SDE3 | open | – | 2026-12-01 | After C1 |
| X-1 | Workflow, use cases and visuals, local data | Lead | claimed | – | 2026-12-01 | Local only; Databricks on hold |
| X-2 | Team workflow rules (CLAUDE.md), this board, client zip clean-up rules | Lead | in review #24 | `docs/ledger-track-a-release` | 2026-12-01 | |
| X-3 | Linters: ruff (Python) and ESLint (TypeScript), config + CI check | Lead | done #83 | `feat/x3-linters` | 2026-12-15 | Formatting is X-17 |
| X-17 | One formatting pull request (`ruff format`, Prettier) and its CI check | – (to be picked up) | open | – | 2026-12-15 | Reformats about 220 Python files: agree a moment when nobody has open work; leave applied Alembic revisions out |
| X-18 | Bug: an agent description added to an evaluation spec blocks the approval of earlier runs (`spec_unchanged`) | Lead | done #85 | `fix/x18-spec-fingerprint` | 2026-12-15 | Caused by US11 and #73; no scoring rule changed |
| X-19 | Bug: the client zip is refused by its own scan (made-up e-mail addresses and a path in the UI and tests); test it in CI | Lead | done #87 | `fix/x19-client-zip` | 2026-12-15 | Scan rules stay as strict |
| X-20 | A use case's prompt, golden set, judges and checks all visible inside its MLflow experiment; one command fills in existing use cases | Lead | done #89 | `feat/x20-experiment-view` | 2026-12-15 | Display only: prompt text, approvals and scoring do not change; no migration; coupling map 1.13.0 |
| X-21 | Studio prompts v2: for any life or medical insurance use case, not claims only; golden sets with use cases beyond claims | Lead | done #91 | `feat/x21-studio-prompts-v2` | 2026-12-16 | Platform wording is use-case neutral from now on; claims content only as an example |
| X-22 | Model names without the `claims-` prefix (`small`, `medium`, `judge`, …): code, config, Kong, MLflow AI Gateway, stored data | Lead | done #92 | `feat/x22-model-names` | 2026-12-16 | Alembic 0017 (data only); Kong configuration and MLflow endpoints change too |
| X-23 | Bug: approving a run from before X-22 stores the old model name with the decision | Lead | done #94 | `fix/x23-decision-model-name` | 2026-12-16 | Follow-up to X-22; no migration |
| X-24 | Simpler pages: score cards first, one short line per page with the rest behind an info button, no repeated names, no cut-off tables | Lead | done #96 | `feat/x24-simpler-pages` | 2026-12-16 | UI only; no API change; demo scripts follow the wording |
| X-25 | A use case can have several prompts: the studio's two prompts become one use case with one MLflow experiment | Lead | done #97 | `feat/x25-prompts-per-use-case` | 2026-12-16 | MLflow links many prompts to one experiment; ADR-033 and coupling map 1.15.0, Alembic 0018 |
| X-26 | Guidance while building: field meanings, contradictions between sample and settings, a scorer tried on the real records, leftover starter text, failures in plain words; bug: studio records name `reply_draft` in every use case | Lead | done #99 | `feat/x26-guidance-checks` | 2026-12-16 | From the first use case built in the app; Alembic 0019 only if field meanings need a column |
| X-27 | Scorers page with real data in place of the static Prompt & Model Scorer page; create and change open the studio | Lead | done #101 | `feat/x27-scorers-page` | 2026-12-16 | After X-26 |
| X-28 | Create use case is a page with steps (describe, fields, sample, scorers, prompt, first test) in place of the dialog and the static studio page | Lead | done #100 | `feat/x28-create-use-case-page` | 2026-12-16 | After X-26; reuses its checks |
| X-4 | Models page: *Upgrade readiness* tab (model retirement / upgrade use case from the 11-24 mock), planned preview with sample data | Lead | done #27 | – | 2026-12-01 | UI only, no backend; banner "Planned · coming soon"; sample data |
| X-5 | Agent Registry: data model (registry tables, Claims Copilot as the default entry), Agents page as the way into agents, chat per agent with its conversations in a sub-panel, Claims Copilot off the left panel, architecture ER update | Lead | done #29 | – | 2026-12-01 | ADR-026 and revision 0009 used; local Postgres at 0009; Databricks not migrated |
| X-6 | Use cases and Datasets pages fail on local profiles (datasets need a Unity Catalog prompt name): list use cases without datasets, catalogued notice instead of raw text | Lead | done #31 | – | 2026-12-01 | Stopgap; real fix is B6 (own DatasetStore, SDE3) |
| X-7 | Left panel Admin group: Access & roles, Environments, Developer guide (moved from the footer), Doctor (last) | Lead | done #33 | – | 2026-12-01 | Doctor page itself is C2 (SDE3); only places in the panel change |
| X-8 | Architecture page: target architecture from the 2026-12-02 review (single AWS view, Kong with three model providers, MCP servers on AWS, metrics in Snowflake/MongoDB, evaluation traces in Unity Catalog, Still to agree table), data flow and data model split Aurora / Delta / metrics, no application data in the platform | Lead | done #35 | – | 2026-12-02 | Docs only (`docs/architecture/lighthouse-architecture.html`); code still keeps platform data in Delta: Aurora profile, prompt hand-over, metrics export are later items |
| X-9 | Architecture page in two variants: AWS + Databricks + Kong centric (the X-8 page, renamed) and Databricks + Kong centric (new, same format: Databricks Apps, Unity Catalog for platform data and usage metrics, managed MCP, Kong in its own account) | Lead | done #37 | – | 2026-12-03 | Docs only (`docs/architecture/`); requested so both options can be presented |
| X-10 | Fix `dev` tests broken by #38: access check `CHECKS`/`run_only` restored (notebook 07 uses them), features ship every tab on (as documented), `app.yaml` regenerated (`LIGHTHOUSE_FEATURES`), docker-environment test sets its own host | Lead | done #41 | – | 2026-12-14 | Unplanned fix, asked by the Lead; claimed in this pull request |
| X-11 | Access UI gaps found in a browser click-through: no page data before sign-in; Home of a superadmin showed a refusal (published-prompt list needed `playground.run`, now `registry.view`); Playground hidden without `playground.run` | Lead | done #54 | – | 2026-12-14 | Follow-up to AC6 |
| X-12 | Workspace identifiers out of git: catalog, SQL warehouse ID and Lakebase project committed by #38 become placeholders; real values in git-ignored `config/environments/<env>.local.yaml`; `lh_env.py clean`; release zip renders them in-zip | Lead | done #55 | – | 2026-12-14 | Asked by the Lead; values stay in git history (no rewrite) |
| X-13 | Fixed top header: Lighthouse logo and caption top left, signed-in person (account menu) top right, off the left panel; Access & roles: roles as tables (roles, and what each role can do) | Lead | done #59 | – | 2026-12-14 | Asked by the Lead after the AC13 local check; UI only (roles API also returns each role's permissions) |
| X-14 | Left panel: Admin shown only to people with an admin permission; Admin opens as an overlay menu (no expand/collapse); Doctor and Environments hidden from the panel; Developer guide moved to Operate below Observability | Lead | done #61 | – | 2026-12-14 | Asked by the Lead after X-13; UI only |
| X-15 | One-command local setup after a pull (`scripts/setup_local.py`: `.env` with generated local secrets, compose stack up, Kong seeded, `lighthouse` database created, platform migrations to head, model catalog synced, sign-in organizations and group mappings written, UI rebuilt, then a readiness check); demo-pg creates the `lighthouse` database on first start; Postgres "table does not exist" shown as "Part of the platform is not set up yet" (was "Conversation storage is not available"); app logs a schema-behind-head warning at start; onboarding doc to revision 0011 | Lead | done #64 | – | 2026-12-15 | Asked by the Lead: developers who pulled `dev` could not sign in (their schema was behind head, 0009). No revision, ADR or coupling-map number needed |
| X-16 | *Create prompt* for use cases made in the app: offered in the dialog and from the use case, variables checked against the use case's inputs, use case must belong to the active organization | Lead | done #75 | `feat/x16-prompt-for-app-use-cases` | 2026-12-15 | Asked by the Lead; follow-up to US6, before US7 |
| X-29 | Brand rules for the web UI: colours, type, icons, wording as a rule document and as theme tokens, with a check in CI | Lead | done #104 | `feat/x29-brand-theme` | 2026-12-17 | From the client's brand guidelines (document stays out of the repository); ADR-035 |
| X-30 | WCAG 2.1 AA: keyboard, names, focus, skip link, contrast on every page, with an automated check | Lead | done #105 | `feat/x30-wcag-aa` | 2026-12-17 | After X-29 |
| X-31 | The product is shown as Nebula, with its own mark; internal names (CLI, settings, tables) stay | Lead | done #106 | `feat/x31-nebula-name` | 2026-12-17 | After X-29; ADR-036; the Lead picks the mark; name and mark need the client's brand approval before use beyond a demonstration |
| X-32 | Home page as a hero page per persona: developer, reviewer and admin each see their own next step; several roles add their blocks together | Lead | done #109 | `feat/x32-persona-home` | 2026-12-17 | After X-31; a clickable preview first, the Lead confirms it before it is merged; follows permissions, not role names |
| X-33 | Home shows what a person's access allows, without a switch; test sign-ins can carry local display names from a git-ignored file | Lead | done #112 | `feat/x33-home-by-access` | 2026-12-17 | After X-32; names never in the repository |
| X-34 | The test sign-in *Group Benefits Developer* belongs to Group Benefits only | Lead | done #114 | `fix/x34-gb-developer-one-org` | 2026-12-17 | After X-33; switching organizations is shown as Platform Admin |
| X-35 | Prompt Registry: *Edit prompt* registers the next version; delete one, several or all versions; who created a prompt is shown | SDE3 | done #102 | `pras` | 2026-12-16 | ADR-034, coupling map 1.16.0; deleting is replaced by X-36 |
| X-36 | Agents, prompts and use cases are retired, never deleted: SCD2 history on `agent`, `org_resource` and `use_case`; *Retire* instead of *Delete*; Edit and Retire, a Status column and filters on Use cases; table `prompt_release`; retire rules, filters and status looks in `config/lifecycle.yaml` | SDE3 | done #110 | `pras` | 2026-12-17 | ADR-037 and ADR-038, revisions 0019-0021, coupling map 1.17.0; local stack only, not run on Databricks |
| X-37 | Model catalog page under Operate: alias, display name and description per model, edited by org admins; table `model_alias` (SCD2) kept in step with `config/model_aliases.yaml`; aliases accepted wherever a model is chosen; who acted is recorded as the person's e-mail (also for retire and agent records) | SDE3 | done #122 | `pras` | 2026-12-17 | ADR-040, revision 0027, coupling map 1.21.0; after X-36 and AG4 (AG4's aliases are gateway routes, a different layer); replaced by X-40 |
| X-38 | Agents without a gateway key: say whether one is needed, instead of *none* | Lead | done #124 | `fix/x38-key-wording` | 2026-12-17 | |
| X-39 | Organizations shown as *Platform Team* and *Benefits Team*; IDs unchanged | Lead | done #126 | `feat/x39-org-names` | 2026-12-17 | Revision 0028 |
| X-40 | Add and edit models in Model Management, Catalog; the separate Model catalog page and its alias column (X-37) go away | Lead | done #128 | `feat/x40-catalog-edit` | 2026-12-17 | ADR-041, revision 0029; replaces ADR-040 |
| X-41 | AI Gateway: configure the Kong connection in Nebula (addresses, key, Admin API, offered models) with checks and instructions | Lead | done #129 | `feat/x41-kong-connection` | 2026-12-17 | ADR-042, revision 0030, coupling map 1.22.0; after X-40 |
| X-42 | Model Management, Catalog: edit icon instead of the link, and **Retire** with a confirmation; a retired model is no longer offered | Lead | done #131 | `feat/x42-model-retire` | 2026-12-17 | no revision; extends ADR-041 |
| X-43 | Names: the agent *Scorer Studio* becomes **Prompt Scorer Studio**; kinds of golden datasets *Main*, *Additional*, *Seed file* | Lead | done #136 | `feat/x43-names` | 2026-12-17 | revision 0032 (data only) |
| X-44 | Prompts belong to people: everyone sees the prompts they own or that are shared with them; share inside the organization (can view, can edit) or outside (view only); clone a shared prompt; an owner for every prompt without one | Lead | done #138 | `feat/x44-share-prompts` | 2026-12-17 | ADR-043, revision 0033 |
| X-45 | Golden Datasets: download a template with example records (CSV, JSON, JSONL) for the chosen use case; a clone made outside the organization leaves the field descriptions behind | Lead | done #140 | `feat/x45-dataset-templates` | 2026-12-17 | No shared numbers |
| X-46 | Edit, share, clone, retire and delete are icon buttons everywhere; every retire, delete, archive or revoke asks first and shows what depends on it; a prompt scorer a saved configuration uses is not retired | Lead | done #143 | `feat/x46-icon-actions` | 2026-12-17 | No shared numbers (extends ADR-037) |
| UM0 | Plan: users and organizations: add, edit, suspend, CSV onboarding (`docs/spec-user-org-management.md`) | Lead | done #144 | `docs/plan-user-org-management` | 2026-12-18 | Planning only |
| UM1 | Organizations: rename with names unique across the platform, Platform Team locked, icons | TL | done #149 | `pras` | 2026-12-18 | Revision 0034; built and tested locally (draft pull request); after UM0; can run beside UM2 |
| UM2 | People: add before first sign-in, edit, suspend, one home organization, superadmins and auditors added by superadmins only, default superadmin at installation | SDE3 | done #153 | `feat/um2-people` | 2026-12-18 | Revision 0035, ADR-044 used; after UM0; local stack only |
| UM3 | Bulk onboarding by CSV: template, preview, result | TL | done #157 | `feat/um3-csv-onboarding` | 2026-12-18 | No revision; after UM2 |
| UM4 | Move a person to another organization: superadmins only, with a reason, new owner for their prompts, confirmation | SDE3 | done #160 | `feat/um4-move-person` | 2026-12-19 | No revision, ADR or coupling-map change; after UM2; local stack only |
| X-47 | The sign-in page no longer offers *Compliance Auditor* (`hidden: true` in `dev_personas.yaml`); tests still sign in as the auditor | Lead | done #146 | `feat/x47-hide-auditor-sign-in` | 2026-12-18 | Local sign-in only; no revision |
| X-48 | Icons and an *Actions* heading in every list (Agent Registry, Use cases, Review & Publish, Golden Datasets, Prompt Scorers, Evaluations, Traces); one *Open* icon; MLflow as an icon; catalog models set by the profile get their icons; Observability tab *PostgreSQL*; Home chart with lying bars | Lead | done #147 | `feat/x48-icon-actions-headings` | 2026-12-18 | UI only; no revision |
| X-49 | Charts of names (models, use cases, purposes, organizations) lie sideways on Observability and Home, like the Home pulse chart; charts by day stay upright | Lead | done #148 | `feat/x49-sideways-bars` | 2026-12-18 | UI only |
| X-50 | Checks before review: `scripts/check_before_pr.py` (conflict with `dev`, ruff, full pytest with the Postgres tests, UI checks) is required before a pull request is opened for review (CLAUDE.md, template); CI's `test` job runs the Postgres tests with its own Postgres | Lead | done #150 | `feat/x50-checks-before-pr` | 2026-12-18 | Tooling and CI; no revision |
| X-51 | Team skills: `/next-item`, `/build-item`, `/ready-for-review`, `/review-pr` (any role, before the Lead merges), `/after-merge`, set up with `My role:` in `CLAUDE.local.md`; check `pr-ready` (summary all ✅, row `done`) | Lead | done #151 | `feat/x51-dev-skills` | 2026-12-18 | Tooling and CI; no revision |
| X-52 | Copilot kit for the client's repository (`handover/copilot/`: AGENTS.md, Copilot instructions, the five skills, backlog, workflows `ci`, `pr-ready`, `copilot-setup-steps`) shipped in the hand-over zip; kept in step with our skills by `kit_sync_check.py`; hand-over zip v3 committed | Lead | done #152 | `feat/x52-copilot-kit` | 2026-12-18 | Tooling, hand-over; no revision |
| X-53 | Hand-over zip v4: UM1 and UM2 (revisions 0034, 0035, default superadmin setting) with the Copilot kit; release notes say what is new | Lead | done #154 | `feat/x53-handover-v4` | 2026-12-18 | Hand-over; no revision |
| X-54 | Copilot on Databricks: `docs/databricks-with-copilot.md` and skill `databricks-setup` in the client kit (UC, MLflow, Lakebase, app, serving endpoints without Kong; read-only first, ask before each write; Kong later needs a profile); `check_before_pr.py --no-postgres`; hand-over zip v5 | Lead | done #155 | `feat/x54-copilot-databricks` | 2026-12-18 | Hand-over; no revision |
| X-55 | Copilot on Databricks, pointing: the guide and skill `databricks-setup` point the client copy at Databricks through `scripts/lh_env.py` (the agent finds catalog, warehouse, Lakebase and endpoints read-only and writes `dev.local.yaml`), `--profile databricks-serving` everywhere, pointing check, `lh_env.py clean` before commits; hand-over zip v6 | Lead | done #156 | `feat/x55-copilot-env` | 2026-12-18 | Hand-over; no revision |
| X-56 | Superadmin may do everything (ADR-045): `["*"]` + `access.override` past separation of duties, sharing and suspension; manages people everywhere; gives themselves org roles and drops them again | Lead | done #158 | `feat/x56-superadmin-all` | 2026-12-19 | ADR-045; no revision |
| X-57 | Hand-over zip v7 (UM3 bulk onboarding, X-56 superadmin may do everything) for the client's Databricks workspace | Lead | done #159 | `feat/x57-handover-v7` | 2026-12-19 | Hand-over; no revision |
| X-58 | People: hide the edit, suspend and reactivate icons on superadmin rows for org admins (UM2 follow-up; the API already refuses them, the screen should not offer them) | SDE3 | open | – | 2026-12-20 | UI only; no revision; follow-up of #153 |
| X-59 | Hand-over zip v8 (UM4 move a person, superadmins only) for the client's Databricks workspace | Lead | done #162 | `feat/x59-handover-v8` | 2026-12-20 | Hand-over; no revision |
| X-60 | Ledger audit and split: statuses brought up to date (done, superseded, stale), then `docs/ledger/` (board, state, roadmap, one file per Progress log entry, archive); checks, skills and rules follow | Lead | claimed | `feat/x60-ledger-split` | 2026-12-20 | No revision; `pr-ready` reads the new board path |
| AC0 | Access control plan: organizations, roles (superadmin, auditor, org admin, developer, reviewer, viewer), sign-in ready for SSO (`docs/spec-access-control.md`); replaces R4 | Lead | done #39 | `docs/plan-access-control` | 2026-12-14 | Planning only |
| AC1 | `access/` core: roles config, policy engine (deny by default, separation of duties, last admin), authorizer with `access.mode` | Lead | done #40 | – | 2026-12-14 | ADR-028 (renumbered: #38 merged ADR-027 first) |
| AC2 | Revision 0010: organizations, principals, bindings, group mappings, sessions, audit; `org_id` on resource tables; existing data mapped to the AgenticPlatform org; seed pack | Lead | done #43 | – | 2026-12-14 | Revision 0010; coupling map 1.7.0; taken over from the SDE3 (not started), the Lead's decision |
| AC3 | Sign-in: providers return a principal (dev, databricks_apps, oidc_header with JWT check), sign-in service, sessions, `/api/me` | Lead | done #45 | #45 | 2026-12-14 | Coupling map 1.8.0; after AC1, AC2; taken over from the TL (not started), the Lead's decision: build all AC items today, SDE3 reviews and picks up after |
| AC4 | Keycloak in the local stack + native OIDC provider (code + PKCE), `local-oidc` profile | Lead | done #46 | #46 | 2026-12-14 | After AC3; taken over from the TL (not started), the Lead's decision: build all AC items today, SDE3 reviews and picks up after |
| AC5 | Enforcement: permission on every route, org filter on every query, coverage + cross-org isolation tests | Lead | done #47 | #47 | 2026-12-14 | After AC2, AC3; taken over from the SDE3 (not started), the Lead's decision: build all AC items today, SDE3 reviews and picks up after |
| AC6 | UI: sign-in page, org switcher, button gating, Access & roles and Organizations pages; demo scripts | Lead | done #51 | – | 2026-12-14 | After AC3, AC5 |
| AC7 | Admin error details (ADR-023 View details) | Lead | done #52 | – | 2026-12-14 | After AC5, AC6 |
| AC8 | Separation of duties end to end (API + CLI) | Lead | done #48 | #48 | 2026-12-14 | After AC5; taken over from the SDE3 (not started), the Lead's decision: build all AC items today, SDE3 reviews and picks up after |
| AC9 | Org attribution: usage tags, Kong org header, per-org cost view | Lead | done #49 | #49 | 2026-12-14 | After AC2; taken over from the TL (not started), the Lead's decision: build all AC items today, SDE3 reviews and picks up after |
| AC10 | Agents and service principals scoped to orgs | Lead | done #50 | #50 | 2026-12-14 | After AC5; taken over from the TL (not started), the Lead's decision: build all AC items today, SDE3 reviews and picks up after |
| AC11 | Docs and rules for access control (CLAUDE.md, metrics, runbook, architecture) | Lead | done #53 | – | 2026-12-14 | After AC6-AC10 |
| AC12 | Test the complete access-control package once as a Databricks App, then stop everything | Lead + all | open | – | 2026-12-14 | After AC1-AC11; Lead's OK; AC1-AC11 are local only |
| AC13 | Developers approve; self-approval per organization (`allowed` by default, org admin can set `blocked`, recorded and badged when used); "Waiting for your review" first on Home + count on Review queue | Lead | done #57 | – | 2026-12-14 | ADR-029, revision 0011 (`organization.self_approval`) used; asked by the Lead after the local check; before AC12 |

| US0 | Plan: use cases as experiments, declarative scorers in a file store, golden datasets, Use case studio as an agent (`docs/spec-use-case-studio.md`); replaces R2, R3, R11 | Lead | done #66 | `docs/plan-use-case-studio` | 2026-12-15 | ADR-030; planning only |
| US1 | Spike: MLflow 3.18 scorer registration and versions, `genai.evaluate` with registered scorers, evaluation datasets on the open-source server; Databricks from documentation only | Lead | done #67 | – | 2026-12-15 | Local only |
| US2 | Use case = experiment: experiments index and Use cases page; unmanaged experiments for superadmins and AgenticPlatform org admins (label, assign to an org) | Lead | done #68 | `feat/us2-use-case-experiments` | 2026-12-15 | Revision 0012; after US1 |
| US3 | `ScorerStore` port (local folder, S3, Unity Catalog volume); `scorer`, `scorer_version` tables | Lead | done #69 | `feat/us3-scorer-store` | 2026-12-15 | Revision 0013, coupling map 1.10.0; after US1 |
| US4 | Scorer format v1 + compiler, built-in gate library, MLflow registration, scorer review, Scorers tab | Lead | done #70 | `feat/us4-scorer-format` | 2026-12-15 | Revision 0014; after US2, US3 |
| US5 | Evaluation configurations: pinned dataset and scorer versions, prompts, models; `lighthouse eval --config`; UI | Lead | done #71 | `feat/us5-eval-configurations` | 2026-12-15 | Revision 0015; after US4 |
| US6 | Dataset upload (JSONL, CSV), review and pick, v1 then next versions | Lead | done #72 | `feat/us6-golden-datasets` | 2026-12-15 | No revision; coupling map 1.12.0; after US2 |
| US7 | Studio agent core: prompts, tracked calls, schema check and repair, starter rubric and judge, guided scorer drafting, own golden set | Lead | done #76 | `feat/us7-studio-agent-core` | 2026-12-15 | `claims-medium` locally; after US4 |
| US8 | Studio golden-data drafting from an uploaded sample, edge cases, review and pick | Lead | done #78 | `feat/us8-studio-golden-drafting` | 2026-12-15 | After US6, US7 |
| US9 | Studio UI: chat with live draft preview; accept, edit, reject; demo scripts | Lead | done #79 | `feat/us9-studio-page` | 2026-12-15 | After US7, US8 |
| US10 | Finalisation run with Databricks models (Lead's personal Free Edition account), compared with local drafts | Lead | done #80 | `docs/us10-databricks-drafts` | 2026-12-15 | Scorer set only: no gain, stay with the local model; record drafting not measured on Databricks |
| US11 | Register the studio in the Agent Registry as a demo agent | Lead | done #82 | `feat/us11-studio-agents` | 2026-12-15 | Agent Registry work merged (#73); no revision, no ADR number |
| US12 | Next phase: Python scorers written by the studio from the user's description, approved, run only in evaluation jobs | – | open | – | 2026-12-15 | Not this cycle |
| AG0 | Plan: Nebula as the control side of the AI gateway (`docs/spec-ai-gateway.md`) | Lead | done #115 | `docs/kong-control-plane` | 2026-12-17 | Planning only |
| AG1 | Six questions for the client's Kong team (licence, version, Redis, Admin API, logs, other tools) | Lead | open | – | 2026-12-17 | AG5 waits for the answers |
| AG2 | Agents and their keys written to Kong from the registry, sync status, check and repair | Lead | done #116 | `feat/ag2-gateway-agents` | 2026-12-17 | ADR-039, revision 0022, coupling map 1.18.0; after AG0 |
| AG3 | *Copy prompt* with the version header; agents on an old version are visible | Lead | done #118 | `feat/ag3-copy-prompt` | 2026-12-17 | After B3 |
| AG4 | Model aliases edited in Nebula, and which agents may use which | Lead | done #119 | `feat/ag4-model-aliases` | 2026-12-17 | Revision 0024, coupling map 1.20.0; after AG2 |
| AG5 | Budgets counted by Kong, using the stop of AG7 | Lead | open | – | 2026-12-17 | Revision 0031; after AG1, AG7, B3; needs the AI Gateway Enterprise licence |
| AG7 | Stop and resume an agent's model calls by an administrator (split from AG5; needs no licence) | Lead | done #121 | `feat/ag7-stop-resume` | 2026-12-17 | Revision 0025; after AG4 |
| AG6 | Later: automated prompt delivery to agents, with the client's team | – | open | – | 2026-12-17 | Not this phase |
Phase 2-3 items (B4-B9, B7a, D1, E1) are `open` with the owners in the spec; add a row when one is claimed.

## Resume here (last updated 2026-12-19)

**Users and organizations (UM0-UM4, `docs/spec-user-org-management.md`):** planned 2026-12-18. UM1 (TL, #149, revision 0034), UM2 (SDE3, #153, revision 0035, ADR-044) and UM3 (TL, #157) merged. UM4 (SDE3, move by superadmins) built on `feat/um4-move-person`, in review #160; the plan is complete when it merges. Pick up: pull `dev`, then tell your assistant "Implement UM<n> from `docs/spec-user-org-management.md`".

**Use case studio (US0-US12, `docs/spec-use-case-studio.md`):** planned 2026-12-15; US1 (MLflow spike), US2 (use case = experiment) US3 (scorer files and versions), US4 (scorer format, check, review, Scorers tab) US5 (evaluation configurations), US6 (dataset upload, review and versions), X-16 (prompts for use cases made in the app) US7 (studio drafts scorers) and US8 (studio drafts golden records), US9 (the studio page) done; US10 (Databricks models) showed no gain, so drafting stays local. US11 (studio in the Agent Registry) done; X-3 (linters) done. Open: X-17 (formatting), to be agreed with the team. The studio drafts only after a person approved `studio_scorer_draft` v1 and `studio_dataset_draft` v1 in the Prompt Registry. Approval is per environment: each local registry needs its own. Local `lighthouse` database at 0016.

**Access control (R4 → AC0-AC13):** AC1-AC11 and AC13 (developers approve, self-approval per organization) on `dev` and on `main` (#62, `a409b83`, 2026-12-15), local only; Next: AC12, one
test of the whole package as a Databricks App, only with the Lead's OK. Start locally with
`LIGHTHOUSE_ACCESS_MODE=enforce` (profile `local-postgres`, or `local-oidc` + Keycloak). After every pull: `python3 scripts/setup_local.py` (X-15).

**Workspace v2 — Track A done and on `main` 2026-12-01** (A1 #18, A2 in A1, A3 #19, A4 #20, A5 #21, A6 #22;
`dev` → `main` #23, merge `ccc810d`; deploy job skipped, `DEPLOY_ON_MAIN` unset). **Track C (C1 + C2) merged into `dev`
by the SDE3 as #25** (`49dd941`): `config/workspace.yaml` (ADR-025), `lighthouse platform doctor`, notebook
`07_workspace_doctor`, notebook 00 step 0a, in-app **Doctor** page (Admin). Its notes say it was run
read-only against a Databricks workspace; the Doctor page's browser rendering was not yet checked.
Tracks B and D not started. Spec with owners: `docs/spec-workspace-v2.md`.
**Databricks on hold (user, 2026-12-01):** launch nothing on Databricks; always ask before starting
Lakebase or the app. The Lead is adjusting the workflow and use cases and testing the visuals on the
local stack with local data.
(A) left panel grouped Workspace / Build / Operate (Experiments dropped: our use case is that
container; Datasets, Use cases and Review & publish become pages; Models, AI Gateway, Observability
with Traces added); (B) Kong as the only gateway (ngrok tunnel to local Kong for our dev
workspace/demos only; Kong logs feed `gateway_usage`) and **Databricks showcase layers with
backups**: each Databricks service (Unity Catalog, Vector Search, Genie, managed MCP, Lakeview, UC
traces, `system.ai` models, usage system table) is used where the client grants it, and its backup
(Lakebase, own registry/dataset store, pgvector, app-served MCP, experiment traces, Kong logs) runs
where it is not; (C) `platform doctor` + `config/workspace.yaml`: setup reports workspace/model
differences with file:line and the replacement; (D) three access requests to the client (one
schema + one warehouse; Vector Search, Genie, managed MCP switches; optional admin-only
`system.ai` + usage table), sheet `~/Downloads/lighthouse-databricks-access-requests.xlsx`.
Unity Catalog and Vector Search are expected at once, so their backups are phase 3.
Phase 0: S1 (App → ngrok → Kong on Free Edition egress), S2 (MLflow without UC), S3
(send the three requests; record the answers). Owners are roles in git (Lead, TL, SDE3).
**Client run of zip v2 (2026-11-30):** setup worked but finding and fixing the workspace name and
model names across files by hand was slow → Track C.
**Branching (from 2026-12-01):** `dev` is the default branch; feature branches from `dev`, pull
requests into `dev` (check `test` required); `main` only through a pull request from `dev`
(check *PR into main comes from dev*), approved by the code owner; the owner keeps the admin bypass.
TL and SDE3 are collaborators with the **Write** role (no bypass; the SDE3's invite was pending on 2026-12-01).
`dev` and `main` cannot be deleted or force-pushed; `dev` takes squash merges only, `main` merge commits
only; merged branches are deleted on GitHub automatically (locally: `git pull --prune`, `git branch -D`).
Rollback = a revert pull request into `dev` (CLAUDE.md → Team workflow).

**State:** `main` = `dev` at `ccc810d` (#17-#23: Workspace v2 spec, branch rules, Track A). Earlier: #14
client setup with demo data + access check (ADR-024), #15 zip cleaned at build time. Open branches: see the Work board.
**Dev (Free Edition):** schemas at 0008; main `f2a1461` (#14) deployed; the user validated the
copilot (STD checklist questions now answered with quotes) and the setup; app `lighthouse-demo-dev`
and Lakebase **stopped** (`demo_env.py down`). Vector Search endpoint `lighthouse-vs` still runs
(~96 DBU/day idle; delete only when the user asks). #15 needs no deploy (zip tooling, docs).
**Databricks is for demos only** (user, 2026-11-30): develop and test locally; start with
`python scripts/demo_env.py up`, stop with `down`.
**Client hand-over:** `~/Downloads/lighthouse-claim-settlement-poc-v2.zip` (commit `1805a3c` content,
seed 2 prompts / 4 datasets / 9 runs) shared with the team to run on the client workspace; v1
(2026-11-27) kept. The repository keeps everything; cleaning happens only in the zip
(`scripts/build_handover.py`, `--deny` terms from the local assistant memory). Next zip: v3.
**Waiting for:** the team's results from the client workspace (first real run of the access check's
SDK calls and the seed import's MLflow calls; both were tested with fakes and local Postgres only).
**Next:** fix what the client run reports; then R1a–R12, R4 (access control incl. admin error
details), R15 (lift-and-shift; the seed pack is its first slice).
The repository is **public**; merges to `main` use the admin bypass only with the user's explicit
OK each time.

**Client workspace deployment — planned, not started.** The demo goes onto the client's
Databricks workspace, deployed by us with a **developer account** from the client's **Windows 11
virtual desktop** (Databricks CLI available there). Plan and commands: `docs/deployment-runbook.md`.
- **Route A (preferred):** CLI from the virtual desktop: install Python 3.12 + Databricks CLI,
  unzip, `pip install -e ".[platform,app]"`, `databricks auth login`, `lighthouse platform verify`
  / `models sync` / `genie ensure`, create Lakebase `lighthouse-demo` + `CREATE EXTENSION vector`,
  write `variable-overrides.json`, `bundle deploy -t dev`, `platform app grants`, `bundle run
  lighthouse_prompt_eval`, `bundle run lighthouse_demo`.
- **Route B (fallback, UI only):** zip into a UC Volume, unzip with a notebook snippet into the
  user folder, run `notebooks/00_workspace_setup` steps 0-2, deploy from the workspace bundle panel
  (or web terminal), notebook 00 step 3 for grants, job "Run now", notebook 06 to start.
- **Hand-over package:** `~/Downloads/lighthouse-claim-settlement-poc.zip` (local only, not in git;
  205 files, built from `main` at `310ace2` plus the built UI `apps/lighthouse_demo/web/dist`, so
  Node is not needed on the desktop). Left out: `.git`, `.github`, `.gitignore`, `CLAUDE.md`,
  `CLAUDE_HANDOFF.md`, `docs/ledger.md`, `LICENSE` (user's decision; README License section
  removed), meeting-summariser scripts/tests/metric rows. README clone step replaced by "unzip".
  Scanned clean for company/client names, personal names, e-mails, workspace hosts and IDs
  (screenshots checked too). Rebuild it the same way after any code change (tests on the copy:
  291 pass; `bundle validate` works without git).
- **Ask the client admin before the session:** the prerequisites and permissions tables of the
  runbook (UC `USE CATALOG` + `CREATE SCHEMA`, `CAN_USE` on a SQL warehouse, create Apps /
  Lakebase / Vector Search endpoint / Genie space, `CAN_QUERY` on the `system.ai` models, managed
  MCP preview on, OAuth or PAT for the CLI) and outbound HTTPS from the desktop (workspace host,
  `*.databricksapps.com`, Entra ID login, PyPI or mirror, CLI download).
- **Unknowns to settle on the day:** which `system.ai` models the workspace serves (change only
  `config/model_catalog.yaml` + `model_pricing.yaml` + bundle model variables); Lakebase flavour
  (`demo_env.py` controls autoscaling projects only; provisioned instances via the UI; no Lakebase
  → `session_store=sqlite` and drop the app's `lakebase` resource); Vector Search endpoint quota;
  whether the workspace bundle Deploy panel exists. Notebook 00 has not run on a workspace yet.

**Demo for the engagement lead: Monday 2026-11-30 — ready.** User validates and runs it through
on 2026-11-28.
- Script: `docs/demo-script.md` (10 steps, dry-run timings, fallbacks); screenshots in
  `apps/lighthouse_demo/fallback/`.
- Start 30 min before: `python scripts/demo_env.py up --deploy` (Lakebase on, deploy, app on,
  warm-up, prints the URL); afterwards `python scripts/demo_env.py down`.
- Live switches without restart: notebook `06_demo_app_controls` step 3 (model, cache, grounding,
  Genie, Lakebase/SQLite), applied within ~60 s.
- Databricks state now: app `lighthouse-demo-dev` STOPPED, Lakebase project `lighthouse-demo`
  compute disabled (IDLE). Default model `claims-alt-qwen-next`.
- Workspace IDs are not in git: `.databricks/bundle/dev/variable-overrides.json` (gitignored)
  holds `genie_space_id` and `warehouse_id`; recreate with `lighthouse platform genie ensure` and
  the SQL warehouse list if the file is lost.

**Open user actions:**
0. Client deployment: send the runbook prerequisites/permissions to the client admin; copy the zip
   to the virtual desktop; schedule the deployment session (A15-A17).
1. Validation run-through (2026-11-28); report anything to fix.
2. Optional before Monday: approve a prompt version (notebook 05 step 9) so the handoff uses the
   governed `@champion` template (otherwise it says it was written without the approved template).
3. Phase 6 (Agent Bricks side by side) only if wanted; the script presents it as the next step.
4. Replace illustrative rates in `config/model_pricing.yaml` when contract rates exist.
5. Rotate the CI service principal secret before 2027-02-23.

**Known limits:** turns are serialised (single presenter); Genie answers take 10-20 s; avoid
`claims-medium` live (reasoning, p95 > 2 min); on Free Edition Lakebase can only be stopped by
disabling the branch endpoint; chat history in SQLite mode is lost on app restart.

Quick re-entry commands:
```bash
docker compose up -d && python scripts/seed_ui_demo.py        # local stack + UI demo state
python -m pytest -q                                            # 375 tests, offline
lighthouse prompt list --prompt-name claim_intake_triage
export DATABRICKS_CONFIG_PROFILE=lighthouse                    # Databricks CLI profile
```

## Framework roadmap (agreed 2026-11-29; pick items from here this week)

**Goal:** a framework on the platform that lets developers build, evaluate and release their own
agents. Developers own their use cases, golden datasets, prompts and scorers as **platform data**
(Unity Catalog), not git files; admins own the common scorers every use case gets by default.

**Principles:** owned + versioned + diffable (like prompts) for every artifact; every run pins the
versions it used (prompt, dataset, use case/scorers, model); approvals bind to that evidence;
common rules (non-decision boundary, safety) cannot be removed by a use case owner.

**Order:** R13 comes first: every later item is built through its ports, so a move to another
vendor (AWS, Snowflake; MLflow unchanged) stays an adapter job. The coupling map is
`docs/portability.md` (versioned; updated with every change that touches a vendor service).

| # | Item | Gap today | Target | Status |
|---|---|---|---|---|
| **R13** | **Portability ports (do first)** | Platform layer written against Databricks: Delta SQL dialect, `system.ai_gateway.usage`, Delta time travel for dataset versions, managed MCP tools, Lakebase/SDK auth (~1/3 of the code; map in `docs/portability.md` v1.0.0) | 15 ports (ModelGateway, UsageTagging, UsageSource, PlatformStore, DatasetStore, PromptRegistry, TraceStore, ToolProvider, VectorIndex, TextToSQL, SessionStore, Identity, Hosting, Dashboards, HumanReview) with Databricks as one implementation chosen by profile; order: DatasetStore (own snapshots) → UsageSource → PlatformStore queries → ToolProvider registry → Identity → dialect-aware migrations | **done 2026-11-30**: steps 1-5 merged (#10); step 6 (dialect-aware migrations + writers, Postgres as second target, `local-postgres` profile) on branch `feat/r13-step6-dialect-migrations`; AWS services map + lift-and-shift plan in `docs/portability.md` |
| R1 | Golden sets owned by developers | Golden set = git file, synced read-only to UC | `<use case>_golden` UC dataset, adopted once from the seed file, edited/versioned in the app; evals default to it and pin its version; file sync stops after adoption | **built 2026-11-29** (adopt per use case from the UI; approvals-on-golden rule is R5) |
| R2 | Use cases created in the app | `config/evals/*.yaml` in git | Use case = versioned UC record (adapter, variables, output fields, gates, rubric, judges, scoring); create/edit/compare in the app; runs record the use case version (successor of `scorer_version`) | planned as US0-US12 (`docs/spec-use-case-studio.md`, 2026-12-15) |
| R3 | Scorer library: common + own | Scorers only inside one spec | Admin-managed **common scorers** (e.g. json_object, non_decision_boundary, safety) merged by default into every use case; owners add gates, rubric criteria and judge guidelines; preview a scorer on a dataset before saving | planned as US0-US12 (`docs/spec-use-case-studio.md`, 2026-12-15) |
| R4 | Ownership and access hierarchy | No owners or roles in the app | Owner per use case / dataset / prompt / scorer; roles admin, developer, reviewer (reviewer ≠ author for approvals); mapped to UC grants; app acts on behalf of the signed-in user (OBO) instead of one service principal (also fixes the Apps write gap); admins get **View details** on error banners (modal with the log lines and actual error for the notice's reference, ADR-023), never shown to non-admins | done: built as AC0-AC11 (`docs/spec-access-control.md`, 2026-12-14, adds organizations and superadmins); Databricks test AC12 pending |
| R5 | Golden-set governance | A golden edit after an approval goes unnoticed | Flag published versions whose approval used an older golden version; one-click re-evaluation on the new version; optional rule: approvals only on the golden set | open |
| R6 | Agents as first-class artifacts | Only prompt versions are evaluated and released | Agent registry (model, prompt refs, tools/MCP servers, guardrails) with versions, trace-based evaluation (tool-call correctness, groundedness) and the same review → publish gate; Playground runs agents | open |
| R7 | Dataset tooling | JSONL paste/upload only | CSV/Excel import, generate cases from traces (production → golden), duplicate-content detection, dataset aliases (e.g. @golden, @regression) | open |
| R8 | Scale and navigation | Fine for ~10 use cases | Use-case home pages (prompts, datasets, runs, owners in one place), search everywhere, pagination | open |
| R9 | Platform plumbing | Specs/datasets per workspace prefix | Multi-team schemas, promotion dev → prod of use cases/datasets/prompts, audit log of all changes | open |
| R14 | Pagination on every list | Tables render all rows (fine at demo size; slow and long as data grows) | One shared `Pagination` component (page size 10 default / 25 / 50 / 100, prev/next, "x-y of N"; filters reset to page 1) on: Prompt Registry list and versions, Evaluations runs, run results (cases), compare cases, use cases, datasets table, dataset records, dataset versions, dashboard calls and latency tables, eval jobs. Server-side `limit`/`offset` (or cursor) for runs, records, calls and versions; client-side for short lists. Rule in CLAUDE.md | **built 2026-11-30** (same branch; ADR-022). Records page in the browser (editing needs them all); eval jobs show at most 4 recent cards (no table) |
| R15 | Lift-and-shift tooling (after the planned items) | Moving to a new platform (AWS first) would be manual | `lighthouse platform export/import`, datasets and prompt export/import, MLflow history (evaluate `mlflow-export-import`), index rebuild, validation (counts + checksums), cutover runbook; plan in `docs/portability.md` | planned (not started) |
| R1a | Auto-adopt on first evaluation | A run before adoption reads the seed file and leaves an un-adopted golden table (legacy-style history) | The first evaluation of a use case adopts its golden set as v1 first, so a new workspace's history starts clean at v1 by construction | open |
| R1b | Seed-run equivalence | Runs made before adoption point at the seed file | Adoption records the seed file + version; runs on that seed show "equivalent to golden v1" | open (only matters for workspaces that ran before adoption) |
| R10 | Environment seeding policy | One deployment path ships the synthetic samples everywhere | **dev:** optional synthetic starter bundle (one use case with spec, scorers, prompt v1, golden set) to learn the flow. **UAT / prod:** structures only (migrations, scorer library of common scorers), no synthetic data; the client's own artifacts arrive by promotion from dev (R9: export/import of use case + scorers + dataset + approved prompt, with versions and approvals) or are created there. Controlled by the profile (e.g. `platform.seed_samples: true` on dev only); deployment runbook updated per environment | open |
| R11 | AI-assisted authoring studio | Admins/developers must know our formats (spec YAML, golden JSONL, judge guidelines) to set up a use case | A guided chat (through Unity Gateway, tracked, synthetic data only) where a user describes the task and brainstorms with an LLM; it drafts every artifact **in the platform's formats** and validates them before anything is saved: use case (variables, output fields, adapter), scorers (common ones pre-selected from the library + suggested gates, rubric criteria, judge guidelines), prompt v1, golden records (inputs + expected fields + per-case guidelines) including edge cases (decision requests, prompt injection, out of scope, identifiers, unclear input). The user reviews and edits each draft, previews prompt × dataset in the Playground, then creates them as owned artifacts (pending review: never auto-approved or published). Also: "explain this failing run / suggest a fix" on evaluation results, and "generate more cases like these" on a dataset. Guardrails: PII detection on uploads and generated data, no real customer data, every generated artifact labelled as AI-drafted until a human edits or accepts it | planned as US0-US12 (`docs/spec-use-case-studio.md`, 2026-12-15) |
| R12 | Formats and templates | Formats are implicit in code and samples | Published JSON schemas + downloadable templates (JSONL/CSV) for dataset records, use cases and scorers; the app validates against them (shared by R11, imports and the API); a "Formats" page in the Developer guide | open |

## Open action items

| # | Action | Owner | Notes |
|---|---|---|---|
| A1 | Practise the UI demo: Playground edit → save v3 → Run judges → `lighthouse eval` → compare runs → `lighthouse promote` | User | Steps in `docs/mlflow-ui-guide.md`; local stack only |
| A2 | Raise the PR for `feat/lighthouse-cli` (7 commits) after the user's manual validation | Claude, when asked | The user merges from the CLI (`gh pr merge <n> --merge`) |
| A3 | First `@champion` approval: local `claim_settlement_review` / `claim_intake_triage`, and Databricks dev (`dev_<user>_lighthouse.claim_settlement_review` v3, evidence run `16f8f14342704ea6900c48f4a41cb6c3`, mock) | User (human decision) | Until then the agent and `lighthouse try` fail closed by design. Prefer a real-model run as evidence (A5) |
| A4 | Target `ci` after the merge: schema `workspace.lighthouse` belongs to SP `lighthouse-ci`; the user gets `PERMISSION_DENIED` reading it, so the first `ci` approval needs a grant to the user or a promote run as the SP | User + Claude | Decide on the grant (USE SCHEMA, EXECUTE, MANAGE on prompts) or an SP-run promote |
| A5 | Real-model job run on dev: `databricks bundle run lighthouse_prompt_eval --params app_model=claims-medium,scorer_mode=llm-judges,judge_model=claims-judge` | Claude, when asked | Gives READY evidence based on real models, not the mock |
| A6 | Verify SP `lighthouse-ci` can call the Unity Gateway model services (real-model CI runs) | Claude | Not verified; mock CI works |
| A7 | Rotate the `lighthouse-ci` OAuth secret before **2027-02-23** | User | Commands in `docs/databricks-setup.md` step 7 |
| A8 | Bind the reviewer to an authenticated identity and enforce author ≠ approver (ADR-009, open) | Claude | `--reviewer` is free text today |
| A9 | Agree the rubric/judge weights (0.6/0.4) and the 0.8 threshold with a claims SME (ADR-008) | User | Per spec in `config/evals/` |
| A10 | `lighthouse prompt register` CLI command (planned in the developer guide) | Claude | Registration is via `scripts/register_prompt.py` or the Playground today |
| A11 | Explore the Databricks UI equivalent (AI Playground, prompts, judges on Unity Gateway); the UI seed is local only | Claude + User | `seed_ui_demo.py` refuses non-local tracking URIs |
| A12 | Clean-up (ask first): local prompts `gapcheck_claim_settlement_review`, `local.claim_settlement_review`; local experiments `/gapcheck-eval`, `/lighthouse-error-path-check`, `/Shared/lighthouse-claim-settlement-poc`, `gateway/zz-check`, `gateway/zz-check-claims-small` (created by Claude's tests), `gateway/kong-claims-small`/`-medium` (unused since the seed), test runs in `/lighthouse-eval-dev`; the `lighthouse-account` profile in `~/.databrickscfg` (no account access) | Claude, when asked | The two `zz-check` experiments are Claude's own leftovers |
| A13 | Optional: rotate `KONG_API_KEY`; Claude's output once showed its first 6 hex characters | User | Local-only key |
| A14 | Optional: raise Docker Desktop memory to 4 GB (2 GB caused an MLflow OOM earlier) | User | |
| A15 | Client workspace: confirm prerequisites and developer permissions with the client admin (runbook sections 1-3) | User | Before the deployment session; missing features are SKIPPED, not fatal, except Apps, UC, a SQL warehouse and one chat model |
| A16 | Client workspace: deploy per `docs/deployment-runbook.md` (route A, route B as fallback) and fill in the "Check the deployment" table | User + Claude | Record the deployment-time and success KPIs (`docs/metrics.md`) and any runbook fix |
| A17 | First real run of `notebooks/00_workspace_setup` (route B) | User + Claude | Untested on a workspace; fix and re-zip if a step fails |

## Environment state (2026-11-26)

**Local stack** (`docker compose`): MLflow 3.18 at http://localhost:5000 (SQLite, proxied
artifacts, AI Gateway with encrypted keys, custom code judges enabled), Kong 3.9.3 + Postgres
(proxy :8100, Admin :8101, Manager :8102), Ollama models qwen3.5-4b-32k, qwen3.5-9b-32k,
gemma4-e4b-32k (judge).
- Experiment `/lighthouse-ui-sample` (id 10): prompts `claim_intake_triage` v1/v2 (`@candidate` →
  v2) and `claim_settlement_review` v1 linked; dataset `claim_intake_triage_golden`; 9 registered
  judges; evaluation runs v2 `002e680a…` (93.4%, READY) and v1 `9448c5f7…` (89.8%, READY).
- Gateway endpoints `kong-claims-small` / `-medium` (track into exp 10), `kong-claims-judge`.
- No `@champion` anywhere locally.

**Databricks Free Edition** (host `<workspace host>`, CLI profile `lighthouse`):
- Vector Search endpoint `lighthouse-vs` (STANDARD, created 2026-11-27); no platform schemas yet
  (the notebook creates `dev_<user>_ai_*`).
- dev target deployed from branch head `17206e1`; job run `299740435896324` SUCCESS (mock,
  deterministic; prompt v3 unchanged; baseline skipped because there is no champion).
- ci target deployed from `main` (PR #1 and #2 merged) by SP `lighthouse-ci` via OAuth M2M;
  prompt `workspace.lighthouse.claim_settlement_review` v1.
- GitHub environment `databricks`: `DATABRICKS_HOST`, `DATABRICKS_CLIENT_ID`, secret
  `DATABRICKS_CLIENT_SECRET` (expires 2027-02-23).

## Progress log

### 2026-12-20 (Lead: X-59 hand-over zip v8)

- Zip v8 built from dev after #160 (UM4): release notes add *Move a person to another organization*. No new revision since v7 (head 0035). Seed pack unchanged (2026-12-16; UM4 adds no demo state).

### 2026-12-20 (Lead: board, X-58 for SDE3)

- **UM4 merged (#160).** The UM series (UM0-UM4) is done. **After pulling:** `python3 scripts/setup_local.py` (UI build); no migration.
- **Planned X-58 (SDE3):** the UM2 follow-up from the #153 review, until now only in the Progress log. On *People*, an org admin still sees the edit, suspend and reactivate icons on a superadmin's row, although the API refuses those changes (superadmins only). Hide them, or show them disabled with the reason, for anyone without `access.grant.any`; add a UI test.

### 2026-12-20 (Lead: UM4 review fixes on #160)

- **Reviewed #160 (approved), then fixed the three should-fix findings on the branch at the Lead's request:** (1) one move at a time across server processes: the move's first step changes the home organization only while it is still the old one (`store.move_home_org`, named query `move_home_org`); a move planned before another finished changes nothing and gets `person_changed` (409), and a grant or revoke refused while the steps run is reported the same way (undone first). (2) Prompts, datasets and use cases the person owns in the old org all get the new owner (`OWNED_KINDS`); the dialog field is now *New owner of what they own*; the impact says agents and scorers stay with the old org, whose org admins can change them. (3) Demo step A4d's expected result reworded (as an org admin no row has a move icon). Also: the `person.move` audit event is at platform scope (from and to org), so org admins never see where a person went; refusals are audited at platform scope instead of with the client's `from_org_id`.
- **Tested:** `tests/test_people_move.py` +4 (stale plan to another and to the same org, a role changed while moving, and for the org admin of each organization every route, body field, add by e-mail or file and group mapping that could move someone: refused, homes unchanged, audit silent); Postgres move test now also checks the dataset owner and the stale claim. `check_before_pr.py`: all ✅, 1843 passed, 1 skipped. **Not tested:** Databricks; two real server processes (simulated with a stale plan).

### 2026-12-19 (SDE3: UM4 move a person to another organization)

- **Built (#160, `feat/um4-move-person`):** *People* → the two-arrows icon *Move … to another organization* (superadmins only, `access.grant.any`) → organization, roles there, new owner of their prompts (only when they own any) → **Review move** → what changes, read from `GET /api/access/people/{id}/move/impact?to_org_id=`, and a reason (5-500 characters) → **Move person** (`POST /api/access/people/{id}/move`). `access/moves.py` (`PersonMover`, called by `AccessAdmin.move_person` / `move_impact`): every refusal of UM-D12 as `PersonMoveRefused` (a `BindingChangeRefused` with its rule; notice `person_move_refused`); old roles revoked and new ones granted through the audited `grant`/`revoke`; home org changed; owned prompts stay in the old org with the chosen owner; shares to the person there end; sessions end (`store.end_sessions`); one `person.move` audit event with the org IDs and the reason's length. One unit: each step registers its undo and a failing step undoes the rest. A per-person lock plus the body's `from_org_id` (the org the superadmin saw the person in; not in the spec's body list, added for the "moved twice at once" rule) give the second move `person_changed` (409). KPI *People moved*; demo step A4d; brand guide icon `ArrowRightLeft`; the move call is in the ask-first rule test; `npm run a11y` covers the move dialog and its confirmation (with `A11Y_PERSONA="Platform Admin"`).
- **Tested:** `tests/test_people_move.py` (16: the move with two prompts and a share, past work keeps the name, every refusal, impact blockers, 403 for org admins, auditor, developer and viewer, crafted body 422, conflict and two moves at once, undo when a step fails, notices); `tests/test_postgres_platform.py` (move and undo on stored rows; 36 passed); browser check with Playwright on the local app (local Postgres, enforce, 22 checks: org admin has no icon and gets 403, last org admin refused in the dialog, form and confirmation, session ends, next sign-in opens Platform Team, audit without the reason's text; moved back afterwards); `npm run a11y` no findings on the move dialog. **Not tested:** Databricks; the lock across several server processes (it holds per process; the `from_org_id` check narrows the window). Found, not part of UM4: Home at 320 px is 12 px too wide for the superadmin (not for the org admin).
- **After pulling:** `python3 scripts/setup_local.py` (rebuilds the UI); no migration.

### 2026-12-19 (Lead: X-57 hand-over zip v7)

- Zip v7 built from dev after #157 (UM3) and #158 (X-56): release notes name both and that no e-mail is sent. No new revision since v6 (head 0035). Seed pack unchanged (2026-12-16).

### 2026-12-19 (Lead: X-56 superadmin may do everything)

- After the client demo the Lead decided that the superadmin is a full administrator (ADR-045 replaces AC-D3): every permission (`["*"]`, new ones included), `access.override` past separation of duties, sharing and suspension (rule `override` in the audit), people of every organization, own developer, reviewer or org admin roles that can be dropped again. Fixed still: own platform role, last superadmin and org admin, self-suspension, auditor read-only. Invitations send no e-mail (none is sent anywhere); people are linked at their first sign-in.

### 2026-12-18 (Lead: review of UM3 #157)

- Review fix on the branch: `add_person` and `plan_person` now apply UM-D6 (`_platform_person_guard`): an org admin could add org roles to a superadmin by hand or by file (single add answered 200). Now 403, and the file preview shows the row as "managed by a superadmin". Test added.

### 2026-12-18 (TL: UM3 bulk onboarding by CSV)

- **Built (#157):** *People* → **Add people from a file**: template (`GET /api/access/people/template.csv`), preview and apply (`POST /api/access/orgs/{org_id}/people/import`, `?check=1` previews and writes nothing), result download. `access/onboarding.py` reads the file (256 KB, 500 rows, UTF-8 with or without BOM, header check, a cell starting with `= + - @`, tab or carriage return refuses the whole file) and gives each row `add`, `update roles`, `unchanged` or a named fault; rows without a fault go through `AccessAdmin.add_person`, which checks each again, so a file cannot reach another organization or give a platform role. Results are written back with a leading `'` on risky cells. Ten uploads per administrator per hour (previews and applies counted apart, in memory of one server process). Audit: `person.add` per person and one `person.import` per file with counts only. Two catalogued notices (`people_file_invalid`, `import_rate_limited`). No revision, ADR or coupling-map change.
- **Tested:** `tests/test_people_import.py` (49 tests: template round trip, every fault kind, BOM and CRLF, limits, formula cells, preview writes nothing, same file twice, other organization and platform roles, audit and logs without addresses, rate limit); `check_before_pr.py` all green with the Postgres tests; `npm run a11y` on the dialog's steps 1 and 2 (local app, no findings). **Not tested:** Databricks; the limiter across several server processes (it counts per process).
- **Decision:** a formula cell refuses the whole file rather than one row (the spec gives it no row-fault kind).
- **After pulling:** `python3 scripts/setup_local.py` (rebuilds the UI); no migration.

### 2026-12-18 (Lead: X-55 pointing the client copy at Databricks, hand-over v6)

- Found while answering the Lead: `lighthouse` uses the profile `local` (local stack) when none is given, and the v5 guide copied the runbook's `--profile databricks` (Unity Gateway; `platform verify` calls every model through it). The guide now uses `--profile databricks-serving` everywhere, sets `LIGHTHOUSE_PROFILE`, and points the copy through `scripts/lh_env.py` (`dev.local.yaml` with the values the agent finds read-only; `check`, `render`, `show`, a pointing check; `clean` before commits). Simulated on a fresh copy of the zip. Hand-over zip v6.

### 2026-12-18 (Lead: X-54 Copilot on Databricks, hand-over v5)

- The client runs the platform on Databricks without a local stack and without Kong for now. The kit adds `docs/databricks-with-copilot.md` and the skill `databricks-setup` (steps of the runbook in order, what an agent may do alone, serving endpoints without Kong). Finding: a Kong connection entered on *AI Gateway* applies only to a profile whose gateway is Kong (`platform/live.py`); Kong on Databricks needs a new profile (a planned item when their Kong is ready).
- `check_before_pr.py --no-postgres` for machines without Docker (marked ⏭️; CI runs the Postgres tests). Hand-over zip v5 in `handover/releases/`.

### 2026-12-18 (Lead: UM2 merged, X-53 hand-over v4)

- **UM2 merged (#153, SDE3).** Reviewed by the Lead's assistant: one must-fix fixed on the branch before merge (an org admin of Platform Team could suspend, edit or remove a superadmin; now superadmins only, test added). Follow-up for SDE3 (should fix): hide the edit and suspend icons on superadmin rows for org admins. **After pulling:** `python3 scripts/setup_local.py` (revision 0035), restart the app. UM3 (TL) and UM4 (SDE3) can start.
- **X-53:** hand-over zip v4 (UM1, UM2, the Copilot kit) in `handover/releases/`; v3 kept.

### 2026-12-18 (SDE3: UM2 people)

- Built UM2 from `docs/spec-user-org-management.md` on `feat/um2-people`: people belong to one home organization and can be added before their first sign-in (ADR-044). Revision **0035** (`principal.email_key`, unique index on Postgres; `disabled` → `suspended`; a home organization filled for every person; shared addresses and people in two organizations logged, never merged). `AccessAdmin`: `add_person`, `edit_person`, `set_person_status`, `remove_invited`, `add_platform_person`, `install_superadmins`, `people_manager` (UM-D6). Sign-in links an `invited` person by a verified e-mail only (`email_not_verified` otherwise); groups never give a role outside the home organization (`other_org`). Routes `/api/access/orgs/{org_id}/people` (list, add, edit, status, impact, remove) and `/api/access/platform/people`; `POST .../members` removed. `lighthouse access bootstrap` and notebook 00 step 1 install the default superadmin. UI: *People* tab (score cards, search, status filter, icons with confirmation) replaces *Members*; *Platform roles* tab for superadmins. Notices, KPIs, demo step A4, runbook, required config, notebook 02 updated; `npm run a11y` scans the Add person dialog.
- Tests that relied on groups putting a new person in two organizations now model a role held from before UM2 (`tests/access_people.py` `in_second_org`).
- Tested locally (`check_before_pr.py`, Postgres tests included; UI seen in the browser on the local stack, `npm run a11y` no findings). **Not run:** anything on Databricks.
- **After pulling:** apply revision 0035 with or before the code (`python3 scripts/setup_local.py` or `lighthouse platform db upgrade`), restart the app. With `LIGHTHOUSE_BOOTSTRAP_SUPERADMINS` set, run `lighthouse access bootstrap` once.

### 2026-12-18 (Lead: X-52 Copilot kit, hand-over v3)

- The client's repository (from the hand-over zip) works with GitHub Copilot: `handover/copilot/` goes to the zip's root (`AGENTS.md`, `.github/copilot-instructions.md`, `.github/skills/` with the same five skills on `docs/backlog.md`, workflows `ci.yml`, `pr-ready.yml`, `copilot-setup-steps.yml`, template, `docs/kpis.md`, `docs/decision-log.md`, `.gitignore`). `check_before_pr.py` (now finds the base branch itself) and `pr_ready_check.py` (`BOARD_FILE`) ship too.
- **New rule for everyone:** a change to `CLAUDE.md`, `.claude/skills/`, the two check scripts or our pull request template makes the same change in `handover/copilot/` in the same pull request; `pr-ready` fails otherwise (label `no-kit-change` when it does not apply to the client).
- Hand-over zip **v3** built from this branch, tested unzipped, committed in `handover/releases/`.

### 2026-12-18 (Lead: X-51 team skills)

- **For everyone, once:** add `My role: TL` (or `SDE3`, `Lead`) to your git-ignored `CLAUDE.local.md`. Then in Claude Code: `/next-item` → `/build-item` → `/ready-for-review` → ask a teammate for `/review-pr <n>` → when it has no open must-fix and CI is green, ask the Lead to merge → `/after-merge`. Details: `.claude/skills/README.md`.
- **Changed rule:** authors no longer merge their own pull requests; a teammate reviews with `/review-pr`, the Lead merges. New check `pr-ready`: a ready pull request into `dev` needs the all-✅ `check_before_pr.py` summary and its row at `done #<pr>` (drafts, `Board:`, reverts pass).

### 2026-12-18 (Lead: UM1 merged; X-50 checks before review)

- **UM1 merged (#149, TL).** Before merge the Lead's assistant fixed one test on the branch: `tests/test_postgres_platform.py` failed twice (an older test rolled back to 0027 and renamed through the store, which now needs `name_key`). CI was green because it did not run the Postgres tests. UM2 (SDE3) and UM3/UM4 are unblocked. **After pulling:** `python3 scripts/setup_local.py` (applies revision 0034), restart the app. TL: your local `pras` branch is behind the squash merge: `git switch dev && git pull --prune && git branch -D pras`, then branch `feat/um3-...` for the next item.
- **X-50 (new rule for everyone):** before opening a pull request for review, run `python3 scripts/check_before_pr.py` and paste its summary into *How it was tested*. It runs a conflict check with `dev`, ruff, the full `pytest` **with the Postgres platform tests** (local demo-pg) and the UI checks when UI files changed. CI's `test` job now runs the Postgres tests too, so a broken one turns CI red.

### 2026-12-18 (TL: UM1 organization rename)

- Built UM1 from `docs/spec-user-org-management.md`: organization names unique across the platform (`access/names.py`: NFKC, trim, collapsed spaces, case folding; 2-60 characters), revision **0034** (`organization.name_key`, backfilled; a duplicate is logged, never renamed, and the unique index waits for it; Postgres unique index, none on Databricks), permission `org.rename` (superadmin, org admin for their own organization), `AccessAdmin.rename_org` and `POST /api/access/orgs/{org_id}/name`, notices `org_name_taken`, `default_org_locked`, `org_name_invalid`, KPI *Organization renames refused*. Platform Team can no longer be renamed or suspended. UI: rename icon and dialog, suspend and reactivate as icons with confirmation.
- Tested locally: `pytest` 1658 passed, `ruff check .`, `npm run lint` (0 errors), `npm run build`. **Not run:** the Postgres test for the unique index and the race of two renames (`tests/test_postgres_platform.py`, needs `LIGHTHOUSE_TEST_PG_URL` on a scratch database), `npm run a11y`, anything on Databricks.
- **Open:** `lighthouse platform doctor` does not list duplicate names yet (the revision only logs them); needs a board item. Draft pull request #149 into `dev`.
- **After pulling:** apply revision 0034 with or before the code (`lighthouse platform db upgrade`); restart the app.

### 2026-12-18 (Lead: X-49 sideways bars)

- `Bars` (Dashboard.tsx) takes `sideways`: every chart whose bars are names (Calls by model and status, tokens, latency and cost by model, cost by purpose, calls by use case on Observability; tokens, response time and organizations on Home) lies on its side, names on their own line, long ones cut with the full name on hover and in *Show as table*. Charts by day stay upright. **After pulling:** `python3 scripts/setup_local.py`, restart the app.

### 2026-12-18 (Lead: X-48 icons and Actions headings)

- Every list names its *Actions* column. *Open* is one icon everywhere (`Eye`, `OpenButton`); MLflow links are an icon (`MlflowLink`, "Open in MLflow"); Review & Publish uses icons (review, run evaluation, open, open to publish); Prompt Scorers: the arrow became *Open* plus *Change in Prompt Scorer Studio*.
- Model Management, Catalog: models routed by the environment's settings only (`judge-alt`, `mock`) show *Edit* (adds the model to the catalog, pre-filled) and *Retire* (blocked with the reason); `mock` says it is a test model.
- Observability: the tab *Lakebase* is now *PostgreSQL* (Lakebase on Databricks today, RDS PostgreSQL on AWS); Home's health card too.
- Home: the chart lies on its side, largest first, model names on their own line (long names cut, full name on hover and in the table).
- Rule test: hidden Actions headings, text links to open and to MLflow fail `tests/test_brand_rules.py`. **After pulling:** `python3 scripts/setup_local.py` (UI build), restart the app.

### 2026-12-18 (Lead: X-47 auditor off the sign-in page)

- The local sign-in page no longer lists *Compliance Auditor* (Lead's request for the demo): `hidden: true` on the persona in `config/access/dev_personas.yaml`. The role and its group mapping stay; tests and scripts still sign in with the key `auditor`. To offer it again, remove `hidden: true`.
- **After pulling:** restart the app. No revision.

### 2026-12-18 (Lead: UM0 plan for users and organizations)

- Update after the Lead's review: the default superadmin is named in the spec (name only; no e-mail or other personal data); role checkboxes confirmed; **UM4** added: moving a person to another organization, superadmins only (UM-D12).
- Spec `docs/spec-user-org-management.md`: the Lead's requirements, eleven decisions (one home organization per person; people added before first sign-in, linked by a verified e-mail; unique e-mail addresses and organization names; Platform Team locked; who manages whom; suspend, not delete; groups never move people; CSV only into the admin's own organization), the security and accessibility checks, and per item what to build, the tests and *Done when*.
- Board: UM1 (TL), UM2 (SDE3), UM3 (TL, after UM2). Claimed: revision 0034 (UM1), revision 0035 and ADR-044 (UM2).
- The default superadmin's e-mail is set per environment in `LIGHTHOUSE_BOOTSTRAP_SUPERADMINS`, never in git.

### 2026-12-17 (SDE3: X-37 model catalog)

- **Model catalog** (Operate, below Model Management): every model with its role, status, gateway route, price and calls, and an **alias**, display name and description that org admins edit (*Edit*, *History*). Developers and the superadmin read; reviewers and viewers do not see the page. Switch: feature `model_catalog`.
- The table `model_alias` (SCD2) holds every version with who and when; the newest is shown. `config/model_aliases.yaml` follows the table: a save writes both, an edit of the file is applied by `lighthouse platform models sync`, `models aliases export` writes the file from the table. `Profile.model` resolves an alias at run time, so agents, the Playground, evaluations, chat and `lighthouse eval --model <alias>` accept it.
- Who acted is the person's e-mail in `created_by`, `updated_by` and `retired_by` (models, agents, prompts, use cases, prompt releases); ownership checks keep the principal ID. The e-mail is not written to the YAML file unless `rules.write_changed_by` is true (the repository holds no e-mails).
- **After pulling:** `python3 scripts/setup_local.py` (revision 0027).
- Checked on the local stack and Postgres. Not checked: Databricks (migrations 0019-0021 and 0027, the primary-key changes), the page in a browser by a second person.

### 2026-12-17 (SDE3: X-36 retire instead of delete, prompt releases)

- *Delete* is *Retire* on the Agent Registry, the Prompt Registry (versions or the whole prompt) and Use cases; retired is final, nothing is deleted. Refused while something relies on it (agent → prompt → use case); nothing under a retired use case changes. Use cases get *Edit* (made in the app) and *Retire*, a Status column and a status filter; every list has one.
- `agent`, `org_resource` (a prompt's row) and `use_case` keep SCD2 history (`is_active`, `retired_at`, `retired_by`, `valid_from`, `valid_to`, `is_current`). New table `prompt_release`: the published prompt each agent runs and the one before it, written on publish and agent changes, filled by `lighthouse platform releases sync` (local setup and notebook 02 run it).
- Rules, filters, status labels and colours, release slots and actors are in `config/lifecycle.yaml`.
- **After pulling:** `python3 scripts/setup_local.py` (revisions 0019-0021).
- Checked on the local stack and Postgres. Not checked: Databricks.

### 2026-12-16 (SDE3: X-35 prompt edit and delete)

- *Edit prompt* registers the next version; versions or a whole prompt can be deleted (kept as history), with who created a prompt. Superseded for deleting by X-36.

### 2026-12-18 (Lead: X-46 icon actions and confirmations)

- Edit, share, clone, retire, archive, delete, remove and revoke are icon buttons everywhere (`IconButton`), named on hover, on focus and for screen readers. The words stay inside dialogs.
- Every retire, archive, delete, remove and revoke asks first (`ConfirmDialog`) and shows what stands in the way and what else changes (`GET .../impact`, `impact.py`). Before, revoking a role, removing a group mapping, suspending an organization, deleting a conversation and ending a share happened at the first click.
- A prompt scorer version that a saved configuration uses is no longer retired; before, the configuration silently stopped working.
- **New pages follow the same rule**: CLAUDE.md, `docs/brand-guidelines.md` and `tests/test_brand_rules.py`, which fails otherwise.
- **After pulling:** `python3 scripts/setup_local.py` (UI build), then restart the app. No revision.

### 2026-12-17 (Lead: X-45 dataset templates)

- *Upload sample* offers a template per format (CSV, JSON, JSONL) with two example records made for the chosen use case: its inputs, output fields, guidelines, facts and case ID (`dataset_template.py`). Records that still hold the example text are not picked in the review.
- A clone made outside the organization no longer takes the field descriptions along; names of inputs and output fields still come, because the prompt is tested by them (ADR-043). Prompt scorers are not copied, inside or outside.
- **After pulling:** `python3 scripts/setup_local.py` (UI build), then restart the app. No revision.

### 2026-12-17 (Lead: X-44 shared prompts)

- **Who sees a prompt** (ADR-043, revision 0033): its owner and the people it is shared with; organization admins, reviewers and platform roles see all. *Share*: inside as Can view or Can edit (a person or everyone), outside as Can view only. *Clone*: a use case and prompt of one's own, with the golden dataset only inside the organization.
- New: `access/sharing.py`, `api/prompt_sharing.py`, `PromptSharing.tsx`, permissions `prompt.view.all`, `prompt.share`, `prompt.owner.assign`, command `lighthouse platform prompts assign-owner`. A list or route that names a prompt filters with `scope.sees_prompt`, never `scope.owns("prompt", ...)`.
- Fixed on the way: editing a prompt made of chat messages saved them as plain text.
- **After pulling:** `python3 scripts/setup_local.py` (revision 0033; prompts without an owner go to the `ap-developer` persona), then restart the app.
- Checked on a copy of the local data as five people. Not checked: Databricks, a screen reader.

### 2026-12-17 (Lead: X-43 names)

- *Datasets* is **Golden Datasets** and *Scorers* is **Prompt Scorers** everywhere people read it (#132-#134); `tests/test_product_names.py` keeps it so.
- The agent *Scorer Studio* is **Prompt Scorer Studio**; the kinds of golden datasets are *Main*, *Additional* and *Seed file*.
- **After pulling:** `python3 scripts/setup_local.py` (revision 0032), then restart the app.

### 2026-12-17 (Lead: X-42 models can be retired)

- *Model Management → Catalog*: a pencil and a **Retire** icon per model. Retiring asks for confirmation; default models and models an agent uses are refused with the reason.
- A retired model is no longer offered anywhere, and can be brought back by editing its status. No migration.

### 2026-12-17 (Lead: X-41 Kong connection configured in Nebula)

- *AI Gateway → Configure connection*: addresses, key, Admin API, environment name and offered models, with a test and a list of what to ask the Kong team for. Only a working connection can be saved.
- Key and token are stored encrypted (`LIGHTHOUSE_SECRETS_KEY`) and never shown again.
- Tested by moving a copy of the app from one open-source Kong to another. Not tested: paid Kong, several nodes, Databricks.
- **After pulling:** `python3 scripts/setup_local.py` (revision 0030, new secret in `.env`), then restart the app.

### 2026-12-17 (Lead: X-40 models edited in the Catalog)

- *Model Management → Catalog* has **Add model** and **Edit**. The separate *Model catalog* page and the alias per model (X-37) are gone; *alias* now only means a route in the AI Gateway.
- A model or price saved in the app is no longer changed by `models sync`.
- **After pulling:** `python3 scripts/setup_local.py` (revision 0029), then restart the app.

### 2026-12-17 (Lead: X-39 organization names)

- AgenticPlatform is shown as *Platform Team* and Group Benefits as *Benefits Team*; the test sign-ins are named after them. The IDs (`agenticplatform`, `group-benefits`) stay, so nothing moves.
- Messages that said "platform team" for the superadmins now say "platform administrator".
- **After pulling:** `python3 scripts/setup_local.py` (revision 0028), then restart the app.

### 2026-12-17 (Lead: X-38 wording for agents without a key)

- An agent without a gateway key shows *not needed (runs in Nebula)* when the app runs it with the platform's key, and *not created yet* otherwise.
- Revision 0027 (X-37) was merged before 0026, so AG5 takes the next free number when it is built.

### 2026-12-17 (Lead: AG7 stop and resume)

- An administrator stops an agent's model calls on its *Gateway access* (**Stop calls**, optional reason) and resumes them there. Kong refuses the agent on every alias; the chat and the studio refuse it too. A *paused* agent is stopped as well.
- **After pulling:** `python3 scripts/setup_local.py` (revision 0025).
- Checked with an isolated database and Kong 3.9.3. Not checked: the paid edition, several nodes, Databricks.

### 2026-12-17 (Lead: AG4 model aliases)

- The platform superadmin changes the model behind `small` and `medium` on the AI Gateway page; judges stay fixed. An agent's *Gateway access* has **Choose models**: calls to any other alias are refused by Kong.
- **After pulling:** `python3 scripts/setup_local.py` (revision 0024, and a new Kong route for `judge-alt`, which no longer shares `medium`'s).
- Checked with an isolated database and Kong 3.9.3. Not checked: the paid edition, several nodes, Databricks.

### 2026-12-17 (Lead: AG3 copy prompt, agents on another version)

- An agent's details have **Copy prompt** and the header to send (`X-Nebula-Prompt: <name>@<version>`). When an agent reports another prompt than the published one, its details and the AI Gateway page show the published one under it.
- The platform's own agents already name their prompt version through the call tags, so they need no header.

### 2026-12-17 (Lead: B3 Kong's calls in Observability)

- Every call through the local Kong lands in `gateway_usage` with its agent and the prompt version the agent reports (`X-Nebula-Prompt: <name>@<version>`). An agent's page and the AI Gateway page show its calls of the last 7 days.
- **After pulling:** `python3 scripts/setup_local.py` (revision 0023; Kong restarts once because its log now goes to `.lighthouse/kong-logs/`). A key in the URL (`?apikey=`) is refused from now on; send it as a header.
- Checked with an isolated database and Kong 3.9.3: calls made while the app was stopped arrived afterwards, once each; no key or text in the log or the table. Not checked: the paid edition, several nodes, Databricks.

### 2026-12-17 (Lead: AG2 agents and keys in the AI gateway)

- Saving or retiring an agent writes Kong at once; a check every 60 s repairs differences. *Gateway access* on an agent creates, replaces and removes its key (shown once); the AI Gateway page lists every agent's state.
- **After pulling:** `python3 scripts/setup_local.py` (revision 0022). The app then adds your agents to the local Kong by itself; `LIGHTHOUSE_GATEWAY_ADMIN=none` in `.env` switches it off.
- Checked with an isolated database and open-source Kong 3.9.3. Not checked: the paid edition, several Kong nodes, Databricks.

### 2026-12-17 (Lead: AG0 plan for the AI gateway)

- Nebula sets agents, keys, aliases and budgets in Kong; Kong applies them by itself, so agents keep working when Nebula is down. Prompts are copied by hand in this phase; Kong records their name and version.
- Measured on a throwaway open-source Kong 3.9.3; the paid edition's budgets are from documentation only. B3 moved from the TL to the Lead.

### 2026-12-17 (Lead: X-34 one organization for the Group Benefits developer)

- The test person is no longer a viewer in AgenticPlatform; the role goes at the next sign-in (group sync). Tests of a person in several organizations bring their own (`tests/access_people.py`).
- Profile `local-oidc`: an already imported Keycloak realm keeps the old group until it is imported again.

### 2026-12-17 (Lead: X-33 home by access, local sign-in names)

- Home shows everything a person's access allows; the switch between Developer, Reviewer and Admin is gone.
- Local test sign-ins can carry display names: `LIGHTHOUSE_DEV_NAMES` in `.env` names a git-ignored file (`config/access/*.local.yaml`, lines `<persona key>: <name>`). The sign-in page shows the name and, below it, what the person is. The repository keeps the neutral names.

### 2026-12-17 (Lead: X-32 home page per persona)

- Home opens with a greeting and the most urgent next step; developers, reviewers and admins get their own cards and lists, several personas add up, and a switch shows one of them. Permissions decide, not role names.
- Admins also see *Platform pulse* (what needs attention, what to watch, what is healthy) and charts: cost per day, evaluation results, tokens and response time by model; platform admins also tokens by organization. Existing endpoints only.
- New mark (a star in a sweep of light) in place of the Orbit mark; same approval still open.
- Fixed: the app opened for a moment before the sign-in page and every request of that moment was refused (401).
- Not shown because the platform does not measure them yet: token budgets, model retirement dates, groundedness over time.

### 2026-12-17 (Lead: X-31 the product is shown as Nebula)

- Name and the Orbit mark in the app, the browser tab and the notes in MLflow; commands, settings and tables stay *lighthouse* (ADR-036).
- Open: approval of name and mark by the client's brand team.

### 2026-12-17 (Lead: X-30 WCAG 2.1 AA)

- Skip link, page titles, named controls, rows that open with the keyboard, focus kept in dialogs, charts as tables, full fields say so,
  usable at 320 px. Shared parts in `web/src/components/a11y.tsx`; `npm run a11y` checks the running app.
- Still for a person: a pass with a screen reader.

### 2026-12-17 (Lead: X-29 brand rules and theme)

- Rules from the client's brand guidelines in `docs/brand-guidelines.md`; tokens, font and focus in the web UI; a test keeps them (ADR-035).
- Open questions for the client's brand team: red for errors, the icon set, approval of the platform's name and mark.

### 2026-12-16 (Lead: X-27 Scorers page)

- *Scorers* lists every scorer with use case, status and latest pass rate; create and change open the studio. No migration.
- A new use case was built in a throwaway copy of the local stack up to the configuration form (create, upload, scorer saved
  and checked, prompt v1); approving the scorer and the run are left to a person. Not run on Databricks.

### 2026-12-16 (Lead: X-28 use case pages)

- A use case opens as a page with five steps instead of an overlay; *Create use case* is its first step. The static page behind
  *Draft a use case with AI* is removed. UI only, no API change. Local stack only, not run on Databricks.
- Taken before X-27. Open: the studio does not draft the fields or the prompt yet (needs a new, approved studio prompt).

### 2026-12-16 (Lead: X-26 guidance while building)

- The platform says in plain words what does not fit: sample against settings, a scorer against the correct answers, starter
  text left in a prompt, a scorer that fails every record. Details in `docs/spec-use-case-studio.md`.
- No migration and no new studio prompt version; approvals are unchanged. Local stack only, not run on Databricks.

### 2026-12-16 (Lead: X-25 several prompts in one use case)

- `use_case:` in an evaluation spec: specs with the same value share one use case and one MLflow experiment. The studio's two
  prompts are `use_case_studio`. Fingerprints and approvals are unchanged.
- After the pull run `python3 scripts/setup_local.py`: it applies revision 0018 and syncs the experiments (the newest of the two
  earlier studio experiments is renamed and keeps its runs; the other stays readable).
- Local stack only, not run on Databricks. Open: several prompts in a use case created in the app.

### 2026-12-16 (Lead: X-24 simpler pages)

- Home shows its score cards first for every role (this replaces the order chosen in AC13); Review & Publish and
  Observability also start with their cards.
- One short line per page, the rest behind an info button (`InfoButton`, `info` of `Page`); footnotes about files and
  commands removed, names no longer repeated, fewer columns, so that no table is cut off at 1440 px.
- Shared `Stat` and `Verdict` in `ui.tsx` replace three separate score cards. No API change.

### 2026-12-16 (Lead: X-23 model name of a decision)

- The decision on a run from before the rename is stored with the current model name. A decision stored with the old one
  between revision 0017 and this fix keeps it; correct it by hand (`release_decision.model_key`).
- The Lead approved and published studio scorer prompt version 5 and dataset prompt version 3 (local registry).

### 2026-12-16 (Lead: X-22 model names)

- The logical model names are `small`, `medium`, `judge`, `judge-alt`, `alt-qwen-next` and `alt-llama`: the platform serves any
  use case, so they no longer say `claims-`. Same in Kong (`/ai/small`), the MLflow AI Gateway (`kong-small`), the Databricks
  variables' descriptions, the docs and the seed pack (renamed by script; nothing else in it changed).
- Revision 0017 renames them in existing rows, so prices, costs and quality history stay connected. MLflow runs keep the name
  they were logged with.
- **After pulling:** `python3 scripts/setup_local.py` (migration, Kong routes), then `python scripts/seed_ui_demo.py` if you use
  the MLflow AI Gateway, then restart the app. Restart your own scripts with the new names; the old ones still work.
- Evaluation runs of the three claims use cases that still wait for approval have to be run again: their files mention a model
  name in a comment, and any change there counts. Published prompts are not affected.
- Follow-up to X-20: an unchanged judge got a new version in about every second run. Fixed.

### 2026-12-16 (Lead: X-21 studio prompts v2)

- The studio's two prompts, their golden sets and the starter text of a new prompt serve any life or medical insurance use
  case, not claims only. The rule is in CLAUDE.md (*Platform first*).
- `scripts/setup_local.py` registers version 2 where the newest version is our version 1; your own versions stay. Version 1
  stays in use until a person approves version 2.
- The studio corrects a wrong closing bracket in a model's answer, and its retry message quotes the text a pattern misses.
- Local evaluation (`medium`): dataset prompt 14 of 14, approved by the Lead; scorer prompt 16 of 16, approved by the Lead. Not run on Databricks.

### 2026-12-15 (Lead: X-20 use cases visible in MLflow)

- Open a use case's experiment in MLflow: **Prompts**, **Datasets** and **Judges** now hold what belongs to it, and the
  description at the top lists every check. Prompts were linked to MLflow's default experiment before.
- Kept up to date by registering a prompt, an evaluation, approving or retiring a scorer, and creating or changing a use
  case. `lighthouse platform experiments sync` fills in existing ones; `scripts/setup_local.py` runs it.
- Rule-based checks are only in the description: registered in MLflow, one of them stops it from listing any judge.
- Databricks: judges are registered with their endpoint name (they were skipped with the shipped profiles), the Prompts
  tab gets its schema, and a shared experiment lists all its use cases. From the documentation and MLflow's code;
  **not run on a workspace yet**, it belongs in AC12.

### 2026-12-15 (Lead: X-19 client zip)

- The client zip builds again: five made-up examples in the access page and tests now use `example.com`. The scan rules
  did not change.
- A test runs the scan on the repository, so CI refuses a new example the zip would refuse. Use `example.com`.
- The zip now ships `app.yaml` (placeholders only): the Databricks Apps **Deploy** button reads it. The tests pass inside
  the zip; three checks that read repository-only files are skipped there.
- No client release was made. The next one still needs a current seed pack (`platform seed export`).

### 2026-12-15 (Lead: X-18 approval check and agent entries)

- The approval check `spec_unchanged` no longer counts the `agent:` entry of an evaluation spec. Earlier runs of
  `claim_intake_triage` and the two studio prompts can be approved again without a new evaluation.
- Any other change in the file still blocks the approval. A run made while the entry was counted needs a new evaluation.

### 2026-12-15 (Lead: X-3 linters)

- CI check `test` now also runs `ruff check .`, ESLint and the UI build, so it blocks a merge. After a pull:
  `python -m pip install -e '.[dev,platform,app]'` and `npm ci` in `apps/lighthouse_demo/web`.
- Found and fixed: `api/identity.py` could not be read by Python 3.10 and 3.11, which the project supports.
- Rules catch mistakes, not layout. React's 40 dependency warnings are shown but do not fail. Formatting is now X-17.

### 2026-12-15 (Lead: US11 studio in the Agent Registry)

- Two entries, because an agent runs one prompt: **Scorer Studio** and **Golden Record Studio**. They open on the Use
  cases page. No revision; after a pull, `python3 scripts/setup_local.py` registers them.
- New: `lighthouse platform agents sync --new-only`, which leaves registered agents as they are.
- On a workspace already at 0016, run that command once. Not run on Databricks.

### 2026-12-15 (Lead: US10 studio drafts with a Databricks model)

- `databricks-qwen35-122b-a10b` gave 3 of 12 usable scorer drafts with the studio's answer cap and 7 of 12 with four times
  the cap; the local model gives 12 of 12. Its thinking uses up the answer length and cannot be switched off.
- Golden-record drafting was not run there. Only model endpoints were called; nothing else was started on Databricks.
- Details and limits: `docs/spec-use-case-studio.md`, *US10 findings*. No code changed.

### 2026-12-15 (Lead: US9 studio page)

- Scorers: **Draft with the studio** (chat beside an editable draft) and **Change with the studio**. Datasets: the studio
  proposes records in the sample review and for a saved dataset. Nothing is saved or picked by the studio.
- `POST /api/scorers/validate` also returns the file as fields, so the page can edit it part by part.
- Checked in Chrome with access enforced and `claims-medium`: scorers with the published prompt; records with version 1 on
  a separate test server, because `studio_dataset_draft` still waits for a person's approval. Not run on Databricks.

### 2026-12-15 (Lead: US8 studio golden-data drafting)

- The studio proposes golden records and edge cases (six scenarios) from a sample or a saved dataset. They come back
  like a reviewed upload; the developer picks and saves them. API only; the page is US9.
- New: prompt `studio_dataset_draft`, its evaluation spec and 12 golden requests. Both studio drafters now limit the
  length of a model answer. ID numbers that start with 000 count as invented in the upload review.
- After a pull, `python3 scripts/setup_local.py` registers the prompt. A person evaluates and approves it before the
  studio drafts records.
- Local result with `claims-medium` and the local judge: 12 requests, gates 100 %, combined 96.7 %, one judge error, READY FOR
  HUMAN REVIEW. Drafted and saved one golden set live. Not run on Databricks.

### 2026-12-15 (Lead: US7 studio agent core)

- The studio drafts a rubric criterion or an LLM judge from the developer's words, checks it, repairs it at most
  twice, or says why it cannot. It saves nothing. API only; the page is US9.
- New: prompt `studio_scorer_draft`, its evaluation spec and 12 golden requests, permission `studio.use`
  (developers, org admins), usage activity `studio`.
- After a pull, `python3 scripts/setup_local.py` registers the prompt. It must be evaluated and approved by a person
  before the studio drafts.
- Local result with `claims-medium` and the local judge: 12 requests, gates 100 %, combined 94.4 %, READY FOR HUMAN REVIEW.
  Saved and checked one draft live. Not run on Databricks.

### 2026-12-15 (Lead: X-16 prompts for use cases made in the app)

- *Create prompt* offers every use case of the organization, also from the use case itself; the Playground and
  *New version* know its inputs, gates and saved cases; *Run evaluation* leads to its configurations.
- With access enforced: a prompt can only be created for a use case of the active organization, and a prompt
  of another organization can no longer be run, checked or read by name in the Playground and evaluation options.
- Checked on the local stack in the browser from a new use case to a run accepted as approval evidence
  (2 cases, `claims-small`). Not run on Databricks.

### 2026-12-15 (Lead: US6 dataset upload, review and versions)

- Upload a CSV or JSONL sample, say what each column is, pick the records, save v1; later changes are new
  versions. Local profiles now keep datasets in our own tables (`platform.dataset_store: platform`), so a use
  case made in the app can be evaluated locally. No migration.
- Two people changing one version: the second is refused and asked to reload.
- Use cases with datasets stay in their organization.
- Checked on the local stack in the browser: use case, scorer, CSV upload, v1, v2, compare, a configuration run
  (3 cases, `claims-small` through Kong); golden set adopted and used by `lighthouse eval`. Not run on Databricks.
- Follow-up to plan: *Create prompt* for use cases made in the app.

### 2026-12-15 (Lead: US5 evaluation configurations)

- A configuration fixes dataset version, scorers, prompt versions and models; runs use exactly that plus the
  mandatory gates and the safety judge, from the Configurations tab or `lighthouse eval --config`.
- Revision 0015 (`eval_config`; `eval_run.config_id`, `scorers`).
- A run of a configuration is approval evidence only while its scorers are approved and nothing it fixes
  about the rules has changed.
- Fixed: evaluation jobs, run details and traces of another organization could be opened (access enforced).
- Checked on the local stack: 11 cases of `claim_intake_triage` with a custom judge, `claims-small` and
  `claims-judge` through Kong. Not run on Databricks. A use case made in the app needs US6 to have a dataset
  locally.

### 2026-12-15 (Lead: US4 scorer format, check, review)

- Scorer format v1 with examples in the file; built-in gates in code; a scorer is approved only after it got
  its own examples right. Scorers tab on each use case; *Create use case* makes one with its experiment.
- Revision 0014 (check result and note); US5 takes 0015. New permissions `scorer.create`,
  `scorer.version.approve`, `scorer.version.reject`.
- A use case that has scorers cannot be moved to another organization.
- Checked on the local stack: one use case and one judge from creation to approval in Chrome, the judge on
  `claims-judge` through Kong, its MLflow copy without the gateway key. Not run on Databricks.
- Evaluations do not use custom scorers before US5.

### 2026-12-15 (Lead: US3 scorer files and versions)

- `ScorerStore` port (coupling map 1.10.0): local folder, S3, Unity Catalog volume, chosen in the profile.
  Files are written once, outside git and the package; tables `scorer` and `scorer_version` (revision
  0013) hold the key, SHA-256, author and status.
- Local folder and local Postgres tested for real; S3 and the volume with fakes only. Databricks profiles
  start at `scorer_store: none` until US10.
- Groundwork only: nothing in the app uses it before US4 (format, review, Scorers tab).

### 2026-12-15 (Lead: US2 use case = experiment)

- Each use case of `config/evals` logs its evaluations to its own MLflow experiment; on by default locally,
  off on Databricks until tested there. Earlier runs stay in the shared experiment.
- Use cases page: experiment link per use case; assigned experiments list as use cases of their
  organization. New tab *All experiments* for superadmins and AgenticPlatform org admins (search, label,
  assign, unassign; audited). Permission `usecase.experiment.assign`, checked in AgenticPlatform.
- Revision 0012 (columns on `use_case`, no data step); linked experiments never enter a seed pack.
- Creating a use case in the app moved to US4 (it needs scorers to be evaluated).
- Checked on the local stack (Postgres, MLflow, Kong + Ollama, Chrome as four roles); not run on Databricks.
  After the pull: `python3 scripts/setup_local.py` (applies 0012, rebuilds the UI).

### 2026-12-15 (Lead: US1 MLflow spike)

- MLflow 3.18, local only (findings table in `docs/spec-use-case-studio.md`). Judges and built-in
  deterministic scorers register per experiment with versions. Code scorers (our rubric engine) are
  refused outside Databricks, so rubric criteria run in process. A registered judge stores its
  `extra_headers` in plain text, so definitions are registered without credentials and the gateway is
  bound at run time; this was proven end to end on the local server with `claims-judge`. Open-source
  datasets keep records but no versions (Databricks only), so our version store stays. The local judge
  passed a reply that promises an amount: US4 adds a judge check before approval.
- Spec decisions US-D6 and US-D8 and item US4 updated; `tests/test_mlflow_scorer_capabilities.py` (5
  tests, offline) pins the behaviours. Nothing run on Databricks.

### 2026-12-15 (US planned: use cases, scorers, datasets, Use case studio; Lead)

- Brainstormed with the Lead. A use case is an MLflow experiment. Experiments not created through the
  platform are shown only to superadmins and AgenticPlatform org admins, who can label and assign them.
  Custom scorers are declarative (rubric + LLM judge); no Python upload; Python scorers written by the
  studio come in the next phase. Scorer files sit in a file store (local, S3, Unity Catalog volume) with
  references in platform tables, and are reviewed like prompts. Golden datasets are v1 then next versions.
  Evaluations run only a saved selection. The studio is an agent on the platform (`claims-medium`
  locally; a small finalisation run on Databricks models with the Lead's OK). Agent Registry
  integration waits for the Agent Registry work in progress.
- Spec `docs/spec-use-case-studio.md`, ADR-030, board rows US0-US12. Numbers claimed: revisions
  0012-0014, coupling map 1.10.0.

### 2026-12-15 (Lead: X-15 one-command local setup)

- `python3 scripts/setup_local.py`: the one command after every pull (and on a new laptop). It installs
  `.venv` when `pyproject.toml` changed (uv when present), writes `.env` with generated local secrets (never
  replaces a value, never prints one; `KONG_PG_PASSWORD` left to its compose default), starts the compose
  stack and seeds Kong, creates the `lighthouse` database, migrates to head, syncs the model catalog, writes
  the sign-in organizations and group mappings (the app's own `ensure_directory`), registers the starter
  prompt only when none exists and builds the UI; then a readiness check (`--check` runs only that).
  `demo-pg` creates the `lighthouse` database on a new volume (`docker/demo-pg/`); `run_local.sh` rebuilds a
  stale UI. Postgres "relation/column does not exist" now shows *Part of the platform is not set up yet*
  (was *Conversation storage is not available*); the app logs `platform_schema_behind` at start on local
  Postgres. The log formatter keeps `reason` (it was dropped, also for `platform_records_skipped`).
  Sign-in data stays out of the migrations on purpose: revision 0010 creates the AgenticPlatform
  organization everywhere; the personas' organizations and group mappings are local-only and must never
  reach a client or Databricks database. Script, `docker/` and its test stay out of the client zip.
- Tested: `pytest` (877 passed), `tests/test_postgres_platform.py` (14), hand-over tests (42); a developer's
  case on a scratch prefix: schemas at 0009 → app start logs `platform_schema_behind`, sign-in shows the
  corrected notice → setup command → 0011, every persona signs in under enforce with its role; full setup on
  the Lead's laptop: `Ready` in 19 s; a new `demo-pg` volume creates `lighthouse` (throwaway container).
  Not tested: a brand-new laptop end to end (no second machine), Windows/PowerShell, Databricks (not touched).

### 2026-12-15 (X-15 claimed, Lead)

- Developers who pulled the access-control work could not sign in. Reproduced locally on a scratch
  prefix: with the platform schema at 0009 (where the onboarding doc stopped), dev sign-in fails because
  the access tables of revision 0010 are missing, and the notice wrongly says conversation storage
  (Lakebase) is unavailable. After `platform db upgrade` to 0011 the same sign-in works for every persona.
  X-15 adds one setup command and fixes the misleading notice.

### 2026-12-15 (Lead: release `dev` → `main`)

- #62 merged into `main` with a merge commit (`a409b83`), using the admin override (the Lead's explicit OK
  for #62). It brings AC0-AC11 and AC13 (access control), the Agent Registry (revision 0009), X-10-X-14 and
  the workspace-config changes. Before deploying `main` anywhere, apply revisions 0009-0011 to the target
  first. Deploy on push to `main` stays off; nothing was run on Databricks (AC12 still waits for the Lead's OK).

### 2026-12-14 (Lead: X-14 admin menu and panel clean-up)

- *Admin* is one entry in the panel footer that opens an overlay menu (closes on a choice, a click
  outside or Escape; also in the collapsed rail). It is shown only to people holding an admin
  permission: Access & roles for `org.member.manage`, `org.settings.manage` or `access.audit.view` (org
  admins, auditors, superadmins), Organizations for `org.manage`/`org.create` (superadmins). The same
  rules apply when a page is opened by URL (`permits()` in `Sidebar.tsx`; falls back to Home). Doctor
  and Environments are no longer listed (`/#doctor`, `/#environments` still open them); Developer guide
  moved to Operate below Observability. Tested: `npm run build`, browser check for six personas
  (developer, reviewer, viewer: no Admin; auditor and org admin: Access & roles; platform admin: both),
  no console errors. Not tested: Databricks (AC12).

### 2026-12-14 (X-14 claimed, Lead)

- Lead's observations: developers, reviewers and viewers should not see Admin; Admin as an overlay menu; hide Doctor and Environments; Developer guide under Operate.

### 2026-12-14 (Lead: X-13 top header and role tables)

- Fixed top header across the app: sidebar toggle, Lighthouse logo and caption top left, the account
  menu (person, roles, organization switch, sign out) top right, opening downwards; logo and account
  menu removed from the left panel. Access & roles: the role list became two tables, *Roles* (role,
  applies to, who it is for) and *What each role can do* (actions × roles: ✓, "own and shared", –), drawn
  from `GET /api/access/roles`, which now returns each role's permissions. Demo script, spec and runbook
  wording updated. Tested: `pytest`, `npm run build`, browser screenshots (expanded and collapsed panel,
  menu open, role tables) with no console errors. Not tested: Databricks (AC12).

### 2026-12-14 (X-13 claimed, Lead)

- Lead's observations from the local check: header with logo and account menu top right; roles on Access & roles as tables.

### 2026-12-14 (Lead: AC13 developers approve, self-approval per organization)

- Developers approve, reject and publish; `organization.self_approval` (revision 0011, ADR-029):
  `allowed` by default (decision recorded as self-approved: approval record, version tag, badge on Review
  & Publish), `blocked` keeps ADR-028 rule 2. The engine reads it from the resource, the API and
  `lighthouse promote` from the store. Org admins and superadmins set it on *Access & roles → Settings*
  (`POST /api/access/orgs/{org_id}/settings`, audited); the Organizations page shows it. The review queue
  marks `can_decide` and `yours`; people who may approve see *Waiting for your review* first on Home and
  a count on Review & Publish. Viewer stays read-only (test). ADR-029, CLAUDE.md, spec, runbooks,
  notebooks 00/02, metrics, both demo scripts and the architecture ER updated.
- Tested: `pytest` (864 passed), `tests/test_postgres_platform.py` on local Postgres (14), `npm run
  build`, browser click-through in enforce mode (developer, reviewer, admin see their queue first and
  the count; viewer does not; admin changes the setting; no console errors). Local `lighthouse` database
  upgraded to 0011. Not tested: Databricks (AC12).

### 2026-12-14 (AC13 planned, Lead)

- After the local check of AC1-AC11 the Lead asked that one person can build and approve: developers
  get approve, reject and publish; self-approval becomes an organization setting (`allowed` by default,
  an org admin can set `blocked` for production work), recorded on the release decision and shown as a
  badge; people who can approve see "Waiting for your review" first on Home. Viewer stays read-only.
  Replaces fixed rule 2 of ADR-028 (ADR-029, revision 0011). Spec: AC-D11 and AC13.

### 2026-12-14 (Lead: X-12 workspace identifiers out of git)

- The catalog, SQL warehouse ID and Lakebase project committed by #38 are placeholders now in
  `config/environments/dev.yaml`, `app.yaml`, `config/workspace.yaml` and notebook 08. Real values live in
  the git-ignored `config/environments/dev.local.yaml` (merged by `scripts/lh_env.py`; start from
  `_local.example.yaml`). `render` fills them in, `clean` puts the placeholders back (a test fails until it
  is run), `deploy` cleans up itself, and `package_release.py` writes the values only into the VM zip
  (plus `dev.local.yaml`). **SDE3:** create `config/environments/dev.local.yaml` before your next render or
  release (values from the Lead, not in git). The old values remain in git history; no history rewrite.

### 2026-12-14 (Lead: X-11 access UI click-through)

- Clicked through the signed-in pages in headless Chrome (enforce, local Postgres) as developer, org
  admin and superadmin: buttons and pages match the role table. Fixed what it found (X-11): data was
  requested before sign-in (401s), a superadmin's Home showed "Your role does not allow this"
  (published-prompt list now needs `registry.view`), Playground and *Test in Playground* hidden
  without `playground.run`. After the fix: no failed requests or console errors.

### 2026-12-14 (Lead: AC11 access-control docs; AC series AC1-AC11 complete locally)

- AC11: CLAUDE.md access-control rule (declare every route in `api/permissions.py`, org claim and
  scoping, separation of duties, CSRF, no e-mails/tokens in logs) and the admin-error-details rule;
  client runbook *Sign-in and access control* (identity choice, Entra ID app registration, groups claim
  and overage, ALB OIDC on ECS/EKS, bootstrap superadmin, audit → enforce); architecture pages: access
  tables shown as built, "identity flow" moved from *Still to agree* to agreed; R4 → done.
- Hand-over to SDE3: AC1-AC11 are merged on `dev` and tested locally only (offline suite, local
  Postgres, Keycloak e2e, enforce smoke). Open: AC12 (one Databricks App test of the whole package,
  Lead's OK needed). Known limits: error details are per app instance; Databricks Apps sign-in,
  Lakebase session ownership and Unity Gateway `lh_org` tags untested on a workspace.

### 2026-12-14 (Lead: AC7 admin error details)

- AC7 built locally: failures keep their details by reference in memory (error chain, traceback, the
  request's log lines; secrets and e-mails masked; 24 h, 500 entries); *View details* on notices for
  `error.details.view`, decided by the policy even in audit mode; other orgs, unknown and expired
  references answer 404. Tested: offline (who sees what in enforce and audit, masking, bounds),
  `npm run build`. Not tested: several app instances (details are per instance), Databricks (AC12).

### 2026-12-14 (Lead: AC6 access UI)

- AC6 built locally: sign-in page (test persons; single sign-on button for `oidc`), account menu with
  organization switcher and sign out, CSRF header on every change, buttons hidden by permission,
  *Access & roles* (members, identity-provider groups, audit) and *Organizations* pages over
  `/api/access/*` (feature `access`), demo scripts updated. Fixed: enforce mode refused the built UI's
  `/assets` (undeclared static mount), so the sign-in page was blank. Tested: offline, `npm run build`,
  enforce smoke on local Postgres (sign-in, members, grant/revoke, mappings, audit, CSRF refusal,
  developer refused), sign-in page in headless Chrome. Not tested: signed-in pages clicked through in a
  browser; Databricks (AC12). Local `lighthouse` database upgraded to 0010.

### 2026-12-14 (Lead: AC10 org-scoped agents and conversations)

- AC10 built locally: agents carry their org (list and chat refuse other orgs when enforced),
  conversations carry principal and org in both session stores (old stores migrate in place) and are
  private when enforced, service principals created by org admins and used by the CLI by ID. Tested:
  offline, SQLite and Postgres session stores, platform Postgres. Not tested on Lakebase (AC12).

### 2026-12-14 (Lead: AC9 org attribution)

- AC9 built locally: `lh_org` tag on every call (default AgenticPlatform), the active org and principal of
  a signed-in request on its calls, `model_invocation` / `gateway_usage` org columns written, Kong
  `X-Lighthouse-Org` header, per-org usage, dashboard and chargeback queries (no new revision: the org
  predicate reads the 0010 columns). Coupling map 1.9.0. Tested offline and on local Postgres. Not
  tested: Unity Gateway tag sync on a workspace (AC12). UI org filter in AC6.

### 2026-12-14 (Lead: AC8 separation of duties)

- AC8 built locally: author principal tag on registered versions, SoD check on decision and publish
  (API) and `lighthouse promote` (CLI, `LIGHTHOUSE_USER`), release decision carries org, author and
  reviewer principal IDs. Tested: author refused, another reviewer and an org admin approve, author may
  reject, audit records would-deny, CLI refuses the author, Postgres store. Not covered: versions
  registered before AC8 (no author tag), dataset editors (later item).

### 2026-12-14 (Lead: AC5 enforcement)

- AC5 built locally: a permission on every route (`api/permissions.py`, coverage test both ways), the
  route guard (resource org and owner from `org_resource`), per-org lists and org assignment of new
  prompts and datasets (`api/org_scope.py`), the principal as recorded user. Tested: cross-org
  isolation, own vs any edits, superadmin and reviewer limits, audit never blocks, Postgres store.
  Left for later items: usage/dashboard org predicates (AC9), conversations (AC10), SoD on authors
  (AC8); local default stays `audit` until AC6 adds the sign-in UI.

### 2026-12-14 (Lead: AC4 Keycloak and native OIDC)

- AC4 built locally: `OidcProvider` (code + PKCE, signed state cookie, JWKS-verified ID token),
  `/auth/callback`, Keycloak 26.4 in `docker-compose.yml` with a realm generated from the dev personas,
  profile `local-oidc`. Tested: offline suite (fake IdP: state, nonce, audience, issuer, signature,
  expiry, tampered cookie, open redirect) and `pytest -m keycloak` against the local Keycloak (persona
  signs in, group becomes the org role). Not tested: Entra ID / Okta, ALB in front of ECS (AWS).

### 2026-12-14 (Lead: AC3 sign-in)

- AC3 built locally (no Databricks): identity providers (`dev` personas, `databricks_apps`,
  `oidc_header` with ALB ES256 JWT verification), sign-in service (JIT principal on issuer + subject,
  group sync from `idp_group_mapping`, bootstrap superadmin from `LIGHTHOUSE_BOOTSTRAP_SUPERADMINS`,
  hashed server-side sessions with 8 h / 1 h idle limits), `/auth/*`, `/api/me`, `/api/me/org`,
  CSRF double submit, seven catalogued notices. Profile `local-postgres` signs in with dev personas
  in `audit` mode. Coupling map 1.8.0. Tested: offline suite, sign-in round trip on local Postgres.
  Not tested: Databricks Apps headers on a real workspace (AC12).

### 2026-12-14 (AC3-AC10 claimed by the Lead)

- AC2 merged (#43). The Lead takes AC3, AC4, AC9, AC10 (TL) and AC5, AC8 (SDE3), none started, to
  build the whole AC series today; the SDE3 reviews and picks up afterwards. AC12 (Databricks test)
  stays for later with the Lead's OK.

### 2026-12-14 (AC2 in review #43, Lead)

- AC2: Alembic `0010_access_control` (8 tables; `org_id` on 8 tables; AgenticPlatform org and
  backfill; prompts/datasets as org resources), `platform/access_queries.py`, `access/store.py`
  (BindingSource + AuditSink), `access/admin.py` (grant/revoke/disable/orgs through the fixed rules,
  first-superadmin bootstrap), seed pack (orgs, group mappings, resources; never people), coupling
  map 1.7.0. Local Postgres at head 0010 (tests); Databricks not migrated (AC12).

### 2026-12-14 (AC1 merged; AC2 claimed, Lead)

- AC1 merged (#40). AC2 moved from the SDE3 to the Lead (not started; no branch or pull request).

### 2026-12-14 (X-10: `dev` green again, Lead)

- #38 merged with `test` failing (11 tests). Fixed in X-10: `platform/access_check.py` back to its
  `CHECKS`/`run_only` version (notebook 07 runs one check per cell; "the setup never creates a
  catalog" wording), `config/features.yaml` ships every tab on (`docs/feature-flags.md`), `app.yaml`
  regenerated from `config/environments/dev.yaml` (host unset), docker-environment test sets a
  placeholder host. 616 passed, 8 skipped locally.

### 2026-12-14 (AC1 in review #40, Lead)

- AC0 merged (#39). AC1 (#40): `config/access/roles.yaml`, `lighthouse_poc/access` (catalog, RBAC
  engine, binding rules, authorizer `off | audit | enforce`), ADR-028 (#38 took ADR-027 first, so AC
  numbers moved: ADR-028, map 1.7.0/1.8.0). Local tests only.
- `dev` was red after #38; fixed by X-10 (#41); #40 rebased on it.

### 2026-12-14 (AC planned: access control, Lead)

- Brainstorm with the Lead: one enterprise per deployment with many organizations (business units);
  row-level `org_id` isolation; superadmins manage but never approve; org admins and reviewers approve
  within their org, never their own work; default org **AgenticPlatform** holds everything existing;
  dev login + Keycloak to prove OIDC locally. Target: AWS + Databricks + Kong (app on ECS/EKS,
  Aurora for platform data, Databricks as the engine). Build and test locally only; one Databricks
  App test of the complete package at the end (AC12). ER on both architecture pages updated. Spec `docs/spec-access-control.md`; items AC0-AC12 on
  the board (owners proposed: Lead AC1/AC6/AC7/AC11, SDE3 AC2/AC5/AC8, TL AC3/AC4/AC9/AC10);
  ADR-027, revision 0010 and coupling map 1.5.0/1.6.0 claimed. R4 superseded.

### 2026-12-03 (X-9 claimed)

- X-9 added to the board (Lead): the architecture page in two variants (AWS + Databricks + Kong; Databricks + Kong); docs only.

### 2026-12-02 (X-8 claimed)

- X-8 added to the board (Lead): architecture page aligned to the 2026-12-02 architecture review; docs only.

### 2026-12-01 (X-4 Models upgrade readiness; X-5 Agent Registry)

- X-4 merged (#27): Models page tabs Catalog and Upgrade readiness (planned preview, sample data).
- X-5 (#29): Agent Registry tables `agent`, `agent_version`, `agent_tool` (Alembic 0009, ADR-026) with
  the Claims Copilot as the default entry; Agents page = the way into agents; chat per agent with its
  conversations in a sub-panel; `chat_session.agent_id` in both conversation stores; old `#chat` links
  redirect; architecture ER updated. Local Postgres upgraded to 0009; **Databricks not migrated**:
  apply 0009 with or before the next deploy (the Agents page shows the built-in entry until then).

### 2026-12-01 (Track A released to `main`; Databricks on hold)

- #22 (A6 + Overview blank-page fix) merged into `dev`; #23 `dev` → `main` opened and merged with the
  Lead's admin bypass (`ccc810d`, merge commit so `main` and `dev` share history). Checks `test` and
  "PR into main comes from dev" passed; the deploy job was skipped (`DEPLOY_ON_MAIN` not set), so
  nothing reached the workspace. Track A has not run against the Databricks profile yet.
- Track C (setup doctor, `config/workspace.yaml`) picked up by the SDE3.
- Until the user says otherwise: no Databricks launches; ask before starting Lakebase or the app.
- Team workflow rules in CLAUDE.md, the Work board, client zip allow-list (nothing internal ships; the new
  scan found a developer temp path in `seed/demo/runs.json`, rewritten in the zip, fix at the next seed
  export), branch auto-delete, squash-only `dev`, rollback by revert pull request (#24).
  Work continues locally (workflow, use cases, visuals) on the `local-postgres` stack.

### 2026-12-01 (Track A on `dev`: navigation, review queue, Home, Agents/Models/Gateway, Traces)

- A1 grouped left panel (#18; A2 included), A3 Review & publish queue (#19, `GET /api/review/queue`),
  A4 Home as landing page (#20), A5 read-only Agents, Models, AI Gateway (#21, config only, no
  outside calls), A6 Observability → Traces (latest 100 MLflow traces, summaries only).
- All tested on the local stack only (profile `local-postgres`, app on port 8788); no Databricks call.
- Found on the local stack: the copilot's live default model `claims-alt-qwen-next` has no local route
  (Agents page warns; KPI "Unrouted defaults"); no local prompt is published (Home shows 0).
- An old app instance from 2026-11-30 still runs on port 8787 with the `databricks` profile; the user
  may stop it (`kill 89382`).

### 2026-12-01 (Workspace v2 plan; `dev` branch and branch rules)

- Compared the mock's navigation (Workspace / Build / Operate) with the app; decisions per page in
  the spec (Track A).
- Planned the Unity Catalog removal around Kong and Lakebase (Track B), the setup doctor (Track C)
  and the admin-access register (Track D); 22 work items in 4 phases with role owners and sizes.
- Created `dev` from `main`, made it the default branch, added rulesets and the source-branch check
  (`.github/workflows/branch-policy.yml`); CI tests also run on pushes to `dev`.

### 2026-11-30 (night: merges #14-#15, dev deploy, hand-over zip v2)
- #14 merged and deployed to dev (`demo_env.py up --deploy`, warm-up all ok); the user validated the
  copilot and the setup; app and Lakebase stopped afterwards.
- Hand-over zip v2: built by `scripts/build_handover.py --version v2 --deny ...`. Leaves out LICENSE,
  .gitignore, .github, ledger, assistant files, meeting-summariser scripts/tests and the builder;
  rules as `docs/engineering-guide.md`; person fields in `seed/demo` -> `lighthouse-seed` (reviewer
  names were typed as plain names, which the e-mail rule missed); `RELEASE_NOTES.md`; scan clean;
  unzipped tests 395 passed. User decision: never remove anything from the repository, clean only
  in the zip (CLAUDE.md rule, #15).
- Architecture page committed (#15): solution architecture with animated flows and the Unity AI
  Gateway / Kong toggle, data flow diagram, Delta Lake ER diagram.

### 2026-11-30 (evening: dev migration + deploy, copilot fix, client setup with demo data; ADR-024)
- Dev: 0008 applied, main deployed and started; warm-up all `ok`. Billing (`system.billing.usage`):
  Vector Search ~96 DBU/day idle, the lockout on 11-29 came at ~133 DBU that day.
- Copilot: "What documents should a short-term disability claim file contain?" and the last-day-worked
  question got "I do not have this information" with no tool call (logs: one model call, no
  `mcp_tool_called`). `GuidanceSearchVerifier` sends such drafts back once; verifiers can set
  `withheld_answer`. KPI "Unsearched refusal".
- Client setup (ADR-024): `platform/seed_pack.py` + `lighthouse platform seed export|import`;
  `platform/access_check.py` + `lighthouse platform access-check`; notebook 00 step 0b (stops on
  MISSING with the admin request list) and step 4 (seed import); app grants with `--authoring`, the
  app experiment is created when missing; `scripts/build_handover.py` (zip from a commit, seed
  required, no LICENSE/ledger/CI/local-only scripts). Seed pack from dev: 2 prompts
  (`claim_settlement_review` v3-v4 @champion v4, `claim_evidence_request` v1-v2 @champion v2),
  4 datasets with 6 change-log versions (all with snapshots; 6 captured from Delta history),
  9 runs, 351 case results, 4 decisions, 6 app settings, usage history (501 model calls, 306
  gateway rows, 402 vector queries; imported only with `--include-usage`). Hygiene scan clean.
- Tests: offline suite + `tests/test_seed_pack.py`; seed import on local Postgres
  (`tests/test_postgres_platform.py`, 7 passed). Docs: runbook (steps 0 and 6, zip), portability
  1.3.0, metrics, CLAUDE.md rule, `seed/README.md`.

### 2026-11-30 (developer onboarding; branch `docs/developer-onboarding`)
- `docs/developer-onboarding.md`: laptop setup for macOS and Windows (WSL2 recommended, PowerShell
  equivalents) in three tracks (A local core, B demo app locally on `local-postgres`, C Databricks
  dev), each with verification steps; everyday commands; troubleshooting. Linked from README,
  `docs/local-development.md`, the app README.
- `run_local.sh --local`: the demo app without Databricks (local-postgres profile, loads `.env`,
  SQLite sessions); `LIGHTHOUSE_APP_PORT`. Verified: UI, Playground through Kong/Ollama recorded in
  Postgres, Dashboard. Every Track A check command was run on this laptop.
- Consistency: install `.[dev,platform,app]` everywhere, Node 20+ in prerequisites, `.env.example`
  (local-postgres, `LIGHTHOUSE_PLATFORM_DB_URL`), `.gitattributes` (`*.sh` LF for Windows clones),
  KPI "Developer onboarding time". Windows steps written from the documented tools, not yet run on a
  Windows laptop: the first Windows developer confirms or fixes them.

### 2026-11-30 (R13 step 6: Postgres as the second target; branch `feat/r13-step6-dialect-migrations`)
- One revision chain for every dialect: revisions stay Databricks SQL (authoring dialect, run as
  written; checksum of 0001-0008 pinned by a test), `SqlDialect.ddl()` translates for Postgres,
  `per_dialect(...)` for what does not translate (0001/0004 gateway system table, 0005 MERGE + UC
  function → Postgres function). Postgres: one transaction per revision, dependent views restored
  when a view's columns change, restore points SKIPPED.
- Writers per dialect (model catalog, rate card, app settings, usage events; Databricks SQL
  byte-identical), `dialect.round` (found by the real-database test: Postgres has no
  round(double, n)), Postgres engine from `platform.database_url` (autocommit), profile `extends:`
  and `config/profiles/local-postgres.yaml`; usage recording no longer requires Unity Gateway.
- Verified on local Postgres only (demo-pg container, database `lighthouse`; no Databricks calls):
  CLI `db upgrade` / round trip / `models sync` (idempotent), `tests/test_postgres_platform.py` (6),
  demo app on `local-postgres`: runs page, dashboard and rate card from Postgres, a Playground call
  recorded and read back through the cost views. 414 offline tests (+6 Postgres, skipped in CI).
- Known gap: dataset/use-case pages need a UC prompt name (clear message on OSS MLflow): DatasetStore
  on OSS MLflow is a follow-up. Docs: portability map 1.2.0 (dialect rules, Databricks → AWS service
  pointers dated 2026-11, lift-and-shift tooling plan = R15), ADR-021 addendum, 3 KPIs, CLAUDE.md,
  `docs/local-development.md`.
- PR #12 CI fixes: a test needed the optional `psycopg` driver (now skipped without it); live
  app settings were not applied on a machine up for less than 60 s (monotonic clock vs a last-read
  time of 0; CI runners): "never read" is now explicit. Merged with the user's OK.

### 2026-11-30 (morning: merges, dev deploy, UI buttons; branch `fix/ui-button-consistency`)
- CLAUDE.md rules from this session: shared `btn` variants and verb-first labels; no demo /
  synthetic wording in the UI (docs keep it; demo scripts updated with label changes); migrations
  applied with or before the deploy that ships them, notebook 02 revision table and upgrade steps kept
  current; probe the warehouse on Free Edition; admin error details come with R4. PR #11 merged.
- Same branch: sidebar subtitle "Agentic Platform" (no demo / synthetic-data wording anywhere in the
  UI; the user calls it out live; docs unchanged); menu order Playground, Prompt Registry,
  Evaluations, Dashboard, **Claims Copilot**, Developer CLI; "+ New copilot chat" removed: the
  Claims Copilot menu item starts a new conversation, past ones stay listed below
  (`docs/demo-script.md` steps 3 and 5 reworded). Kept: "synthetic starter bundle" (Environments
  roadmap concept) and the new-prompt skeleton text sent to models.
- User-facing errors (ADR-023), same branch: the user saw bare 500s on Dashboard and Evaluation run
  (cause: the daily compute limit). `api/errors.py` catalogue (daily limit, rate limit, warehouse,
  Lakebase, sign-in, permission, setup incomplete/migration, not published, registry, model, tools,
  time-out, unreachable, configuration, fallback) → polite notice with a log reference; handlers for
  every unhandled exception, 5xx HTTPException and chat stream; `ErrorNotice` + `ApiError`/`noticeOf`
  in the web app replace every inline error text (13 pages/dialogs + chat). Dataset listing no longer
  hides a failed Unity Catalog read (returns `notice`). Verified against the real locked workspace on a
  local server: Dashboard, Evaluations, run page and Datasets show the amber notice, no raw text.
  KPIs in `docs/metrics.md`, CLAUDE.md rule, portability map 1.1.1, `tests/test_api_errors.py` (22).
- #9 and #10 squash-merged to `main` (admin bypass, user OK); #10 conflict in this ledger resolved
  by merging `main` into the branch (CI green before merge).
- Notebook 02: revision table (0001-0008), *Apply pending migrations* cell (upgrade to head, prints
  restore points), round-trip note now names 0008; notebook 00 step 1 and
  `docs/deployment-runbook.md` (A6): upgrading an existing deployment.
- `databricks bundle deploy -t dev` from `864596f`; 0008 blocked by the daily limit (see Resume).
- `fix/ui-button-consistency`: `btn` in `ui.tsx` gets one base (same height via border on every
  variant, `px-3 py-1.5`, `gap-1.5`, `font-medium`, `whitespace-nowrap shrink-0`, 14 px icons) and new
  `approve`, `reject`, `back` variants; hand-rolled buttons moved to it (Publish, approve/reject
  submit, Compare runs, Review version, Playground Run, back links, plain `text-accent` links).
  Checked in headless Chrome with the fake backend: every page button 34 px, none wraps.
  Not touched: sidebar/nav, icon-only and segmented toggle buttons (own styles by design); model
  names wrap in the runs table (column width, not a button).

### 2026-11-30 (night: R13 ports 1-5, R14 pagination; branch `feat/r13-r14-ports-pagination`)
- Unattended session while the user slept. Nothing merged, deployed, approved or started on
  Databricks. Branch `chore/demo-fallback-ledger`: ledger tidy-up (+ fallback screenshots when the
  workspace quota allowed). Branch `feat/r13-r14-ports-pagination` (rebased on it): 375 tests offline.
- R13 step 3 PlatformStore: `platform/queries.py` (named queries) + `platform/dialect.py`
  (databricks, postgres, snowflake; `platform.dialect`); `api/services.py`, `api/evaluations.py`,
  `api/datasets.py`, dashboard window SQL now free of Databricks-only SQL.
- R13 step 1 DatasetStore: Alembic **0008** `eval_dataset_snapshot`; each saved version writes its
  records (best effort, SKIPPED until 0008); versions/compare by ref `v<n>` (own) or `d<n>` (Delta,
  optional extra for older versions). `/api/datasets/{name}/diff` takes refs (bare ints = Delta).
- R13 step 2 UsageSource (`platform.usage_source`: `databricks_system_table` | `none`): CLI
  `platform usage sync`, verification and notebooks 04/05 use it.
- R13 step 4 ToolProvider (`platform.tool_provider`: `databricks_managed_mcp` | `mcp_servers` +
  URLs); step 5 Identity (`platform.identity`: `databricks_apps` | `oidc_header` | `none`).
- R14: shared `Pagination` (10/25/50/100, prev/next, x-y of N) on 15 lists; server paging for
  evaluation runs (`/api/evals/runs?limit&offset&filters` -> total + facets) and drill-down calls
  (`/api/dashboard/calls`). Checked in headless Chrome against a fake backend (37 runs: 1-10 of 37,
  page 2, size 25, BLOCKED filter 1-12 of 12; calls 1-10 of 32).
- Docs: portability map 1.1.0, ADR-021 addendum, ADR-022, KPIs, CLAUDE.md rules.
- Found: the Free Edition workspace hit its **daily compute limit** around 01:00 IST on 2026-11-30
  ("hit your free daily limit"); warehouse queries failed until the reset. Watch usage on demo day.

### 2026-11-29 (demo UI: Prompt Registry, Evaluations, Playground, Dashboard; ADR-020)
- Branch `feat/ui-registry-evals-dashboard` (not committed yet). Sidebar: Playground, Claims
  Copilot, Prompt Registry, Evaluations, Dashboard. Registry review/approve/publish from the UI
  (publish = separate gated step), Playground on published prompts only (`@champion`, server-side
  template, contract check), MLflow-style evaluations (traces + rationales, compare), dashboard
  with the Lakeview filters and drill-down. Demo script steps 8-11 rewritten. 340 tests offline.
- Live (dev workspace, read-only): `claim_settlement_review` v4/v3 pending, `@champion` unset;
  v4 + run `1ee28c79` passes all 7 evidence checks (approve live in demo step 9b; do not approve
  before). Registry list ~20 s cold; traces 16-45 s cold; dashboard first load ~3.7 s, then every window/filter 2-5 ms (one cached 90-day window, stale-while-revalidate). Sidebar collapsible (button or `[`).
- Later the same day: register new versions and run evaluations from the UI (`api/jobs.py`: CLI
  `eval --json` in a child process, queue, cancel, progress, finish notices), next-step banner per
  version, side-by-side compare with captions, responsive tables, Developer CLI page. 346 tests.
  Verified live: job path end to end with a nonexistent version (fails in 8 s, real error shown;
  nothing written). No real evaluation was started by Claude (would add runs to the dev data).
- Evening: use cases view (specs read-only), New prompt for a use case, Playground Published / In
  development with variables and gate check, Test in Playground from the registry, datasets (golden
  sets + UC evaluation datasets: create, add records, evaluate on a selected dataset), fixed
  `mlflow:` dataset lookup on Databricks. Use case 2 `claim_evidence_request` registered (v1, v2) and
  evaluated (recorded); use case 3 doc `docs/demo-usecase-intake-triage.md` (prompts, 5-record
  dataset + 3 incremental rows). Creating the UC dataset `claim_intake_triage_demo` was blocked by
  the permission check: create it from the UI before the demo.
- Late: dataset versions (Alembic 0007 `eval_dataset_change`; edit/delete/add records with a note,
  Versions tab, Compare side by side, runs record the dataset digest). Migration 0007 applied by the
  user (dev prefix at 0007). Use case 2 recorded in UC: v1 run `58c0676a` BLOCKED (gates 0%, 6
  cases), v2 run `9a098990` READY 100%; both versions pending review (user reviews/publishes v2). Use case 3 prompts verified: v1 BLOCKED, v2 READY 93.7% (golden
  set, unrecorded drafts). Fixed: offline tests could reach the real warehouse through the new SQL
  writer (now refused when reads are injected).
- Night: user created `claim_intake_triage_demo` from the UI (v1). Consistency checks dataset /
  prompt / use case everywhere (errors block, warnings explain; API + UI). Dataset dialog picks the
  use case from the records.
- Datasets UX: one searchable table (use case / kind filters, sort, records, version, last change
  from the change log), full-width detail with back link; golden sets read-only by design with
  "Copy to an editable dataset"; dataset names unique per use case (case-insensitive, checked as
  you type and on the server).
- 2026-11-30: Roadmap pages in the UI (sidebar "Roadmap": Use case studio R11/R2, Scorer library
  R3, Agents R6, Access & roles R4, Environments R9/R10/R5), each with a "Coming soon · work in
  progress" banner, capabilities, "available today" links and static previews stamped "Preview ·
  not live" (no backend calls). Demo script: "Broader picture" step after step 11.
- 2026-11-30: Use cases page as a table (prompt latest/published, golden set, scorers, latest run;
  one query each for golden sets and latest runs) with a detail modal: version selector (default
  latest) showing that version's latest result (verdict, per-criterion pass rates, runs) next to the
  scoring rules. Run evaluation from the Evaluations page now chooses use case → version (latest by
  default) → dataset. Warm-up primes use cases and datasets (cold list ~40 s, warm ~30 ms).
- 2026-11-30: `lighthouse platform app grants --authoring` (prompt schema MANAGE/CREATE, marketplace
  MODIFY, experiment CAN_EDIT for the app identity) so approve/publish, register, datasets and
  evaluation jobs work on Databricks Apps; eval jobs pass PYTHONPATH (Apps imports from `src/`).
- Open (superseded by --authoring once applied): the Apps service principal lacks `MANAGE` on the prompt schema and experiment edit rights,
  so approve/publish only work in the local app (decision pending: grant, or present the
  governance steps from `run_local.sh`). New pages have no fallback screenshots yet.

### 2026-11-27 (client deployment preparation; PR #6)
- Scan for company/client names, the user's e-mail and personal names: only "Arjun" in two docs
  (replaced by role, merged) and the user's name in `LICENSE` (repo unchanged; left out of the zip).
- `docs/deployment-runbook.md` (Windows virtual desktop CLI route + UI-only route, permissions,
  connectivity, checks, troubleshooting), `notebooks/00_workspace_setup.py`, bundle sync excludes
  local state without `.gitignore`, deployment KPIs. Hand-over zip built in Downloads.
- Free Edition demo app shown live once and stopped again (app + Lakebase down).

### 2026-11-27 (demo phase 7: rehearsal)
- Dry run on Apps found hallucinations (handoff from memory; Genie follow-up invented case IDs;
  boundary answer described another claim). Fixed: CaseFactVerifier (case IDs must come from this
  turn's tool results; one corrective round, then withheld), follow-up rule, handoff fallback
  returns real case facts, DecisionQuestionGuardrail (human-examiner sentence first).
- `docs/demo-script.md` (10 steps, timings, fallbacks), `apps/lighthouse_demo/fallback/*.png`,
  `demo_env.py up --deploy`; dev target pins genie_space_id, warehouse_id, session_store=lakebase.
- Monday: `python scripts/demo_env.py up --deploy` 30 min before; `down` after. Everything DOWN now.

### 2026-11-27 (demo phases 2-5: agent, API, UI, Apps, Lakebase; ADR-019)
- Agent loop + guardrails + claims copilot (default model claims-alt-qwen-next; gpt-oss returned
  empty replies on follow-ups -> one retry); FastAPI (SSE chat, playground, usage, evals, cache,
  warm-up); React UI (copilot, playground, dashboard, evaluations).
- Databricks App `lighthouse-demo-dev` (app service principal, grants applied), Lakebase project
  `lighthouse-demo` (CU_1, pgvector 0.8.7, app schema lighthouse_app). Both DOWN after testing
  (`scripts/demo_env.py down`; Lakebase endpoint disabled). `up` path not yet exercised end to end.
- Local: docker compose demo-pg (5434). 322 tests offline.

### 2026-11-27 (demo phase 1: claims data and MCP tools; ADR-018)
- Revision 0005 applied to dev: `dev_<user>_ai_claims` (claim_case 40, claim_document 160,
  `get_claim_case`). Genie space "Lighthouse claims (dev_<user>)" (ID in the local bundle overrides; a duplicate created by the first lookup was trashed).
- `agents/` package: core tool contract, MCP client, Databricks MCP tools, claims copilot tool set.
  Live via managed MCP: case lookup (and not found), guidance (off-topic refused), Genie (SQL +
  answer). Tool calling 32/32 across 4 models. 297 tests offline.

### 2026-11-27 (traces in Unity Catalog, gated promote; ADR-017)
- Traces stored in UC tables `workspace.dev_<user>_lighthouse.lh_<experiment>_*` via
  `tracking.activate_experiment` (table-prefix form; schema form disabled on Free Edition).
- New bundle experiment `lighthouse-claim-settlement-poc-uc-dev` (old one is an archive: an
  experiment with traces cannot be linked). Live: drafts and v4 evaluated READY, all recording DONE.
- Notebook 05 step 9: promotes only when registered + READY + no gate failed + score >= 80%;
  running it is the human approval. Not run by Claude.
- Prompts tab on Databricks lists prompts by the selected catalog/schema (filters unsupported).

### 2026-11-27 (evaluation and review recording, ADR-016)
- `experiment_assets.py` (capability-checked) + `platform/eval_records.py` + `PlatformWriter`:
  eval links the prompt version to run and traces, upserts the UC eval dataset
  `<catalog>.<prompt schema>.claim_settlement_review_golden`, registers the 3 judges
  (`databricks:/databricks-gpt-oss-120b`), creates a Review App session (`--review-session`),
  writes `eval_run` + `eval_case_result`; promote logs a HUMAN `lighthouse_release_review`
  assessment and a `release_decision` row.
- Free Edition, live 2026-11-27: all five work. Databricks quirks handled: dataset search
  rejects `filter_string`, dataset tags not supported, search results must be re-fetched by name
  to update; judge registration needs `databricks:/` models; labeling sessions need a schema.
- Notebook 05 live: v4 registered, run `dfaf84fb...` BLOCKED (hard gate pass 0.83), 67 UC rows,
  review session created; promote dry run refused (correct). Real promote left to the user.

### 2026-11-27 (grounded answers)
- `platform/grounding.py`: `GroundedAnswerer` answers only from retrieved passages or says
  "I do not have this information in the knowledge base." (score 0). Checks: calibrated dense
  confidence (floor 0.50, no model call below), `claims-small` answerability with citations and
  quotes, verbatim quote verification. Notebook 03 cell 4E step 6. Live: 5/5 out-of-knowledge
  questions refused, 4/4 sample questions grounded. Uncommitted.

### 2026-11-27 (attribution everywhere, notebook 05)
- ADR-015: usage tracker in every gateway client (profile defaults, run, case), judges tagged via
  scorer headers, app calls recorded per run (`tracked_run` in `try_case`, `run_eval`,
  `scripts/evaluate.py`, notebook 01). Revision 0004: `gateway_usage` copy + views on it,
  `model_invocation.activity`; dashboard Activity filter; hourly job
  `lighthouse-platform-usage-sync` (paused in dev mode); CLI `lighthouse platform usage sync`.
- Storage/latency analysis (system.query.history): slow queries were planning on
  `system.ai_gateway.usage` (~2 s each), not missing partitions; views now 4-5× faster.
- Live: `lighthouse try` (claims-small, CSET-STD-001) and `lighthouse eval --limit 2`
  (claims-medium + claims-judge, run `f46ac8081b1e43c494154f94187dc428`, READY) recorded 4 app
  events with activity/run/case/prompt version.
- Notebook `05_prompt_experiments_guide.py` (team guide: registry → draft → try → register
  (optional) → eval vs baseline → MLflow → promote dry run → tracked usage).

### 2026-11-27 (vector search explorer)
- Notebook 03 section 4: chunking/indexing explained at the top, 15 synthetic sample queries,
  five retrieval strategies (`platform/retrieval.py`), comparison and recommendation. Live run on
  the dev prefix: all hit@3 = 1.0; MRR dense 0.956, hybrid 0.911, filtered_hybrid 0.956,
  parent_document 0.911, llm_rerank 1.000 (~2.4 s/query). Built-in reranker not enabled on
  Free Edition. Strategy choice for the assistant is a proposal awaiting the user.
- Unattributed gateway usage explained: 49 untagged calls, all by the user's identity, made before
  request tagging existed (2026-11-25 eval/judge runs; 2026-11-27 Claude's model probes).
  Applications (eval, try, agent) still do not tag calls: next platform phase.

### 2026-11-27 (later)
- Notebook 02 run by the user on Databricks: `dev_<user>_ai_*` created, 8 events.
- Revision `0003_model_cost` (ADR-014): `model_price` rate card (`config/model_pricing.yaml`,
  illustrative rates), views `v_model_price`, `v_model_call_cost`, `v_model_cost_daily`.
  Applied to the dev prefix; live downgrade/upgrade round trip OK.
- Notebook `03_explore_platform_data.py` (3 cells per schema; all 30 queries checked against the
  dev prefix) and `04_observability_dashboard.py` (step-by-step dashboard build).
- AI/BI dashboard deployed and published from code (id `01f1ea1a597b1c13818274593514d3dc`).
- Sample traffic (Claude, dev prefix): 16 real gateway calls, 2 `empty_response` errors;
  12 bogus error rows from a first attempt without `DATABRICKS_HOST` deleted (the generator now
  stops on configuration errors instead of recording them).

### 2026-11-27
- Local MLflow UI/eval walkthrough wrapped up (meeting-summariser case closed; results in the
  2026-11-26 entry; its harness stays local-only and bundle-excluded).
- AI Marketplace data platform on Databricks (ADR-012, ADR-013, `docs/ai-marketplace-platform.md`):
  Unity Catalog schemas `ai_marketplace` / `ai_observability` / `ai_knowledge` (10 tables, 4 views),
  Alembic migrations on a SQL warehouse (`lighthouse platform db …`, revisions 0001 baseline,
  0002 column + backfill example, restore points in `schema_migration_audit`), governed model
  list `config/model_catalog.yaml` (type-2 sync), gateway embeddings client + request tags,
  knowledge base (7 synthetic guidance docs) on Vector Search (Delta Sync, self-managed
  embeddings), `lighthouse platform verify` and notebook `02_ai_marketplace_platform_setup.py`.
- Model probe through Unity Gateway (2026-11-27): chat ok for gpt-oss-20b/120b, qwen35-122b,
  qwen3-next-80b, llama-4-maverick; embeddings only qwen3-embedding-0-6b (1024-d); frontier and
  gte/bge 404 on Free Edition.
- Live check in throwaway prefix `zzcheck_` (Claude): `lighthouse platform verify` 8/8 PASS
  (upgrade, idempotent catalog sync, downgrade/upgrade round trip, restore points, gateway
  probes, knowledge embedding, vector query top hit `kb-life-evidence`, 14/21 events matched in
  `system.ai_gateway.usage`). `zzcheck_` schemas and index dropped afterwards; Vector Search
  endpoint `lighthouse-vs` kept (Free Edition allows one; the notebook reuses it).

### 2026-11-26
- Meeting-summariser iteration (local experiment 10 only; real transcripts never leave the machine).
  Harness `scripts/meeting_summariser_iterate.py` (dataset / run / judge `--votes N` / summary /
  compare; bundle-excluded; unloads the 9b after every pass), dataset `meeting_summariser_transcripts`
  (4 meetings), app model and judge both qwen3.5-9b (user's choice for 16 GB RAM).
  - Judge round 1: aligned judges with the prompt's own unknown markers; `summary_json_format` v2
    (R7 evidence times, R8 SPEAKER labels, R9 money; v1 had failed the prompt for "undefined", which
    the prompt itself mandates). Round 2: material errors only, header and relative deadlines count
    as stated, rationale under 60 words (judge JSON parse errors 6 → 0).
  - Prompts: v1 (Playground), v2 (evidence times, relative due dates, task specifics, reply-owner,
    decision scope, pending items, self-check), v3 (people only with a work fact, speaker
    corrections, no decision/action overlap, evidence time before value in the schema).
  - Results, judge checks passing (all-judges pass 0/4 everywhere): v1 21% (1 vote), v2 29%, v3 18%
    (3-vote majority, runs `2a134958…`, `3c4a4033…`). Judge vote agreement only 46–50%: the 9b judge
    contradicts itself on half of (meeting, judge) pairs, so v2 vs v3 is within noise. Format judge
    25% for every version (R7/R8 persist: wording does not change the 9b's behaviour).
  - **Reading:** the measuring instrument, not the prompt, is now the limit. Next session options:
    (a) per-item judging (score each action item / decision, fraction correct) instead of one yes/no
    per long meeting; (b) gemma4 as judge for scored runs (model swaps; transcripts must stay local,
    so no hosted judge); (c) more deterministic code checks; (d) R7 evidence times as post-processing
    or a warning; (e) keep v2 as the current best prompt. User decides.
- Judge 7 `summary_json_format`: deterministic code judge for the meeting-summariser JSON
  (R1-R6), `scripts/meeting_summary_format_judge.py`, registered in experiment 10, excluded from
  the bundle sync. Replaces the structure rule of LLM judge 6, which gave contradictory verdicts on
  identical structure; the user narrows judge 6 to filler/repetition.
- Ollama service: `OLLAMA_KEEP_ALIVE=30m` (all models stay loaded until 30 min after their
  queue drains). Set in `~/Library/LaunchAgents/sh.brew.ollama.plist`; `brew services restart`
  or `brew upgrade ollama` regenerates that file and drops it, so re-add it afterwards and reload with
  `launchctl bootout gui/$(id -u)/sh.brew.ollama; launchctl bootstrap gui/$(id -u) <plist>`.
  On this 16 GB Mac gemma4 (~8.7 GiB) and a qwen model do not fit together: Ollama evicts
  one to load the other regardless of keep-alive.
- UI: user-created prompt `meeting-summariser` in experiment 10, evaluated with six registered
  LLM judges `summary_*` on `kong-claims-judge` (one criterion each; a combined six-criterion
  judge failed to parse on every trace). Its traces are local-only by the user's decision:
  never copy them to Databricks or git.
- Fixed: MLflow UI "Detect issues" failed through Kong with 400 "request body doesn't contain
  valid prompts". Kong's 8 KB proxy body buffer spilled the ~20 KB judge request to disk, so
  ai-proxy (and the pre-function shims) saw no body; `KONG_NGINX_PROXY_CLIENT_BODY_BUFFER_SIZE=10m`.
  Verified verification passes on `kong-claims-medium` and `kong-claims-judge`; `kong-claims-small`
  (4b) cannot meet the discovery judge's output format.
- Seeded the local MLflow UI (`scripts/seed_ui_demo.py`, ADR-011): gateway endpoints, triage
  prompts v1/v2, dataset, 6 code judges (`ui_judges.py`) and 3 LLM judges on
  `gateway:/kong-claims-judge`; verified the UI loop (Playground-style call → trace → judges).
- Fixed: registered code judges must be self-contained (MLflow stores only the function body);
  clients need `MLFLOW_SERVER_ENABLE_CUSTOM_SCORERS` too.
- Deployed dev from the branch and ran the job: SUCCESS, READY, baseline skipped (no champion).

### 2026-11-25
- Consumers load `@champion` and fail closed; the job evaluates each registered version against
  `@champion` (ADR-010).
- `lighthouse promote`: evidence-bound approval record, then alias move (ADR-009); verified
  locally and on Unity Catalog (UC tag keys reject dots; UC omits aliases on versions).
- `lighthouse eval`: hard gates + weighted rubric + LLM judges → combined review score and verdict,
  `--baseline` comparison (ADR-008); unsafe draft BLOCKED, safe draft READY.
- MLflow UI AI Gateway → Kong (Bearer→apikey and reasoning_effort shims in Kong; ADR-007); triage
  sample prompt and 11-case golden set.
- MLflow artifacts proxied by the server (the old local path broke every client upload).
- `lighthouse` CLI: prompt list/show/diff, cases, try; content-addressed drafts (ADR-006).
- CI deploys as SP `lighthouse-ci` (OAuth M2M; no OIDC on Free Edition); `ci` root path in the
  SP's home folder; PR #1 and #2 merged, first `main` deploy green.
- Earlier the same day: config profiles, Kong gateway, LLM judges, Databricks bundle, Unity
  Gateway real-model runs (ADR-001 to ADR-005).
