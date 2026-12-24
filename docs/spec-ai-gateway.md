# Spec: Nebula as the control side of the AI gateway (AG)

**Status:** **AG0-AG4, AG7 and B3 done** (#115-#121, #117); AG1 and AG5 open, AG6 later. **Extended 2026-12-24 (AG21):** AG8 to AG20, AG22 and AG23, so that models, limits, fallback and guardrails are set in Nebula too; order, files, rollout and risks: `docs/plan-ai-gateway.md`. Originally proposed 2026-12-17 (product lead: the Lead). Agreed with the Lead on 2026-12-17.
Changes the *AI Gateway* line of `docs/spec-workspace-v2.md` ("read-only; no gateway admin from the app") and
takes over its item **B3**.

Items, owners and order are under *Work items*; their rows are on the Work board, `docs/ledger/board.md`.
Shared numbers claimed here:
- **ADR-039** (AG2)
- **Alembic revisions 0022** (AG2), **0023** (B3), **0024** (AG4), **0025** (AG7) and **0031** (AG5)
- **coupling map 1.18.0** (AG2), **1.19.0** (B3), **1.20.0** (AG4)
- since AG21: **ADR-058** (AG9), **ADR-059** (AG11), **ADR-060** (AG14); **revisions 0043** (AG8), **0044** (AG11), **0045**
  (AG12), **0046** (AG13), **0047** (AG14), **0048** (AG18). The other items claim the next free coupling-map version when they start.

## How to pick up an item

1. `git switch dev && git pull`, then `python3 scripts/setup_local.py`; or `/next-item`.
2. **Read before building** (the assistant too): the item's section; the decisions G-1 to G-18; *Who controls what*; *Data* and
   *API*; *Rules for every item*; the item's wave in `docs/plan-ai-gateway.md`.
3. A question this file does not answer goes to the Lead; the answer is added here in the same pull request.

## Why

Agents, models and keys are configured in Kong by hand today, so Kong and the registry can drift apart. All calls
share one key, so Kong cannot tell one agent from another, and nothing reads Kong's log. People should configure
agents, model aliases, access and budgets in one place, and a spent budget must stop an agent's model calls.

## Decisions

| # | Decision |
|---|---|
| G-1 | **Nebula sets the rules, Kong applies them.** No model call waits for Nebula. When Nebula is down, registered agents keep working; only changes and new agents wait. |
| G-2 | **The registry is the source of truth.** Saving updates Kong through its Admin API; a regular check compares Kong with the registry and repairs differences. Nebula touches only the Kong objects it created (tag `managed-by:nebula`), and the model name behind an alias (AG4). |
| G-3 | **One identity and key per agent.** Kong knows the agent by its key. The key is shown once and never stored or logged by Nebula. Retiring an agent removes its access. |
| G-4 | **Kong never holds prompt text.** In this phase a developer copies the published prompt into the agent. Kong records only the prompt's name and version. |
| G-5 | **The agent reports its prompt version** in the header `X-Nebula-Prompt: <name>@<version>`, because a pasted copy can be older than the published one. The agent's name is proven by its key; the prompt version is what the agent says. |
| G-6 | **Budgets are counted by Kong** with AI Rate Limiting Advanced (paid: AI Gateway Enterprise), shared between nodes through Redis. |
| G-7 | Automated delivery of prompts to agents is a later phase, after a session with the client's team. It must not make agents depend on Nebula at run time. |

| G-8 | **Built against Kong's Admin API** (self-hosted Kong), in the development environment first. Konnect, Kong's hosted control plane, is a second adapter (AG20), built only if a deployment uses it. |
| G-9 | **One owner per setting.** What Nebula sets is changed only in Nebula, what the platform's operators set only in their tool. Neither writes the other's objects; a full sync of another tool is limited to that tool's own tag. |
| G-10 | **No service in the path of a model call is part of the Nebula app.** The output check (AG16) is a small service of its own next to the gateway. This keeps G-1 true. |
| G-11 | **Nebula never sees provider credentials.** The operators define *provider connections* (name, provider, address or region, reference to the secret); Nebula picks one by name. |
| G-12 | **Only allowed models reach the gateway.** Publishing asks the model register (MM8) first, in its mode: off, warn or enforce. |
| G-13 | **Guardrails sit on models, limits on agents.** For one type of plugin Kong runs only the most specific one, so a guardrail on an agent would switch the model's off. |
| G-14 | **Guardrails are managed in Nebula, not in Git** (assumed): versions, test cases, approval, history, and an export as a file. |
| G-15 | **A guardrail watches before it blocks, where the gateway can watch.** Blocking needs passed test cases and the approval of a second person. Open-source Kong 3.9 (local stack) cannot watch: there the page offers only blocking and says so. |
| G-16 | **Who approves** (assumed): permission `gateway.guardrail.approve`, given to organization admins and checked in Platform Team, because a model serves every organization. Nobody approves their own version; a superadmin may (ADR-045), and it is recorded. |
| G-17 | **The page offers only what this gateway can do.** The adapter reports it from the gateway's version and plugins; a missing one is shown with the reason, never as an error. |
| G-18 | **First release** (assumed): models, agents and limits, and prompt rules in watch mode where the gateway has it. Blocking, personal data, output checks and budgets follow. |

G-14, G-16 and G-18 were recommended and not yet confirmed by the Lead in so many words; merging this plan confirms them.

**Rejected:** guardrails on or off per agent (G-13); writing to Kong with `deck` from Nebula (it replaces whole sets of objects); the
output check inside the app (G-10). Also rejected: Kong asking Nebula before every call. It stopped traffic on the next call in our test, but ties every
model call to Nebula being up.

## Who controls what

| Setting | Set in | Items |
|---|---|---|
| Models: alias, model behind it, publish and remove | **Nebula** | AG4, AG11 |
| Agents, keys, which models they may call, stop and resume | **Nebula** | AG2, AG4, AG7 |
| Request and size limits, fallback order, token budgets | **Nebula** | AG12, AG13, AG5 |
| Guardrails: prompt rules, personal data, output checks, content safety | **Nebula** (on or off, thresholds, models) | AG14 to AG17 |
| Call tags, prompt version, trace and conversation ID | sent by the caller, read by Nebula | B3, AG3, AG8 |
| Usage, guardrail results, version and health of the gateway | shown in Nebula only | B3, AG10, AG18 |
| Servers, network, TLS, licence, Redis, provider credentials, log destination | **operators** | AG22 |
| The services behind the personal-data, output and content-safety checks | **operators** (hosting) | AG16, AG17, AG22 |
| Blocking calls that go round the gateway | **operators** (network rules) | AG22 |

Later, not planned here: vendor agents that cannot send our headers, and routing by the content of a call.

## How it works

1. A person creates or edits an agent. Nebula saves it, then writes to Kong: a consumer (agent and organization as
   tags), its key, the model aliases it may use and, from AG5, its budget.
2. The page shows *In sync*, *Waiting* or *Failed* with the reason. A failed write never undoes the save; it is
   tried again.
3. The agent calls Kong with its key, a model alias and the prompt header.
4. Kong writes one log record per call to a file, queue or storage, **not to Nebula**. Nebula reads from there into
   `gateway_usage`, so records written while Nebula is down are read later.

**Never in the log or our tables:** keys, authorization headers, prompt text, answers.

## When something is down

| Down | Still works | Waits |
|---|---|---|
| Nebula | Calls of registered agents, budget limits in Kong | New agents and changes; Observability catches up |
| Kong's control plane (hybrid mode) | Calls, with the last saved settings | Changes from Nebula |
| Redis | Calls; each Kong node counts by itself | An exact total, so an agent can overspend |

## What was measured (2026-12-17)

Throwaway open-source Kong 3.9.3 (Postgres, two or three nodes on one laptop, a fake model); removed afterwards.

| Change | Time until every node applied it |
|---|---|
| New agent and key | about 4 s |
| Model alias points to another model | up to 5 s |
| Stop by a blocking plugin on the agent | 0.5 to 21 s |
| Stop by removing the agent from the allowed group | at once on the node that got the change, up to 20 s on another |

The log record of a call held the agent, its tags, the alias, the prompt header, tokens, cost and status, without
the key. A call refused for a wrong key is logged without an agent.

**From Kong's documentation, not tested:** everything about the paid edition, hybrid mode and Redis.

## Open-source Kong and the paid edition

| Part | Open source (local stack) | Paid edition (client) |
|---|---|---|
| Admin API | Yes; no sign-in of its own, so it must be reachable only from the platform | Yes, with accounts and roles |
| Agents, keys, aliases, logs | Yes | Yes |
| Budgets in tokens or cost | No: the page says budgets are not available on this gateway | Yes, with the AI Gateway Enterprise licence |

A budget can be slightly overspent: Kong counts a call after its answer, so calls already running still finish.
Kong 3.x documents windows in seconds (30 days); calendar months are documented for AI Gateway 2.x.

## Questions for the client's Kong team (AG1)

1. Does the licence include AI Gateway Enterprise?
2. Which version, and is it hybrid mode, one cluster with a database, or Konnect?
3. Can Kong get a Redis? None is provisioned today.
4. May Nebula have its own limited Admin API account and a private network path to it?
5. Where do Kong's logs go today, and may Nebula read them?
6. Does another tool write to the same Kong? A full decK sync would delete what Nebula created.

## Work items

| # | Item | Owner | Size | After | Done when |
|---|---|---|---|---|---|
| AG0 | This plan | Lead | S | – | merged |
| AG1 | Ask the client's Kong team the six questions; record the answers | DevOpsTL | S | – | answers in the ledger |
| AG2 | `GatewayAdmin` port with the Kong Admin API: agent identity, key (create, replace, remove), sync status, regular check and repair; Agents and AI Gateway pages | Lead | L | AG0 | an agent made in Nebula calls a model through local Kong with its own key; a change made by hand in Kong is repaired; retiring ends its access · **done (ADR-039)**; its model aliases follow in AG4 |
| B3 | Kong logs → `gateway_usage` (`UsageSource` `kong_log`), with agent and prompt version; read by the app and by `platform usage sync` (other places for the log, such as a queue or S3, after question 5) | Lead (from the TL) | M | AG2 | calls appear in Observability within a minute, once each; no keys or prompt text |
| AG3 | *Copy prompt* with the header; the platform's own agents name their version in the call tags; the published version shown under an older one | Lead | M | B3 | an agent on an old version is visible on its page |
| AG4 | Model aliases edited in Nebula, and which agents may use which | Lead | M | AG2 | an alias points to another model without a change in any agent · **done (ADR-039)** |
| AG5 | Budget per agent and per organization, warning before the limit; a spent budget uses the stop of AG7 | DevOps | L | AG10, AG23, AG7, B3 | on a licensed Kong, calls are refused after the budget is spent and resume when it is raised |
| AG7 | An administrator stops an agent's model calls and lets them resume; a paused agent is stopped too | Lead | S | AG4 | a stopped agent's calls are refused within seconds, through Kong and inside the app; only an administrator resumes it · **done (ADR-039)** |
| AG6 | Later: automated prompt delivery, with the client's team | SDE3 | – | AG3 | not this phase |

AG2 to AG4 and B3 are built and tested on the local stack. AG5 needs a licensed Kong (AG23).
Manual stop and resume need no licence (AG7). Dollar budgets need contract
prices: the ones in `config/model_pricing.yaml` are placeholders.

## Data (since AG21)

Every table is append-only with the newest row counting, as `gateway_model` is, unless said otherwise.

- **`gateway_usage.trace_id`, `.conversation_id`** (0043, AG8): from the call's headers; empty for older calls. Also in the view.
- **`gateway_route`** (`{mkt}`, 0044, AG11): `change_id`, `route`, `provider_connection`, `model`, `action` (`publish`, `remove`),
  `changed_by`, `changed_at`. No address and no credential.
- **`gateway_limit`** (`{mkt}`, 0045, AG12): `change_id`, `subject_type` (`agent`, `route`), `subject_id`, `kind`
  (`requests_per_minute`, `request_kilobytes`), `value` (empty: no limit), `changed_by`, `changed_at`.
- **`gateway_fallback`** (`{mkt}`, 0046, AG13): `change_id`, `route`, `position`, `provider_connection`, `model`, `changed_by`, `changed_at`.
- **`gateway_guardrail`** (`{mkt}`, 0047, AG14): one row per version: `guardrail_id`, `version`, `kind`, `name`, `settings` (JSON),
  `routes`, `mode` (`off`, `watch`, `block`), `status` (`draft`, `approved`, `rejected`, `replaced`), `test_result`, `created_by`,
  `created_at`, `decided_by`, `decided_at`, `reason`. **`gateway_guardrail_case`**: `case_id`, `guardrail_id`, `text` (synthetic only),
  `expected` (`pass`, `stop`).
- **`guardrail_event`** (`{obs}`, 0048, AG18): `gateway_request_id`, `event_time`, `guardrail_id`, `version`, `route`, `agent_id`,
  `org_id`, `outcome` (`watched`, `blocked`, `masked`, `error`), `latency_ms`. Never the text that was found.

## API (since AG21)

| Route | Who | Item |
|---|---|---|
| `GET /api/platform/gateway/capabilities` | `dashboard.view` | AG10 |
| `POST /api/platform/gateway/models` `{route, provider_connection, model}` | `gateway.model.manage` | AG11 |
| `DELETE /api/platform/gateway/models/{route}` with `GET .../{route}/impact` | `gateway.model.manage` | AG11 |
| `PUT /api/platform/gateway/models/{route}/limits` | `gateway.model.manage` | AG12 |
| `PUT /api/agents/marketplace/{agent_id}/gateway-limits` | `org.settings.manage` | AG12 |
| `PUT /api/platform/gateway/models/{route}/fallback` | `gateway.model.manage` | AG13 |
| `GET /api/platform/gateway/guardrails`, `GET .../{id}` | `dashboard.view` | AG14 |
| `POST .../guardrails`, `POST .../{id}/versions`, `POST .../{id}/test` | `gateway.guardrail.edit` (new; Platform Team) | AG14 |
| `POST .../{id}/versions/{version}/decision` `{approve, reason}` | `gateway.guardrail.approve` (new; Platform Team) | AG14 |
| `POST .../{id}/off` with `GET .../{id}/impact` | `gateway.guardrail.approve` | AG14 |
| `GET .../{id}/export` | `gateway.guardrail.edit` | AG14 |
| `GET /api/platform/gateway/guardrails/results` | `dashboard.view`; events of the active organization only | AG18 |

`capabilities` answers `{version, edition, features: {<feature>: {available, reason}}}` with the features `publish`,
`request_limit`, `size_limit`, `fallback`, `token_budget`, `prompt_rules`, `watch`, `output_check`, `personal_data`, `content_safety`.
Every later page reads it.

## Rules for every item

- **All knowledge of Kong stays in the adapter** (`platform/gateway_admin.py` and what is split from it). Tables, routes, pages and
  notices speak of models, agents, limits and guardrails, never of plugins or consumers.
- **The adapter contract tests** (AG10) grow with every new port method; the fake, the Kong adapter and a later Konnect adapter pass the
  same ones. Before adding a setting, look up whether Konnect has it too and write a difference into this file.
- **Read, change, write back only our own objects** (tags `managed-by:nebula` and `nebula-env:<env>`). Never write a whole set.
- **Saving never waits for the gateway** and never fails because of it: status *In sync*, *Waiting*, *Failed*; the regular check repairs.
- **Tested for real on the local Kong** where it has the plugin. What needs a licence is tested on the Kong of AG23, and the pull
  request says so; a recorded schema alone is not proof.
- **No prompt or answer text** in a log or table, also not from Kong: `log_blocked_content` and payload logging stay off.

## Items since AG21

Sizes: S up to 1 developer day, M 2-3, L more (split it when it does not fit one review).

| # | Item | Owner | Size | After |
|---|---|---|---|---|
| AG21 | This plan, the roles DevOps and DevOpsTL, the board rows | Lead | S | – |
| AG22 | Operating guide: who owns which gateway object, access, network, logs | DevOpsTL | S | AG21 |
| AG9 | Decision: Kong alone, or together with Unity AI Gateway | DevOpsTL | S | AG21 |
| AG23 | A licensed Kong for development, and what it can do | DevOpsTL | S | AG22 |
| AG8 | Trace and conversation ID on every model call | DevOps | S | AG21 |
| AG10 | Adapter: capabilities, shared contract tests, limited account | DevOps | M | AG21 |
| AG11 | Publish, change and remove a model in the gateway from Nebula | DevOps | L | AG10, MM8 |
| AG12 | Request and size limits | DevOps | M | AG10 |
| AG14 | Guardrail rules with versions, test cases and approval; prompt rules first | DevOps | L | AG10 |
| AG15 | Guardrails page | DevOps | M | AG14 |
| AG13 | Fallback order | DevOps | M | AG11, AG23 |
| AG16 | Output check service | DevOps | M | AG14, AG23 |
| AG17 | Personal data and content safety | DevOps | M | AG14, AG23 |
| AG18 | Guardrail results | DevOps | M | AG15 |
| AG19 | Scoring live traffic per prompt version | DevOps | – | AG8 |
| AG20 | Konnect adapter | DevOps | – | AG10 |

### AG1: questions for the Kong team

The six questions above, with these added: is Konnect used or planned; is the version 3.14 or later (the output check starts there).
The answers go into the ledger without names or contract details. Nothing here waits for them, but they are needed **before
anything is installed at the client**.

### AG5: token budgets

**Builds:** revision 0031 (budget per agent and organization, tokens or cost, window, warning share); port methods `put_budget`,
`remove_budget`; Kong's `ai-rate-limiting-advanced` on the agent; warning and *spent* on the agent's page; a spent budget shows as the
stop of AG7 with its own reason. Redis when Kong has several nodes.

**Tests:** contract tests; warning once per window; raising the budget resumes; two nodes count together (on the Kong of AG23); capability
missing → the page says why.

**Done when:** on a licensed Kong, calls are refused after the budget is spent and accepted again when it is raised.

### AG6 (later): automated prompt delivery

See G-7. Not this phase.

### AG8: trace and conversation ID on every model call

**Builds:** `gateway.py` adds `traceparent` (`telemetry.traceparent()`) next to `X-Correlation-ID` for chat, tool turns and embeddings,
and `X-Nebula-Conversation` for a chat turn, only towards Kong. `kong_usage.py` reads both; revision 0043. *Copy prompt* names both
headers for agents outside the platform. The AI Gateway page shows the share of calls without a prompt version, by agent. The local Kong's
log must contain the headers.

**Tests:** headers on all three kinds of call, none when there is no trace; a malformed header is stored as empty; an MLflow trace never
holds more than before; the share counts only the active organization's agents.

**Done when:** from one line in the application log a developer finds the same call in `gateway_usage`, and a page names the agents that
do not report their prompt version.

### AG9: Kong alone, or together with Unity AI Gateway

**Builds:** ADR-058 in `docs/decisions.md`: both options compared on delay, governance, cost record, vendor dependence and
operation, with what was measured and what was only read. Recommendation to start from: Kong alone, one step less in every call and no
Databricks dependency in the call path. `docs/portability.md` follows the decision.

**Tests:** none (a document); the measured delay names its setup.

**Done when:** the Lead has accepted the ADR, and it says what would make us change it.

### AG10: adapter, capabilities and contract tests

**Builds:** the port gets `capabilities()`; the Kong adapter reads version and available plugins (`/`, `/schemas/plugins/<name>`,
including whether a setting such as watching exists) and caches it for minutes. It reads and writes `ai-proxy` **and**
`ai-proxy-advanced`, so today's aliases also work on a licensed Kong. The connection takes a workspace and an account token (there
today) and the connection test names a missing right. `tests/gateway_contract.py`: one set of tests for every adapter. Route
`capabilities`; the AI Gateway page shows version and what is not available, with the reason. Split the adapter by subject if it passes
about 500 lines. Coupling map 1.42.0.

