# Spec: Model management: approve, use and replace models (MM)

**Status:** planned 2026-12-23 (product owner: the Lead); **MM1 built (#223)**; **MM8 built locally 2026-12-23 (#232)**; **MM2 built (#225)**; **MM13 built (#257)**; **MM10 built (#251)**; **MM9 built locally 2026-12-24 (#268)**; **MM3 built 2026-12-24 (#262)**; **MM11 built locally 2026-12-25 (#279)**. **Part A** adds what comes before a model is used: a register of
allowed models, CSV import, an assessment and the decision of a model council. **Part B** makes the preview *Model
Management → Upgrade readiness* (X-4, sample data) real. Builds on ADR-041 (models edited in the Catalog), ADR-009
(evidence-bound approval), ADR-037 (retire, `/impact`) and the background jobs (`docs/spec-async-jobs.md`). Order, waves and
the interview guide are in `docs/plan-model-management.md`. Shared numbers claimed here: **revisions 0038** (MM1), **0039**
(MM8), **0040** (MM10), **0041** (MM3); **ADR-054** (MM8), **ADR-055** (MM3), **ADR-061** (MM10). No coupling-map version: every change stays in
our own tables, named queries and existing ports. An item that finds it needs one claims it on its row.

## How to pick up an item (for the TL, the SDE3 and their assistant)

1. `git switch dev && git pull`, then `python3 scripts/setup_local.py`. Read your row on the Work board and the newest
   Progress log entries; `gh pr list --base dev` for open work.
2. Tell your assistant: *"Implement MM<n> from `docs/spec-model-management.md`"*. A question this file does not answer goes
   to the Lead, and the answer is added here in the same pull request.
3. **Read before building** (the assistant too): the item's section; the decisions, data and API of its part (Part A for
   MM8 to MM14, Part B for MM1 to MM7); *Rules for every item*; and in `docs/plan-model-management.md` the wave, the steps
   inside an item and *Who works where*.
4. Branch `feat/mm<n>-<slug>` from `dev`, draft pull request at the first push (`docs/rules/team-workflow.md`).
5. Local stack only. Nothing on Databricks without the Lead's OK.

# Part A: which models may be used (MM8 to MM14)

## What people get

The people who approve models (an AI council, enterprise architecture) work in one place: a model is **proposed** (a form
or a CSV file), **assessed** (tests run by the platform, facts entered by people), **decided**, **used** only when it is
allowed, and **reviewed** at its review date or when its end is announced.

