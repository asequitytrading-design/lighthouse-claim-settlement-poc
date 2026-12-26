# Team skills (X-51)

Claude Code skills that walk one board item from pick-up to merge (on GitHub or GitLab, commands in `host.md`), following `docs/rules/team-workflow.md` (imported by `CLAUDE.md`).
They come with every pull of `dev`.

## Set up once

Add one line to your own `CLAUDE.local.md` in the repository root (git-ignored; never commit it):

    My role: SDE3

Use `Lead`, `TL`, `SDE3`, `DevOpsTL`, `DevOps`, `FSDTL` or `FSD` (full stack developer): the role in the *Owner* column of `docs/ledger/board.md`. The skills act only on rows in
that role's name. They never write a person's name into git.

## Planning (Lead and TL)

`/plan-work` comes before the loop: brainstorm first (nothing is written into the repository), then, when the person says so,
the spec, the implementation plan and the board items in one pull request. `python3 scripts/ledger.py plan-check <spec>`
checks that they fit together, so that `/next-item` hands each developer the full context.

## The loop

| Step | Type | What happens |
|---|---|---|
| 1 | `/next-item` | pull `dev`, `setup_local`; pick an open item of your role whose prerequisites are done; branch; draft pull request; row `in review #<pr>` |
| 2 | `/build-item` | build what the spec says, rule by rule (`build-item/checklist.md`) |
| 3 | `/ready-for-review` | merge `dev`, `check_before_pr.py` (all ✅), description from the template, row `done #<pr>`, Progress log, mark ready |
| 4 | `/review-pr <n>` | **a teammate** reviews against the spec, runs the checks on the branch, posts the findings; the author fixes them |
| 5 | | when the review has no open findings and CI is green, ask the Lead to merge; the Lead approves (code owner) and merges with `/review-pr <n>` step 9 |
| 6 | `/after-merge` | delete the branch, pull, `setup_local`; see what the merge unblocked |

`/review-pr` is for everyone: review a teammate's pull request before it goes to the Lead. Fixes are the
author's; the reviewer pushes nothing to someone else's branch unless the author asks.

GitHub check `pr-ready` (`.github/workflows/pr-ready.yml`) fails a ready pull request into `dev` whose
description lacks the all-✅ summary of `check_before_pr.py`, or whose board row is not `done #<pr>`. The `dev`
ruleset merges a pull request only when `test` and `pr-ready` pass and the code owner (the Lead) approved it
(X-67): an author cannot merge their own, and a red check blocks the merge.

Lessons kept in the skills (X-67): paste the summary of the last code commit, never one with a ❌; run the change
for real before review (`/build-item`, `/ready-for-review` step 4); after review findings, the row goes back to
`in review` and the description gets a *Review fixes* section; a reviewer checks first whether the pull request is
already merged or behind `dev`; background jobs have their own checklist lines.

The client's repository gets the same loop for GitHub Copilot from `handover/copilot/` (X-52): keep both in step;
the check `pr-ready` fails a pull request that changes these skills without the kit.
