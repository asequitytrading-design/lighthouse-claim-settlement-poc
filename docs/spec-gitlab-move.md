# Spec: the repository moves to a private GitLab project (GL)

**Status:** planned 2026-12-26 (product owner: the Lead). Shared numbers claimed here: ADR-064 (GL5). No revision, no change to the
app. This repository is public: the address, the organization and the people are never written here; the Lead keeps them in local
notes and gives them to the team directly.

## How to pick up an item

1. `git switch dev && git pull`, or `/next-item`.
2. **Read before building** (the assistant too): the item's section, the decisions and *Rules for every item*.
3. A question this file does not answer goes to the Lead; the answer is added here in the same pull request.

## What people get

The team works in one private repository that colleagues can be invited to, and the code is no longer open to everyone. A hand-over
zip can still be downloaded by its receiver without an account.

Everything runs on GitHub today: three workflows (`.github/workflows/`), rulesets on `dev` and `main`, `CODEOWNERS`, the team skills that
call `gh` (`next-item`, `ready-for-review`, `review-pr`, `after-merge`), `docs/rules/team-workflow.md`, `docs/ledger/README.md`, and the clone
steps in `docs/developer-onboarding.md`. Reused as they are: `scripts/check_before_pr.py`, `scripts/ledger.py`, `scripts/build_handover.py`.

## Decisions

| # | Decision | Why |
|---|---|---|
| GL-D1 | **Prepare first, then switch once.** The team pauses, one push fills the project, everybody sets up from it. Until then no project code stays there: rehearsals run on a temporary branch in the project, which is deleted afterwards, and the Lead is asked before project code is pushed to it. | Two repositories that both accept changes drift apart. A separate throwaway project cannot be created with the Lead's account. |
| GL-D2 | **As it is:** no rename and no code change in the move. | A move must be comparable, branch by branch. |
| GL-D3 | **The full history of `dev` and `main` moves, as it is** (confirmed by the Lead after GL3). Pull request discussions stay in the archived GitHub repository. | Reverts and the ledger rely on the commits. The importer that would bring the discussions is off by default on a self-managed GitLab and makes a new project. |
| GL-D4 | **Old numbers stay `#<n>` (GitHub), new ones are `!<n>` (GitLab).** | GitLab counts from 1 again; `done #12` and `done !12` are different changes. |
| GL-D5 | **GitHub files stay beside the GitLab ones, and the Copilot kit stays on GitHub.** | The kit is for a repository on GitHub, and the project may live on GitHub again later. |
| GL-D6 | **A review is a rule of the team, not of the server.** Only the Lead merges into `dev` and `main`, nobody pushes to them, and a merge waits for a green pipeline and for every thread to be resolved. An Owner can still press *Merge*, so the owners agree not to. | GL1: the free edition cannot require approvals or a code owner, and everyone who is Maintainer or Owner can merge. |
| GL-D7 | **One repository: zips are given out from the GitLab project's package registry** with a token that reads packages only, has an end date and can be withdrawn. No separate repository. | Simple, no account is needed, and the token does not open the code. The receiver's browser reaches the server (seen on 2026-12-26); the download itself is proven in GL2. |
| GL-D8 | **Only if the receiver's network blocks that download:** the zip encrypted with OpenSSL (AES-256) in a public place, the password sent another way. | Opening such a file works on the receiver's machine (tried on 2026-12-26). A plain zip in public would give the source to everyone. |
| GL-D9 | **The POC repository becomes private once the switch is verified (GL7, GL8), and is archived after that (GL9).** Changed by the Lead on 2026-12-26: the receiver needs nothing from it now, so it no longer waits for a first real release. | Closing it does not have to wait longer. Copies taken before cannot be called back. |
| GL-D11 | **The full checks run on the runner for `dev` into `main` only** (Lead, 2026-12-26). A merge request into `dev` is tested by its author and again on a teammate's machine; in GitLab it gets `pr-ready` only, which runs no tests. | The shared runner is small (1 CPU, 3 GB): the tests take 11 minutes there, and several runs at once overloaded it. Waiting for it would delay every change. |

## Rules for every item

- **Never in git, a pull request or a CI log:** the GitLab address, organization, people, tokens, passwords, the receiver of a zip.
- Tokens are typed into the tool that needs them, never into a chat or a file in the repository.
- Only one repository accepts changes at any time.
- Databricks deploys stay off, as today.
- The items do not hold up P0 work: PF10 and PF11 go on until switch day.

## Work items

Sizes: S up to 1 developer day, M 2-3 developer days. *After* names every prerequisite; remarks go in brackets.

