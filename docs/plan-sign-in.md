# Implementation plan: sign-in (SI1 to SI5)

**Status:** planned 2026-12-23. What is built, and *Done when*, is in `docs/spec-sign-in.md`; the Work board has the status.

## Waves

| Wave | TL | SDE3 | Lead | At the end |
|---|---|---|---|---|
| 1 | **SI1** account and password service | model management meanwhile | X-74, X-75 | System exists, without a door |
| 2 | **SI2** routes and sessions | **SI4** shipped prompts and agents | | the API signs System in; defaults have an owner |
| 3 | | **SI3** sign-in page | | a new installation opens in the browser |
| 4 | | | **SI5** settings, then **AC12** on Databricks | ready for a client workspace |

SI2 pushes its request and answer models first, so SI3 can be prepared on them; SI3 starts when SI2 is merged.

## Who works where

| Area | TL | SDE3 | Lead |
|---|---|---|---|
| Core | `access/passwords.py`, `signin.py`, `runtime.py`, `store.py`, `admin.py` | `platform/defaults.py` (new), `scripts/setup_local.py` in SI4 | profiles, doctor |
| API, web | `api/auth.py`, `errors.py`, `permissions.py` | `components/Access.tsx`, `AccessPages.tsx` | – |

X-74, X-75 and X-141 (names) change `providers.py`, `signin.py` or `auth.py`: SI2 starts after them. SI1 and SI4 both touch `setup_local.py`, one after
the other. X-97 (access store split) is not started while SI1 or SI2 is open.

## Bringing it into an environment

1. Put `LIGHTHOUSE_SECRETS_KEY` and `LIGHTHOUSE_SYSTEM_PASSWORD` into the environment's secret store; a different password per
   environment, never one that was sent in a message.
2. Apply the revisions with or before the code; run the bootstrap and the defaults step.
3. Mode `audit`: nothing is blocked; System signs in, changes the password, adds a personal superadmin and the org admins.
4. The personal superadmin signs in with SSO, reviews who would be refused, and suspends System.
5. Mode `enforce`. Way back: `audit` or `off` in the configuration; no data changes.

Locked out: `lighthouse access system-password` by someone with access to the database.

## Risks

| Risk | What we do |
|---|---|
| System becomes everybody's account | Hint on *Platform roles*, doctor line, step 4 above |
| `enforce` shuts out people who work today | `audit` first; doctor and access audit show who has no role |
| The secrets key changes | Stored passwords no longer open; the reset command sets a new one |
| A client has no SSO | Not covered by this version (SI-D4); found in the first conversation about the workspace |
| Studio not usable right after installation | The notice names the prompt that waits; approving is a step in the runbook |

## Questions still open (assumed as recommended)

Passwords for System only; 7 days for Remember me and 8 hours for superadmins; the personal default superadmin stays; System
also owns the Claims Copilot and its prompt; priority P1.

## KPIs (defined in `docs/metrics.md` by the items)

Installations where System is still active 7 days after `enforce`; failed password sign-ins and waiting times; shipped prompts
and agents without an owner; time from migration to the first personal superadmin.
