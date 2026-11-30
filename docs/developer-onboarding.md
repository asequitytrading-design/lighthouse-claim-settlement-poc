# Developer onboarding: set up your laptop (macOS and Windows)

Start here. This page takes a new developer from a clean laptop to a working setup, in three
tracks. Do them in order; stop after the track you need.

| Track | You get | Needs a cloud account? | Time |
|---|---|---|---|
| **A. Local core** | the package, unit tests, local models through the Kong AI gateway, MLflow, the `lighthouse` CLI | no | ~1 h (most of it model downloads) |
| **B. Demo app locally** | the web app (Playground, Prompt Registry, Evaluations runs, Dashboard) with the platform tables on local Postgres | no | +15 min |
| **C. Databricks dev** | the same code against your personal Databricks dev schemas (Unity Gateway, Unity Catalog, the full demo app) | yes: a workspace account from your admin | +30 min |

Ground rules (details in [CLAUDE.md](../CLAUDE.md)): **synthetic data only**, never real claim or
policyholder data; never commit secrets (`.env` is gitignored); the repository is public, so no
workspace hosts, IDs or personal names in git. The local stack binds to `127.0.0.1` only; never
expose it.

## 0. Laptop checklist

| Need | macOS | Windows |
|---|---|---|
| OS | macOS 13+ (Apple silicon or Intel) | Windows 10 22H2+ / 11 with **WSL2** (recommended; see "Windows: WSL2 or PowerShell") |
| Memory / disk | 16 GB RAM recommended (8 GB: use the `mock` model only), ~30 GB free (models ~21 GB) | same |
| git | `xcode-select --install` or Homebrew `brew install git` | inside WSL: `sudo apt install git`; PowerShell route: Git for Windows |
| Python **3.12** (3.10+ works; CI uses 3.12) | `brew install python@3.12` | WSL: `sudo apt install python3.12 python3.12-venv`; PowerShell: python.org installer (tick "Add to PATH") |
| Docker Desktop, **4 GB+ memory** (Settings → Resources) | docker.com | docker.com, with the **WSL2 backend** and WSL integration for your distro on |
| Ollama (local models) | ollama.com (macOS app) | ollama.com **Windows** installer (runs on Windows, used from Docker and WSL) |
| Node.js **20+** (Track B, web UI) | `brew install node` | WSL: nvm or NodeSource; PowerShell: nodejs.org LTS |
| openssl (generate local secrets) | preinstalled | WSL: preinstalled; PowerShell: see step A2 |
| Databricks CLI (Track C only) | `brew install databricks/tap/databricks` | WSL: `curl -fsSL https://raw.githubusercontent.com/databricks/setup-cli/main/install.sh \| sh`; PowerShell: `winget install Databricks.DatabricksCLI` |

Check: `git --version`, `python3 --version`, `docker compose version`, `ollama --version`,
`node --version`.

### Windows: WSL2 or PowerShell

**Use WSL2 (Ubuntu).** The project's scripts are bash (`run_local.sh`, the model loop), the paths
and commands below then work unchanged, and file access is fast. Setup once in an admin PowerShell:
`wsl --install -d Ubuntu-24.04` (ships Python 3.12), reboot, open "Ubuntu", then in Docker Desktop turn on
*Settings → Resources → WSL integration* for Ubuntu. **Clone inside the WSL file system**
(`~/projects/...`), not under `/mnt/c/...` (slow, and Windows line endings break shell scripts).
Run Ollama on Windows; Docker reaches it at `host.docker.internal:11434` (the default).

**PowerShell only** works for Track A and the CLI; the differences are listed in each step as
*PowerShell:*. For `run_local.sh` (Track B/C) use WSL or Git Bash.

## Track A: local core (no cloud account)

### A1. Clone and install

```bash
mkdir -p ~/projects && cd ~/projects
git clone https://github.com/asequitytrading-design/lighthouse-claim-settlement-poc.git
cd lighthouse-claim-settlement-poc
python3.12 -m venv .venv && source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e '.[dev,platform,app]'
python -m pytest -q                 # offline unit tests: expect "... passed, ... skipped"
```

