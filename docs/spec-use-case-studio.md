# Spec: Use cases as experiments, declarative scorers, golden datasets and the Use case studio (US)

**Status:** proposed 2026-12-15 (product lead: the Lead). Brainstormed with the Lead on 2026-12-15.
Narrows and replaces roadmap items **R2** (use cases created in the app), **R3** (scorer library) and
**R11** (AI-assisted authoring studio). It takes the dataset parts of **R7** (upload) and **R12**
(published formats) that the studio needs.

Items, owners and order are under *Work items*; their rows are on the Work board in `docs/ledger.md`.
Shared numbers claimed here:
- **ADR-030** (US0)
- **Alembic revisions 0012** (US2), **0013** (US3) and **0014** (US5)
- **coupling map 1.10.0** (US3: the scorer file store reaches S3 and Unity Catalog volumes)

## Why

Developers can evaluate a prompt today only after they have learned our formats: the evaluation spec
YAML (`config/evals/`), the rubric criterion types, the judge guidelines and the golden JSONL. Those
files live in git, so a new use case needs a pull request. Every evaluation also runs every scorer
the spec lists.

The Lead wants three things:
- a use case to be what an MLflow experiment already is, and nothing more;
- developers to build their own scorers and golden datasets with an AI guide that explains what it
  sets up;
- evaluations to run only the dataset and scorers the developer chose.

## Decisions (brainstorm 2026-12-15)

| # | Decision | Chosen | Not chosen, and why |
|---|---|---|---|
| US-D1 | What a use case is | **A use case is an MLflow experiment** (one to one). The Use cases page lists the experiments of the workspace. The `use_case` table only adds what MLflow does not hold: organization, owner, label, the input variables and output fields, and the settings of the built-in gates. | A separate use-case object next to the experiment would mean two lists to keep in step. |
| US-D2 | Experiments not created through the platform | **Shown only to superadmins and AgenticPlatform org admins** (Lead). They can label one and assign it to an organization, or leave it as it is. Unassigned experiments belong to AgenticPlatform, the org that holds everything that exists (ADR-028). An assigned experiment becomes a managed use case of that org. | Showing them to everyone would leak other teams' work across organizations. |
| US-D3 | Scorer tiers | **Built-in hard gates are code** in the repository (valid JSON object, required fields, the non-decision boundary, safety). Every organization gets them, and a use case can set their settings (for example the required field list) but cannot remove a mandatory gate. **Everything else is a custom scorer**: a declarative file. | Gates as files would let a use-case owner delete the rules that keep the assistant non-decisional. |
| US-D4 | What a custom scorer may contain | **Declarative only in this phase** (Lead): rubric criteria from our criterion types, and LLM judges (guidelines or an instruction template). **Nobody uploads Python.** | Python code scorers come in the **next phase**, written by the studio agent from the user's description, never uploaded. They will run only after review approval and only inside evaluation jobs (US12). |
| US-D5 | Where scorer files live | **A file store behind a new port** (`ScorerStore`), chosen by the profile: a local folder, S3, or a Unity Catalog volume. Files are outside git and outside the wheel or bundle, and immutable once written. Their references (path, version, sha256, owner, org, review status) are in platform tables (`scorer`, `scorer_version`). | Git would make every scorer change a pull request. Storing scorers only in MLflow would base a data feature on a vendor-only capability (ADR-021). |
| US-D6 | How MLflow sees scorers | Every approved scorer version is **also registered in its use case's experiment** (`Scorer.register`, versioned by MLflow), so the MLflow engine and UI can run and show it. Our tables stay the source of truth; the MLflow registration is a mirror and can be rebuilt from them. | MLflow as the source of truth: see US-D5. |
| US-D7 | Scorer review | **A scorer version needs approval before an evaluation may use it**, the same way a prompt version does (Lead). The organization's `self_approval` setting applies (ADR-029). AI-drafted versions stay labelled as AI-drafted until a person edits or accepts them, and are never approved automatically. | Unreviewed scorers would make an evaluation verdict evidence of nothing. |
| US-D8 | Dataset versions | **The first save is v1; every later change makes the next version**, by hand or through the studio. This uses the version store of revisions 0007/0008 (change log and snapshots). MLflow holds the current records for its UI. | As far as we know, MLflow evaluation datasets can be edited but carry no version numbers, so we keep the versions. US1 confirms this. |
| US-D9 | What an evaluation runs | **A saved evaluation configuration per use case:** one dataset version, chosen scorer versions, prompts and models. The built-in gates are always added. A run uses only that selection and records every version it used. Today's `config/evals/*.yaml` stays as an import and seed format. | Running every scorer and dataset in the workspace (Lead: not wanted). |
| US-D10 | The studio | **The studio is an agent built on the platform:** its own prompts in the prompt registry (reviewed and published like any prompt), its own golden set and evaluation configuration, model calls through the gateway with usage tags. Every draft is checked against the format schema before it can be saved; on a failed check the errors go back to the model for a fix, and the simple starter examples are the fallback. | A hard-coded wizard could not be evaluated and improved like the use cases it serves. |
| US-D11 | How the studio starts | **With one simple rubric criterion and one simple LLM judge**, each explained, so the developer knows what is being set up. Then the developer guides the studio: the studio proposes, and the developer can change or reject every part. | Starting from a blank chat leaves the developer guessing what a scorer is. |
| US-D12 | Studio model | **Locally `claims-medium` (Qwen 3.5 9B through Kong)** during development (Lead). When every component is built, a **limited finalisation run** uses Databricks models from the Lead's personal Free Edition account for better drafts (US10). Each such run needs the Lead's OK and is kept small. | Hosted models during development would spend the Free Edition allowance and break the "develop locally" rule. |
| US-D13 | Agent Registry | **Later.** The Agent Registry work in progress belongs to another developer; when it is complete, the studio is registered as a demo agent that uses this platform's capabilities (US11). | Building it now would overlap that work. |

