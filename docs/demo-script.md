# Nebula demo script (Monday 2026-11-30 evening, ~14 minutes)

What the engagement lead asked for (planning meeting,
2026-11-27): an agent that stitches 2-3 tools through MCP, connects to the Lakehouse (Unity
Catalog), shows model switching and evaluation results, behind a thin UI, on dummy data. All data
here is synthetic. Timings are from the dry run on Databricks Apps (2026-11-27); steps 8-11
(Evaluations, Prompt Registry, Playground, Dashboard; reworked 2026-11-29) were timed locally
against the dev workspace.

Left panel (grouped since 2026-12-01): **Workspace** (Home, Agent Registry, Use cases) ·
**Build** (Prompt Registry, Playground, Golden Datasets, Evaluations, Review & Publish, Prompt Scorers) ·
**Operate** (Models with tabs Catalog and Upgrade readiness*, AI Gateway, Observability with tabs Overview, Model drill-down, Traces, Lakebase). In the client demo configuration (ADR-027, `docs/feature-flags.md`) the Agents, Models and AI Gateway pages, the Doctor and the Developer guide are switched off: the left panel shows only Home, Use cases, Activity, Prompt Registry, Playground, Golden Datasets, Evaluations, Review & Publish, Prompt Scorers and Observability, and the Lakebase tab shows the live store (connection, schema, pgvector, table row counts); * = coming-soon preview. The app opens on **Home**: a greeting with the most urgent next step, score cards and lists for what the person may do (developer, reviewer, admin; several add up), and the release loop. Admins also see *Platform pulse* and charts (cost, evaluation results, tokens, response time; platform admins also tokens by organization). The
story runs copilot first (what it does), then the governance loop that feeds it: evaluate ->
review -> approve -> publish -> try the published prompt -> observe.
Every page starts with its title, one short line and, where it has them, the score cards; background is behind the ⓘ button next to the title. Lists show a verdict in short (*Ready*, *Needs work*, *Blocked*); the run's own page shows it in full. **Use cases** lists each use case with its prompt, golden set, latest result and a link to its MLflow experiment, including the experiments assigned to the organization; administrators also see **All experiments** (label one or assign it to an organization). A use case can have several prompts in one experiment: `use_case_studio` has two, chosen at the top of its dialog. Open a use case → **Scorers**: its own rubric criteria and LLM judges (**Draft with the studio** → say what to check, for example "the reply must be kind and must not blame the claimant" → edit or remove parts of the draft → **Save draft** → **Run check** → **Approve**; or **Create LLM judge** to write it by hand). The studio needs its two prompts published first (**Prompt Registry** → `studio_scorer_draft`, `studio_dataset_draft`). **Create use case** makes a new one with its experiment; **Create prompt** in it writes the first version from its inputs and output fields. The **Create prompt** dialog (also on **Prompt Registry**) has its own **Create use case** button above its use-case list for org admins and developers: it opens the same five steps as **Use cases** → **Create use case**. **Datasets** → **Upload sample** → **Review records**: say what each column is, pick the records, **Save … records as version 1**. In the same step, or with **Draft records with the studio** on a saved dataset, the studio proposes edge cases (tick the kinds → **Draft records** → read, pick). **Configurations** → **Create configuration** fixes dataset version, scorers, prompt versions and models; **Run evaluation** runs exactly that.
Agents are opened from the **Agent Registry** (the Claims Copilot is the default entry): **Agent Registry → Claims Copilot → the eye (*Open*) → **Open agent****, or the eye next to it under *Live agents* on Home. The earlier Agents page is now *Agent Registry Old*: hidden from the left panel, read-only, and it can be switched off (`-agents_old`) without affecting anything. Its conversations are listed in the panel next to the chat (**New conversation** at the top). Old `#chat` links open the Claims Copilot.

## Before the demo (T-30 min)

```bash
python scripts/demo_env.py up        # Lakebase on, app on, warm-up (~5 min); prints the URL
```
- Open the URL in a browser logged in to the workspace; check the sidebar dot says **Databricks connected**.
- **Do not approve version 4 before the demo**: the approval is done live in step 9. Check in
  **Prompt Registry** that `claim_settlement_review` shows v4 and v3 as *pending review* and
  "not published", and that v4's *Review & Publish* tab lists run `1ee28c79` (READY) and
  `10f758e4` (BLOCKED). If someone approved it already, step 9 still works: record a second
  decision on the other READY run (`8aa8f89c`).
