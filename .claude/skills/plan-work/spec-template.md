# Spec: <topic> (<PREFIX>)

**Status:** planned <date> (product owner: the Lead). <What it builds on, with ADRs.> Shared numbers claimed here:
<revision 00NN (item), ADR-0NN (item), coupling map, or "none">. <Order and rollout: `docs/plan-<topic>.md`.>

## How to pick up an item

1. `git switch dev && git pull`, then `python3 scripts/setup_local.py`; or `/next-item`.
2. **Read before building** (the assistant too): the item's section; the decisions, data and API below; *Rules for every
   item*; the item's wave in the implementation plan, if there is one.
3. A question this file does not answer goes to the Lead; the answer is added here in the same pull request.

## What people get

<Who has which problem, and what they can do afterwards. What exists already and is reused, with file names.>

## Decisions

| # | Decision | Why |
|---|---|---|
| <PREFIX>-D1 | **<The decision.>** | <The reason, with the fact or file that led to it. Mark an assumed one "(assumed)".> |

## Data

<Tables and columns with meaning, revision, history, what is never stored.>

## API

| Route | Who | Item |
|---|---|---|
| `GET /api/...` | `<permission>` | <PREFIX>1 |

<The shape of an answer another item builds on.>

## Rules for every item

<Only what is particular to this topic; the project rules apply anyway.>

## Work items

Sizes: S up to 1 developer day, M 2-3 developer days. *After* names every prerequisite; remarks go in brackets.

| # | Item | Owner | Size | After |
|---|---|---|---|---|
| <PREFIX>0 | This spec and the Work board rows | Lead | S | – |
| <PREFIX>1 | <name> | <TL or SDE3> | S | <PREFIX>0 |

### <PREFIX>1: <name>

**Builds:** <data, core, API, UI, docs; names of new classes, routes and files.>

**Tests:** <the refusals, races and failures, not only the good case.>

**Done when:** <what a person can do or see that they could not before.>
