---
name: plan-work
description: Plan new work with a maintainer - brainstorm it first without writing anything, then finalise a spec, an implementation plan and the backlog rows that belong together, so that next-item gives each developer the full context. Use when someone wants to plan, brainstorm, scope, write a spec or split work between developers.
---

# Plan work: brainstorm, then spec, plan and backlog rows

Follow `AGENTS.md`. The person decides; you bring facts, options and a recommendation. Go to the next stage only when the
person says so. No code in any of them. The result has one test: a developer who was not in this conversation uses
`next-item` and `build-item` and builds the right thing without asking.

## Stage 1: understand

1. Start from an up-to-date default branch. Read `docs/backlog.md`, `docs/decision-log.md`, open pull requests, existing
   specs (`docs/specs/`), and the code and page as they are today.
2. Say what is already planned or taken and what can be reused, with file names. Check claims about behaviour in the code;
   mark what you did not check as an assumption.

## Stage 2: brainstorm

- Who has the problem, what they do today, the smallest useful first version, what is left out.
- Two or three real options with what each costs, and your recommendation. A few questions at a time, each with a
  recommended answer. An unanswered question is not a decision: list it as open or assumed.
- Raise what applies: who may see, change, approve and undo it; what other organizations see; existing data and running
  installations; two people at once and half-failed changes; every way to do the same thing (page, API, CLI, job, agent);
  slow work as a job; a rule that can stop something in use starts by warning and has a way back; what relies on a thing
  before it is retired; answers you wait for; what must not be in the repository.

For a page, ask how many outside calls (registry, warehouse, database, model) one visit makes. Moving code is planned
as its own item, never mixed with a change in behaviour.

Stop here until the person says to finalise.

## Stage 3: finalise

3. Show the outline: decisions, items with owner, size and order, open and assumed points.
4. **Spec** `docs/specs/<topic>.md`: status; what people get; decisions with their reasons; data; API with permissions; rules
   for every item; a table of work items (item, owner, size, after); and per item *Builds*, *Tests* (refusals and failures
   too) and *Done when*. One item is one pull request a teammate can review in one sitting.
5. **Implementation plan** `docs/specs/<topic>-plan.md` for more than one developer or about five items: waves, who works in
   which files, rollout and way back, risks. Do not repeat the spec.
6. **Backlog rows**, one per item in the order of work. *Notes*: the spec's path; `after <items>` with every prerequisite;
   reserved numbers. `next-item` starts an item only when all of them are done, so split off a part that can start earlier
   as its own item. What waits for an answer from outside is `blocked: <reason>`.
7. **Check it.** Every item of the spec has a row with the same owner and prerequisites; no circle; no number used twice;
   the first item of each developer can start. Then read the first items as their developer, from the row alone, and add
   what is missing.
8. **Decisions** go into `docs/decision-log.md`, with the reason. One pull request `<item>: plan <topic>` with the planning
   item's own row; its description lists the assumed points. A maintainer merges.

## Never

- Write code while planning, or plan around someone else's item.
- Put credentials, client data, e-mail addresses or workspace identifiers into git or a pull request.
- Present an assumption as a decision, or a guess about the code as a fact.
