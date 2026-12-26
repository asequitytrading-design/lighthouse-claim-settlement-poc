#!/usr/bin/env python3
"""Set up, or bring up to date after a pull, everything the app needs locally: one command (X-15).

    python3 scripts/setup_local.py            set up / update, then the readiness check
    python3 scripts/setup_local.py --check    the readiness check only (changes nothing)

Run it after every `git pull`. Each step is idempotent and leaves what is already right alone:

  1. Python environment  .venv with the package and its extras (reinstalled when pyproject.toml changed)
  2. .env                created from .env.example; empty local secrets generated (never printed)
  3. Local stack         docker compose up -d (MLflow, Kong + its Postgres, demo-pg, Keycloak); Kong routes
  4. Platform database   database `lighthouse`, migrations to head, model catalog and rate card synced
  5. Sign-in data        organizations and group -> role mappings of config/access/dev_personas.yaml
  6. Prompts             the starter prompt and the use case studio's two prompts in the local MLflow registry
                         (only when missing; the studio drafts once a person approved its prompts)
  7. Web UI              npm install when the lock file changed, npm run build
  8. Readiness check     every item above, plus the local models in Ollama (models are not pulled: ~21 GB)

Local only: the secrets it writes stay in the git-ignored .env, the stack binds to 127.0.0.1, and it
never touches a Databricks workspace. Standard library only until the virtual environment exists.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
WEB = ROOT / "apps" / "lighthouse_demo" / "web"
STAMP = VENV / ".lighthouse-installed"  # pyproject.toml content the venv was installed from
PROFILE = "local-postgres"
DATABASE = "lighthouse"
STUDIO_VERSION = 2  # the shipped prompts/<name>_v<n>.txt of the use case studio (US7, US8)
STUDIO_PROMPTS = {  # name -> change note
    "studio_scorer_draft": "Drafts one scorer for any life or medical insurance use case, not only claims",
    "studio_dataset_draft": "Proposes golden records for any life or medical insurance use case, not only claims",
}
SERVICES = ("mlflow", "kong-db", "kong", "demo-pg", "keycloak")
OLLAMA_MODELS = ("qwen3.5-4b-32k", "qwen3.5-9b-32k", "gemma4-e4b-32k")  # kong/kong.yaml upstreams
# .env keys generated when empty. KONG_PG_PASSWORD is left alone on purpose: its compose default is
# baked into an existing kong-db volume, and a new value would lock Kong out of it.
SECRETS = {
    "KONG_API_KEY": 24,
    "MLFLOW_CRYPTO_KEK_PASSPHRASE": 32,
    "LIGHTHOUSE_SESSION_SECRET": 32,
    "LIGHTHOUSE_SECRETS_KEY": 32,
}


EARLY_FAILURES: list[str] = []  # failed checks before the readiness step (--check)


class SetupFailed(RuntimeError):
    """A step that the rest depends on did not work; the message says what to do."""


EXTRAS = "dev,platform,app,jobs"  # jobs: PgQueuer for the operational store (ADR-048)
NODE_MIN = (22, 6)  # the UI unit tests run TypeScript with --experimental-strip-types (PF2); package.json "engines"


def say(mark: str, text: str) -> None:
    print(f"  [{mark:<4}] {text}", flush=True)


def step(title: str) -> None:
    print(f"\n{title}", flush=True)


def run(
    cmd: list[str], *, env: dict | None = None, quiet: bool = True, cwd: Path = ROOT, check: bool = True
) -> subprocess.CompletedProcess:
    result = subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=quiet, encoding="utf-8", errors="replace")
    if check and result.returncode != 0:
        tail = "\n".join(((result.stdout or "") + (result.stderr or "")).strip().splitlines()[-12:])
        raise SetupFailed(f"`{' '.join(cmd)}` failed (exit {result.returncode})" + (f":\n{tail}" if tail else ""))
    return result


def http_ok(url: str, timeout: float = 3.0, headers: dict | None = None) -> bool:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=timeout) as r:
            return 200 <= r.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def wait_for(what: str, probe, seconds: int = 180) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if probe():
            return
        time.sleep(2)
    raise SetupFailed(
        f"{what} did not become ready within {seconds} s: `docker compose ps` and `docker compose logs {what}` show why"
    )


def node_version(output: str | None = None) -> tuple[int, int] | None:
    """(major, minor) of the Node on PATH, from ``node --version`` (``v24.2.0``); None when it cannot be read."""
    if output is None:
        try:
            output = subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=20).stdout
        except (OSError, subprocess.SubprocessError):
            return None
    parts = output.strip().lstrip("v").split(".")
    try:
        return int(parts[0]), int(parts[1])
    except (IndexError, ValueError):
        return None


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


# ---------------------------------------------------------------------------------------- stage 1
def stage_one(args) -> int:
    """System Python: check the tools, make .venv, then continue inside it."""
    step("1. Tools and Python environment")
    if sys.version_info < (3, 10):
        raise SetupFailed(f"Python 3.10+ needed (3.12 recommended); this is {sys.version.split()[0]}")
    missing = [tool for tool in ("docker", "node", "npm") if shutil.which(tool) is None]
    if missing:
        raise SetupFailed(f"not installed or not on PATH: {', '.join(missing)} (docs/developer-onboarding.md, step 0)")
    node = node_version()
    if node is None or node < NODE_MIN:
        found = "unreadable" if node is None else ".".join(map(str, node))
        raise SetupFailed(
            f"Node {'.'.join(map(str, NODE_MIN))} or newer needed for the UI checks and tests (`npm test`); this is "
            f"{found} (docs/developer-onboarding.md, step 0)"
        )
    say("ok", f"python {sys.version.split()[0]}, docker, node {'.'.join(map(str, node))}, npm found")
    if not args.check:
        uv = shutil.which("uv")
        if not venv_python().exists():
            say("fix", "creating .venv (Python 3.12)")
            if uv:
                run([uv, "venv", "--python", "3.12", str(VENV)])
            else:
                base = shutil.which("python3.12") or sys.executable
                run([base, "-m", "venv", str(VENV)])
        wanted = (ROOT / "pyproject.toml").read_text(encoding="utf-8") + f"\nextras: {EXTRAS}"  # new extra -> reinstall
        if args.skip_install:
            say("skip", "package install (--skip-install)")
        elif not STAMP.exists() or STAMP.read_text(encoding="utf-8") != wanted:
            say("fix", f"installing the package with extras {EXTRAS} (a few minutes the first time)")
            python = str(venv_python())
            if uv:  # a uv-made venv has no pip
                run([uv, "pip", "install", "-q", "--python", python, "-e", f".[{EXTRAS}]"])
            else:
                if run([python, "-m", "pip", "--version"], check=False).returncode != 0:
                    run([python, "-m", "ensurepip", "--upgrade"])
                run([python, "-m", "pip", "install", "-q", "-e", f".[{EXTRAS}]"])
            STAMP.write_text(wanted, encoding="utf-8")
        else:
            say("ok", ".venv is current with pyproject.toml")
    elif not venv_python().exists():
        raise SetupFailed(".venv is missing: run python3 scripts/setup_local.py (without --check)")
    forwarded = [a for a in sys.argv[1:]] + ["--in-venv"]
    return subprocess.call([str(venv_python()), str(Path(__file__).resolve()), *forwarded])


# ---------------------------------------------------------------------------------------- stage 2
def read_env_file(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def ensure_env_file(check: bool) -> dict[str, str]:
    step("2. Local secrets (.env, git-ignored)")
    env_file = ROOT / ".env"
    if not env_file.exists():
        if check:
            raise SetupFailed(".env is missing: run python3 scripts/setup_local.py")
        shutil.copyfile(ROOT / ".env.example", env_file)
        say("fix", ".env created from .env.example")
    lines = env_file.read_text(encoding="utf-8").splitlines()
    current = read_env_file(env_file)
    filled = []
    for key, size in SECRETS.items():
        if current.get(key):
            continue
        if check:
            say("FAIL", f".env has no {key} (python3 scripts/setup_local.py generates it)")
            EARLY_FAILURES.append(key)
            continue
        value = secrets.token_hex(size)
        replaced = False
        for i, line in enumerate(lines):
            if line.strip().startswith(f"{key}="):
                lines[i], replaced = f"{key}={value}", True
                break
        if not replaced:
            lines.append(f"{key}={value}")
        filled.append(key)
    if filled:
        env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        say("fix", f"generated {', '.join(filled)} (local values, not shown)")
    if not EARLY_FAILURES:
        say(
            "ok",
            ".env has KONG_API_KEY, MLFLOW_CRYPTO_KEK_PASSPHRASE, LIGHTHOUSE_SESSION_SECRET, LIGHTHOUSE_SECRETS_KEY",
        )
    return read_env_file(env_file)


def child_env(dotenv: dict[str, str]) -> dict[str, str]:
    """Environment for the commands below: .env under the shell's own values, the local profile, and
    no Databricks settings (this script never reaches a workspace)."""
    env = {**dotenv, **os.environ}
    for key in ("DATABRICKS_HOST", "DATABRICKS_CONFIG_PROFILE", "DATABRICKS_TOKEN"):
        env.pop(key, None)
    env["LIGHTHOUSE_PROFILE"] = PROFILE
    env.setdefault("LIGHTHOUSE_PLATFORM_PREFIX", "")
    env["MLFLOW_DISABLE_AGENT_HINT"] = "1"
    return env


def compose(*parts: str, env: dict, quiet: bool = True, check: bool = True) -> subprocess.CompletedProcess:
    return run(["docker", "compose", *parts], env=env, quiet=quiet, check=check)


def psql(sql: str, env: dict) -> str:
    return compose(
        "exec", "-T", "demo-pg", "psql", "-U", "lighthouse", "-d", "lighthouse_demo", "-tAc", sql, env=env
    ).stdout.strip()


def remove_renamed_routes(admin: str = "http://127.0.0.1:8101") -> None:
    """Seeding adds routes and never deletes one: the routes named before X-22 go here, after the new ones exist."""
    for name in ("claims-small", "claims-medium", "claims-judge"):
        if http_ok(f"{admin}/routes/{name}"):
            urllib.request.urlopen(
                urllib.request.Request(f"{admin}/routes/{name}", method="DELETE"), timeout=10
            ).close()
            say("fix", f"Kong route {name} removed (now {name.removeprefix('claims-')})")


def ensure_stack(env: dict) -> None:
    step("3. Local stack (docker compose)")
    if run(["docker", "info"], quiet=True, check=False).returncode != 0:
        raise SetupFailed("Docker is not running: start Docker Desktop and run this again")
    logs = ROOT / ".lighthouse" / "kong-logs"  # Kong writes its call log here as its own user (B3)
    logs.mkdir(parents=True, exist_ok=True)
    logs.chmod(0o777)
    compose("up", "-d", *SERVICES, env=env, quiet=False)
    wait_for(
        "demo-pg",
        lambda: (
            compose(
                "exec", "-T", "demo-pg", "pg_isready", "-U", "lighthouse", "-d", "lighthouse_demo", env=env, check=False
            ).returncode
            == 0
        ),
    )
    say("ok", "demo-pg (Postgres) ready on 127.0.0.1:5434")
    wait_for("kong", lambda: http_ok("http://127.0.0.1:8101/status"))
    compose("--profile", "seed", "run", "--rm", "kong-seed", env=env)
    remove_renamed_routes()
    say("ok", "Kong ready on 127.0.0.1:8100; routes loaded from kong/kong.yaml")
    wait_for("mlflow", lambda: http_ok("http://127.0.0.1:5000/health"))
    say("ok", "MLflow ready on http://localhost:5000")


def lighthouse(*parts: str, env: dict) -> str:
    exe = VENV / ("Scripts/lighthouse.exe" if os.name == "nt" else "bin/lighthouse")
    return run([str(exe), "--profile", PROFILE, *parts], env=env).stdout.strip()


def ensure_database(env: dict) -> None:
    step("4. Platform database (Postgres `lighthouse`)")
    if psql(f"SELECT 1 FROM pg_database WHERE datname = '{DATABASE}'", env) != "1":
        psql(f"CREATE DATABASE {DATABASE}", env)
        say("fix", f"database {DATABASE} created")
    before = lighthouse("platform", "db", "current", env=env)
    if "(head:" in before or "base (not migrated)" in before:
        lighthouse("platform", "db", "upgrade", env=env)
        say("fix", f"migrations applied: was {before.split(':', 1)[1].strip()}")
    say("ok", "schema at head: " + lighthouse("platform", "db", "current", env=env).split(":", 1)[1].strip())
    say("ok", "operational store: " + lighthouse("platform", "ops", "upgrade", env=env).split("; now at ", 1)[-1])
    lighthouse("platform", "models", "sync", env=env)
    say("ok", "model catalog and rate card synced")
    say("ok", lighthouse("platform", "agents", "sync", "--new-only", env=env))  # edits made in the app stay


def access_store(env: dict):
    """The app's own access runtime on the local database (dev sign-in): the same code that signs people in."""
    os.environ.update({k: v for k, v in env.items() if k.startswith(("LIGHTHOUSE_", "MLFLOW_"))})
    import logging

    from lighthouse_poc.access.runtime import AccessRuntime
    from lighthouse_poc.platform.runtime import platform_names, warehouse_engine
    from lighthouse_poc.runtime import load_runtime_profile

    logger = logging.getLogger("setup_local")
    logger.addHandler(logging.NullHandler())
    logger.propagate = False
    profile = load_runtime_profile(PROFILE, logger)
    engine = warehouse_engine(profile, platform_names(profile), logger)

    def query(sql):
        from sqlalchemy import text

        with engine.connect() as connection:
            return [dict(r._mapping) for r in connection.execute(text(sql))]

    def execute(sql):
        from sqlalchemy import text

        with engine.begin() as connection:
            connection.execute(text(sql))

    return AccessRuntime.build(profile, lambda: (query, execute), logger), engine