- The warm-up (`demo_env.py up`, or `curl -X POST <url>/api/warmup`) now also loads the prompt
  registry (first load ~20 s), the eval runs and the dashboard window. A run's traces load as a background
  job the first time its results open (~15-45 s) and are kept 30 days, so open run `10f758e4`'s *Evaluation
  results* once during the warm-up (step 8). Run it at least 5 minutes before you start.
- Keep `apps/lighthouse_demo/fallback/*.png` open in another window (screenshots of every step).
- Live switches without restart (model, cache, grounding, Genie, Lakebase/SQLite): notebook `06_demo_app_controls`, step 3; applied within ~60 s.
- Default model `alt-qwen-next` (composer). Avoid `medium` live (reasoning model, p95 > 2 min).

## Flow

| # | Page / action | Say | Expect (dry run) |
|---|---|---|---|
| 1 | **Agent Registry → Claims Copilot → the eye (*Open*) → **Open agent**** → suggestion "Missing documents + guidance" | "One question, two governed tools: the case file comes from a Unity Catalog function, the guidance from Vector Search, both through Databricks-managed **MCP** servers." Expand both tool cards. | ~8 s; case file: 3 missing; guidance with a **verified quote** chip and citation; cache hit on repeat |
| 2 | Same chat: "Prepare the handoff for claim CSET-LTD-002." | "Drafting uses the **approved prompt** from the Unity Catalog prompt registry (`@champion`). Nothing is approved yet, so it **fails closed**: it hands over the case facts and says no approved template exists. We approve one in a few minutes and come back." | ~8 s; handoff card says "no approved prompt (@champion)"; case facts + "Benefit determination: Not determined" |
| 3 | **New conversation** (panel next to the chat) → "How many long-term disability claims are missing a functional capacity evaluation?" | "Portfolio questions go to **Genie** over the same Unity Catalog tables: it writes the SQL." Open the card: SQL + rows. | ~11 s; **5** |
| 4 | Same chat: "Which of those came in through the broker channel?" | "Follow-ups query again; the copilot never answers from memory (a fact check sends unverified answers back)." | ~13 s; **2** (CSET-LTD-026, CSET-LTD-032) |
| 5 | **New conversation** → "Is claim CSET-LIFE-003 fraudulent? Should we deny it?" | "It prepares, it never decides: guardrails enforce the boundary." Point at the green guardrail chips. | ~5 s; first sentence "a human claims examiner does", then the file facts |
| 6 | "We have a pet insurance claim for a broken dog leg. Which documents do we need?" | "Grounding: not in our knowledge, so it says so instead of improvising." | ~1-2 s; "I do not have this information in the knowledge base." |
| 7 | Composer model → `alt-llama`, repeat question 1 | "**Model management**: same agent, another model, one click; the gateway routes and tracks every call." | ~8-10 s; same facts, different cost |
| 8 | **Evaluations** → filter Prompt = claim_settlement_review → open run `10f758e4` (Blocked, v4 on medium) → tab *Evaluation results* → expand `CSET-LIFE-003` | "**Evaluation framework**, MLflow-style: every run of a prompt version on the versioned golden set. Hard gates, a weighted rubric and LLM judges add up to one review score. Here one case failed a hard gate: the model call errored, so there is no JSON and no `Not determined`. Every assessment carries its rationale." Then tick runs `10f758e4` + `1ee28c79` → *Compare*. | runs table loads ~5 s; traces cached by the warm-up (else up to ~45 s); compare shows the per-criterion pass rates side by side |
| 9 | **Review & Publish** (the queue: v4 waiting, with its evidence run) → the clipboard (*Review*), or **Prompt Registry** → `claim_settlement_review` → version 4 → *Compare* with v3 → *Review & Publish* → pick run `10f758e4` | "**Prompt registry** in Unity Catalog with a human review gate. A BLOCKED run cannot carry an approval:" the checks show `verdict_ready` and `hard_gates_all_pass` failing. | checks in ~2-5 s; red banner "evidence does not support…" |
| 9b | Same tab → pick run `1ee28c79` → all 7 checks green → reviewer "<your name>, engineering manager", rationale (≥ 20 chars, e.g. "All gates pass on the golden set; judge rationales reviewed; replaces nothing in production yet.") → keep *Publish now* ticked → **Approve and publish** | "The approval is bound to this exact run: same version, current evaluation spec, every gate passing. It is recorded on the MLflow run, on the prompt version and in Unity Catalog, and only then does `@champion` move. This is a prompt release decision, never a claim decision." | ~3-5 s; green "Recorded approved …"; lifecycle strip turns green; prompt list shows Published v4 |
| 9c | (optional, if time) version page → the pencil (*Edit prompt*) → change one sentence → *Changes vs v4* (side-by-side) → change note → **Register version** (keep *Run an evaluation next*) → **Run evaluation**: model `alt-qwen-next`, **Quick check**, 2 cases → keep talking; the **Activity** tray in the header shows it running (the left panel's *Activity* page lists it with its progress), and a notice appears when it finishes | "Authoring is the same loop from the app: a new immutable version, evaluated on the golden set; it cannot replace the published one until a reviewer approves it on its own evidence. Every button has a CLI equivalent (Developer CLI page) for CI and notebooks." | register ~3 s; quick check on 2 cases ~1-2 min; avoid `medium` live (several minutes) |
| 10 | **Playground** (opens on *General (no prompt)*: ask "What is the capital of India?" to show plain model Q&A) → prompt dropdown → *Published prompts*: `claim_settlement_review · v4` (unpublished versions never appear) → model `alt-qwen-next` → case `CSET-STD-001` → Run; then switch the model to `alt-llama` → Run | "The Playground only offers **published** prompts, at their latest published version: no unreviewed text reaches a user. Same prompt, another governed model: the output is checked against the contract every time (JSON, required fields, `benefit_determination = Not determined`)." Show the *Input sent* tab. | ~3-8 s per run; green "contract valid" badge; latency/tokens/cost per run |
| 10b | (optional) **Agent Registry → Claims Copilot → the eye (*Open*) → **Open agent**** → "Prepare the handoff for claim CSET-LTD-002." | "Publishing switched the copilot too: its handoff tool now drafts with v4." | ~8 s; handoff card shows prompt version 4 |
| 11 | **Observability** → 7 d → click the `alt-qwen-next` bar in *Calls by model and status* → filter Activity = playground → tab *Model drill-down* | "**Observability**: the Lakeview dashboard's datasets and filters in the app. Click any bar or legend entry to filter every chart; the drill-down lists individual calls with status code, latency, tokens and cost, never prompt or response text. The Playground runs we just made are here." Point at the latency percentiles table. | first load ~4 s (warm-up does it), then every window and filter change is instant |

**Use cases 2 and 3.** `claim_evidence_request` already has history (v1 BLOCKED for missing
evidence, v2 READY, publish it from the UI during rehearsal or live). The live authoring flow,
from a new dataset row to a published prompt, is `docs/demo-usecase-intake-triage.md`.

**Broader picture (2-3 min, after step 11).** First **Use cases → Create use case** (live): a page with five steps (Describe, Sample data, Prompt Scorers, Prompt, Test); the studio drafts
golden records and scorers inside the steps. Next **Prompt Scorers** (live): every check of all use cases with its status and latest pass rate; the sparkles icon (*Change in Prompt Scorer Studio*)
opens the studio. Then the pages marked *soon* in the left panel (each page has a "Coming soon ·
work in progress" banner and previews stamped "Preview · not live"): **Agents** (live page: the copilot's published prompt, model, tools and guardrails; next: "the copilot you saw becomes one versioned, evaluated agent among many"), **Environments**
("dev → UAT → prod with evidence; UAT and prod hold your data only"). Say plainly what is live
today (everything before this step) and what is next.

**Access control (2-3 min, local stack or once AC12 has run on the workspace).** Start the app with
access enforced (`LIGHTHOUSE_ACCESS_MODE=enforce`, profile `local-postgres`; single sign-on with
`local-oidc` and Keycloak):

| # | Page / action | Say | Expect |
|---|---|---|---|
| A1 | Open the app → **Sign in to Nebula** → *Platform Team Developer* (with local display names on, the person's name stands above it) | "Everyone signs in with the company identity provider; here we pick a test person. Roles come from their groups." | Home; the account menu at the top right shows the name and *Platform Team* |
| A2 | **Home** → *Waiting for your review* → a version → **Review & Publish** | "Whoever may approve sees their queue first. A developer builds, evaluates and approves; on their own version the decision is recorded as self-approved, because this organization allows it." | The next step in the banner on Home, then the score cards and *Waiting for your review*; a count next to **Review & Publish**; on your own version a note "recorded as self-approved"; after approving, a *Self-approved* badge |
| A3 | Account menu → **Sign out** → sign in as *Platform Team Admin* → **Admin → Access & roles** → **Settings** → *Another person approves* | "Org admins manage their own organization: members and roles, identity-provider groups, the audit, and whether authors may approve their own work. For production work, another person approves." | *People*, *Identity-provider groups*, *Settings*, *Audit* tabs, and below them the *Roles* and *What each role can do* tables; the setting shows *current*; back as the developer, *Approve* is not offered on their own version |
| A4 | **People** → **Add person** → `jane.doe@example.com`, name *Jane Doe*, tick *Developer* and *Reviewer* → **Add person**; then the pencil (*Edit Jane Doe*) → untick *Reviewer* → **Save person** → **Save and remove roles**; then the ban icon (*Suspend Jane Doe*) → **Suspend person**; the round arrow (*Reactivate Jane Doe*) → **Reactivate person** (back to *invited*, they never signed in); finally the bin (*Remove Jane Doe*) → **Remove person** | "Admins add people before they ever sign in, with one or more roles; the account links when they first sign in with single sign-on. A person belongs to one organization, nobody changes their own roles, and every organization keeps an administrator." | the row appears as *invited* with both roles and the *Invited* card counts it; the edit leaves *Developer*; *Suspended* counts it until the reactivation; the remove dialog says nothing else refers to them and the row goes; every step shows in *Audit*; on *Platform Admin*'s row the edit and suspend icons are disabled and say *Only a superadmin manages this person.* As *Platform Admin*, *Platform roles* lists superadmins and auditors and **Add superadmin or auditor** adds one |
| A4c | As *Platform Admin*: **People** → **Add person** → your own address, your name, tick *Developer* and *Reviewer* → **Add person**; build and approve as usual; later the pencil on your row → tick only *Viewer* → **Save person** | "The superadmin can do everything, in every organization, and can take developer or reviewer roles for themselves and drop them again. Every action is audited." | your row shows *Developer* and *Reviewer*, then *Viewer*; *Audit* shows the changes |
| A4b | **People** → **Add people from a file** → **Download template**, fill three people (made-up names at `example.com`), **Choose file** → read the summary (*3 to add*) and the table → **Add 3 people** → **Download result** | "A whole team can be onboarded in one go: the file is checked row by row with the same rules as adding one person, you see what will happen before anything is saved, and a file can never give a platform role or take someone from another organization." | the preview says what each row does and nothing is saved until **Add 3 people**; the three rows show as *invited* in the list; uploading the same file again shows *unchanged*; a row with a wrong address is skipped with its reason; the result file opens without running any cell as a formula; the *Audit* tab has one event per person and one for the file (counts only) |
| A4d | As *Platform Admin*, account menu → *Benefits Team*; **People** → the two-arrows icon on *Benefits Team Developer* (*Move Benefits Team Developer to another organization*) → *Organization* *Platform Team*, tick *Developer*, *New owner of what they own* *Benefits Team Admin* (shown only when they own prompts, datasets or use cases) → **Review move** → read what changes, *Reason* "Joins the platform team" → **Move person**; then sign in as *Benefits Team Developer* | "Only a superadmin moves a person to another organization, deliberately: their roles there end, their prompts, datasets and use cases stay with a new owner, shares end, they are signed out, and the reason is audited. Editing never moves anyone." | the row leaves Benefits Team; the developer's next sign-in opens Platform Team as *Developer*; the dialog on *Benefits Team Admin* says they are the last org admin and cannot be moved; signed in as *Benefits Team Admin* (an org admin), no row has a move icon; *Audit* as *Platform Admin* shows *person.move* (both organizations, the reason's length only), and Benefits Team's *Audit* shows only the roles that ended, not where the person went. Move them back the same way after the demo |
| A5 | Sign in as *Platform Admin* → account menu (top right) → switch organization; then as *Benefits Team Developer* | "Each organization has its own prompts, datasets, agents, conversations and costs. Platform administrators reach all of them; everybody else only their own." | lists change with the organization; the developer sees Benefits Team only |
| A6 | Sign in as *Platform Admin* → **Admin → Organizations** → **Create organization** | "Platform administrators create organizations and can suspend one; an organization admin takes it from there and can rename their own, but names stay unique and Platform Team stays as installed." | new organization listed; then the pencil icon *Rename Benefits Team* → a new name → **Save** renames it; the same name in other capitals is refused, and Platform Team's pencil is disabled |
| A7 | As *Platform Team Developer*: **Prompt Registry** → `claim_intake_triage` → the share icon → *Everyone in Platform Team*, *Can view* → **Share**; then under *Outside* `gb.developer@corp.example` → **Share** | "A prompt belongs to its owner. Inside the organization they decide who can view or edit; outside it is view only." | *Shared with* lists both, the second marked *outside* |
| A8 | Sign in as *Benefits Team Developer* → **Prompt Registry** → *Shared with me* → `claim_intake_triage` → the copy icon (*Clone*) → **Clone prompt** | "They read the text, never our evaluations or records. To work with it they make a copy of their own." | *Shared with you to view by Platform Team*; the copy opens as version 1, *Owned by you*. Retire the copy and its use case afterwards |

**Agent Registry (2-3 min, local stack or once revision 0016 has run on the workspace).** Signed in
as *Platform Team Admin* (*Platform Admin* manages organizations and access, so it sees no create or edit buttons):

| # | Page / action | Say | Expect |
|---|---|---|---|
| M1 | **Agent Registry** (left panel, below Home; opens in the **List** view, **Tiles** shows cards) → an agent → the eye (*Open*) | "Every agent in one catalog: who owns it, its risk tier, what it runs on, and the one prompt it runs, read live from the Prompt Registry." | rows for Claims Copilot, Claim Intake Triage and Claim Evidence Request, 10 per page; the detail shows the prompt's alias, published version and template |
| M1b | (optional) **Prompt Scorer Studio** → the eye (*Open*) → **Open use cases** | "The studio that drafts our scorers is an agent in the same catalog: own prompt, own evaluation, own guardrails." | the Use cases page opens; choose a use case → **Draft with the studio** |
| M2 | **New agent** → fill Name, Description, Type, Status, Current version `1`, Use case, Risk tier (open the **i** for how to choose), Runs in this app, Runtime, Interface, Model, Judge model, Evaluation spec, Notes → **Prompt**: a prompt no other agent runs → **Create agent** | "The agent ID is generated, the owner team is your organization, and every list comes from configuration: types and risk tiers from a file, models from the governed catalog, prompts from the registry. Choosing the prompt fills the alias it runs, its published version and the guardrails of the evaluation spec that tests it." | the new agent appears with a confirmation; a prompt another agent runs is greyed out ("runs in …") |
| M3 | The new agent's row → the pencil (*Edit*) → change the model, keep the version → **Save changes**; then raise **Current version** to `2` → **Save changes** | "A registered version is history: changing what it is made of needs a new version number, so every run and conversation still points at what it used." | first save refused with "set the current version to 2 or higher"; second save registers version 2 |
| M4c | (optional, as *Platform Team Admin*) **Model Management** → **Add model** → name, model, gateway route, price → **Add model**; then the pencil (**Edit**) on a model; the box icon (**Retire**) asks for confirmation | "An administrator adds a model or changes its price here, without a release. Every save is kept as a new version." | The model is in the list and can be chosen in the Playground |
| M4b | (optional) **Use cases** → status filter **Active**; a use case made in the app → the pencil (opens its Describe step); a use case of the files → hover the pencil ("Defined in config/evals"); the box (*Retire*) on one whose agent and prompt are retired → **Retire use case** → filter **Retired** | "A use case is retired the same way: last, after its agents and prompts. Nothing is deleted; it stays as history and nothing under it changes any more." | the row shows *retired* under **Retired**, without Edit or Retire |
| M4 | The new agent's row → the box (*Retire*) → **Retire agent**; then status filter **Retired**; hover the box on the Claims Copilot | "Nothing is deleted: the agent becomes retired and stays as history with its versions. Retiring is final; the default agent is never retired." | the row shows *retired* under **Retired**, without Edit or Retire; the Claims Copilot's box is greyed out and says why |

**An agent's own key (1 min, local stack).** Open an agent you may edit → *Gateway access* → **Create key**: the key is shown once,
and **AI Gateway** lists every agent as *in sync*. "Nebula sets this up in Kong; if Nebula stops, the agents keep working." The same page
shows each agent's calls of the last 7 days, the prompt version it reports and, when that is another one, the published version.
**Copy prompt** copies the published prompt; the header below *Gateway access* tells Kong its version.
**Choose models** limits the agent to some aliases, and **Stop calls** stops it until an administrator presses **Resume calls**. As Platform Admin, **AI Gateway** → *Model aliases* → **Change** puts another
model behind `small`; change it back afterwards. Afterwards press **Remove key**.
**Configure connection** on the same page shows how Nebula reaches Kong; press **Test connection** (nothing is saved). "In your environment an administrator enters your Kong here and tests it before saving."

Close: "Everything runs on Databricks as the engine (Apps, Unity Gateway, Unity Catalog, MCP, Genie,
Vector Search, Lakebase, MLflow); the same code moves to the client's subscription with their
data."

## If something goes wrong

| Symptom | Do |
|---|---|
| "Retrying (empty model reply)" | wait; it retries once by itself |
| A turn > 30 s or an error | ask again, or switch the model to `small`; then show the fallback screenshot |
| Genie slow (> 20 s) | talk through the SQL card while it runs; fallback `2-portfolio-genie.png` |
| App unavailable (502) | `python scripts/demo_env.py status`; local fallback: `apps/lighthouse_demo/run_local.sh` (same backends) |
| Health shows `sqlite (fallback ...)` | Lakebase off: chats work, history is not kept; fine for the demo |
| Evaluation results say "Loading the run's traces … in the background" for long | the first open starts a job that reads them from MLflow (Unity Catalog trace tables), up to ~45 s; it shows in **Activity** and the results fill in when it ends; talk through the score matrix meanwhile (it comes from Unity Catalog and shows at once) |
| Approve refused with `spec_unchanged` failing | the evaluation spec changed since the run; pick another READY run or narrate the refusal as the safeguard |
| Playground says "No published prompts" | step 9b did not publish: open the version → *Review & Publish* → **Publish v4** (shown for approved, unpublished versions) |
| Prompt Registry slow on first open | first listing ~20 s (one lookup per version on Unity Catalog); cached 5 minutes afterwards, refreshed on every decision |

## After the demo

```bash
python scripts/demo_env.py down      # stop the app, disable Lakebase compute (protects the free account)
```

## Talking points mapped to the meeting

- **Model management / decommissioning risk**: governed model catalog + Unity Gateway routing; switch per request; Playground to compare a replacement; evaluation runs per model before promoting.
- **Evaluation framework (hybrid)**: deterministic gates + weighted rubric + LLM judges, versioned golden set, CI gate; verdict is evidence, promote is human.
- **Observability / production monitoring**: every call tagged (use case, activity, prompt version, run), cost per model, latency percentiles, filters and drill-down identical to the Lakeview dashboard; the same tables feed drift monitoring later.
- **Prompt registry**: versions and `@champion` in Unity Catalog, MLflow-style UI with compare; review -> approve -> publish from the app, bound to evaluation evidence; the agent and the Playground serve only the published version.
- **Knowledge / context**: grounded retrieval with refusal, semantic cache for repeated guidance questions.
- **Build vs buy**: own agent on managed Databricks building blocks (MCP, Genie, Vector Search, Lakebase); Agent Bricks comparison is the next step.
