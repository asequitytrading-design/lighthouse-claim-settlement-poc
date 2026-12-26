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
| GL-D1 | **Prepare first, then switch once.** The team pauses, one push fills the project, everybody sets up from it. Until then the GitLab project stays empty; rehearsals happen in a throwaway project. | Two repositories that both accept changes drift apart. |
| GL-D2 | **As it is:** no rename and no code change in the move. | A move must be comparable, branch by branch. |
| GL-D3 | **The full history of `dev` and `main` moves (assumed).** Pull request discussions stay in the archived GitHub repository. | Reverts and the ledger rely on the commits. The importer that would bring the discussions is off by default on a self-managed GitLab and makes a new project. |
| GL-D4 | **Old numbers stay `#<n>` (GitHub), new ones are `!<n>` (GitLab).** | GitLab counts from 1 again; `done #12` and `done !12` are different changes. |
| GL-D5 | **GitHub files stay beside the GitLab ones, and the Copilot kit stays on GitHub.** | The kit is for a repository on GitHub, and the project may live on GitHub again later. |
| GL-D6 | **A review and the checks are rules of the team, not of the server.** Only the Lead merges into `dev` and `main`, after a teammate's review and an all-green `check_before_pr.py` summary in the merge request. Nobody pushes to the two branches. | GL1: the free edition cannot require approvals or a code owner, protected branches name roles only, and the members can all merge. |
| GL-D7 | **One repository: zips are given out from the GitLab project's package registry** with a token that reads packages only, has an end date and can be withdrawn. No separate repository. | Simple, no account is needed, and the token does not open the code. The receiver's browser reaches the server (seen on 2026-12-26); the download itself is proven in GL2. |
| GL-D8 | **Only if the receiver's network blocks that download:** the zip encrypted with OpenSSL (AES-256) in a public place, the password sent another way. | Opening such a file works on the receiver's machine (tried on 2026-12-26). A plain zip in public would give the source to everyone. |
| GL-D9 | **The POC repository becomes private as soon as a zip download works (GL8), and is archived after the switch (GL9).** | Closing it does not have to wait for the switch. Copies taken before cannot be called back. |
| GL-D10 | **No CI on GitLab for now** (Lead, 2026-12-26). The project stores the code; tests and verification run on the developer's machine. | The stack runs locally, and no runner is available to the project. |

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
| GL4 | The checks run on GitLab (deferred, GL-D10) | Lead | M | GL1 |
| GL5 | Team skills and rules for GitLab | Lead | M | GL1 |
| GL6 | Manual for developers, tried by one of them | Lead | S | GL5 |
| GL7 | Switch day | Lead | S | GL3, GL5, GL6 |
| GL8 | The POC repository becomes private | Lead | S | GL2 |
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
to go before the push of GL7 (the Lead is asked first). No runner is available to the project (GL-D10). The package registry is on,
and tokens for a project can be made. The members can all merge, and the edition has no push rule for e-mail addresses (GL-D6).
Still open, both for the team that runs the server: the largest package file and the longest life of a token (GL2 shows whether
they matter).

### GL2: a zip downloaded from GitLab without an account

**Builds:** a harmless test zip in the project's package registry (generic package; the project's code stays empty until GL7), a deploy
token with the scope `read_package_registry` and an end date, and one command for the receiver (Windows Command Prompt) that downloads
the file, and one that shows its SHA-256 (`certutil`). The receiver cannot paste from outside, so the command is sent by a way they can copy from, and
the token is as short-lived as the release needs. The release rules in `docs/rules/engineering.md` get this step, with placeholders.

**Tests:** the token opens the package and is refused for the code (`git clone`, repository files) and for uploading; a withdrawn token
is refused; the receiver downloads the test zip on their own machine and the SHA-256 is the same.

**Done when:** the receiver has downloaded a test zip, then a real release, without an account. If their network blocks it, GL-D8 is built
here instead.

### GL3: the full history checked

**Builds:** a scan of every commit of `dev` and `main` with a secret scanner and with the terms the hand-over build refuses (`--deny`), and a
decision for each hit. A real secret is **replaced where it is used**, first; removing it from the history does not make it safe. The
history is rewritten only for something serious, with the Lead's decision, and before GL7. Old zips under `handover/releases/` are part of
the scan. Results stay in local notes; the log says only that it was done and how many hits were real.

**Tests:** a planted test secret in a throwaway clone is found.

**Done when:** no open hit is left.

### GL4: the checks run on GitLab

**Deferred (GL-D10).** Nothing below is built for the switch. It is picked up if the team wants CI on GitLab.