def ensure_signin(env: dict) -> None:
    step("5. Sign-in data (organizations, group -> role mappings)")
    runtime, engine = access_store(env)
    try:
        runtime.ensure_directory()  # what the app does at the first sign-in; idempotent
        directory = runtime.seed
        say(
            "ok",
            f"{len(directory.organizations)} organizations, {len(directory.group_mappings)} group mappings, "
            f"{len(directory.personas)} personas (config/access/dev_personas.yaml)",
        )
    finally:
        engine.dispose()


def needs_shipped(templates: list[str], shipped: list[str]) -> bool:
    """``templates``: registered texts, newest first; ``shipped``: our versions, newest last. True when there is none,
    or when the newest is an older one of ours: a developer's own version is never overtaken."""
    texts = [t.strip() for t in shipped]
    return not templates or (texts[-1] not in {t.strip() for t in templates} and templates[0].strip() in texts[:-1])


def ensure_prompt(env: dict) -> None:
    """The shipped prompts when the local registry has none, or only an older one of ours. A new version waits for
    a person's approval; until then the published one stays in use."""
    step("6. Prompts (local MLflow registry)")
    import logging

    import mlflow

    from lighthouse_poc.prompt_registry import MLflowPromptRegistry
    from lighthouse_poc.runtime import load_runtime_profile

    logger = logging.getLogger("setup_local")
    profile = load_runtime_profile("local", logger)
    mlflow.set_tracking_uri(profile.tracking_uri)
    registry = MLflowPromptRegistry(logger)
    studio = [
        (
            name,
            [
                "--name",
                name,
                "--template",
                f"prompts/{name}_v{STUDIO_VERSION}.txt",
                "--use-case",
                name,
                "--change-note",
                note,
            ],
        )
        for name, note in STUDIO_PROMPTS.items()
    ]
    for name, options in ((profile.prompt_name, []), *studio):
        versions = registry.versions(name)
        shipped = (
            [(ROOT / "prompts" / f"{name}_v{n}.txt").read_text(encoding="utf-8") for n in range(1, STUDIO_VERSION + 1)]
            if name in STUDIO_PROMPTS
            else []
        )
        if versions and not (shipped and needs_shipped([v.template for v in versions], shipped)):
            say("ok", f"prompt {name} has {len(versions)} version(s); left as it is")
            continue
        out = (
            run(
                [str(venv_python()), "scripts/register_prompt.py", "--profile", "local", *options],
                env={**env, "LIGHTHOUSE_PROFILE": "local"},
            )
            .stdout.strip()
            .splitlines()
        )
        say("fix", out[0] if out else f"prompt {name} registered")


