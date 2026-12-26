# Set up from GitLab (developers, macOS and Windows)

For a developer who already works in the GitHub clone and moves to the company's GitLab on switch day. A new developer
follows [developer-onboarding.md](developer-onboarding.md) and takes the clone address from section 3 here.

**For now the shared runner takes no jobs.** A merge request's pipeline stays *pending*: do not wait for it. Run
`python3 scripts/check_before_pr.py`, paste its summary, and your reviewer runs it too.

The address and names are not in this repository. The Lead gives you `<gitlab-host>`, `<group>` and `<project>`.

## 1. Before the pause

In your GitHub clone, make sure nothing exists only there:

```bash
git status                                            # uncommitted changes
git stash list                                        # stashes
git fetch origin && git log --branches --not --remotes --oneline   # commits that were never pushed
```

Finish and merge open work, or push the branch and tell the Lead its name, so it is moved. Note the folder of this clone:
section 5 copies files from it.

## 2. Access

Ask the Lead to add you to the project (role **Developer**). Sign in at `https://<gitlab-host>` once.

## 3. SSH key, tool and clone

Make a key for GitLab only; your GitHub key stays as it is. macOS Terminal, or Git Bash / WSL on Windows:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519_gitlab -C gitlab      # give it a passphrase
cat ~/.ssh/id_ed25519_gitlab.pub                                  # copy this line
```

Add it under your avatar → *Preferences* → *SSH keys*. Then add to `~/.ssh/config`:

```
Host <gitlab-host>
  User git
  IdentityFile ~/.ssh/id_ed25519_gitlab
  IdentitiesOnly yes
```

Test it: `ssh -T git@<gitlab-host>`. The first time, compare the fingerprint it shows with the one on
`https://<gitlab-host>/help/instance_configuration` before you type `yes`. It should answer with your user name.

Install `glab`, the GitLab command line tool: macOS `brew install glab`; Windows `winget install glab.glab`; or a release
from the GitLab CLI project's page. (Homebrew cannot install from a folder inside `Documents`; use the release then.)

Make a token under *Preferences* → *Access tokens*: a **legacy** token with the scopes `api` **and** `write_repository`,
with an end date. Then sign in and paste it at the prompt only, never into a file or a chat:

```bash
glab auth login --hostname <gitlab-host> --git-protocol ssh
```

Clone into a **new** folder, next to the old one:

```bash
git clone git@<gitlab-host>:<group>/<project>.git nebula
cd nebula
```

On Windows, clone inside WSL, as [developer-onboarding.md](developer-onboarding.md) says.

## 4. Git name and e-mail for this clone

```bash
git config user.name "<your name>"
git config user.email "<your company e-mail>"
git config fetch.prune true
```

Without `--global`, so your other repositories keep their identity. Check: `git var GIT_AUTHOR_IDENT`.

## 5. Copy what Git does not carry

First stop the local stack **in the old folder**, keeping its data (never add `-v`):

```bash
docker compose down
```

Then copy from the old folder into the new one, the ones you have:

| What | Why |
|---|---|
| `.env` | local secrets |
| `CLAUDE.local.md` | your role for the team skills |
| `config/access/*.local.yaml` | your names on the sign-in page |
| `config/environments/*.local.yaml` | your workspace values |
| `.lighthouse/` | local app files |
| `mlflow.db`, `mlruns/` | local MLflow runs made outside Docker |

```bash
OLD=~/projects/<old-folder>
for f in .env CLAUDE.local.md mlflow.db mlruns .lighthouse; do [ -e "$OLD/$f" ] && cp -Rp "$OLD/$f" .; done
cp -p "$OLD"/config/access/*.local.yaml config/access/ 2>/dev/null || true
cp -p "$OLD"/config/environments/*.local.yaml config/environments/ 2>/dev/null || true
```

**Keep your local database and MLflow data.** Docker names its volumes after the folder, so a new folder would start
empty. Add the old folder's name to the new `.env`:

```bash
echo "COMPOSE_PROJECT_NAME=<old-folder>" >> .env      # as `docker volume ls` shows it before the first `_`
```

**Claude Code users:** the assistant's memory belongs to the folder. Copy `memory/` from
`~/.claude/projects/<old folder's path with - for />` to the same place for the new folder.

## 6. Set up and check

```bash
python3 scripts/setup_local.py             # builds .venv and the UI, starts the stack, migrates
python3 scripts/setup_local.py --check     # ends with "Ready"
```

## 7. Your first merge request

With Claude Code, `/next-item` as before: it sees the GitLab remote and uses `glab`
(`.claude/skills/host.md` has each command). By hand:

```bash
git switch dev && git pull
git switch -c docs/<slug>
# change, commit
git push -u origin HEAD
glab mr create --draft --target-branch dev --title "<item>: <what changed>" --description-file <file> --yes
```

Start the description from `.gitlab/merge_request_templates/Default.md`.

## 8. What is different from GitHub

| GitHub | GitLab |
|---|---|
| pull request `#<n>` | merge request `!<n>`; numbering starts at 1 again |
| `gh` | `glab` |
| checks `test` and `pr-ready` on every pull request | a merge request into `dev` gets `pr-ready` only: run `python3 scripts/check_before_pr.py`, and your reviewer runs it too. The full pipeline runs for `dev` into `main` |
| a check starts again when the description changes | run it again: `glab ci run --mr -b <branch>` |
| long descriptions | cut short in the pipeline: keep *How it was tested* at the top |
| the server requires the code owner's approval | it cannot: a teammate approves, only the Lead merges, and owners do not press *Merge* otherwise (ADR-064) |
| old discussions | stay in the archived GitHub repository |

After the switch, **do not push to GitHub**.

## 9. Common errors

| Symptom | Fix |
|---|---|
| `Permission denied (publickey)` | the key is not added in GitLab, or `~/.ssh/config` names another file: `ssh -vT git@<gitlab-host>` shows which is tried |
| `403 insufficient_scope` from `glab auth login` | the token lacks `api`: revoke it and make a new legacy token with both scopes |
| Commits carry your private e-mail | set section 4 in the clone; `git commit --amend --reset-author` for the last one |
| Ports already in use (5000, 8100, 5434) | the old folder's stack still runs: `docker compose down` there |
| The app has no data | `COMPOSE_PROJECT_NAME` is missing from `.env` (section 5): `docker compose down`, add it, run setup again |
| The push to `dev` or `main` is refused | expected: push a branch and open a merge request |