**Builds:** `.gitlab-ci.yml`, merged into `dev` on GitHub (where it does nothing), with the same checks as `.github/workflows/`:

- `python`: ruff, then pytest with a `pgvector` Postgres service (`LIGHTHOUSE_TEST_PG_URL` names the service, not `127.0.0.1`);
- `ui`: `npm ci`, lint, format, tests, build, generated files unchanged;
- `pr-ready`: `scripts/pr_ready_check.py` and `scripts/kit_sync_check.py` with GitLab's values. Draft comes from the title, labels are a comma
  list, `done !<n>` counts as `done #<n>` does. GitLab shortens a long description in its CI variable: the check summary goes to the
  top of the merge request template, or the description is read another way. An edited description does not start a pipeline by itself:
  the message says to run it again;
- `main` takes merge requests from `dev` only.

No deploy job. Rehearsed in a throwaway project, deleted afterwards. If runners cannot pull the images, that is a question of GL1.

**Tests:** in `tests/`, the check scripts with GitLab's values (draft, shortened description, `!<n>`, labels); in the rehearsal, a merge request with
a failing test, one with a failing Postgres test, one with a wrong board row and one into `main` from another branch are all red.

**Done when:** a good merge request is green in the rehearsal, with the same number of tests as on GitHub.

### GL5: team skills and rules for GitLab

**Builds:** ADR-064 (GL-D1 to GL-D10). The skills `next-item`, `ready-for-review`, `review-pr`, `after-merge` and `plan-work` work with merge
requests: they look at the remote and use `gh` or `glab`, with the commands side by side in one shared file instead of in every skill.
`docs/rules/team-workflow.md`, `docs/ledger/README.md` and `scripts/ledger.py` know `!<n>`; the rules say what the server enforces and what is only agreed
(GL-D6), and that the pasted check summary is the only check, read by the reviewer and the Lead (GL-D10). Merge request template from the pull request template. The Copilot kit stays as it is (label `no-kit-change`).

**Tests:** `tests/test_agent_kits.py` and the ledger tests with `in review !<n>` and `done !<n>`; in the throwaway project the whole way once: take an item,
draft, ready, review with changes requested, fix, merge, clean up.

**Done when:** that round trip works with the skills on GitLab, and the skills still work on GitHub.

### GL6: manual for developers

**Builds:** `docs/gitlab-setup.md`, for macOS and Windows, address and names as placeholders: what to do before the pause (push or finish open
work); ask for access; SSH key; Git name and e-mail for this clone; clone into a **new** folder; copy the files Git does not carry (`.env`,
`CLAUDE.local.md`, `config/access/*.local.yaml`, `config/environments/*.local.yaml`); `python3 scripts/setup_local.py`; the first merge request; what is different
from GitHub; common errors. `docs/developer-onboarding.md` points to it.

**Tests:** one developer follows it on their own machine against the throwaway project, without help; what they had to ask is added.

**Done when:** that developer has the app running and a merge request open.

### GL7: switch day

**Builds:** the switch, in this order: announce the day; open pull requests are merged, or their branches are named to be moved; the team
pauses; `dev` and `main` are pushed; protected branches, merge checks and members are set; the repository rules about a public repository are
kept (no people, hosts or IDs), only the sentence that it is public changes; `python3 scripts/check_before_pr.py` is all green on the pushed `dev`; the team sets up with the manual.

**Tests:** the last commit of `dev` and of `main` is the same on both sides, and so is the number of commits; a push to `dev` is refused; `python3 scripts/setup_local.py --check` in a fresh clone.

**Done when:** every developer has merged or opened one merge request on GitLab, and nobody has pushed to GitHub since the pause.

### GL8: the POC repository becomes private

**Builds:** nothing in code. Before: the team members are collaborators, and the receiver of the zips no longer needs the repository. Then the
visibility changes. On GitHub's free plan a private repository may lose the enforced branch rules and has limited CI minutes:
until GL7 the team keeps the rules by agreement, and the Lead checks both on the day.

**Tests:** without signing in, the repository, an old zip in it and a raw file are not found; a team member can still push; a zip still
downloads the new way; CI still runs.

**Done when:** all four hold.

### GL9: the POC repository is archived

**Builds:** a last sentence in its README that work goes on elsewhere (no address), then *Archive*. CI secrets of the repository are removed,
and the ones used nowhere else are withdrawn.

**Tests:** a push is refused; the pull requests can still be read by the team.

**Done when:** GitLab has been the only place of work for one week.
