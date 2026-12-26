---
name: plan-work
description: Plan new work with the Lead or the TL - brainstorm it first without writing anything, then finalise a spec, an implementation plan and the Work board items that belong together, checked so that /next-item gives each developer the full context. Use when someone wants to plan, brainstorm, scope, write a spec or an implementation plan, split work between developers, or extend a planned feature.
---

# Plan work: brainstorm, then spec, plan and board items

Follow `docs/rules/team-workflow.md`. The person decides; you bring facts, options and a recommendation. Three stages; go
to the next one only when the person says so. **No code in any of them.**

The result has one test: a developer who was not in this conversation runs `/next-item` and `/build-item` and builds the
right thing without asking.

## Stage 1: understand

1. **Role** as in `.claude/skills/role.md`. The Lead and the TL plan. The other roles may brainstorm and draft; the Lead or the TL
   finalises. The Lead sets owners and priorities: a TL's plan proposes them and the Lead confirms them by merging.
2. **Up to date.** `git fetch`. In a clone: clean `dev`, pulled. In a worktree where `dev` is checked out elsewhere: a new
   branch from `origin/dev`. Never touch another checkout.
3. **What exists.** Read before proposing anything:
   - the ledger: `python3 scripts/ledger.py status`, `docs/ledger/state.md`, `docs/ledger/roadmap.md`, open pull requests;
     search the board, the archive and the log for the topic. Work that is already planned, taken or dropped is named, with
     the reason it was dropped;
   - the specs (`docs/spec-*.md`) and decisions (`docs/decisions.md`) on the topic;
   - the code and the page as they are today. Say what can be reused, with file names. Check every claim about behaviour in
     the code; what you did not check is marked as an assumption.
4. **Notes.** Keep `.lighthouse/planning/<slug>.md` (git-ignored): the goal, facts found with their source, options, what
   was decided and by whom, open questions. Update it after every answer, so that another session can go on. If one exists
   for this topic, start from it.

## Stage 2: brainstorm

- Say in a few lines what you found and what surprised you. Then talk it through: who has the problem, what they do
  today, the smallest useful first version, what is left out.
- Give two or three real options with what each costs, and recommend one. Disagree when the facts do.
- Ask only what the code and the documents cannot answer, a few questions at a time, each with your recommended answer.
- Walk through `checklist.md` (same folder) and raise what applies: these are the points planners miss.
- For a page: ask how many outside calls (registry, warehouse, database, model) one visit makes.
- Moving code is its own item, never mixed with a change in behaviour.
- New facts change the plan: say what they change.
- An unanswered question is not a decision. List it as open; when the person says "go on", use the recommended answer and
  mark it as *assumed* in the notes and in the pull request.

**Stop here** until the person says to finalise. Nothing goes into the repository before that.

## Stage 3: finalise

5. **Show the outline** in the conversation: the decisions, the items with owner, size and order, and the open or assumed
   points. Go on when the person agrees.
6. **Spec:** `docs/spec-<topic>.md` from `spec-template.md` (same folder), or a new part of the existing spec of the topic;
   never two specs for one thing. One item is one pull request a teammate can review in one sitting.
7. **Implementation plan:** `docs/plan-<topic>.md` when there is more than one developer or more than about five items:
   waves, who works in which files, rollout and way back, risks, questions still to ask. Below that, a section in the spec.
   The plan never repeats what the spec says.
8. **Board** (`docs/ledger/board.md`), one row per item in the order of work:
   - *What* understandable without the spec; *Owner* a role; *Priority*; *Area*.
   - *Notes*, parts separated by `;`: the spec's path; `after <items>` with **every** prerequisite, also from other people
     and other specs; `revision 00NN`, `ADR-0NN` and other shared numbers. Move *Next free* on.
   - `/next-item` starts an item only when everything after `after` is done. "Can start before" and "partly" do not exist:
     split off the part that can start as its own item.
   - An existing row that must wait for the new work, or the other way round, gets a note. A row of another role is only
     changed with that role's or the Lead's agreement.
   - What waits for an answer from outside is `blocked: <reason>`.
9. **State, roadmap and log:** one line in `docs/ledger/state.md` when the team's focus changes; take a roadmap entry off
   when it is now planned; `python3 scripts/ledger.py log ...` with the decisions and **why**, what was assumed, the order
   and the claimed numbers. The *why* is what gets lost otherwise.
10. **Check the ties:** `python3 scripts/ledger.py plan-check docs/spec-<topic>.md`. Fix every finding. Then read its last
    part, what each role is offered and in which order: is that the order you want, and does nobody wait without need?
11. **Read it as the developer.** For the first item of each owner, follow only the row and what it points to. Is
    everything there: decisions, tables, routes, permissions, tests, *Done when*? Fix what you had to remember from the
    conversation.
12. **Pull request** (GitHub or GitLab: `.claude/skills/host.md`) into `dev`, `<item>: plan <topic>`, as a draft, with the planning item's own row (`done #<pr>`). Run
    `python3 scripts/check_before_pr.py`. The description lists the decisions and the **assumed** points. Mark it ready
    when the person says so. The Lead merges; ask before each use of the admin bypass.

## Changing a plan later

Same skill, on the existing spec: change the spec, the plan and the rows together, and say in the log what changed and why.
An item that is `in review` is only changed with its owner. A question answered while building goes into the spec in the
developer's own pull request.

## Never

- Write code, or build the first item "while at it".
- Plan around another person's item, or give out a shared number that is not claimed on the board.
- Put into git what must not be public: names, e-mails, workspace hosts or IDs, a client's data, lists, contracts or
  internal choices. Describe the mechanism and keep the client's facts in the local notes; say so to the person.
- Present an assumption as a decision, or a guess about the code as a fact.
