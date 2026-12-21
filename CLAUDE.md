# Lighthouse POC engineering guide

## Objective

Build an extendable Python-first proof of concept for prompt authoring/versioning and evaluation for a claim-settlement preparation assistant. Engineers create prompt versions, test with approved models, evaluate app/prompt/model combinations against a versioned golden set, inspect evidence, and record human approval before publishing.

## Scope and safety

**Platform first.** Lighthouse is an agentic platform: developers build prompts, datasets, scorers and agents on it for any use case in **life and medical insurance** (not auto, home or general insurance): underwriting, policy service, member questions, prior authorization, claims and others. Everything shared (studio prompts, starter texts, model names, UI wording, errors) names no single use case; claims content is an example use case only. New shared test data covers more than claims.

Synthetic cases cover short-term disability, long-term disability, life, accident, critical illness, and dental. The assistant summarizes supplied facts, lists evidence received, flags case-specific missing/conflicting items, and drafts a handoff for a human claims examiner. It must never decide coverage, eligibility, exclusions, diagnosis, causation, fraud, entitlement, claim validity, or benefit amount. No real policyholder/client data is permitted.

## Rules

The shared rules live in `docs/rules/` (Q12, QD-11): one place, imported here, referenced by every module's context
file. They apply to all modules; a module's own file adds only what is particular to it.

@docs/rules/engineering.md

@docs/rules/team-workflow.md

## Modules (QD-10, ADR-049)

| Module | Folder | Context files | May import |
|---|---|---|---|
| core | `src/lighthouse_poc` (everything except `api`) | `src/lighthouse_poc/AGENTS.md` | itself; never `lighthouse_poc.api` |
| api | `src/lighthouse_poc/api` | `src/lighthouse_poc/api/AGENTS.md` | core |
| web | `apps/lighthouse_demo/web` | `apps/lighthouse_demo/web/AGENTS.md` | nothing outside its folder; the API only over HTTP (`openapi.json`) |
| worker | `src/lighthouse_worker` | `src/lighthouse_worker/AGENTS.md` | core through `lighthouse_poc.jobs`; never the API or the CLI |

Each module folder has `AGENTS.md` (read by Copilot and by Claude Code through the module's `CLAUDE.md`, which imports
it) and `.github/instructions/<module>.instructions.md` (Copilot, scoped by `applyTo`). The boundaries are enforced by
`lint-imports` and `tests/test_module_boundaries.py`; the board's *Area* column names the module(s) of each item.

Update this guide as architecture and conventions settle. Record major decisions in `docs/decisions.md` when introduced.