## Concepts

```
Workspace (MLflow)
 └─ Experiment ─── = use case (managed: has a use_case row with org, owner, label; unmanaged: AgenticPlatform, admins only)
     ├─ Prompts (MLflow prompt registry, versions, review and publish: unchanged)
     ├─ Datasets (golden sets: our versions v1, v2, …; current copy in MLflow)
     ├─ Scorers
     │   ├─ built-in hard gates (code; settings per use case)
     │   └─ custom: rubric criteria and LLM judges (files in the ScorerStore; versions; review)
     ├─ Evaluation configurations (dataset version + scorer versions + prompts + models)
     └─ Runs (MLflow evaluation runs; pin every version used)
```

## Scorer format v1

One file per scorer version: YAML, schema `lighthouse.scorer/v1`. The JSON Schema is published under
`config/schemas/` and shown on a Formats page in the Developer guide.

```yaml
format: lighthouse.scorer/v1
name: reply_no_amount
kind: rubric                      # rubric | judge
description: The reply never states a benefit amount.
criterion:                        # one of the rubric criterion types in rubric.py
  type: regex_absent
  field: reply_draft
  pattern: '(\$\s?\d|\b\d[\d,.]*\s?(dollars|usd|cad)\b)'
weight: 2
```

```yaml
format: lighthouse.scorer/v1
name: reply_is_polite_and_plain
kind: judge
description: The reply is polite, plain language and asks only for the missing items.
judge:
  type: guidelines                # guidelines | instructions (a template over {{ inputs }}, {{ outputs }}, {{ expectations }})
  guidelines:
    - The reply_draft is polite and in plain language.
    - The reply_draft asks only for the items listed in missing_information.
weight: 1
```

- The compiler turns a file into an MLflow scorer: rubric files into our rubric engine, judges into
  MLflow guideline judges or `make_judge`.
- The scoring rules of today's specs (rubric and judge weights, pass threshold) move into the
  evaluation configuration.
- Files are stored at `<root>/<org_id>/<use case>/scorers/<name>/v<N>.yaml` and are never overwritten.

## Data (platform tables, dialect-aware migrations)

| Revision | Table | Change |
|---|---|---|
| 0012 (US2) | `use_case` | Add `experiment_id`, `managed`, `label`, `variables` (JSON), `output_fields` (JSON) and `gate_settings` (JSON). Existing rows are matched to their experiment by name in the same revision. |
| 0013 (US3) | `scorer`, `scorer_version` | `scorer`: id, org, use case, name, kind, owner. `scorer_version`: version, `storage_uri`, sha256, format version, status (`draft`, `approved`, `rejected`, `retired`), author, `ai_drafted`, the MLflow scorer name and version, the decision (`decided_by`, `decided_at`, `self_approved`) and the change note. |
| 0014 (US5) | `eval_config`; `eval_run` | `eval_config`: id, org, use case, name, dataset name and version, scorer versions (JSON), prompt refs, model keys, scoring weights and threshold. `eval_run` gains `config_id` and the scorer versions used. |