OWNER_PERSONA = "ap-developer"  # owns the prompts nobody owns: shipped, or registered before sign-in


def ensure_owners(env: dict) -> None:
    """Prompts without an owner go to the local developer persona: people see only prompts they own or that are shared
    with them (ADR-043). Runs through the app's own sign-in, so the person and the role exist afterwards."""
    import logging

    from lighthouse_poc.access.sharing import PromptSharing
    from lighthouse_poc.api.registry import PromptRegistryService
    from lighthouse_poc.runtime import load_runtime_profile

    runtime, engine = access_store(env)
    try:
        token, signed_in = runtime.signin.sign_in(runtime.provider.identify(OWNER_PERSONA))
        runtime.signin.sign_out(token)
        profile = load_runtime_profile(PROFILE, logging.getLogger("setup_local"))
        names = PromptRegistryService(profile, logging.getLogger("setup_local")).prompt_names()
        done = PromptSharing(runtime.store, runtime.authorizer).assign_unowned(names, signed_in.principal)
        say(
            "fix" if done else "ok",
            f"{len(done)} prompts without an owner given to the {OWNER_PERSONA} persona"
            if done
            else "every prompt has an owner",
        )
    finally:
        engine.dispose()


def ensure_experiments(env: dict) -> None:
    """Each use case's MLflow experiment shows its prompt, golden set, judges and checks (X-20)."""
    out = lighthouse("platform", "experiments", "sync", env=env).splitlines()
    say(
        "ok",
        f"{sum(1 for line in out if line and not line.startswith(' '))} use cases shown in their MLflow experiments",
    )
    try:  # prompt_release (ADR-038), after the prompts
        say("ok", lighthouse("platform", "releases", "sync", env=env))
    except SetupFailed as exc:  # releases are written again on every publish
        say("warn", f"prompt releases not written: {str(exc).splitlines()[-1]}")
    try:  # the index of prompts and experiments equals MLflow once they exist (PF12)
        say("ok", lighthouse("platform", "index", "check", env=env))
    except SetupFailed as exc:  # the worker's check repairs it
        say("warn", f"prompt index not complete: {str(exc).splitlines()[-1]}")


