# Roadmap and later work

What is not on the board yet. An item moves to the board (with an owner) in a planning pull request. Agreed
2026-11-29, statuses checked 2026-12-20 (X-60); the original table is in `archive/state-2026-12-20.md`.

**Goal:** a framework on the platform that lets developers build, evaluate and release their own agents, owning
use cases, golden datasets, prompts and scorers as platform data. **Principles:** owned, versioned and diffable;
every run pins the versions it used; approvals bind to that evidence; common rules cannot be removed by a use
case owner. **Portability first** (R13): every item goes through the ports in `docs/portability.md`.

## Done

| # | Item | Delivered by |
|---|---|---|
| R1 | Golden sets owned by developers | built 2026-11-29 |
| R2 | Use cases created in the app | US0-US11 (`docs/spec-use-case-studio.md`) |
| R3 | Scorer library: common and own | US3-US5 |
| R4 | Ownership and access hierarchy | AC0-AC13, X-44, UM0-UM4 (`docs/spec-access-control.md`, `docs/spec-user-org-management.md`) |
| R11 | AI-assisted authoring studio | US7-US11 |
| R13 | Portability ports | steps 1-6 (`docs/portability.md`); Postgres is the second target |
| R14 | Pagination on every list | ADR-022, shared `Pagination` |

## Open

| # | Item | What is left |
|---|---|---|
| R5 | Golden-set governance | Flag published versions whose approval used an older golden version; one-click re-evaluation; optional rule: approvals only on the golden set |
| R6 | Agents as first-class artifacts | Agent registry exists (X-5, AG2-AG7); still open: agent versions with trace-based evaluation (tool-call correctness, groundedness) and the review and publish gate; Playground runs agents |
| R7 | Dataset tooling | CSV upload (US6) and templates (X-45) done; open: Excel import, cases from traces, duplicate detection, dataset aliases (`@golden`, `@regression`) |
| R8 | Scale and navigation | Use case pages (X-28) and pagination done; open: search everywhere |
| R9 | Platform plumbing | Multi-team schemas, promotion dev → prod of use cases, datasets and prompts |
| R10 | Environment seeding policy | dev: optional starter bundle; UAT and prod: structures only, artifacts arrive by promotion (R9) |
| R12 | Formats and templates | Templates done (X-45), scorer schema exists; open: published JSON schemas for records and use cases, a *Formats* page |
| R15 | Lift-and-shift tooling | The seed pack is the first slice; open: platform export/import, MLflow history, validation, cutover runbook |
| R1a | Auto-adopt on first evaluation | The first evaluation adopts the golden set as v1 |
| R1b | Seed-run equivalence | Runs on the seed file shown as equivalent to golden v1 |
| A10 | `lighthouse prompt register` | Planned in `docs/developer-workflow.md`; registration is via `scripts/register_prompt.py` or the app today |
| US12 | Python scorers written by the studio | On the board as later |
| AG6 | Automated prompt delivery to agents | On the board as later, with the client's team |

## Dropped 2026-12-20 (X-60)

The workspace v2 items that assumed Kong reached from Databricks through an ngrok tunnel and our own backups
for Databricks services: S1, S2, B1, B2, B4-B9, B7a, B10, D1 (superseded by ADR-027, the app without Kong, and
the AI gateway plan AG0, Nebula controlling the client's own Kong); S3 and E1 became A15-A17 in `state.md`.