| # | Item | Owner | Size | After |
|---|---|---|---|---|
| X-145 | This spec and the Work board rows | Lead | S | – |
| GL1 | Access to GitLab from the Lead's machine, and what the server offers | Lead | S | X-145 |
| GL2 | A zip downloaded from GitLab without an account | Lead | S | GL1 |
| GL3 | The full history checked for secrets, client data and people | Lead | S | X-145 |
| GL4 | The checks run on GitLab | Lead | M | GL1, GL3 |
| GL5 | Team skills and rules for GitLab | Lead | M | GL1, GL3 |
| GL6 | Manual for developers, tried by one of them | Lead | S | GL5 |
| GL7 | Switch day | Lead | S | GL3, GL4, GL5, GL6 |
| GL8 | The POC repository becomes private | Lead | S | GL2, GL7 |
| GL9 | The POC repository is archived | Lead | S | GL7, GL8 |

**Way back:** GitHub is complete until GL7 is proven. If switch day fails, the team goes on there and the GitLab project is emptied.

### GL1: access, and what the server offers

**Builds:** nothing in the repository but the answers below. On the Lead's machine: `glab`, an SSH key of its own for GitLab (an entry
in the SSH configuration; the GitHub key stays), a new folder for the clone with the Git name and e-mail of the organization set
**for that clone only**. The Lead signs in personally. Then look, and note:

- version and edition; whether the project is empty (a README made with the project is a history of its own and blocks the push);
- shared runners, whether they take Docker images and services from the internet, minutes and time limits;
- package registry on or off, largest file, whether tokens for a project may be made and for how long;
- who may invite people; whether pushed commits must carry known e-mail addresses.

What the Lead's access does not show becomes a list of questions for the team that runs the server.

**Tests:** `ssh -T` answers for GitLab **and** still for GitHub; a commit in the new clone carries the organization's e-mail, one in the old
clone the old one.

**Done when:** every point above has an answer or is on the list, and GL-D6 is confirmed or changed here.

**Answers (2026-12-26):** Community Edition. The project is private and not empty: it has the README commit made with it, which has
to go before the push of GL7 (the Lead is asked first). Shared runners were off in the project's settings and are on since, with the
Lead's OK. One job without project code, on a temporary branch, showed that the runner takes Docker images, a Postgres service with
`pgvector`, and packages from PyPI and npm. It has 1 CPU and 3 GB of memory, and a job may run 1 hour. The package registry is on,
and tokens for a project can be made. The Lead's account cannot create projects. The members can all merge, and the edition has no
push rule for e-mail addresses (GL-D6). Still open, both for the team that runs the server: the largest package file and the longest
life of a token (GL2 shows whether they matter).

### GL2: a zip downloaded from GitLab without an account

**Builds:** a harmless test zip in the project's package registry (generic package; the project's code stays empty until GL7), a deploy
token with the scope `read_package_registry` and an end date, and one command for the receiver (Windows Command Prompt) that downloads
the file, and one that shows its SHA-256 (`certutil`). The receiver cannot paste from outside, so the command is sent by a way they can copy from, and
the token is as short-lived as the release needs. The release rules in `docs/rules/engineering.md` get this step, with placeholders.

**Tests:** the token opens the package and is refused for the code (`git clone`, repository files) and for uploading; a withdrawn token
is refused; the receiver downloads the test zip on their own machine and the SHA-256 is the same.

**Done when:** the receiver has downloaded a test zip without an account. If their network blocks it, GL-D8 is built here instead. A
real release is given out only on the Lead's go-ahead.

**Result (2026-12-26):** built and proven with a harmless test zip. The receiver downloaded it on their own machine with no account
and the SHA-256 was the same. The token downloaded the package and was refused for Git access, repository files and uploading; after it
was withdrawn it was refused for the download too. The receiver gets two commands: send them as separate messages, because pasted
as one line they do not work. GL-D8 is not needed.

### GL3: the full history checked

**Builds:** a scan of every commit of `dev` and `main` with a secret scanner and with the terms the hand-over build refuses (`--deny`), and a
decision for each hit. A real secret is **replaced where it is used**, first; removing it from the history does not make it safe. The
history is rewritten only for something serious, with the Lead's decision, and before GL7. Old zips under `handover/releases/` are part of
the scan. Results stay in local notes; the log says only that it was done and how many hits were real.

**Tests:** a planted test secret in a throwaway clone is found.

**Done when:** no open hit is left.