def ensure_ui(skip: bool) -> None:
    step("7. Web UI (apps/lighthouse_demo/web)")
    if skip:
        say("skip", "UI build (--skip-ui)")
        return
    npm = shutil.which("npm") or "npm"
    marker = WEB / "node_modules" / ".package-lock.json"
    lock = WEB / "package-lock.json"
    if not marker.exists() or (lock.exists() and lock.stat().st_mtime > marker.stat().st_mtime):
        say("fix", "npm install (the lock file changed or node_modules is missing)")
        run([npm, "install", "--no-audit", "--no-fund"], cwd=WEB)
    run([npm, "run", "build"], cwd=WEB)
    say("ok", "UI built (web/dist)")


# ------------------------------------------------------------------------------------- readiness
def newest(paths) -> float:
    return max(
        (p.stat().st_mtime for base in paths for p in (base.rglob("*") if base.is_dir() else [base]) if p.is_file()),
        default=0.0,
    )


def readiness(env: dict) -> int:
    step("8. Readiness check")
    failures = len(EARLY_FAILURES)

    def check(ok: bool, good: str, bad: str, required: bool = True) -> None:
        nonlocal failures
        say("ok" if ok else ("FAIL" if required else "warn"), good if ok else bad)
        failures += 0 if ok or not required else 1

    running = set(compose("ps", "--status", "running", "--services", env=env, check=False).stdout.split())
    down = [s for s in ("mlflow", "kong", "demo-pg") if s not in running]
    check(
        not down,
        "containers running: " + ", ".join(s for s in SERVICES if s in running),
        f"not running: {', '.join(down)} (python3 scripts/setup_local.py starts them)",
    )
    check(http_ok("http://127.0.0.1:5000/health"), "MLflow answers", "MLflow does not answer on :5000")
    check(http_ok("http://127.0.0.1:8101/status"), "Kong answers", "Kong does not answer on :8101")
    check(
        http_ok("http://127.0.0.1:8180/realms/lighthouse"),
        "Keycloak realm lighthouse answers (profile local-oidc)",
        "Keycloak does not answer on :8180 (needed only for profile local-oidc)",
        required=False,
    )
    try:
        current = lighthouse("platform", "db", "current", env=env)
        check(
            "(head:" not in current and "base (not migrated)" not in current,
            "schema at head: " + current.split(":", 1)[1].strip(),
            f"schema behind: {current} (python3 scripts/setup_local.py applies the migrations)",
        )
    except SetupFailed as exc:
        check(False, "", f"platform database not reachable: {str(exc).splitlines()[0]}")
        return finish(failures)
    try:
        ops = lighthouse("platform", "ops", "status", env=env)
        check(True, ops, "")
    except SetupFailed as exc:
        check(False, "", f"{str(exc).splitlines()[-1]} (python3 scripts/setup_local.py migrates it)")
    try:  # PF12: the index of prompts and experiments (exit 1 when it differs; the worker's check repairs it)
        index = lighthouse("platform", "index", "status", env=env)
        check(True, index, "", required=False)
    except SetupFailed as exc:
        check(
            False,
            "",
            f"{str(exc).splitlines()[-1]} (the worker's check repairs it; setup_local.py runs one)",
            required=False,
        )
    if env.get("LIGHTHOUSE_ACCESS_STORE", "platform").lower() == "ops":  # PF8: people, bindings, sessions and audit
        try:
            status = lighthouse("access", "store", "status", env=env)
            check(
                "holds people" in status,
                "access store: ops (operational store), it holds the people",
                "access store: ops, but the operational store is empty: copy first with access.store at platform "
                "(LIGHTHOUSE_ACCESS_STORE unset): `lighthouse --profile local-postgres access store move`, then switch",
            )
        except SetupFailed as exc:
            check(False, "", f"access store: ops, but {str(exc).splitlines()[-1]}")
    python = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    worker = subprocess.run(
        [str(python), "-c", "import lighthouse_worker.main, pgqueuer"], env=env, capture_output=True, text=True
    )
    check(
        worker.returncode == 0,
        "worker installed (Q3): `python -m lighthouse_worker --profile local-postgres` runs it as a service",
        f"worker does not import: {(worker.stderr.strip().splitlines() or ['?'])[-1]} (python3 scripts/setup_local.py)",
    )
    check(
        http_ok("http://127.0.0.1:8790/health"),
        "worker service answers on :8790",
        "worker service not running (optional: jobs and schedules run in the app, worker.mode embedded)",
        required=False,
    )
    try:
        runtime, engine = access_store(env)
        try:
            store, directory = runtime.store, runtime.seed
            orgs = [org_id for org_id, _ in directory.organizations if store.get_org(org_id) is not None]
            mapped = {
                (m.idp_group, m.org_id, m.role)
                for org in [None, *(o for o, _ in directory.organizations)]
                for m in store.mappings_for_org(org)
                if m.issuer == runtime.seed_issuer
            }
            wanted = set(directory.group_mappings)
            check(
                len(orgs) == len(directory.organizations) and wanted <= mapped,
                f"sign-in ready: {len(orgs)} organizations, {len(wanted)} group mappings; "
                f"{sum(not p.hidden for p in directory.personas)} personas on the sign-in page",
                "sign-in data incomplete (python3 scripts/setup_local.py writes it)",
            )
        finally:
            engine.dispose()
    except Exception as exc:  # report, never hide: the check must say what is wrong
        check(False, "", f"sign-in data not readable ({type(exc).__name__}): run python3 scripts/setup_local.py")
    dist = WEB / "dist" / "index.html"
    sources = [WEB / "src", WEB / "index.html", WEB / "package.json"]
    check(
        dist.exists() and dist.stat().st_mtime >= newest(sources),
        "UI build is current",
        "UI build missing or older than its sources (python3 scripts/setup_local.py rebuilds it)",
    )
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=3) as r:
            names = {m.get("name", "").split(":")[0] for m in json.load(r).get("models", [])}
        absent = [m for m in OLLAMA_MODELS if m not in names]
        check(
            not absent,
            "Ollama models present: " + ", ".join(OLLAMA_MODELS),
            f"Ollama models missing: {', '.join(absent)} (docs/developer-onboarding.md A3; "
            "sign-in works without them, model calls do not)",
            required=False,
        )
    except (urllib.error.URLError, OSError, ValueError):
        check(False, "", "Ollama not running on :11434 (sign-in works without it; model calls do not)", required=False)
    return finish(failures)


