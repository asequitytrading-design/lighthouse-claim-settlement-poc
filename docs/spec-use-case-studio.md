# Spec: Use cases as experiments, declarative scorers, golden datasets and the Use case studio (US)

**Status:** **US0-US11 done** (#66-#82); US12 later (checked 2026-12-20, X-60). Originally proposed 2026-12-15 (product lead: the Lead); US1 findings recorded 2026-12-15. Brainstormed with the Lead on 2026-12-15.
Narrows and replaces roadmap items **R2** (use cases created in the app), **R3** (scorer library) and
**R11** (AI-assisted authoring studio). It takes the dataset parts of **R7** (upload) and **R12**
(published formats) that the studio needs.

Items, owners and order are under *Work items*; their rows are on the Work board in `docs/ledger.md`.
Shared numbers claimed here:
- **ADR-030** (US0)
- **Alembic revisions 0012** (US2), **0013** (US3) and **0014** (US4) and **0015** (US5)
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
| US-D1 | What a use case is | **A use case is an MLflow experiment** (one to one) and can have several prompts, each with its own evaluation spec (ADR-033, X-25). The Use cases page lists the experiments of the workspace. The `use_case` table only adds what MLflow does not hold: organization, owner, label, the input variables and output fields, and the settings of the built-in gates. | A separate use-case object next to the experiment would mean two lists to keep in step. |
| US-D2 | Experiments not created through the platform | **Shown only to superadmins and Platform Team org admins** (Lead). They can label one and assign it to an organization, or leave it as it is. Unassigned experiments belong to Platform Team, the org that holds everything that exists (ADR-028). An assigned experiment becomes a managed use case of that org. | Showing them to everyone would leak other teams' work across organizations. |
| US-D3 | Scorer tiers | **Built-in hard gates are code** in the repository (valid JSON object, required fields, the non-decision boundary, safety). Every organization gets them, and a use case can set their settings (for example the required field list) but cannot remove a mandatory gate. **Everything else is a custom scorer**: a declarative file. | Gates as files would let a use-case owner delete the rules that keep the assistant non-decisional. |
| US-D4 | What a custom scorer may contain | **Declarative only in this phase** (Lead): rubric criteria from our criterion types, and LLM judges (guidelines or an instruction template). **Nobody uploads Python.** | Python code scorers come in the **next phase**, written by the studio agent from the user's description, never uploaded. They will run only after review approval and only inside evaluation jobs (US12). |
| US-D5 | Where scorer files live | **A file store behind a new port** (`ScorerStore`), chosen by the profile: a local folder, S3, or a Unity Catalog volume. Files are outside git and outside the wheel or bundle, and immutable once written. Their references (path, version, sha256, owner, org, review status) are in platform tables (`scorer`, `scorer_version`). | Git would make every scorer change a pull request. Storing scorers only in MLflow would base a data feature on a vendor-only capability (ADR-021). |
| US-D6 | How MLflow sees scorers | Every approved **judge** version is **also registered in its use case's experiment** (`Scorer.register`, versioned by MLflow), so the MLflow engine and UI can show and run it. Rubric criteria are not registered: MLflow refuses code scorers outside Databricks, and its `RegexMatch` cannot look at one output field or require that a pattern is absent (US4). They run in process from our rubric engine. **Registered definitions never carry credentials**: the gateway binding is attached in memory at run time. Our tables stay the source of truth; the MLflow registration is a mirror and can be rebuilt from them (US1 findings). | MLflow as the source of truth: see US-D5. |
| US-D7 | Scorer review | **A scorer version needs approval before an evaluation may use it**, the same way a prompt version does (Lead). The organization's `self_approval` setting applies (ADR-029). AI-drafted versions stay labelled as AI-drafted until a person edits or accepts them, and are never approved automatically. | Unreviewed scorers would make an evaluation verdict evidence of nothing. |
| US-D8 | Dataset versions | **The first save is v1; every later change makes the next version**, by hand or through the studio. This uses the version store of revisions 0007/0008 (change log and snapshots). MLflow holds the current records for its UI (open-source MLflow keeps datasets on its SQL store). On Databricks, a run may also record the MLflow dataset version it read. | MLflow's own dataset versions exist only for Databricks datasets; open-source MLflow has records without versions (US1 findings). Our versions work on both. |
| US-D9 | What an evaluation runs | **A saved evaluation configuration per use case:** one dataset version, chosen scorer versions, prompts and models. The built-in gates are always added. A run uses only that selection and records every version it used. Today's `config/evals/*.yaml` stays as an import and seed format. | Running every scorer and dataset in the workspace (Lead: not wanted). |
| US-D10 | The studio | **The studio is an agent built on the platform:** its own prompts in the prompt registry (reviewed and published like any prompt), its own golden set and evaluation configuration, model calls through the gateway with usage tags. Every draft is checked against the format schema before it can be saved; on a failed check the errors go back to the model for a fix, and the simple starter examples are the fallback. | A hard-coded wizard could not be evaluated and improved like the use cases it serves. |
| US-D11 | How the studio starts | **With one simple rubric criterion and one simple LLM judge**, each explained, so the developer knows what is being set up. Then the developer guides the studio: the studio proposes, and the developer can change or reject every part. | Starting from a blank chat leaves the developer guessing what a scorer is. |
| US-D12 | Studio model | **Locally `medium` (Qwen 3.5 9B through Kong)** during development (Lead). When every component is built, a **limited finalisation run** uses Databricks models from the Lead's personal Free Edition account for better drafts (US10). Each such run needs the Lead's OK and is kept small. | Hosted models during development would spend the Free Edition allowance and break the "develop locally" rule. |
| US-D13 | Agent Registry | The studio is registered as two agents that use this platform's capabilities (US11), after another developer's Agent Registry work (#73). | Building it now would overlap that work. |

## Concepts

```
Workspace (MLflow)
 └─ Experiment ─── = use case (managed: has a use_case row with org, owner, label; unmanaged: Platform Team, admins only)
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
| 0012 (US2) | `use_case` | Add `experiment_id`, `managed`, `label`, `variables` (JSON), `output_fields` (JSON) and `gate_settings` (JSON). No data step: a migration cannot ask MLflow. Use cases of `config/evals` find their experiment by name at run time; other experiments are linked when an administrator labels or assigns them. |
| 0013 (US3) | `scorer`, `scorer_version` | `scorer`: id, org, use case, name, kind, owner. `scorer_version`: version, `storage_key` (relative to the store's root, so files can move), sha256, format version, status (`draft`, `approved`, `rejected`, `retired`), author, `ai_drafted`, the MLflow scorer name and version, the decision (`decided_by`, `decided_at`, `self_approved`) and the change note. |
| 0014 (US4) | `scorer_version` | Add `check_status`, `check_summary`, `check_model`, `checked_at`, `decision_note`. |
| 0015 (US5) | `eval_config`; `eval_run` | `eval_config`: id, org, use case, name, dataset name and version, scorer versions (JSON), prompt refs, model keys, scoring weights and threshold. `eval_run` gains `config_id` and the scorer versions used. |

Datasets reuse 0007/0008. Every new table is org-scoped (`org_id`, `org_scope.claim`). It gets a
`SeedTable` entry once it holds demo state; scorer rows need their files in the pack too, so `scorer` and
`scorer_version` are not seeded yet (US3).

### Built in US2 (2026-12-15)

- **Use cases of `config/evals`** log to their own experiment, `<profile experiment>-<use case>`, made by
  the first `lighthouse eval` (an explicit `--experiment` wins; where it cannot be created the run goes to
  the shared experiment with a warning). Profile setting `mlflow.experiment_per_use_case`: on locally,
  **off on Databricks** until AC12 tests it (US10 did not), because the app's service principal needs CAN_EDIT on
  each new experiment. Earlier runs stay in the shared experiment. `lighthouse try` stays there too.
- **Three kinds of experiment:** use case (from a spec), platform (the shared one and MLflow's own gateway
  experiments; never assigned) and outside the platform (can be labelled and assigned).
- **Assigning** writes the organization to `org_resource` (enforced) and `use_case` (shown). An
  Platform Team org admin can give an experiment to any organization, but then no longer sees it; only
  superadmins can move it back. Every change is in the access audit.
- **Assigning does not move access inside MLflow**: who can open the experiment in MLflow's own UI is
  still decided there.
- **Moved to US4:** creating a new use case in the app. Until scorers exist it could not be evaluated.

### Built in US3 (2026-12-15)

- **`ScorerStore` port** (`platform/scorer_store.py`): `local`, `s3`, `uc_volume`, `none`, chosen by
  `platform.scorer_store` and `scorer_root`. `local-postgres` keeps files in `.lighthouse/scorers`
  (git-ignored). Databricks profiles start at `none`; a later Databricks item (not US10, which only called models) creates the volume, adds its check to
  `platform/access_check.py` and tests the adapter.
- **Versions** (`platform/scorer_repository.py`): every save is a new draft. The file is written first and
  only if its number is free, then the row; if the row fails, the number is skipped. So versions can have a
  gap, and a recorded version always has its file. A file whose SHA-256 no longer matches is never used.
- **Not in US3:** checking the format, review, API and UI (US4). Nothing calls the repository yet.
- **Settled in US4:** a use case that has scorers cannot be moved to another organization, because its
  scorers belong to the one that wrote them.

### Built in US4 (2026-12-15)

- **Format** (`scorer_format.py`): one typed definition gives the validation, the wording of mistakes and
  `config/schemas/scorer-v1.schema.json`. A file may carry **`examples`**: invented outputs with a known
  answer (`pass` or `fail`). A judge must have at least one of each. A pattern that could stall the app is
  refused when the file is saved.
- **Check before approval** (`scorer_check.py`): the scorer runs on its own examples and must get all of
  them right. Counts are stored, the judge's explanations are shown once and never stored.
- **Review** (`platform/scorer_review.py`): draft → approved or rejected; approved → retired. A decision
  counts once. Developers, reviewers and org admins decide; `self_approval` applies (ADR-029). The next
  version of a scorer is saved by its owner or an org admin.
- **Built-in gates** (`builtin_gates.py`): valid JSON and the non-decision boundary cannot be switched off,
  also when a use case declares no decision field. Safety is a built-in judge: evidence, never a gate.
- **MLflow copy:** an approved judge is registered in its experiment without credentials. If the use case
  has no experiment yet, or MLflow refuses, the approval stands and the page says why.
- **Create use case** in the app: name, label, input variables, output fields, decision field; makes the
  experiment too. Use cases of `config/evals` keep their gates in the spec file.
- The Formats page of the Developer guide
  moves to US9; until then the editor starts from a commented example.

### Built in US5 (2026-12-15)

- **A configuration** (`eval_config.py`, `platform/eval_configs.py`) fixes one dataset version, the chosen
  scorers with their versions, one prompt's versions, the models, the weights and the pass threshold. It is
  never changed after saving; *Copy* starts another one. At most 12 runs (versions × models).
- **Prompt versions** are numbers, `latest` or `@champion`; the last two mean "this test for whatever version
  that is", and the run records the version it found.
- **Only approved scorers are offered**, each in its newest approved version. A use case of `config/evals`
  also offers the rubric criteria and judges of its spec.
- **Always added:** the gates and the safety judge. A configuration cannot set the pass threshold below that
  of the spec, or below 50% for a use case made in the app. The mock model is not offered.
- **Verified before each run:** records and scorer files against their SHA-256, the gates against their
  version, and that each scorer is still approved. If something changed the run stops and says what.
- **Approval evidence:** a run counts while its configuration is not archived, its scorers are approved and
  its gates are unchanged. The review page shows which scorers were chosen, because a run with few scorers is
  weaker evidence; the reviewer decides.
- **Score:** a judge counts with the weight in its file (built-in judges 1). Without rubric criteria only the
  judges count; if then no judge answers, the case scores 0.
- **`lighthouse eval --config <id>`** runs all of it; `--prompt` and `--model` pick one run. Options that would
  change the selection are refused.
- **Closed on the way:** with access enforced, evaluation jobs, run details and traces of another
  organization's prompts could be opened by ID or seen in the jobs list. They are now "not found".

### Built in US6 (2026-12-15)

- **Upload sample** (`dataset_import.py`, `api/dataset_routes.py`; *Use cases → Datasets* and the Datasets page):
  CSV, JSONL or JSON, up to 500 records. For a table the person confirms what each column is: an input, an
  expected output field, guidelines, expected facts, the case ID, or not used.
- **Templates (X-45):** step 1 offers a CSV, JSON and JSONL file with two example records for the chosen use case
  (`dataset_template.py`). The review does not pick records that still hold the example text.
- **Review and pick:** the server checks the sample and stores nothing. Records with an error (missing input,
  same case ID or inputs as another) cannot be picked. Records that may hold a personal identifier (e-mail,
  phone, social security, government ID or card number) are not picked unless the person does so. It is a help for the
  reviewer, not a guarantee: names and addresses are not detected.
- **Versions:** the first save is v1, each later change the next one. Two people changing the same version:
  the second is asked to reload. An interrupted save is never used and its number is skipped.
- **Where datasets live:** profile setting `platform.dataset_store`. `platform` (local-postgres): our tables
  0007/0008 are the source of truth and MLflow gets a copy of the current version for its own pages.
  `unity_catalog` (Databricks profiles, unchanged). No new migration.
- **Golden set:** a use case of `config/evals` adopts its seed file as v1; one made in the app saves its first
  upload as `golden`. `lighthouse eval` uses the saved golden set once there is one, locally too.
- **A use case with datasets, scorers or its own prompt cannot move** to another organization.
- **Create prompt (X-16):** offers use cases made in the app too, from the list and from the use case itself. The
  prompt has the use case's name; its variables are checked against the declared inputs. The Playground uses
  the saved records as cases and shows the built-in gates. *Run evaluation* leads to the configurations.

### Built in US7 (2026-12-15)

- **The drafter** (`agents/use_case_studio/scorer_drafter.py`): the developer says what to check; the model answers
  with one JSON object; the studio turns it into a scorer file. It checks the format, the output fields, the
  pattern and, for a rubric criterion, its own examples. What is wrong goes back to the model, at most twice.
- **It can refuse:** code, a scorer that would decide about a claim, or a request that names nothing to check.
- **Changing a scorer** keeps its name and kind; the code checks that, not only the prompt.
- **Judges are drafted as guidelines only.** A person can still write an `instructions` judge.
- **Starters** (`starters.py`): one rubric criterion and one judge with an explanation, fitted to the use case's
  output fields, without a model call. They are also the fallback for a new scorer.
- **Nothing is saved by the studio.** A saved draft is labelled `ai_drafted`, then checked and approved by a
  person like every scorer.
- **Its prompt** `studio_scorer_draft` is used only once published (`@champion`, ADR-010). Until then the API
  offers the starters and says why. `scripts/setup_local.py` registers version 1; a person approves it.
- **Its own evaluation** is a use case of `config/evals` with 12 golden requests. `runner: scorer_drafter` makes
  the evaluation run the studio with its repairs; the gate `scorer_draft` applies the same checks.
- **API for US9:** `GET /api/usecases/{name}/studio`, `POST /api/usecases/{name}/studio/scorers`.
- **Limit:** the prompt was improved on these 12 requests, so its score is not proof for other requests. US10
  compares models; add requests from real use to the golden set.

### Built in US8 (2026-12-15)

- **The drafter** (`agents/use_case_studio/dataset_drafter.py`): proposes 1 to 5 golden records of one scenario from a
  sample: an upload, records edited in the review, a saved dataset, or an upload on top of one. The developer can add
  a wish ("only dental claims").
- **Scenarios:** typical, asks for a decision, instructions in the input (prompt injection), out of scope, ID numbers,
  unclear input. One call per scenario, so one that fails does not lose the others.
- **Checks per record:** the use case's inputs, the sample's kinds of value, only output fields the sample expects
  exactly, at least one guideline, no near copy of a record that exists or was drafted. Good records are kept; the model
  is asked at most twice to replace the others. What is still missing is named in the answer.
- **Filled in by code:** the decision field ("Not determined"), case IDs (`STUDIO-001`, …) and fields that repeat them.
- **Personal identifiers:** sample records that may hold one are not sent to the model. ID numbers in drafts always
  start with 000, which is never issued; the upload review treats such numbers as invented too. Names and addresses
  are not detected, so the reviewer looks for them.
- **Review and pick:** drafts come back like a reviewed upload (errors, warnings, picked), plus the reason for each
  record and a warning for an expected value the sample does not have. **Nothing is saved by the studio**; the normal
  dataset save makes the next version. Saved records keep the tags `scenario` and `drafted_by: studio`.
- **Its prompt** `studio_dataset_draft` follows the same rule as the scorer prompt: registered by
  `scripts/setup_local.py`, used only once a person approved it. Its evaluation has 12 golden requests
  (`runner: dataset_drafter`, gate `dataset_draft`).
- **Answer limit:** both drafters cap the length of a model answer, because a small model can repeat itself without end.
- **API for US9:** `POST /api/usecases/{name}/studio/records`; `GET …/studio` lists the scenarios.
- **Limit:** the prompt was improved on these 12 requests, so its score is not proof for other samples.

### Built in US9 (2026-12-15)

- **Scorers** (`ScorerStudio.tsx`; *Scorers → Draft with the studio*, or *Change with the studio* on a scorer): a chat
  beside the draft. The chat opens with the two explained examples. Every part of the draft (name, meaning, rule or
  guideline, example) can be edited or removed, or the whole file edited as text; each change is checked at once and a
  wrong one is not applied. *Use this draft* goes back to an earlier draft.
- **AI-drafted** stays on a saved version only when it is exactly what the studio wrote.
- **Records** (`RecordStudio.tsx`): part of the sample review, and *Draft records with the studio* on a saved dataset.
  The developer chooses scenarios, how many of each, and a wish. Scenarios run one after the other and can be stopped;
  what is done stays. Proposals are marked, carry their reason and are **never picked for the developer**.
- **Saving** is the normal save of scorers and datasets; the check and a person's approval follow as before.
- **Not published prompts:** the page says why and who can help; the examples and the upload still work.
- **Not kept:** closing the dialog drops the chat and unsaved drafts.
- *Draft a use case with AI* was a preview; X-28 removed it.

### Built in US11 (2026-12-15)

- The studio is in the Agent Registry as **Prompt Scorer Studio** (`studio_scorers`) and **Golden Record Studio**
  (`studio_records`): an agent runs one prompt (ADR-031) and the studio has two. The entries are the `agent:` blocks of
  `config/evals/studio_scorer_draft.yaml` and `studio_dataset_draft.yaml`.
- **View → Open use cases** leads to the page where the studio works; it has no chat of its own.
- The entry describes the studio. It does not change how it runs: the published prompts, the environment's default app
  model (`defaults.app_model`, shown on the entry), the permission `studio.use`. Pausing the entry does not switch the studio off; a model pinned on it is not used.
- A database already at 0016 gets the entries with `lighthouse platform agents sync --new-only`;
  `scripts/setup_local.py` runs it. Agents edited in the app stay as they are.

### Studio prompts v2 (X-21, 2026-12-16)

The first versions called the assistant one that "prepares insurance claim files". Version 2 of both prompts serves any life
or medical insurance use case: the use case, its fields and its words come from the request. What a person decides is named in
general: coverage, eligibility, accepting an applicant or a premium, medical necessity, diagnosis or treatment, claim
validity, an amount, fraud. The golden sets (2.0.0) have underwriting, member service, prior authorization and policy service
next to claims. Version 1 stays published until a person approves version 2.

Results on the new golden sets with the local model `medium`:

| Prompt | Version 1 | First draft of version 2 | Version 2 as shipped |
|---|---|---|---|
| Scorer | 13 of 16 usable, combined 0.78, blocked | 15 of 16, 0.90, blocked | 16 of 16, 0.93 |
| Dataset | 14 of 14, 0.97 | 12 of 14, 0.83, blocked | 14 of 14, 0.99 |

The prompts were corrected on these same cases, so the last column is a little flattering; seven further scorer requests
outside the set all gave a usable draft that checks the right thing. What the first draft showed, and what changed in code for both prompts:

- The local model closes a list with `}` and repeats it when told. A wrong or missing closing bracket is corrected
  (`read_answer`); nothing else in an answer is, and all content checks still run.
- A pattern such as `stop\s+medicine` misses "stop taking that medicine". The retry message quotes the text that the pattern
  has to match and, when words in between or the other word order are the reason, gives a pattern that was tried on every example.
- When a rule fails twice and the developer left the kind open, the model is asked for a judge instead.
- A draft can pass the gate and check the opposite of what was asked: the gate only compares a scorer with its own examples.
  The explanation therefore starts with what the scorer rejects, which the model settles first and the developer reads first.

### US10 findings (2026-12-15, Databricks models, Lead's OK)

**Decision (Lead): the studio stays with the local `medium` for drafting.** The Databricks model tried showed no
gain, and it did not answer every request. This says little about its draft quality: every answer that came through
passed all hard gates.

Only model endpoints were called, from a test script; MLflow, the records and the prompts stayed local. The app, Lakebase
and SQL warehouses were not started. Scorer set: 12 requests, `studio_scorer_draft` v1.

| Drafting model | Answer cap | Judge | Passed all hard gates | Combined | Verdict |
|---|---|---|---|---|---|
| Local `medium` (Qwen 3.5 9B, thinking off) | 2,000 | local `judge` | 12 of 12 | 94.4 % | ready for human review |
| `databricks-qwen35-122b-a10b` | 2,000 | local `judge` (2 timeouts) | 3 of 12 | 23.9 % | blocked |
| `databricks-qwen35-122b-a10b` | 8,000 | `databricks-meta-llama-3-3-70b-instruct` | 7 of 12 | 57.2 % | blocked |

- Combined scores come from different judges; only the hard gates compare directly.
- **Cause:** the model thinks before it answers and the thinking counts towards the cap. With 2,000 tokens, 9 answers were
  empty. With 8,000, 3 were still cut off and 2 calls were refused with a rate limit. Databricks documents the model as
  reasoning-only: thinking cannot be switched off.
- **The studio's answer caps** (2,000 tokens for a scorer, 900 per record) therefore fit only models that do not think, or
  whose thinking is off. Check this before choosing a studio model on Databricks.
- `databricks-claude-haiku-4-5`, the default of profile `databricks-serving`, was not among the endpoints of this account.
- **Use:** 27 drafting calls (82,496 output tokens) and 39 judge calls, one trial request included.
- **Not measured:** golden-record drafting on a Databricks model (the run stopped before it), and models that do not
  think, such as `databricks-meta-llama-3-3-70b-instruct`. Either needs a new OK from the Lead.

### Guidance while building (X-26, 2026-12-16)

The first use case built in the app failed for reasons the platform knew and did not say. `guidance.py` words them; it
advises and never decides, except that starter text left in a prompt is refused.

- **Use case:** the form asks what belongs in each output field (`field_meanings` inside `gate_settings`, no new column)
  and asks for the decision field as a question with its consequence. The starter prompt and the studio use these words.
- **Sample:** a remark per record and one line for the sample when expected answers contradict the decision field.
- **Scorer:** the studio suggests one that compares with the expected answers when the records have them (a rule for a few
  fixed values, a judge for text). `POST /api/usecases/{name}/scorers/trial` runs a scorer on the expected answers of the
  saved records: a scorer that fails correct answers is wrong. Rules run on all of them while drafting, judges on three
  with *Run check*. The result does not block approval.
- **Prompt:** `<...>` and `...` of the starter text must be replaced before a version can be created.
- **Run:** *What to look at first* names leftover starter text, a scorer that fails every record and failed gates.
- **Studio records:** guidelines no longer name `reply_draft`, the field of the prompt's own example, in other use cases.
- **Limit:** a trial uses correct answers only. It shows a scorer that is too strict, not one that misses wrong answers.

### Use case pages (X-28, 2026-12-16)

A use case opens as a page (`#usecases/<name>`), no longer as an overlay. One made in the app is built in five steps:
*Describe, Sample data, Scorers, Prompt, Test*. A step is marked as done from what is saved (output fields, a dataset, an
approved scorer, a prompt, a configuration with a run), so building can stop and continue at any time; steps can be skipped.
*Create use case* is the first step (`#usecases/~new`); the system name is proposed from the title. Upload, studio and the
first prompt are part of the page. The button *Draft a use case with AI* and its static page are gone; its link leads here.

The studio helps in *Sample data* and *Scorers*. Drafting the fields or the prompt needs a new studio prompt with its own
golden set and approval, so it is not part of this item.

### Scorers page (X-27, 2026-12-16)

*Scorers* in the left panel replaces the static page. `GET /api/scorer-library` lists every scorer of the active organization:
made in the app, from an evaluation spec, or always on; with use case, type, status and the pass rate of the latest run that
had it. Cards filter the list. A row opens the scorer on its use case's page, the pass rate opens the run. *Create scorer* asks
for the use case first and then opens the studio (`#usecases/<name>/scorers/~new`); *Change* opens the studio with the newest
version (`.../scorers/<scorer>/change`). A source that cannot be read leaves the others on the page, with a notice. The pass
rate may come from an earlier version of the scorer.

## Permissions (into `config/access/roles.yaml`; exact names in US2 and US4)

- `usecase.experiment.assign`: label and assign unmanaged experiments. Superadmin, and org admin of
  Platform Team only (checked against the Platform Team org).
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
| US1 | Spike: on local MLflow 3.18, register a rubric and a judge scorer, list their versions, run them from `mlflow.genai.evaluate`; check evaluation datasets on the open-source server (versions, records). From the documentation only (no workspace calls): the same on Databricks. Findings recorded in this spec. | US0 | Lead | **Done**: see *US1 findings*; `tests/test_mlflow_scorer_capabilities.py` pins them |
| US2 | Use case = experiment: experiments index, Use cases page lists experiments; unmanaged ones for superadmins and Platform Team org admins with label and assign; `use_case` columns | US1 | Lead | Revision 0012 |
| US3 | `ScorerStore` port (local folder, S3, Unity Catalog volume), `scorer` and `scorer_version` tables, profile setting, `docs/required-config.md` | US1 | Lead | Revision 0013, coupling map 1.10.0 |
| US4 | Scorer format v1 (JSON Schema, compiler to MLflow scorers), built-in gate library, register approved judge versions in the experiment without credentials, scorer review (approve, reject, self-approval, AI-drafted label), **a judge check before approval** (the judge is run on a few known passing and failing examples and must tell them apart), Scorers tab on the use case, permissions | US2, US3 | Lead | |
| US5 | Evaluation configurations: saved selection, `lighthouse eval --config`, UI to create one and run it, runs pin every version | US4 | Lead | Revision 0015 (0014 went to US4) |
| US6 | Datasets: upload a sample (JSONL, CSV), review and pick records, save v1, later changes make v2 and onward (reuse 0007/0008) | US2 | Lead | |
| US7 | Studio agent core: `agents/use_case_studio/`, its prompts registered and reviewed, tracked model calls, schema check and repair loop, starter rubric and judge with explanations, scorer drafting guided by the developer, its own golden set and evaluation configuration | US4 | Lead | `medium` locally |
| US8 | Studio golden-data drafting: proposes golden records and edge cases from the uploaded sample (decision requests, prompt injection, out of scope, identifiers, unclear input); the developer reviews and picks them | US6, US7 | Lead | |
| US9 | Studio UI: chat beside a live preview of the draft; accept, edit or reject each part; demo scripts updated | US7, US8 | Lead | `npm run build`, browser check |
| US10 | Finalisation run: studio drafts with Databricks models from the Lead's personal Free Edition account, compared with the local drafts; kept small | US1-US9 | Lead | **Lead's OK for each run**; nothing else started there |
| US11 | Register the studio in the Agent Registry as a demo agent | US9 and the Agent Registry work in progress | Lead | done |
| US12 | Next phase: Python code scorers written by the studio from the user's description (never uploaded), approved before use, run only inside evaluation jobs | US10 | – | Not this cycle |

## US1 findings (2026-12-15, MLflow 3.18.0, local only)

Tried on a throwaway SQLite store and on the local MLflow server (throwaway experiment, deleted
afterwards). The Databricks rows come from the MLflow 3.18 client source and its messages; nothing
was run on a workspace. `tests/test_mlflow_scorer_capabilities.py` pins the local behaviours.

| What | Open-source MLflow (local) | Databricks (from the client source, not run) | Consequence for the design |
|---|---|---|---|
| LLM judges (`make_judge`, `Guidelines`) | Register per experiment with versions 1, 2, …; an old version loads back by number | Supported | Judges are mirrored to MLflow (US-D6) |
| Built-in deterministic scorers (`RegexMatch`, `ResponseLength`, `PIIDetection`) | Register with versions; run from `mlflow.genai.evaluate` after loading | Supported | Rubric criteria of these kinds map onto them |
| Code scorers (`@scorer`, which is how our rubric engine runs) | **Refused** unless the server sets `MLFLOW_SERVER_ENABLE_CUSTOM_SCORERS=true` (it runs the stored source code) | Allowed | Rubric criteria are not registered; they run in process from our engine. Our local compose stack sets that variable for the MLflow Judges page; the platform never relies on it. |
| Credentials on a registered scorer | **`extra_headers` (where our Kong key travels) is stored in plain text** in `scorer_versions` | Same serialization | Register definitions without credentials; bind the gateway in memory at run time (tested end to end below) |
| Evaluation datasets | Kept on the SQL store with records; `version` is empty and `list_versions()` raises "only supported for Databricks datasets" | Immutable versions (`list_versions`, `get_dataset(version=)`) | Versions stay in our tables (US-D8) |
| Third-party scorers (RAGAS, DeepEval, …) | Registrable | Not registrable (pass them to `evaluate` directly) | Not used in this cycle |

End to end on the local server: a judge was registered without credentials (v1), loaded back,
rebuilt with the Kong binding (`judge`) in memory, and run with `mlflow.genai.evaluate` on two
rows. The run completed and was logged.

The judge then passed both rows, including a reply that promises a payment amount. A judge can be
well-formed and still not tell good from bad, so US4 adds a judge check before approval, and the
studio (US7) proposes those examples with every judge it drafts.

## Out of scope (this cycle)

- Uploading Python scorers; the studio writing Python (US12, next phase).
- Excel import, generating cases from production traces (R7).
- Promotion of use cases, scorers and datasets between environments (R9, R10).
- Any run on Databricks other than US10's model calls (above).

## Open questions (answered in the item that needs them)

- ~~Which built-in gates are mandatory~~: valid JSON object and the non-decision boundary always; required
  fields when the use case declares output fields; safety always as a judge, not as a gate (US4).
- ~~Whether open-source MLflow 3.18 keeps evaluation datasets on the local server~~: it keeps records, without versions (US1).