**Result (2026-12-26):** done. Every commit of `dev` and `main`, the old zips, the images and the commit messages were scanned, and a
planted test secret was found. No real secret; nothing is replaced and the history is not rewritten. The Lead decided every other hit.

### GL4: the checks run on GitLab

**First step:** measure the full tests (Python with Postgres, then the UI) on the runner, which has 1 CPU and 3 GB of memory: the
time of each, and whether memory is enough. If one job is too slow or runs out of memory, the tests are split into several jobs; if
that does not do it, the team that runs the server is asked for a bigger runner. The measuring needs project code on the temporary
branch, so the Lead is asked first (GL-D1).

**Measuring plan.** A copy of the files as one commit, without history and without the old zips, on a temporary branch `measure/…`
(a push there starts the `python` and `ui` jobs; `pr-ready` needs a merge request). Three runs: cold, with the npm cache, and once
more to see the spread. Noted for each job: queue time, duration, the time of the install steps and of the tests, the 25 slowest
tests, peak memory, and the number of tests passed and skipped against GitHub's run of the same commit.

| If | Then |
|---|---|
| a job runs out of memory (exit 137) | split it (Python: the Postgres tests and the rest; UI: lint and tests, then build), and measure again |
| the whole pipeline takes more than 20 minutes | split the Python tests into parallel jobs; if the runner takes one job at a time, that does not help |
| it still fails or stays too slow | ask the team that runs the server for a bigger runner |

The branch is deleted afterwards. The pipeline records and job logs stay on the server.

**Measured (2026-12-26),** three runs on the runner, all green and within seconds of each other:

| Job | Duration | Peak memory of its container | Tests |
|---|---|---|---|
| `python` | 11 minutes (tests 9 min 16 s) | 1.7 GB of the runner's 3.3 GB | 3354 passed, 2 skipped |
| `ui` | 4 minutes (with the npm cache too) | 0.8 GB | all passed |

The two jobs run at the same time and a pipeline takes 11 minutes, so nothing is split and no bigger runner is asked for. A job
waits at most 2 seconds. GitHub runs the same code with the same result (3354 passed, 2 skipped) in under 2 minutes.

**Several jobs at once:** the runner takes four jobs together. Test merge requests opened at once ran more than one `python`
job at a time, ran about seven times slower, lost a test worker and left the runner taking no jobs. So one `python` and one `ui`
job run at a time (`resource_group`), and the tests run for `main` only (GL-D11). The refusals were therefore **not** proven on
the runner; that moves to GL7.

**Builds:** `.gitlab-ci.yml`, merged into `dev` on GitHub (where it does nothing), with the same checks as `.github/workflows/`:

- `python`: ruff, then pytest with a `pgvector` Postgres service (`LIGHTHOUSE_TEST_PG_URL` names the service, not `127.0.0.1`);
- `ui`: `npm ci`, lint, format, tests, build, generated files unchanged;
- `pr-ready`: `scripts/pr_ready_check.py` and `scripts/kit_sync_check.py` with GitLab's values. Labels are a comma
  list, `done !<n>` counts as `done #<n>` does. Draft comes from the title, and the check is **red for a draft**: marking a
  merge request ready starts no pipeline, so a draft's green one would let it merge unchecked. A check summary without its
  `Not run:` line is refused. GitLab shortens a long description in its CI variable: the check summary goes to the
  top of the merge request template, or the description is read another way. An edited description does not start a pipeline by itself:
  the message says to run it again;
- `main` takes merge requests from `dev` only.

Every job has a time limit (`python` 30 minutes, `ui` 15, the two small ones 5). No deploy job. Rehearsed on temporary branches in the project (GL-D1), deleted afterwards.

**Tests:** in `tests/`, the check scripts with GitLab's values (draft, shortened description, `!<n>`, labels) and the rules of
the pipeline.