def finish(failures: int) -> int:
    if failures:
        print(f"\nNot ready: {failures} check(s) failed (above).")
        return 1
    print(
        "\nReady. Start the app:  apps/lighthouse_demo/run_local.sh --local   ->  http://localhost:8787\n"
        "Sign in with any persona on the sign-in page (enforced access: LIGHTHOUSE_ACCESS_MODE=enforce)."
    )
    return 0


def stage_two(args) -> int:
    dotenv = ensure_env_file(args.check)
    env = child_env(dotenv)
    if not args.check:
        ensure_stack(env)
        ensure_database(env)
        ensure_signin(env)
        ensure_prompt(env)
        ensure_owners(env)
        ensure_experiments(env)
        ensure_ui(args.skip_ui)
    return readiness(env)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="Readiness check only; change nothing")
    parser.add_argument("--skip-install", action="store_true", help="Do not (re)install the Python package")
    parser.add_argument("--skip-ui", action="store_true", help="Do not build the web UI")
    parser.add_argument("--in-venv", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.in_venv:
        print("Lighthouse local setup" + (" (check only)" if args.check else "") + f"  [{ROOT.name}]")
    try:
        return stage_two(args) if args.in_venv else stage_one(args)
    except SetupFailed as exc:
        print(f"\nStopped: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped (interrupted). Run it again: every step is safe to repeat.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