**Tests:** the contract against the fake and the local Kong; an account without rights; a plugin that is missing; an alias with several
targets is shown and not overwritten.

**Done when:** the page says truthfully what the connected Kong can do, and an existing alias on `ai-proxy-advanced` can be changed.

### AG11: publish a model to the gateway

**Builds:** ADR-059, revision 0044; provider connections (G-11) in the profile's `gateway.admin.providers`, with a new line in
`docs/required-config.md`; port methods `put_route`, `remove_route`; a service, route and model plugin per alias, tagged, with the
credential only as a reference. First check that the local Kong resolves such a reference in `ai-proxy`; if it does not, stop and
ask the Lead. *Publish to gateway* in Model Management, Catalog; the register is asked first (G-12). Removing asks first, says which agents,
configurations and evaluations use the alias, and is refused while one does. A hand-made route is never taken over.

**Tests:** publish, change, remove, repair after a change by hand; a name already used by a hand-made route; a model the register refuses,
in each mode; gateway down; two people at once; the credential never appears in an answer, log or row.

**Done when:** a model added in Nebula answers through the gateway within 10 seconds, without anyone opening Kong.

### AG12: request and size limits

**Builds:** revision 0045; requests per minute on the agent, request size on the model (G-13); port methods `put_limit`,
`remove_limit`; fields on the agent's gateway card and the model's row; a refused call reaches the person as a catalogued notice that
names the limit. Counting per node or shared: the page says which, from the connection's setting.