**Nightly run of `dev` (described, not switched on).** With GL-D11 nothing tests `dev` by itself: a fault shows at the next merge
into `main`. A scheduled pipeline on `dev`, once a night, would run `python` and `ui` (rule: `$CI_PIPELINE_SOURCE == "schedule"`,
plus that source in `workflow`; the schedule is set in the project's *Pipeline schedules*). It is switched on only when the team
that runs the server agrees, or the project has a runner of its own.

**Done when:** the pipeline file is in `dev`, the checks were measured green on the runner with the same number of tests as on
GitHub, and the tests above pass. The refusals are proven at GL7.

### GL5: team skills and rules for GitLab

**Builds:** ADR-064 (GL-D1 to GL-D9). The skills `next-item`, `ready-for-review`, `review-pr`, `after-merge` and `plan-work` work with merge
requests: they look at the remote and use `gh` or `glab`, with the commands side by side in one shared file instead of in every skill.
`docs/rules/team-workflow.md`, `docs/ledger/README.md` and `scripts/ledger.py` know `!<n>`; the rules say what the server enforces and what is only agreed
(GL-D6), including that an Owner can still press *Merge* and the owners agree not to. `review-pr` and the merge step refuse without a
teammate's approval and an all-green check summary for the last commit. Merge request template from the pull request template. The Copilot kit stays as it is (label `no-kit-change`).

**Tests:** `tests/test_agent_kits.py` and the ledger tests with `in review !<n>` and `done !<n>`; on temporary branches (GL-D1) the whole way once: take an item,
draft, ready, review with changes requested, fix, merge, clean up; a merge without a teammate's approval, or without an all-green
summary for the last commit, is refused by the skill.

**Done when:** the tests above pass and the skills still work on GitHub. The round trip on GitLab is tried right after the switch,
on the first real items (GL7): the project has no code before it.

### GL6: manual for developers

**Builds:** `docs/gitlab-setup.md`, for macOS and Windows, address and names as placeholders: what to do before the pause (push or finish open
work); ask for access; SSH key; Git name and e-mail for this clone; clone into a **new** folder; copy the files Git does not carry (`.env`,
`CLAUDE.local.md`, `config/access/*.local.yaml`, `config/environments/*.local.yaml`); `python3 scripts/setup_local.py`; the first merge request; what is different
from GitHub; common errors. `docs/developer-onboarding.md` points to it.

**Tests:** one developer follows it on their own machine against a temporary branch (GL-D1), without help; what they had to ask is added.

**Done when:** the manual is in `dev`. It is tried by the first developer to set up after the switch (GL7), who has the app running
and a merge request open without help; what they had to ask is added.

### GL7: switch day

**Builds:** the switch, in this order: announce the day; open pull requests are merged, or their branches are named to be moved; the team
pauses; `dev` and `main` are pushed; the merge rules are set (on `dev` and `main`, merging for Maintainers and pushing for nobody;
new people join as Developer; *All threads must be resolved* on, *Pipelines must succeed* as soon as the runner works); the repository rules about a public repository are
kept (no people, hosts or IDs), only the sentence that it is public changes; the pipeline is green once the runner works; the team sets up with the manual.

**The runner (Lead, 2026-12-26):** the switch does not wait for it; pushing `dev` and `main` starts no pipeline. *Pipelines must
succeed* stays off until the runner takes jobs again **and** the team that runs it has agreed to our limit (one `python` and one
`ui` job at a time, each with a time limit). Until then a merge request rests on the check summary of its author and of the
reviewer's own run; the pipeline refusals, and the first merge into `main`, wait. After the switch, the pipeline rules for `rehearsal/dev` and `measure/` branches are removed.

So that the work goes on without losing context: the ledger, specs, rules and skills move with the history. What Git does not carry is
moved by hand: the pull request descriptions and review comments are saved to files kept outside this public repository, and the Lead's
local notes and assistant memory are copied for the new folder.

**Tests:** the last commit of `dev` and of `main` is the same on both sides, and so is the number of commits; a push to `dev` is refused; a Developer
cannot merge; a red pipeline and an open thread each block a merge; before the first merge into `main`, one merge request at
a time: a failing test, a failing Postgres test and a merge request into `main` from another branch are each red, and a wrong
board row into `dev` is red; `python3 scripts/setup_local.py --check` in a fresh clone.

**Done when:** every developer has merged or opened one merge request on GitLab, and nobody has pushed to GitHub since the pause.

### GL8: the POC repository becomes private

**Builds:** nothing in code. It waits for the Lead's go-ahead. Before: the switch is verified (GL7: both sides hold the same
commits), the team members can reach the code on GitLab, and the receiver of the zips needs nothing from this repository (the
Lead confirmed that for now on 2026-12-26). Then the visibility changes. On GitHub's free plan a private repository may lose the
enforced branch rules and has limited CI minutes; after the switch nobody pushes to it.

**Tests:** without signing in, the repository, an old zip in it and a raw file are not found; a team member can still read it; a zip still downloads the new way.

**Done when:** all three hold.

### GL9: the POC repository is archived

**Builds:** a last sentence in its README that work goes on elsewhere (no address), then *Archive*. CI secrets of the repository are removed,
and the ones used nowhere else are withdrawn.

**Tests:** a push is refused; the pull requests can still be read by the team.

**Done when:** GitLab has been the only place of work for one week.
