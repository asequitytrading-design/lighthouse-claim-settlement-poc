# Team skills (X-51)

Claude Code skills that walk one board item from pick-up to merge, following `docs/rules/team-workflow.md` (imported by `CLAUDE.md`).
They come with every pull of `dev`.

## Set up once

Add one line to your own `CLAUDE.local.md` in the repository root (git-ignored; never commit it):

    My role: SDE3

Use `Lead`, `TL` or `SDE3`: the role in the *Owner* column of `docs/ledger/board.md`. The skills act only on rows in
that role's name. They never write a person's name into git.

## The loop

| Step | Type | What happens |
|---|---|---|
| 1 | `/next-item` | pull `dev`, `setup_local`; pick an open item of your role whose prerequisites are done; branch; draft pull request; row `in review #<pr>` |
| 2 | `/build-item` | build what the spec says, rule by rule (`build-item/checklist.md`) |
| 3 | `/ready-for-review` | merge `dev`, `check_before_pr.py` (all ✅), description from the template, row `done #<pr>`, Progress log, mark ready |
| 4 | `/review-pr <n>` | **a teammate** reviews against the spec, runs the checks on the branch, posts the findings; the author fixes them |
| 5 | | when the review has no open findings and CI is green, ask the Lead to merge |
| 6 | `/after-merge` | delete the branch, pull, `setup_local`; see what the merge unblocked |

`/review-pr` is for everyone: review a teammate's pull request before it goes to the Lead. Fixes are the
author's; the reviewer pushes nothing to someone else's branch unless the author asks.

GitHub check `pr-ready` (`.github/workflows/pr-ready.yml`) fails a ready pull request into `dev` whose
description lacks the all-✅ summary of `check_before_pr.py`, or whose board row is not `done #<pr>`.

The client's repository gets the same loop for GitHub Copilot from `handover/copilot/` (X-52): keep both in step;
the check `pr-ready` fails a pull request that changes these skills without the kit.