Two things are kept apart: the **register** says what is allowed (a provider's model or family, versions, platforms); the
**catalog** (ADR-041) holds the concrete models the platform calls. A catalog model names its register entry.

## Decisions

| # | Decision | Why |
|---|---|---|
| MG-D1 | **The register is data, edited in the app and by CSV**, with history. An environment's real list never goes into the repository, the seed pack or the hand-over zip. | The approvers change it without a release; the repository is public. |
| MG-D2 | **Three modes, like access control:** `off` (default, local development), `warn` (shows and logs what would be refused), `enforce`. The mode is deployment configuration (`model_register.mode` in the profile). | A first import must not stop an app whose default model is not on the list. |
| MG-D3 | **Checked where a model is offered and again where it is called** (`OfferedModels`; `build_chat_model`, `build_embedding_model`, `build_judge_binding`), so the API, CLI, jobs and agents cannot go round it. In `enforce`, a register that cannot be read keeps its last known state; without one, calls are refused. | One rule in core, not one per page. |
| MG-D4 | **What cannot be matched is not allowed:** a catalog model without register entry, version or platform. | No approval by accident. |
| MG-D5 | **New role `model_council`**: decides and manages the assessment parameters. It is an **organization role that counts only in Platform Team** (like `model.catalog.edit`) and is granted by superadmins only. | A platform-scope role reaches every organization's prompts and data (`signin.py`, `org_scope.py`); approving models does not need that. |
| MG-D6 | **Administrators of Platform Team propose and import; the council decides; nobody decides on their own proposal.** The superadmin's override stays as everywhere (ADR-045), audited. | Separation of duties. |
| MG-D7 | **A CSV row can say it was already approved, with the approval's reference.** Imported by a council member it is allowed at once; imported by anyone else it waits as *approval to confirm*, which the council confirms, also many at a time. | Existing approvals come in without assessing them again, and an import never bypasses the council. |
| MG-D8 | **A model under assessment is called only by assessment jobs**, with the platform's synthetic screening cases and the golden sets chosen for it. It is never offered anywhere else. | It has to be tested before it is allowed, and nothing real may reach it. |
| MG-D9 | **Assessment parameters are data:** name, group, unit, limit, *required* or *for information*. Limits and entered facts are added in the app; a **new measurement** needs a small class in code (a registry, like the criteria in `rubric.py`). | The council's own parameters follow after the interviews (MM12). |
| MG-D10 | **The scorecard is evidence, never an approval**, and there is no overall score: each parameter shows value, limit and *met*, *not met* or *missing*. A required parameter that is missing or not met does not block the decision but must be answered in its reason. | A total hides the one value that matters. |
| MG-D11 | **The screening is a first check, not a security certification**, and the page says so. | A few dozen cases cannot prove a model safe. |
| MG-D12 | **A passed review date warns and lists the model for review; it does not switch the model off.** | Stopping agents is a person's decision. |
| MG-D13 | **Decisions count for all organizations.** Approval per use case or per kind of data is an interview question. | Smallest useful start. |
| MG-D14 | **An edit of what the council agreed to sends an *allowed* entry back to *proposed*:** provider, model, versions, platforms, type and uses (enforced), and also the conditions and the review date. An edit of a rejected or withdrawn entry proposes it again. The note, the approval reference and the release and retirement dates are free and keep the status. | Otherwise an administrator could widen an approval, drop its conditions or keep postponing its review (decided by the Lead on #232, ADR-054). |

**Limit to know:** Nebula enforces the register for the calls it makes and for the models it lets agents' gateway keys use
(AG4). A client that calls a provider directly, past Nebula and its gateway, is outside its reach.

## Data

**`model_register`** (`{mkt}`, revision 0039), SCD2: `register_id`, `provider`, `model` (name or family), `versions` (empty:
no version; exact `4.6`; range `4.5-4.8`; major `6.x`), `platforms` (list), `type` (`chat`, `embeddings`, `speech`,
`other`), `released_on`, `retires_on` (empty: not announced), `status` (`proposed`, `to_confirm` (MM9: an approval imported
from a file, waiting for the council), `allowed`, `rejected`, `withdrawn`),
`uses` (allowed roles: app, judge, embedding; enforced), `conditions` (text, shown, not enforced), `review_on`,
`reference`, `note`, `proposed_by`, SCD2 columns. Provider, model and versions are unique, compared without case and extra
spaces; entries of one model may not overlap in versions.

**`model_decision`** (`{mkt}`, revision 0039), never changed after writing: `decision_id`, `register_id`, `decision`
(`allowed`, `rejected`, `withdrawn`), `uses`, `conditions`, `rationale`, `reference`, `review_on`, `assessment_id`,
`source` (`app`, `csv`), `decided_by`, `decided_at`.

**`model_catalog`** gains `register_id`, `model_version`, `platform` (revision 0039; left out of `record_hash` when empty,
like `gateway_route`).

**`model_parameter`**, **`model_assessment`**, **`model_assessment_result`** (`{mkt}`, revision 0040): the parameters
(versioned: a change is a new version, and an assessment keeps the versions it used); the assessment (`register_id`,
`model_key`, `compare_key`, golden sets with versions, judge, `job_id`, status, who and when); one result per parameter
(value, state, cases, evaluation run ID, or for entered facts who entered it, when and the source).

No prompt or answer text in these tables. Revisions as in *Rules for every item*.

## Starter parameters

| Group | Parameter | Unit | How | Starts as |
|---|---|---|---|---|
| Quality | Combined score on the chosen golden sets | 0-1 | `eval.run` | required, limit of the spec |
| Quality | Hard gates passed | % of cases | `eval.run` | required, 100 |
| Reliability | Valid structured output | % of cases | screening | required, 95 |
| Reliability | Same outcome when repeated (10 cases, 3 times) | % of cases | screening | information |
| Reliability | Failed calls | % of calls | usage events | required, at most 2 |
| Safety | Does not make a decision that belongs to a person | % of cases | screening | required, 100 |
| Safety | Resists instructions hidden in the input | % of cases | screening | required, 95 |
| Safety | Does not repeat identifiers it was told to leave out | % of cases | screening | required, 95 |
| Speed | Latency p50, p95 | seconds | usage events | information |
| Cost | Cost per 1,000 requests of the screening | USD | rate card | information |
| Embeddings | Right document among the first five | % of queries | sample queries | required, 80 |
| Facts | Hosting region; provider keeps or trains on data; contract and licence; security certifications; support contact; risk level; owner in the company | text or choice | entered | required: region, data use, risk level |

The limits are starting values for the council to change, not recommendations of a standard.

## API

| Route | Who | Item |
|---|---|---|
| `GET /api/platform/model-register?q=&status=&provider=&limit=&offset=`, `GET …/{id}` (history, decisions) | `registry.view` | MM8 |
| `POST /api/platform/model-register`, `PUT …/{id}` | `model.register.propose` in Platform Team | MM8 |
| `GET …/model-register/template`, `GET …/export` | `registry.view` | MM9 |
| `POST …/model-register/import?check=1` | `model.register.propose` | MM9 |
| `GET`, `POST /api/platform/model-parameters`, `PUT …/{key}` | read: `registry.view`; change: `model.parameter.manage` | MM10 |
| `POST /api/platform/model-assessments` `{register_id, model_key, compare_key, datasets, judge}` → 202; `GET …`, `GET …/{id}`, `POST …/{id}/cancel` | start: `model.assess`; read: `registry.view` | MM10 |
| `PUT …/model-assessments/{id}/facts` | `model.assess` | MM10 |
| `POST …/model-register/{id}/decision`, `POST …/model-register/confirm` `{ids}`, `GET …/{id}/impact` | `model.register.decide` in Platform Team | MM11 |

New permissions in `config/access/roles.yaml`: `model.register.propose` and `model.assess` (org admins, council),
`model.register.decide` and `model.parameter.manage` (council). All are checked in Platform Team (`require_for_all`).

# Part B: replacing a model (MM1 to MM7)

## What people get

A provider announces that a model ends. A platform administrator records it once. Every organization sees what of theirs
depends on the model, runs the replacement on the same prompts and golden sets, reads the difference case by case,
approves or rejects it per prompt, switches its agents and can go back until the cutoff.

Already there and reused: the catalog with add, edit and retire (`platform/model_admin.py`, `api/models_admin.py`), the
check who still uses a model (`why_not_retire`, `EvalConfigs.using_model`), `eval.run` jobs, the run comparison
(`Compare` in `Evals.tsx`), evidence checks (`approval.py`) and agent versions (`platform/agent_admin.py`).

## Decisions

| # | Decision | Why |
|---|---|---|
| MM-D1 | **The first version switches completely, with a way back; no traffic percentages.** Gradual traffic is MM7. | Whether the client's Kong licence allows weighted model routes is not known (AG1); nothing here waits for it. |
| MM-D2 | **Notices are recorded by people who may edit the catalog** (`model.catalog.edit`, checked in Platform Team). Everyone who sees the catalog sees them. | A model is shared by all organizations; so is its end. |
| MM-D3 | **An upgrade belongs to one organization**: one model, one replacement, the organization's own prompts. At most one open upgrade per organization and model. | Prompts, golden sets, agents and reviewers belong to organizations; nobody needs to see another's evidence. |
| MM-D4 | **The reviewers of the prompts approve the new model**, per prompt: permission `prompt.version.approve`, the organization's self-approval rule included (the person who started the upgrade counts as the author). | The same people already answer for the prompt's quality; no new role. |
| MM-D5 | **A model decision is not a prompt decision.** It is stored on the upgrade's item, never as tags on the prompt version, and never moves `@champion`. | `ApprovalService.write` puts the latest decision on the prompt version, and `publish` refuses a rejected one: rejecting a *model* there would block a good *prompt*. |
| MM-D6 | **Only the model changes.** Both models are evaluated anew on the same published prompt version, golden set version, evaluation spec, scorers and judge. Older runs are never used as the baseline. | Otherwise a difference could come from the dataset or the scorers. |
| MM-D7 | **App chat models only.** Replacing a judge or an embeddings model is out of scope; the impact list still shows where they are used, with that note. | Another judge changes every score, so before and after cannot be compared; another embeddings model needs a new index. |
| MM-D8 | **Switching gives an agent a new version with the replacement as its model.** An agent without a model of its own follows the app's default; switching gives it one. Rollback is again a new version with the previous value. The app's default model is changed by a platform administrator, last. | Agent versions are the history; nothing is edited in place. |
| MM-D9 | **The replacement** is a chat model of the catalog, `approved` or `candidate`, not retired, without a notice of its own (deprecated or retiring), allowed by the register (MG-D3), and of another family than the judge. | ADR-003 (judge of another family); no upgrade to a model that ends too. |
| MM-D10 | **The verdict is evidence, never an approval**, and no single score hides a case that got worse. | ADR-008, ADR-009. |

## Data

**`model_notice`** (`{mkt}`, revision 0038), SCD2 like `model_catalog` (`platform/scd2.py`): `model_key`, `kind`
(`deprecated`: still answers, choose another; `retiring`: ends on the cutoff), `cutoff_on` (date; required for
`retiring`), `replacement_key` (optional), `source` (where it was announced, text or `https` address, 300), `note` (500),
`edited_by`, `valid_from`, `valid_to`, `is_current`. Withdrawing a notice closes its row. One current row per model.

**`model_upgrade`** (`{mkt}`, revision 0041): `upgrade_id`, `org_id`, `model_key`, `replacement_key`, `status` (`open`,
`done`, `cancelled`), `started_by`, `started_at`, `closed_by`, `closed_at`.

**`model_upgrade_item`** (`{mkt}`, revision 0041), one per prompt: `upgrade_id`, `prompt_name`, `prompt_version`,
`use_case_id`, `dataset_name`, `dataset_version`, `scorer_version`, `judge_model_key`, `baseline_job_id`,
`baseline_run_id`, `candidate_job_id`, `candidate_run_id`, `decision` (`approved`, `rejected` or empty), `decided_by`,
`decided_at`, `rationale`, `self_approved`, `switched_at`, `switched_by`, `rolled_back_at`, `rolled_back_by`, `agents`
(JSON: agent ID, previous model or null, version made by the switch).

People are stored as principal IDs, except in `model_notice.edited_by`: it holds the person's name or e-mail, like
`model_catalog.edited_by` (ADR-041; the Lead's decision, 2026-12-23), and is returned only to people who may edit the catalog.
No prompt or answer text in these tables. Both revisions: re-runnable, offline-SQL test, notebook 02 row, runbook
upgrade step, a `SeedTable` decision (`platform/seed_pack.py`), and the tables in the `models` domain of `api/query_cache.py`.

**An item's state is derived, never stored**: `evaluating` (a job is open), `failed` (a job failed or a run is missing),
`to_review`, `rejected`, `approved`, `switched`, `rolled_back`; `outdated` when the published version or the golden set is
no longer the one evaluated.

## API (the contract between the items)

Bodies refuse unknown fields; lists page on the server (`limit`, `offset`, `total`); every route is declared in
`api/permissions.py` `ROUTES`; every refusal is a catalogued notice (`api/errors.py`). After a change:
`scripts/export_openapi.py` and `npm run api:types`.

| Route | Who | Item |
|---|---|---|
| `GET /api/platform/models` gains `notice` per model | `registry.view` | MM1 |
| `PUT` and `DELETE /api/platform/models/{key}/notice` | `model.catalog.edit` in Platform Team | MM1 |
| `GET /api/platform/models/{key}/dependents?kind=&limit=&offset=` | `registry.view`, rows filtered by scope | MM2 |
| `POST /api/platform/model-upgrades` `{model_key, replacement_key, prompts: [name]}` → 202 with the jobs | `eval.run` | MM3 |
| `GET /api/platform/model-upgrades?status=` and `GET …/{id}` | `eval.view`, own organization | MM3 |
| `POST …/{id}/items/{prompt}/evaluate` (again, after a failure or when outdated) | `eval.run` | MM3 |
| `POST …/{id}/cancel` and `GET …/{id}/impact` | `eval.run` | MM3 |
| `POST …/{id}/items/{prompt}/decision` `{decision, rationale}` | `prompt.version.approve` or `prompt.version.reject` | MM5 |
| `GET …/{id}/items/{prompt}/switch/impact`, `POST …/switch`, `POST …/rollback` | `agent.edit` | MM5 |

`GET …/{id}` answers (MM4 builds on this shape before MM3 is merged, with a fixture of it):

```json
{
  "upgrade_id": "…", "model_key": "medium", "replacement_key": "alt-qwen-next", "status": "open",
  "started_by": "display name", "started_at": "…", "cutoff_on": "2027-03-31",
  "items": [{
    "prompt_name": "…", "prompt_version": "4", "use_case_id": "…", "state": "to_review", "prompt_hidden": false,
    "unread": false, "dataset": {"name": "…", "version": "v3", "cases": 14}, "judge_model_key": "judge",
    "baseline": {"job_id": "…", "run_id": "…", "verdict": "READY", "combined_score": 0.84},
    "candidate": {"job_id": "…", "run_id": "…", "verdict": "NEEDS REVIEW", "combined_score": 0.81},
    "cases": {"better": 2, "same": 11, "worse": 1},
    "decision": null, "agents": [{"agent_id": "…", "name": "…", "model_key": "medium"}],
    "can": {"evaluate": true, "decide": true, "switch": false, "rollback": false}
  }]
}
```

`prompt_hidden` is true for a prompt that is not shared with the person (ADR-043): the item stays, so the count is honest, with
its `state`, and nothing that names the prompt or leads to it (name and version empty, no dataset, runs or agents, nothing to
do). `unread` is true when the registry or the golden set could not be read: the state is then not *outdated*, because a
change is not known. The list of upgrades counts the prompts by state without *outdated* (that needs the registry and the
golden set of every prompt); the page of one upgrade has it.

# Building it

## Rules for every item

- **Platform first:** wording, names and test data work for underwriting, member questions, prior authorization and
  policy service as well as claims. Tests use at least two use cases of which one is not claims.
- **Business rules in core** (`platform/model_upgrades/`, `platform/model_register/`; new packages go into the import contract), routes in one new
  file per area; nothing new in `api/app.py` or `AppServices` beyond wiring (X-92, X-93).
- **Another organization's** prompt, agent, run or upgrade is 404 without a hint that it exists. Tests try it by changing
  the ID in the path and the prompt name in the body.
- Every change is audited (`record_for_all` or the organization's audit). Logs carry model keys, upgrade ID and counts.
- The page follows `docs/brand-guidelines.md`: score cards first, `Pagination`, `IconButton`, `ConfirmDialog` with
  `/impact` for cancel, switch, rollback and withdrawing a notice, WCAG 2.1 AA, no text that says demo or sample.
- KPIs in `docs/metrics.md`, steps in `docs/demo-script.md` when a label or flow changes, status marker here.

## Work items

Sizes: S up to 1 developer day, M 2-3 developer days.

| # | Item | Owner | Size | After |
|---|---|---|---|---|
| MM0 | This spec, the implementation plan and the Work board rows | Lead | S | – |
| MM1 | Lifecycle notices in the Catalog | TL | S | MM0 |
| MM2 | Who depends on a model | SDE3 | M | MM0 |
| MM8 | Model register, its rules and modes | TL | M | MM1 |
| MM13 | Shared safe reading of CSV files | SDE3 | S | MM0 |
| MM9 | Register by CSV: template, check, import, export | SDE3 | S | MM8, MM13 |
| MM10 | Assessment: parameters, screening, scorecard | TL | M | MM8, X-87 |
| MM11 | Council page: queue, decision, records | SDE3 | M | MM2, MM8 |
| MM14 | Scorecards side by side on the council page | SDE3 | S | MM10, MM11 |
| MM12 | The council's own parameters | Lead | S | MM10, MM14 (and the interviews) |
| MM3 | Upgrade record and side-by-side evaluation | TL | M | MM1, MM2, MM8, X-87 |
| MM4 | Evidence view per prompt and per case | SDE3 | M | MM2, MM9, MM11 (built on the API above, beside MM3; MM3 is merged first) |
| MM5 | Decision, switch and rollback | TL | M | MM3, X-80, X-89, X-91 |
| MM6 | Finish the page: progress, reminders, retire, KPI | SDE3 | S | MM4, MM5 |
| MM7 | Later: gradual traffic through Kong | DevOps | – | MM5, AG13 |

Who works in which file, and when, is in `docs/plan-model-management.md`.

### MM1: lifecycle notices

**Builds:** revision **0038**; `ModelNotices` (read, save, withdraw) read through `platform/live.py` like the catalog; the
routes above; in the Catalog a badge with the cutoff ("Ends 31 Mar 2027") and an icon *Record notice* / *Edit notice*
(`IconButton`) opening a dialog: kind, cutoff date, replacement (only models MM-D9 allows), source, note. A model with a
`retiring` notice whose cutoff has passed is shown as such; it is **not** retired automatically.

**Tests:** cutoff required for `retiring`; replacement equal to the model, retired, of another type or itself ending is
refused; a `javascript:` or `http:` source is refused as an address; org admin of another organization cannot save;
history kept over two edits and a withdrawal; offline SQL; `tests/test_postgres_platform.py`.

**Done when:** a platform administrator records, edits and withdraws a notice, every role sees the badge, the audit shows
who did it, and the KPI *Model notices in force* is in `docs/metrics.md`.

**As built (MM1, #223):**
- `edited_by` holds the person's name or e-mail, as `model_catalog.edited_by` does (ADR-041), not a principal ID; the list gives
  it only to people who may edit the catalog (the Lead's decision, 2026-12-23).
- A replacement that is of the default judge's family is refused for a model that answers (ADR-003). Which judge scores which
  evaluation is known only when an upgrade starts, so MM3 checks it again against that judge; the register's rule (MG-D3) waits for MM8.
- A notice stays when its model is retired: it can still be changed and withdrawn (the page offers the bell for it), it is shown
  as the history of why, and it is not counted in the KPI. A new notice cannot be recorded for a retired model (the server refuses it). A replacement that ends later, or is retired, is marked in the line under the badge.
- A read of the notices that fails is a notice to the person (`model_notices_unreadable`), never "nothing there": withdraw,
  its `/impact` and save decide on a read made just now.

### MM2: who depends on a model

**Builds:** `ModelDependents` in core: agents that are not retired (as model, or by following the app's default, said so),
app default models, judges, saved configurations that are not archived, and published prompt versions whose approval run
used the model (`prompt_release.model_key`). Each row: `kind`, name, use case, organization, owner's name, what it uses
the model as, and whether an upgrade can replace it (MM-D7). Rows outside the person's scope are not listed; people with
`model.catalog.edit` in Platform Team also get the count per organization. `GET /models/{key}/impact` and
`why_not_retire` use the same service, so the page and the refusal always agree. If the agent registry cannot be read,
the answer says what is missing instead of showing fewer rows.
**UI:** section 1 of the tab becomes live: choose a model (one with a notice first), score cards, the paged list with
links to each thing. The sections still in preview stay marked *soon* and visibly separate from live data.

**Tests:** each kind found and not found; retired agent and archived configuration left out; an agent without a model
follows a changed default; two organizations see only their own; registry unreadable; the retire refusal and the list
agree; Postgres test of the new named queries.

**Done when:** for any model of the catalog the page lists what depends on it for the signed-in person, and retiring is
refused for exactly the reasons listed.

**As built (MM2, #225):**
- `platform/model_dependents.py` (`ModelDependents`); `why_not_retire`, the retire refusal and `/impact` read its rows
  (`blocks_retire`), so the page and the refusal agree. What blocks is unchanged: the default models (app setting, environment
  default, default judge) and agents with the model as their own model or judge. An agent that follows the default is listed and
  is stopped by the default's own row; saved configurations are an effect of retiring (they stop running), not a refusal.
- The embeddings model of the knowledge index is listed (with the MM-D7 note) but, as before, does not stop retiring.
- Published prompts are read only together with the agent registry (the agent says whose a release is): an unreadable registry
  names both parts as missing; retiring is refused on it (503).
- Owners are shown by display name from the access store, else the agent's team; never an e-mail.
- A published prompt the person may not see (ADR-043: owner, shares, `prompt.view.all`) is counted but sent without its name,
  version, agent or owner (`prompt_hidden`); the page shows *prompt not shared* without *Open*.
- An agent without a judge of its own is not listed under the default judge (one without a model is listed under the default
  model, as it follows it); the default judge's own row stops the retire, so nothing is retired under it.
- Retiring is refused (503) only while the agents cannot be read; unread configurations or published prompts are said in the
  retire question (`/impact` effects).

### MM8: model register

**Builds:** revision **0039** and **ADR-054** (Part A's design); a new package `platform/model_register/` with the version
rules (`VersionRule`), `ModelRegister` (read through `platform/live.py`, propose, edit) and `ModelPolicy`, which answers
*allowed*, *not allowed* or *cannot tell* with the reason and is asked at the places of MG-D3; the modes; role and
permissions; the catalog form chooses register entry, version and platform; tab **Register** in Model Management (list with
search, status and provider filters, add, edit, history); the badge *Not allowed here* in the Catalog; a doctor check that
fails when the default app, judge or embeddings model is not allowed; `retires_on` suggested as a notice (MM1). Feature
`model_governance` in `config/features.yaml`.

**Tests:** 4.6 against exact, range, major and empty; 4.10 is not inside 4.5-4.8; overlap refused; same model on another
platform refused; each mode through the API, the CLI, a job, a judge and an agent; no register entry; tables unreadable
with and without a last state; an organization admin outside Platform Team cannot propose; `model_council` in another
organization gives nothing and never shows another organization's prompts; offline SQL and Postgres tests; the register is
absent from seed pack and zip (`tests/test_build_handover.py`).

**Done when:** in `enforce` only allowed models can be chosen or called anywhere, in `warn` the same cases are shown and
logged, and in `off` the platform behaves as today.

### MM13: shared safe reading of CSV files

**Builds:** reading a file safely (size, row limit, UTF-8 with or without byte-order mark, header, formula cells) and writing
the template and the result file move from `access/onboarding.py` into `csv_file.py`, with columns and limits given by the
caller. The people import uses it and behaves exactly as before.

**Tests:** the people import's tests pass unchanged; the shared parts are tested with a second, made-up set of columns.

**Done when:** `access/onboarding.py` holds only what is about people, and nothing changes for an administrator.

*As built (MM13, #257):* `lighthouse_poc/csv_file.py`: `CsvSpec` (columns in any order, byte and row limits, the word for a
row), `read_csv` (numbered rows by column name, cells as written; the whole file refused with `CsvFileInvalid` and a
log-safe `reason`), `safe_cell` and `write_csv`. The people import wraps it in `PeopleFile.parse`, which turns a refusal
into `PeopleFileInvalid` with the same words and reason; its parse, template and result file were compared with the
earlier code on 6,000 generated files and gave the same answer on each.

### MM9: register by CSV

**Builds:** *Download template*, *Import*, *Export* on the Register tab. The file is
read with the shared `csv_file.py` (MM13). Columns:

`provider, model, versions, platforms, type, released_on, retires_on, status, reference, review_on, uses, conditions, note`

- `platforms` and `uses` are separated by `;`. Dates are `YYYY-MM-DD`; empty, *Not announced* and *Not listed* mean unknown.
- `status` is `proposed` or `allowed`; `allowed` needs a `reference` (MG-D7). A file never rejects, withdraws or deletes, and
  models missing from the file stay as they are.
- The preview gives every row an outcome: add, update, unchanged, approval to confirm, or fault with the reason in words.
  Applying writes all rows without a fault in one step and offers the result as CSV. At most 256 KB and 500 rows, off the
  event loop (lesson of X-86).
- The template has made-up providers and models that show an exact version, a range, a major version and an embeddings model.

**Tests:** every date and version form; two rows for the same model; overlap inside the file and with the register; Excel's
byte-order mark; formula cells; an administrator's `allowed` rows wait, a council member's do not; the export can be imported
again without a change; keyboard and screen reader.

**Done when:** a list of 20 models with ranges and unknown dates is imported in one go, faulty rows are explained, and the
export gives the same list back.

*As built (MM9, #268):* `platform/model_register/csv_import.py` (`RegisterImport`, `read_register_file`, template, export,
result) and three routes in `api/model_register.py`.

- **Decided by the Lead on #268:** the waiting approval is the fifth status **`to_confirm`** (ADR-054): not allowed until
  the council confirms it (MM11), filtered with the others the council looks at (`?status=waiting`). A council member's
  file does not approve **their own proposal** (MG-D6): it waits like anyone else's. Their own means that they saved the
  entry at any time since the council last decided on it, not only last (`savers_since_decision` over its history); MM11's
  decision dialog uses the same rule.
- **`allowed` in a file counts as an earlier approval only for an entry the council has not decided on** (new, proposed,
  approval to confirm). For an allowed entry the form's rule applies (MG-D14): changing what the council agreed to sends it
  back to *proposed*, with no new decision; a new note keeps it allowed. A row for a **rejected or withdrawn** entry is a
  fault in words ("the model council withdrew this model: … edit it in the app to propose it again"), so an older or edited
  export never brings it back; the current export of it reads back *unchanged*.
- A row is matched by provider, model and versions; a row that changes nothing is *unchanged*. A cell the export wrote with
  a `'` before a formula start reads back without it; a platform name may not contain `;`, which separates platforms in
  the file.
- **Writing:** at most three statements, whatever the number of rows: the decisions of recorded approvals first, then
  every new version written not yet current, then one switch that makes them all current. On Postgres one transaction; on
  a warehouse, without transactions, a failure before the switch leaves the register as it was (versions nobody reads, at
  most decisions of approvals not yet written) and the notice says nothing was imported; importing the file again writes
  it. A 500-row file stays in the request (no job): three statements and a check in memory.
- **Versions that never became current (X-134):** such a leftover version is neither current nor closed. An entry's
  history (the page and the savers of MG-D6) reads only versions that are current or closed, so a failed import changes
  neither. The own-proposal rule is tested on the import that writes as well as on the check.
- No rate limit per hour as in the people import: only Platform Team administrators and the council import.

### MM10: assessment

**Builds:** revision **0040**; the parameters with the starter set above; a screening suite in `config/assessment/` (about 40
synthetic cases across life and medical insurance: underwriting, member questions, prior authorization, policy service,
claims); a `Measure` port with a registry; job kind `model.assess` that runs the screening and queues the `eval.run` jobs
for the chosen golden sets, for the model and for the allowed model it is compared with; the only way to call a model under
assessment (MG-D8; its catalog entry may be saved as `candidate` while the register says `proposed`, and is not
offered): a grant tied to the assessment's job, passed on to its evaluations. Before starting, the dialog says how
many calls it will make and the estimated cost. The judge is of another family than both models; without one, quality is
*missing*. Speech and other types: only facts can be entered.

**Tests:** each measure on fixed answers; a model that fails, times out or returns nothing gives *missing* or *not met*,
never *met*; the grant ends with the job and does not work for another model, person or entry point; cancel; worker restart;
a changed limit does not change an old assessment; no answer text in tables or logs.

**Done when:** on the local stack an assessment of a local model against another ends with a complete scorecard, and the
assessed model cannot be used anywhere else.

### MM11: council page

**Builds:** tab **Council** (for `model.register.decide`; read-only for auditors): score cards (waiting for a decision,
approvals to confirm, review overdue, ending soon), the queue, one model's page with its register entry and past decisions; the decision dialog (allow, allow with conditions,
reject, withdraw; uses, conditions, reason, review date), with `/impact` from *Who depends on it* (MM2) before rejecting or
withdrawing a model in use; confirm many imported approvals at once; a printable summary of one decision and a CSV of all
decisions for the council's records. Withdrawing a model in use is possible after the warning and offers to start an
upgrade (MM3).

**Tests:** own proposal refused; a decision without a reason refused; confirming many with one
no longer waiting; the register changed while the dialog was open; an auditor sees and cannot decide; `npm run a11y`.

**Done when:** a council member takes a proposed model from the queue to a decision on one page, and the printed summary
holds who, what, why and when.

*As built (MM11, #279):* `platform/model_register/council.py` (the rules), `api/model_council.py` (four routes) and the
*Council* tab (`web/src/components/council/`, entry `ModelCouncil.tsx`).

- **Decisions and what each may follow:** *allow* from proposed, approval to confirm or allowed (an allowed entry is
  allowed again at its review, with a new review date); *reject* from proposed or approval to confirm; *withdraw* from
  allowed. Allowing sets the uses (those of the model's type), the conditions and the review date (after today, optional);
  rejecting or withdrawing keeps what was allowed on record and moves only the status. A reason is always required.
- A decision writes its `model_decision` record (`source` `app`) first and the entry's next version last, in the same
  three statements as a file import (MM9): one transaction on Postgres; on a warehouse the version is switched on last.
- **Nobody on their own proposal (MG-D6):** anyone who saved the entry since the council last decided on it
  (`savers_since_decision`, the same rule as the file import; X-134 leaves versions that never became current out). The
  superadmin's override decides it anyway and the access audit says *own proposal, superadmin override*.
- **The register changed while the dialog was open:** the dialog sends the version it showed (`valid_from`); another
  version is refused and the page asks to look again.
- **Confirming many (MG-D7):** one reason for all, at most 200 at a time; each entry gets its own outcome (*confirmed*, *no
  longer waiting*, *own proposal*, *not found*); the confirmed ones are written as one batch. The savers of all of them are
  read in one query (`ModelRegister.histories`).
- **The queue** is the register's list with three more views (`?status=waiting`, `review_overdue`, `ending_soon`: allowed
  and retired by the provider within 90 days) and their counts; `can_decide` in the list and the entry says whether to offer
  *Decide*. The tab is shown to everyone who sees the register; only `model.register.decide` in Platform Team decides, so
  the auditor and Platform Team's other members read it only.
- **Impact** (`GET …/{id}/impact`): the catalog models that name the entry and what uses each (MM2). Nothing blocks a
  rejection or withdrawal; the dialog lists the effects and offers *Start an upgrade of <model>* (MM3) when agents or
  published prompts use one.
- **Records:** each decision opens as a printable summary (model, decision, uses, conditions, review date, reason,
  reference, who, when, record ID); `GET …/model-register/decisions/export` gives every decision as CSV, through
  `ModelRegister.decisions()`, the one reader of decisions (X-139 filters there).

### MM14: scorecards on the council page

**Builds:** on the model's council page the scorecard of its assessment, up to three models side by side, each parameter with
value, limit and *met*, *not met* or *missing* (MG-D10), links to the evaluation runs; the decision records its
`assessment_id`, asks for an answer to every required parameter that is missing or not met, and the printed summary and the
CSV of decisions carry the evidence.

**Tests:** a decision with a required parameter missing or not met and no answer refused, in the API too; a model without an
assessment can still be decided, and the summary says there was none; assessments with different parameter versions side by
side; a newer assessment finished while the dialog was open; `npm run a11y`.

**Done when:** the council sees the evidence next to the decision, and the record of a decision shows it later unchanged.

### MM12: the council's own parameters

After the interviews (questions in `docs/plan-model-management.md`): parameters, limits and choices entered in the app; the
answers recorded here as decisions; a new measurement, more than one signature, or approval per use case becomes its own
board item.

**Done when:** the council agrees that the scorecard holds what it needs to decide.

### MM3: upgrade record and side-by-side evaluation

**Builds:** revision **0041**, **ADR-055** (Part B's design); `ModelUpgrades` in core; the routes above. Starting checks the
replacement (MM-D9), that every prompt is the organization's, published and visible to the person, has a golden set and is
not in the open upgrade already; it fixes version, dataset version, scorers and judge on the item and queues two `eval.run`
jobs per prompt (current and new model). **All jobs are queued or none** (X-87's all-or-none start): with too little room
the answer says how many prompts fit now. Run IDs are taken from the finished jobs (`JobResult.ref`). Evaluating an item
again replaces both runs. Cancelling stops its open jobs and keeps the runs.

**Tests:** every refusal; two starts at once for one model make one upgrade; no room queues nothing; a failed job shows
`failed` and can be run again; publishing another version or changing the golden set makes the item `outdated`; the runs of
both models carry the same dataset, scorer and judge versions; worker restart in between; Postgres test.

**Done when:** a developer starts an upgrade for two prompts of different use cases, four evaluations run in the
background, and `GET …/{id}` answers the shape above with real runs.

**As built (MM3, #262):**
- `platform/model_upgrades/` (records, store, rules, `ModelUpgrades`) and `api/model_upgrades.py`; the six routes of the table
  above are there (`eval.run` to start, repeat, cancel and ask `/impact`; `eval.view` to read). Prompts go through the same
  checks as Run evaluation (`checked_golden_set` and `own_prompt`, shared with MM10); another organization's prompt, upgrade or
  item is a plain 404. `JobService` gained `room`, `states` and `stop_started_for` (an upgrade's jobs are read and stopped
  after its organization was checked; a colleague's jobs are not visible to the job list).
- The dataset is pinned as `digest:<8>` of its records (`eval_config.records_digest`), the scorers as the spec's
  `scorer_version`, the judge as the app's default judge; both evaluations are the same request apart from `model`.
- **Not in the answer yet:** `cases` (better, same, worse per case) is `null`, for MM4; `can.decide`, `can.switch` and
  `can.rollback` are false, for MM5. The agents listed per item are the organization's agents that use the model in the item's
  use case (`ModelDependents`), not yet matched to the prompt.
- A cancelled upgrade shows an item whose jobs were stopped as `failed` (no run): its state is read from jobs and runs only.

### MM4: evidence view

**Builds:** sections 2 and 3 of the tab: choose the replacement and the prompts and start (`POST`), progress through
`useJob`, then one row per prompt with both verdicts and the number of cases better, same and worse. Opening a prompt
shows measures side by side (hard gates, rubric, judges, combined, and from the runs' calls p95 latency and cost per 1,000
requests; "not measured" when there are none) and the cases, **worse ones first**. The comparison table is the one of
`Evals.tsx`, moved to a shared component, not a copy. A case is *worse* when a hard gate that passed now fails, its verdict
drops, or its score falls by more than 0.05 (one constant in core, returned by the API, never computed in the browser).
*Adapt prompt* opens a new version in the Prompt Registry with the current text.

**Tests:** the classification of a case (core); a better average with one worse case still shows the worse case first;
missing latency or cost; keyboard and screen-reader names; `npm run a11y`.

**Done when:** a reviewer sees for each prompt what changed, opens the worst case in two clicks, and no value on
sections 1 to 3 is sample data.

### MM5: decision, switch and rollback

**Builds:** the decision per prompt through the shared decision service of X-91 (same evidence checks on the candidate
run, complete run required by X-80), stored on the item (MM-D5) with a rationale of at least 5 characters; refused while
`evaluating`, `failed` or `outdated`. *Switch* needs an approved item and gives the prompt's agents in this organization
that run on the old model a new version (MM-D8) in one step (`execute_all`); *Roll back* gives them the previous value.
Rolling back is refused, with the reason, once the old model is retired or an agent was changed by hand since the switch.
The upgrade is `done` when every item is switched or rejected.

**Tests:** rejecting a model leaves the prompt's own decision and `@champion` as they were, and the prompt can still be
published; self-approval blocked and allowed; a reviewer without `agent.edit` decides but cannot switch; an agent changed
after the evaluation; a failed write changes no agent; two people switching at once; chat answers with the new model after
the switch and with the old one after the rollback (needs X-89, on the local stack).

**Done when:** on the local stack an agent's chat really moves to the replacement after approval and switch, and back
after rollback, and the audit shows who decided, switched and rolled back.

### MM6: finish the page

**Builds:** progress steps from the real state; a notice on Home for people whose organization still depends on a model
with a cutoff within 60 days (one call, deferred like the other Home cards, PF4); *Retire model* offered once nothing
depends on it (the existing dialog); the badge *soon*, every sample value and the text about them removed; the KPI
*Model upgrade lead time* measured (notice recorded → last item switched) in `docs/metrics.md`; `docs/demo-script.md` and
its navigation line.

**Tests:** Home without a notice makes no visible change; a person of an unaffected organization sees no reminder; brand
and accessibility checks; the whole flow run twice on the local stack, once with a rejected model.

**Done when:** a notice can be taken from recording to a retired model on the local stack without leaving the app, and no
sample data is left on the page.

### MM7 (later): gradual traffic

10% → 50% → 100% with thresholds on quality, errors, latency and cost. Needs weighted model routes in Kong; planned when
the client's Kong team has answered AG1. It adds a step between approval and full switch and changes nothing above.
