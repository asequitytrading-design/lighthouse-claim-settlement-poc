#!/usr/bin/env bash
# Run the Lighthouse demo locally: API (FastAPI, port 8787) serving the built UI.
#   apps/lighthouse_demo/run_local.sh               against your Databricks dev workspace (CLI profile)
#   apps/lighthouse_demo/run_local.sh --local       no Databricks: local stack (Kong + Ollama + MLflow)
#                                                   and the platform tables on local Postgres
#                                                   (profile local-postgres, docs/developer-onboarding.md)
#   add --dev to either: Vite dev server with hot reload (UI on :5173, proxies /api to :8787)
#   LIGHTHOUSE_APP_PORT=8788 ...  serve on another port (not with --dev)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
LOCAL=0 DEV=0
for arg in "$@"; do
  case "$arg" in
    --local) LOCAL=1 ;;
    --dev) DEV=1 ;;
    *) echo "unknown option: $arg (use --local and/or --dev)" >&2; exit 2 ;;
  esac
done
export MLFLOW_DISABLE_AGENT_HINT=1
PORT="${LIGHTHOUSE_APP_PORT:-8787}"
if [ "$LOCAL" = 1 ]; then
  # Local stack: .env holds KONG_API_KEY (the app does not read .env itself)
  [ -f .env ] || { echo "missing .env: cp .env.example .env and fill it (docs/developer-onboarding.md)" >&2; exit 2; }
  set -a; . ./.env; set +a
  unset DATABRICKS_HOST DATABRICKS_CONFIG_PROFILE
  export LIGHTHOUSE_PROFILE=local-postgres
  export LIGHTHOUSE_PLATFORM_PREFIX="${LIGHTHOUSE_PLATFORM_PREFIX:-}"
  export LIGHTHOUSE_SESSION_STORE="${LIGHTHOUSE_SESSION_STORE:-sqlite}"
  export LIGHTHOUSE_ENVIRONMENT=local
  TARGET="local stack + Postgres platform (database lighthouse)"
else
  export DATABRICKS_CONFIG_PROFILE="${DATABRICKS_CONFIG_PROFILE:-lighthouse}"
  HOST="$(awk -v p="[$DATABRICKS_CONFIG_PROFILE]" '$0==p{f=1;next} /^\[/{f=0} f && $1=="host"{print $3}' ~/.databrickscfg)"
  export DATABRICKS_HOST="${DATABRICKS_HOST:-$HOST}"
  USER_SLUG="$(databricks current-user me -o json | python3 -c 'import json,sys,re; u=json.load(sys.stdin)["userName"].split("@")[0].lower(); print(re.sub(r"[^a-z0-9]+","_",u).strip("_"))' 2>/dev/null || echo user)"
  export LIGHTHOUSE_PLATFORM_PREFIX="${LIGHTHOUSE_PLATFORM_PREFIX:-dev_${USER_SLUG}_}"
  export LIGHTHOUSE_SCHEMA="${LIGHTHOUSE_SCHEMA:-${LIGHTHOUSE_PLATFORM_PREFIX}lighthouse}"
  export LIGHTHOUSE_ENVIRONMENT="${LIGHTHOUSE_ENVIRONMENT:-dev}"
  TARGET="workspace $DATABRICKS_HOST | prefix $LIGHTHOUSE_PLATFORM_PREFIX | prompts $LIGHTHOUSE_SCHEMA"
fi
WEB="$ROOT/apps/lighthouse_demo/web"
[ -d "$WEB/node_modules" ] || (cd "$WEB" && npm install --no-audit --no-fund)
echo "$TARGET"
if [ "$DEV" = 1 ]; then
  (cd "$WEB" && npm run dev) &
  echo "UI with hot reload: http://localhost:5173"
else
  # Build when missing or older than its sources (after a pull the old build would serve the old UI)
  if [ ! -f "$WEB/dist/index.html" ] || [ -n "$(find "$WEB/src" "$WEB/index.html" "$WEB/package.json" -newer "$WEB/dist/index.html" -print -quit)" ]; then
    (cd "$WEB" && npm run build)
  fi
  echo "Open http://localhost:$PORT (warm up first: curl -X POST localhost:$PORT/api/warmup)"
fi
exec "$ROOT/.venv/bin/uvicorn" lighthouse_poc.api.app:create_app --factory --port "$PORT"