**Tests:** the next call is refused and the minute after accepted (local Kong); empty removes the limit; another organization's agent →
404; a limit survives stop and resume.

**Done when:** an administrator limits one agent in Nebula and the others are not affected.

### AG13: fallback order

**Builds:** revision 0046; an ordered list of allowed models per alias, tried on a timeout or a server error, never on a refusal;
`ai-proxy-advanced` with priorities; usage and the page show which model answered. An alias fixed for evaluations (`upstream_model`) takes
no fallback, because scores must come from one model.

**Tests:** first model down → second answers, and is recorded; a guardrail refusal or a limit does not fall back; the register refuses a
fallback model; a gateway without the feature.

**Done when:** on the Kong of AG23 an agent keeps answering while its first model is switched off, and the page shows it.

### AG14: guardrail rules

**Builds:** ADR-060, revision 0047, the two permissions (G-16); `platform/gateway_guardrails.py` with versions, cases, decision, export and
the regular check; first kind `prompt_rules` (words and patterns to refuse or allow, Kong's `ai-prompt-guard`). Test cases run **through the
gateway** on a temporary check route that answers by itself, so no model is called and Kong's own pattern engine decides; check first
that the guard runs before that answer. Going to `watch` needs passed cases, going to `block` also a second person's approval; switching
off is immediate. A blocked call becomes a catalogued notice.

**Tests:** every step refused without its condition; own approval refused, superadmin recorded; a pattern Kong rejects; a changed rule
made by hand is repaired; two rules of one kind on one model (refused or merged, never silently dropped); a long prompt over the
plugin's body size; gateway without `watch`.

**Done when:** a prompt-injection rule written in Nebula stops its test cases on the local Kong and lets the others pass, and its history
says who approved it.

### AG15: guardrails page

**Builds:** *Guardrails* under AI Gateway: list (paginated) with kind, models, mode and status; editor with test cases and their
result; review dialog with what changes; *Off* with `ConfirmDialog` and `/impact`; export. Features the gateway lacks are shown with
the reason.

**Tests:** the UI checks and `npm run a11y`; `useAccess().can()` hides what a person may not do; 1440 px; the steps in `docs/demo-script.md`.

**Done when:** an administrator writes, tests and submits a rule and a second one approves it, without help.

### AG16: output check service

**Builds:** `src/lighthouse_guard`, a small service of its own (G-10) with its own module rules and import contract: it receives an answer
and says pass or stop. Checks: decision wording and required format, reusing the existing guardrail and scorer code of core, not copies.
Its rules are per use case, so nothing shared names claims. Kind `output_check` (Kong's `ai-custom-guardrail`), with the behaviour when the
service is down as a setting: refuse for decision wording. **Measure the delay first,** above all for streamed answers, which must be held
back to be checked; report the number to the Lead before building the rest.

**Tests:** the sentences of X-78; a streamed answer; service down in both settings; concurrent calls; no answer text in its log.

**Done when:** on the Kong of AG23 an answer that states a claim decision does not reach the caller, and the added delay is recorded.

### AG17: personal data and content safety

**Builds:** kinds `personal_data` (mask or refuse; Kong's `ai-sanitizer`) and `content_safety` (`ai-aws-guardrails`): which categories,
which models, mode. The operators host the service or create the cloud guardrail; Nebula stores its reference only.

**Tests:** synthetic names, numbers and addresses masked before the model sees them; the service down; settings the gateway refuses.

**Done when:** on the Kong of AG23 a synthetic member number is masked on its way to the model, switched on from Nebula.

### AG18: guardrail results

**Builds:** revision 0048; `guardrail_event` from the gateway's log, read with the usage; share blocked and watched, added delay, and *false
alarm* marked by a reviewer, by rule and version, on the Guardrails page.

**Tests:** each event once; an unknown rule; another organization's events are not counted; no found text stored.

**Done when:** before a rule goes from watch to block, the approver sees how many real calls it would have stopped.

### AG19 (blocked): scoring live traffic per prompt version

Needs an agreement on reading stored prompts and answers of live calls with the client's information security team.

### AG20 (blocked): Konnect adapter

Only if a deployment uses Konnect. A second adapter that passes the contract tests, its connection settings, and a new look at budgets and
log reading. Settings are written again from Nebula; **agents need new keys**, because Nebula never stores them. Needs a test
gateway and an access token.

### AG22: operating guide

**Builds:** `docs/kong-operations.md`: the table *Who controls what* as concrete objects and tags; how the operators' `deck` or Terraform is
limited to their own tag, with a tried example; the Admin API private, with TLS and an account limited to one workspace;
provider connections and secret references; Redis; where the call log goes and which fields and headers it needs; network rules against
calls round the gateway; upgrade and way back. The gateway's low-level design (kept outside the repository) is corrected to match.

**Tests:** the limited sync is tried on the local Kong: Nebula's objects survive it.

**Done when:** an operator sets up a Kong for Nebula from this page alone, and a sync from their side deletes nothing of ours.

### AG23: a licensed Kong for development

**Builds:** a licence for the development environment (outside the repository, never in it); an optional Compose override that starts
that Kong next to the local one; a result table in `docs/kong-operations.md`: version, and for each feature of `capabilities` whether it
works, what it needs and its measured delay. Terraform, licence file and hosts stay out of git.

**Tests:** each plugin of AG5, AG13, AG14 (watching), AG16 and AG17 called once with synthetic text.

**Done when:** DevOps can test those items without waiting for the client. If no licence is given, this row becomes `blocked` with the
reason.

## KPIs (added to `docs/metrics.md` by the items that build them)

- **Gateway sync delay** (seconds from save to *In sync*; target < 10 locally) – AG2
- **Differences repaired** (count per day; target 0) – AG2
- **Log delay** (seconds from call to `gateway_usage`; target < 60) – B3
- **Calls without a known agent or prompt version** (% of calls; target < 5) – B3, AG3
- **Overspend after a budget is spent** (% of the budget; target < 2) – AG5
- **Time to publish** (seconds from *Publish* to the first answer through the gateway; target < 10) – AG11
- **Settings changed by hand in the gateway** (count repaired per week; target 0) – AG10
- **Fallback share** (% of calls answered by another than the first model) – AG13
- **Guardrail block rate, false alarms and added delay** (per rule and version) – AG18
- **Calls without a trace ID** (% of calls; target < 5) – AG8
- **Time to stop** (seconds from limit or admin stop to the last accepted call; measured on the client's edition first) – AG5
