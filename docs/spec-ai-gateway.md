# Spec: Nebula as the control side of the AI gateway (AG)

**Status:** **AG0-AG4, AG7 and B3 done** (#115-#121, #117); AG1 and AG5 open, AG6 later (checked 2026-12-20, X-60). Originally proposed 2026-12-17 (product lead: the Lead). Agreed with the Lead on 2026-12-17.
Changes the *AI Gateway* line of `docs/spec-workspace-v2.md` ("read-only; no gateway admin from the app") and
takes over its item **B3**.

Items, owners and order are under *Work items*; their rows are on the Work board in `docs/ledger.md`.
Shared numbers claimed here:
- **ADR-039** (AG2)
- **Alembic revisions 0022** (AG2), **0023** (B3), **0024** (AG4), **0025** (AG7) and **0031** (AG5)
- **coupling map 1.18.0** (AG2), **1.19.0** (B3), **1.20.0** (AG4)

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

**Rejected:** Kong asking Nebula before every call. It stopped traffic on the next call in our test, but ties every
model call to Nebula being up.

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
| AG1 | Ask the client's Kong team the six questions; record the answers | Lead | S | – | answers in the ledger |
| AG2 | `GatewayAdmin` port with the Kong Admin API: agent identity, key (create, replace, remove), sync status, regular check and repair; Agents and AI Gateway pages | Lead | L | AG0 | an agent made in Nebula calls a model through local Kong with its own key; a change made by hand in Kong is repaired; retiring ends its access · **done (ADR-039)**; its model aliases follow in AG4 |
| B3 | Kong logs → `gateway_usage` (`UsageSource` `kong_log`), with agent and prompt version; read by the app and by `platform usage sync` (other places for the log, such as a queue or S3, after question 5) | Lead (from the TL) | M | AG2 | calls appear in Observability within a minute, once each; no keys or prompt text |
| AG3 | *Copy prompt* with the header; the platform's own agents name their version in the call tags; the published version shown under an older one | Lead | M | B3 | an agent on an old version is visible on its page |
| AG4 | Model aliases edited in Nebula, and which agents may use which | Lead | M | AG2 | an alias points to another model without a change in any agent · **done (ADR-039)** |
| AG5 | Budget per agent and per organization, warning before the limit; a spent budget uses the stop of AG7 | Lead | L | AG1, AG7, B3 | on a licensed Kong, calls are refused after the budget is spent and resume when it is raised |
| AG7 | An administrator stops an agent's model calls and lets them resume; a paused agent is stopped too | Lead | S | AG4 | a stopped agent's calls are refused within seconds, through Kong and inside the app; only an administrator resumes it · **done (ADR-039)** |
| AG6 | Later: automated prompt delivery, with the client's team | – | – | AG3 | not this phase |

AG2 to AG4 and B3 are built and tested on the local stack. AG5 needs a licence or the client's test gateway.
Manual stop and resume need no licence (AG7). Dollar budgets need contract
prices: the ones in `config/model_pricing.yaml` are placeholders.

## KPIs (added to `docs/metrics.md` by the items that build them)

- **Gateway sync delay** (seconds from save to *In sync*; target < 10 locally) – AG2
- **Differences repaired** (count per day; target 0) – AG2
- **Log delay** (seconds from call to `gateway_usage`; target < 60) – B3
- **Calls without a known agent or prompt version** (% of calls; target < 5) – B3, AG3
- **Overspend after a budget is spent** (% of the budget; target < 2) – AG5
- **Time to stop** (seconds from limit or admin stop to the last accepted call; measured on the client's edition first) – AG5