Datasets reuse 0007/0008. Every new table is org-scoped (`org_id`, `org_scope.claim`), gets a
`SeedTable` entry, and appears in the hand-over seed pack only when it holds demo state.

## Permissions (into `config/access/roles.yaml`; exact names in US2 and US4)

- `usecase.experiment.assign`: label and assign unmanaged experiments. Superadmin, and org admin of
  AgenticPlatform only (checked against the AgenticPlatform org).
- `scorer.create`, `scorer.edit` (exists), `scorer.version.approve`, `scorer.version.reject`:
  developers and org admins, the same way as the prompt permissions. Viewers stay read-only.
- `studio.use`: developers and org admins.
- Every new route goes into `api/permissions.py` `ROUTES`.

## Work items

Every item is local only, like the access-control work. The Databricks steps (US10, and every Free
Edition call) need the Lead's OK.

| Item | What | Depends on | Owner | Notes |
|---|---|---|---|---|
| US0 | This plan: spec, ADR-030, board rows | – | Lead | ADR-030 |
| US1 | Spike: on local MLflow 3.18, register a rubric and a judge scorer, list their versions, run them from `mlflow.genai.evaluate`; check evaluation datasets on the open-source server (versions, records). From the documentation only (no workspace calls): the same on Databricks. Findings recorded in this spec. | US0 | Lead | No code kept except tests that pin the findings |
| US2 | Use case = experiment: experiments index, Use cases page lists experiments; unmanaged ones for superadmins and AgenticPlatform org admins with label and assign; `use_case` columns | US1 | Lead | Revision 0012 |
| US3 | `ScorerStore` port (local folder, S3, Unity Catalog volume), `scorer` and `scorer_version` tables, profile setting, `docs/required-config.md` | US1 | Lead | Revision 0013, coupling map 1.10.0 |
| US4 | Scorer format v1 (JSON Schema, compiler to MLflow scorers), built-in gate library, register approved versions in the experiment, scorer review (approve, reject, self-approval, AI-drafted label), Scorers tab on the use case, permissions | US2, US3 | Lead | |
| US5 | Evaluation configurations: saved selection, `lighthouse eval --config`, UI to create one and run it, runs pin every version | US4 | Lead | Revision 0014 |
| US6 | Datasets: upload a sample (JSONL, CSV), review and pick records, save v1, later changes make v2 and onward (reuse 0007/0008) | US2 | Lead | |
| US7 | Studio agent core: `agents/use_case_studio/`, its prompts registered and reviewed, tracked model calls, schema check and repair loop, starter rubric and judge with explanations, scorer drafting guided by the developer, its own golden set and evaluation configuration | US4 | Lead | `claims-medium` locally |
| US8 | Studio golden-data drafting: proposes golden records and edge cases from the uploaded sample (decision requests, prompt injection, out of scope, identifiers, unclear input); the developer reviews and picks them | US6, US7 | Lead | |
| US9 | Studio UI: chat beside a live preview of the draft; accept, edit or reject each part; demo scripts updated | US7, US8 | Lead | `npm run build`, browser check |
| US10 | Finalisation run: studio drafts with Databricks models from the Lead's personal Free Edition account, compared with the local drafts; kept small | US1-US9 | Lead | **Lead's OK for each run**; nothing else started there |
| US11 | Register the studio in the Agent Registry as a demo agent | US9 and the Agent Registry work in progress | Lead | blocked until that work is complete |
| US12 | Next phase: Python code scorers written by the studio from the user's description (never uploaded), approved before use, run only inside evaluation jobs | US10 | – | Not this cycle |

## Out of scope (this cycle)

- Uploading Python scorers; the studio writing Python (US12, next phase).
- Excel import, generating cases from production traces (R7).
- Promotion of use cases, scorers and datasets between environments (R9, R10).
- Any run on Databricks before US10.

## Open questions (answered in the item that needs them)

- Which built-in gates are mandatory for every use case, and which only when the use case declares a
  decision field (US4). Proposal: valid JSON object and safety always; required fields and the
  non-decision boundary from the use case's output fields.
- Whether open-source MLflow 3.18 keeps evaluation datasets on the local server (US1). If it does not,
  the local profile keeps datasets only in our tables.
