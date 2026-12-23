# Spec: Model upgrades: notice, impact, evidence, switch, way back (MM)

**Status:** planned 2026-12-23 (product owner: the Lead). Makes the preview *Model Management → Upgrade readiness*
(X-4, sample data) real. Builds on ADR-041 (models edited in the Catalog), ADR-009 (evidence-bound approval), ADR-037
(retire, `/impact`) and the background jobs (`docs/spec-async-jobs.md`). Items, owners and order are under *Work items*;
their rows are on the Work board. Shared numbers claimed here: **revision 0038** (MM1), **revision 0039** and
**ADR-054** (MM3). No coupling-map version: every change stays in our own tables, named queries and existing ports. An
item that finds it needs one claims it on its row.

## How to pick up an item (for the TL, the SDE3 and their assistant)

1. `git switch dev && git pull`, then `python3 scripts/setup_local.py`. Read your row on the Work board and the newest
   Progress log entries; `gh pr list --base dev` for open work.
2. Tell your assistant: *"Implement MM<n> from `docs/spec-model-upgrade.md`"*. A question this file does not answer goes
   to the Lead, and the answer is added here in the same pull request.
3. Branch `feat/mm<n>-<slug>` from `dev`, draft pull request at the first push (`docs/rules/team-workflow.md`).
4. Local stack only. Nothing on Databricks without the Lead's OK.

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
| MM-D9 | **The replacement** is a chat model of the catalog, `approved` or `candidate`, not retired, without a retirement notice of its own, allowed in this environment (MM-D11), and of another family than the judge. | ADR-003 (judge of another family); no upgrade to a model that ends too. |
| MM-D11 | **An environment can allow only certain models** (MM8): provider, family with versions, and the platform that runs them (for example AWS Bedrock, Azure, Databricks). It applies to app models, judges and embeddings. No list means no limit (local development). The list is the environment's own configuration, never in the repository. | A company approves models and providers centrally; the platform must not offer, evaluate or switch to another one. |
| MM-D10 | **The verdict is evidence, never an approval**, and no single score hides a case that got worse. | ADR-008, ADR-009. |

## Data

**`model_notice`** (`{mkt}`, revision 0038), SCD2 like `model_catalog` (`platform/scd2.py`): `model_key`, `kind`
(`deprecated`: still answers, choose another; `retiring`: ends on the cutoff), `cutoff_on` (date; required for
`retiring`), `replacement_key` (optional), `source` (where it was announced, text or `https` address, 300), `note` (500),
`edited_by`, `valid_from`, `valid_to`, `is_current`. Withdrawing a notice closes its row. One current row per model.

**`model_upgrade`** (`{mkt}`, revision 0039): `upgrade_id`, `org_id`, `model_key`, `replacement_key`, `status` (`open`,
`done`, `cancelled`), `started_by`, `started_at`, `closed_by`, `closed_at`.

**`model_upgrade_item`** (`{mkt}`, revision 0039), one per prompt: `upgrade_id`, `prompt_name`, `prompt_version`,
`use_case_id`, `dataset_name`, `dataset_version`, `scorer_version`, `judge_model_key`, `baseline_job_id`,
`baseline_run_id`, `candidate_job_id`, `candidate_run_id`, `decision` (`approved`, `rejected` or empty), `decided_by`,
`decided_at`, `rationale`, `self_approved`, `switched_at`, `switched_by`, `rolled_back_at`, `rolled_back_by`, `agents`
(JSON: agent ID, previous model or null, version made by the switch).

People are stored as principal IDs. No prompt or answer text in these tables. Both revisions: re-runnable, offline-SQL
test, notebook 02 row, runbook upgrade step, a `SeedTable` decision (`platform/seed_pack.py`), and the tables in the
`models` domain of `api/query_cache.py`.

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
    "prompt_name": "…", "prompt_version": "4", "use_case_id": "…", "state": "to_review",
    "dataset": {"name": "…", "version": "v3", "cases": 14}, "judge_model_key": "judge",
    "baseline": {"job_id": "…", "run_id": "…", "verdict": "READY", "combined_score": 0.84},
    "candidate": {"job_id": "…", "run_id": "…", "verdict": "NEEDS REVIEW", "combined_score": 0.81},
    "cases": {"better": 2, "same": 11, "worse": 1},
    "decision": null, "agents": [{"agent_id": "…", "name": "…", "model_key": "medium"}],
    "can": {"evaluate": true, "decide": true, "switch": false, "rollback": false}
  }]
}
```

## Rules for every item

- **Platform first:** wording, names and test data work for underwriting, member questions, prior authorization and
  policy service as well as claims. Tests use at least two use cases of which one is not claims.
- **Business rules in core** (`platform/model_upgrades/`, new package: add it to the import contract), routes in one new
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
| MM0 | This spec and the Work board rows | Lead | S | – |
| MM1 | Lifecycle notices in the Catalog | TL | S | MM0 |
| MM2 | Who depends on a model | SDE3 | M | MM0 |
| MM8 | Allowed models per environment | TL | S | MM1 |
| MM3 | Upgrade record and side-by-side evaluation | TL | M | MM1, MM2, MM8, X-87 |
| MM4 | Evidence view per prompt and per case | SDE3 | M | MM2 (built on the API above; merged after MM3) |
| MM5 | Decision, switch and rollback | TL | M | MM3, X-80, X-89, X-91 |
| MM6 | Finish the page: progress, reminders, retire, KPI | SDE3 | S | MM4, MM5 |
| MM7 | Later: gradual traffic through Kong | not assigned | – | MM5, AG1 |

MM1 and MM2 run at the same time, then MM8, then MM3 and MM4. Files: the TL works in the Catalog (`PlatformPages.tsx`, new
`ModelNotice.tsx`), the SDE3 in `ModelUpgrade.tsx` and its parts, so the two do not edit the same component.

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

### MM8: allowed models per environment

**Builds:** a list `models.allowed` in the environment's configuration (`config/environments/<env>.local.yaml`, git-ignored;
the template and the local example show made-up entries): `provider`, `family`, `versions` (exact, a range such as
`4.5-4.8`, or a major version such as `6.x`), `platforms`, `released_on`, `retires_on` (empty: not announced). The catalog
entry says which platform runs it. `AllowedModels` in core answers *allowed*, *not allowed* or *cannot tell* with the
reason; *cannot tell* (no version or platform on the entry) counts as not allowed. With a list in force:
- saving a model as `approved` or `candidate`, and choosing a default, judge, embeddings model or replacement, is refused
  when it is not allowed; such models are not offered for chat, the Playground, agents and evaluations, nor accepted by
  the API, the CLI or a job;
- the Catalog shows *Not allowed here* with the reason, and *Who depends on it* (MM2) works for them, so they can be
  replaced; the setup doctor fails when the app's default, judge or embeddings model is not allowed;
- a `retires_on` in the list is suggested as a notice (MM1), never recorded by itself.

A model the platform has no use for (its type is neither chat nor embeddings, such as speech) may be on the list but
cannot be added to the catalog.

**Tests:** exact version, range and major version (4.10 is not inside 4.5-4.8); same family on a platform that is not
allowed; no list; an entry without a version; a model that is not allowed called through the API, CLI and a job; the
doctor; the list never appears in logs, the seed pack or the hand-over zip (`tests/test_build_handover.py`).

**Done when:** with a list in the local environment, only listed models can be saved for use, chosen or called, and
removing the list restores today's behaviour.

### MM3: upgrade record and side-by-side evaluation

**Builds:** revision **0039**, **ADR-054** (this design); `ModelUpgrades` in core; the routes above. Starting checks the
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
