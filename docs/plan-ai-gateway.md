# Implementation plan: AI gateway controlled from Nebula (AG5, AG8 to AG20, AG22, AG23)

**Status:** planned 2026-12-24. What is built, and *Done when*, is in `docs/spec-ai-gateway.md`; the Work board has the status.

## Who

**DevOpsTL** clarifies and decides with others: questions, licence, operating guide, the Kong or Unity decision; and reviews DevOps' pull
requests. **DevOps** builds, core to page. The Lead merges.

## Waves

| Wave | DevOpsTL | DevOps | At the end |
|---|---|---|---|
| 1 | **AG22** guide, **AG9** decision, **AG1** answers | **AG10** adapter, **AG8** trace ID | Nebula knows what the gateway can do |
| 2 | **AG23** licensed Kong | **AG12** limits, **AG11** publish a model (after MM8, TL) | models and limits set in Nebula only |
| 3 | reviews, starter rules with the use case owners | **AG14** rules, **AG15** page | prompt rules, tested and approved |
| 4 | | **AG13** fallback, **AG16** output check, **AG17** personal data, **AG18** results, **AG5** budgets | everything on a licensed Kong |
| Later | AG19, AG20: get the answers | AG19, AG20, MM7 gradual traffic | |

Waves 1 to 3 run on the open-source Kong of the local stack, except watching (G-15). Wave 4 needs AG23.

## Who works where

| Area | Files | Also touched by |
|---|---|---|
| Adapter | `platform/gateway_admin.py`, `tests/gateway_contract.py` | – |
| Core | `platform/gateway_models.py`, new `gateway_limits.py`, `gateway_guardrails.py`; `platform/kong_usage.py` | – |
| Model calls | `gateway.py` | **MM8** (TL): AG8 starts from a fresh `dev`, whoever merges second adapts |
| API | `api/gateway_agents.py` and new route files, `permissions.py`, `errors.py` | X-92, X-93 (Lead) move code out of `services.py` and `app.py`: put new routes in their own files |
| Web | `GatewayAccess.tsx`, new `Guardrails.tsx`; in AG11 `ModelForm.tsx` | X-100 (Lead), MM items (TL, SDE3) in Model Management |
| Service | `src/lighthouse_guard` (AG16) | Q13 (folder layout) |

## Bringing it into an environment

1. The operators set up Kong from the guide (AG22): account, workspace, provider connections, log.
2. Revisions with or before the code. Connect on the AI Gateway page; run the connection test; read what is available.
3. Publish one model and one agent; compare with the usage page. Then the rest.
4. Guardrails: watch for some days, read the results (AG18), then a second person approves blocking.

**Way back:** each guardrail has *Off*, each limit and fallback can be removed, an alias goes back to its earlier model. Disconnecting Nebula
leaves Kong running with the last settings.

## Risks

| Risk | What we do |
|---|---|
| The client uses Konnect after all | One adapter knows Kong, contract tests, AG20. Ask now (AG1), at the latest before installing |
| No licence for development | AG5, AG13, AG16, AG17 wait; the other items do not |
| Another tool's full sync deletes our objects | Tag limit in the guide, tried in AG22; the regular check puts settings back, but **not agent keys** |
| One developer for all the building | About 25 to 35 developer days in a row; TL or SDE3 can take AG15 or AG18 |
| The Admin API is reachable by others | Private network, TLS, limited account; the connection test warns |
| The output check delays streamed answers | Measured first; the Lead decides before the rest is built |

## Questions still open

Konnect or self-hosted, version and licence, Redis, log destination (AG1). Confirmed by the Lead on 2026-12-24: G-14, G-16, G-18, priority P1.