*PowerShell:* `py -3.12 -m venv .venv`, `.\.venv\Scripts\Activate.ps1` (if blocked:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`), then
`python -m pip install -e ".[dev,platform,app]"` (double quotes).

The extras: `dev` = tests, `platform` = migrations and Databricks SQL, `app` = the web API and the
Postgres driver. Installing all three keeps every command on this page working.

### A2. Local secrets (`.env`)

```bash
cp .env.example .env
openssl rand -hex 24     # paste as KONG_API_KEY
openssl rand -hex 24     # paste as KONG_PG_PASSWORD
openssl rand -hex 32     # paste as MLFLOW_CRYPTO_KEK_PASSPHRASE
```

*PowerShell* (no openssl): `-join ((1..24) | ForEach-Object { '{0:x2}' -f (Get-Random -Max 256) })`
(use `1..32` for the passphrase). Keep `LIGHTHOUSE_PROFILE=local`. `.env` never leaves your laptop.

### A3. Local models (once, ~21 GB)

Kong routes the logical models (`claims-small`, `claims-medium`, `claims-judge`) to Ollama models
with a 32k context (`kong/kong.yaml`). Pull the base models and create the 32k copies:

```bash
ollama pull qwen3.5:4b && ollama pull qwen3.5:9b && ollama pull gemma4:e4b
for m in qwen3.5:4b qwen3.5:9b gemma4:e4b; do
  printf 'FROM %s\nPARAMETER num_ctx 32768\n' "$m" > /tmp/Modelfile
  ollama create "$(echo "$m" | tr ':' '-')-32k" -f /tmp/Modelfile
done
ollama list                          # qwen3.5-4b-32k, qwen3.5-9b-32k, gemma4-e4b-32k
```

*PowerShell:*

```powershell
foreach ($m in "qwen3.5:4b", "qwen3.5:9b", "gemma4:e4b") {
  ollama pull $m
  "FROM $m`nPARAMETER num_ctx 32768" | Set-Content -Encoding ascii Modelfile
  ollama create (($m -replace ':', '-') + '-32k') -f Modelfile
}
```

8 GB laptops: skip this step and use `--model mock` (plumbing only, not model quality).

### A4. Start the stack

```bash
docker compose up -d                  # MLflow :5000, Kong :8100-8102, Postgres for Kong and demo-pg :5434
docker compose run --rm kong-seed     # load the gateway routes from kong/kong.yaml (again after editing it)
docker compose ps                     # all "running" / "healthy"
```

| Service | URL |
|---|---|
| MLflow UI | http://localhost:5000 |
| Kong AI gateway | http://localhost:8100/ai/<logical-model>/chat/completions |
| Kong Admin API / Manager | http://localhost:8101 / http://localhost:8102 (unauthenticated: local only) |
| Postgres for the demo app and platform tables (`demo-pg`) | 127.0.0.1:5434 |

### A5. Verify (you are done with Track A when all four pass)

```bash
set -a; . ./.env; set +a              # PowerShell: the lighthouse CLI reads .env itself; for curl set $env:KONG_API_KEY
curl -s -H "apikey: $KONG_API_KEY" -H 'Content-Type: application/json' \
  localhost:8100/ai/claims-small/chat/completions -d '{"messages":[{"role":"user","content":"Reply: ok"}]}'
lighthouse cases                                                                       # golden case IDs
lighthouse try --prompt file:prompts/claim_settlement_v1.txt --case CSET-LTD-002 --model mock          # wiring
lighthouse try --prompt file:prompts/claim_settlement_v1.txt --case CSET-LTD-002 --model claims-small  # real model
```

1. The `curl` returns a `chat.completion` whose `model` is `qwen3.5-4b-32k`.
2. `lighthouse cases` lists `CSET-STD-001`, `CSET-LTD-002`, ...
3. `try` prints the gates (`PASS ...`) and a trace ID; the trace is in MLflow at http://localhost:5000.
4. `python -m pytest -q` passed in A1.

Next: the daily prompt loop is in [developer-workflow.md](developer-workflow.md); the local stack
in depth (Kong, judges, artifacts) in [local-development.md](local-development.md).

## Track B: the demo app locally (no cloud account)

The `local-postgres` profile is `local` plus the AI Marketplace platform tables on the `demo-pg`
Postgres (R13, [portability.md](portability.md)).

```bash
docker compose exec demo-pg psql -U lighthouse -d lighthouse_demo -c "CREATE DATABASE lighthouse"   # once
lighthouse --profile local-postgres platform db upgrade      # platform tables (migrations 0001-0008)
lighthouse --profile local-postgres platform models sync     # model catalog + rate card
python scripts/register_prompt.py --profile local            # a prompt in the local MLflow registry
apps/lighthouse_demo/run_local.sh --local                    # builds the UI once (Node 20+), serves http://localhost:8787
```

Open http://localhost:8787. Works locally: **Playground** (local models; each call is recorded in
Postgres), **Prompt Registry** (local MLflow), **Evaluations → Runs**, **Dashboard** (reads the
recorded calls and the rate card from Postgres), **Developer CLI**, roadmap pages. Databricks-only
for now: **Claims Copilot** tools (Genie, Vector Search, managed MCP), **Use cases** and
**Datasets** (they need Unity Catalog; the page says so). UI hot reload while you edit:
`apps/lighthouse_demo/run_local.sh --local --dev` (UI on http://localhost:5173).

Verify: `lighthouse --profile local-postgres platform db current` prints `0008_eval_dataset_snapshot`;
a Playground call appears on the Dashboard (Overview → calls; refresh after a minute).

Optional real-database tests (when you change platform SQL; CLAUDE.md):

```bash
LIGHTHOUSE_TEST_PG_URL=postgresql+psycopg://lighthouse:lighthouse-local-only@127.0.0.1:5434/lighthouse \
  python -m pytest tests/test_postgres_platform.py -q
```

## Track C: Databricks dev (workspace account)

Ask your admin for: a user in the workspace, access to the SQL warehouse and the Unity Gateway
model services, and (for the app) the dev bundle permissions. Everything you create lives in your
**personal dev prefix** `dev_<your-user>_` (schemas, prompts, experiment), so developers never
overwrite each other.

```bash
databricks auth login --host https://<workspace-host> --profile lighthouse    # browser sign-in (OAuth)
databricks current-user me --profile lighthouse                                # who am I
export DATABRICKS_CONFIG_PROFILE=lighthouse
lighthouse --profile databricks platform db current --prefix dev_<you>_      # your schemas' revision
lighthouse --profile databricks platform db upgrade --prefix dev_<you>_      # if behind head
apps/lighthouse_demo/run_local.sh                                             # the app against your dev schemas
```

The workspace host comes from your admin; keep it in `~/.databrickscfg` and `.env`, never in git.
Free Edition workspaces have a daily compute limit: when it is reached every query fails until it
lifts (the app says so politely). Then work on Track A/B. More: [developer-workflow.md](developer-workflow.md)
("Against Databricks from a laptop"), [databricks-setup.md](databricks-setup.md),
[deployment-runbook.md](deployment-runbook.md) (a new workspace, Windows route included).

## Everyday commands

| Task | Command |
|---|---|
| Start / stop the local stack | `docker compose up -d` / `docker compose down` (data stays in Docker volumes) |
| Unit tests | `python -m pytest -q` |
| Try a prompt on one case | `lighthouse try --prompt file:<path> --case <id> --model claims-small` |
| Golden evaluation | `lighthouse eval ...` ([developer-workflow.md](developer-workflow.md)) |
| Demo app (local / Databricks dev) | `apps/lighthouse_demo/run_local.sh --local` / `apps/lighthouse_demo/run_local.sh` |
| Reload gateway routes after editing `kong/kong.yaml` | `docker compose run --rm kong-seed` |

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `KONG_API_KEY` errors from `kong-seed` or 401 from Kong | `.env` not filled, or the app started without it: fill `.env`; `run_local.sh --local` loads it; for `curl` run `set -a; . ./.env; set +a` |
| Kong returns 502/503 for a model | Ollama not running or the `-32k` model missing: `ollama list`; on Windows/Linux, if Docker cannot reach Ollama, start Ollama with `OLLAMA_HOST=0.0.0.0` |
| MLflow container restarts / exits | Docker memory below 4 GB: raise it in Docker Desktop → Resources |
| Port already in use (5000, 8100-8102, 5434, 8787) | another tool uses it: stop it; for the app `LIGHTHOUSE_APP_PORT=8788 apps/lighthouse_demo/run_local.sh --local` |
| `run_local.sh: /usr/bin/env: 'bash\r'` (Windows) | Windows line endings (`.gitattributes` keeps `*.sh` LF for fresh clones): clone inside WSL, or `git config --global core.autocrlf input` and clone again |
| `ModuleNotFoundError` (alembic, fastapi, psycopg) | install all extras: `python -m pip install -e '.[dev,platform,app]'` |
| `database "lighthouse" does not exist` | run the `CREATE DATABASE lighthouse` line of Track B once |
| Datasets / Use cases page shows a configuration message locally | expected: they need Unity Catalog (Track C) |
| Databricks: "hit your free daily limit" | Free Edition compute allowance used up; wait until it lifts, work locally meanwhile |
| Databricks: `PERMISSION_DENIED` | missing grant: ask your admin; never use another developer's prefix |

Something missing or wrong on this page? Fix it in the same change that taught you (this guide is
part of the code; keep the commands runnable).
