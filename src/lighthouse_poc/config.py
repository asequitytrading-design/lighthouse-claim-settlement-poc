"""Environment profiles: one code path, configuration decides local vs Databricks.

A profile is a YAML file under ``config/profiles``. String values may reference
environment variables as ``${VAR}`` (required) or ``${VAR:-default}``. Unset required
variables only fail when the value is actually needed, so a Databricks profile can be
loaded to run the mock model without Unity Gateway variables present.
"""

from __future__ import annotations

import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Iterator, Mapping

import yaml

from .exceptions import ConfigurationError
from .model_names import current_model_name

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PROFILE_DIR = PROJECT_ROOT / "config" / "profiles"
PROFILE_ENV_VAR = "LIGHTHOUSE_PROFILE"
# kong: local OSS gateway; unity_gateway: Databricks Unity Gateway; databricks_serving: direct
# OpenAI-compatible Databricks serving endpoints (<host>/serving-endpoints), no gateway (ADR-027).
GATEWAY_KINDS = {"kong", "unity_gateway", "databricks_serving"}
AUTH_TYPES = {"none", "api_key_header", "bearer_env", "databricks_sdk"}
MODEL_KINDS = {"gateway", "mock", "mlflow_uri"}
MODEL_TASKS = {"chat", "embeddings"}

_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


class _Unresolved(str):
    """Placeholder for a value whose required environment variable is unset."""

    def __new__(cls, raw: str, missing: tuple[str, ...]):
        obj = super().__new__(cls, raw)
        obj.missing = missing
        return obj


def _interpolate(value: Any, env: Mapping[str, str]) -> Any:
    if isinstance(value, dict):
        return {k: _interpolate(v, env) for k, v in value.items()}
    if isinstance(value, list):
        return [_interpolate(v, env) for v in value]
    if not isinstance(value, str):
        return value
    missing: list[str] = []

    def substitute(match: re.Match) -> str:
        name, default = match.group(1), match.group(2)
        resolved = env.get(name) or default
        if resolved is None:
            missing.append(name)
            return match.group(0)
        return resolved

    result = _VAR.sub(substitute, value)
    return _Unresolved(value, tuple(missing)) if missing else result


def require(value: str | None, what: str) -> str:
    """Return a resolved config value or raise a ConfigurationError naming the variable."""
    if isinstance(value, _Unresolved):
        raise ConfigurationError(f"{what} needs environment variable(s) {', '.join(value.missing)} (from '{value}')")
    if value is None or value == "":
        raise ConfigurationError(f"{what} is not configured")
    return value


@dataclass(frozen=True)
class AuthConfig:
    type: str = "none"
    header: str | None = None
    env: str | None = None
    value: str | None = field(default=None, repr=False)  # type "stored" (ADR-042); None: cannot be read


GATEWAY_ADMIN_KINDS = {"none", "kong"}


@dataclass(frozen=True)
class GatewayAdminConfig:
    """How Nebula changes the gateway's settings (GatewayAdmin port, ADR-039). ``none``: it does not."""

    kind: str = "none"  # none | kong (Admin API)
    url: str | None = None  # Admin API, reachable from the platform only
    token_env: str | None = None  # name of the env var with the Admin API token (paid Kong)
    workspace: str | None = None  # Kong workspace (paid Kong); None = default
    environment: str = "local"  # names this deployment's objects; unique per shared gateway
    check_seconds: float = 60.0  # compare the gateway with the registry this often; 0 = only on request
    models: tuple[str, ...] = ()  # models an alias may be moved to (the gateway must reach them)
    token_stored: bool = False  # the token was entered in the app (ADR-042)
    token: str | None = field(default=None, repr=False)  # its value; None with token_stored: cannot be read


@dataclass(frozen=True)
class GatewayConfig:
    kind: str
    base_url: str
    auth: AuthConfig
    timeout_seconds: float = 120.0
    max_retries: int = 1
    admin: GatewayAdminConfig = field(default_factory=GatewayAdminConfig)


@dataclass(frozen=True)
class ModelRoute:
    """A logical model name and how this environment's gateway serves it."""

    alias: str
    kind: str = "gateway"
    route: str | None = None
    upstream_model: str | None = None
    params: Mapping[str, Any] = field(default_factory=dict)
    model_uri: str | None = None  # kind=mlflow_uri only, e.g. "databricks" managed judge
    task: str = "chat"  # chat | embeddings

    def request_model(self) -> str:
        """Value for the OpenAI ``model`` field. Empty lets a pinning gateway choose."""
        if self.upstream_model is None:
            return ""
        return require(self.upstream_model, f"upstream_model for '{self.alias}'")


@dataclass(frozen=True)
class EvaluationConfig:
    """Concurrency limits for mlflow.genai.evaluate (local models need low values)."""

    max_workers: int | None = None
    max_scorer_workers: int | None = None
    judge_timeout_seconds: int | None = None

    def environment(self) -> dict[str, str]:
        env = {}
        if self.max_workers:
            env["MLFLOW_GENAI_EVAL_MAX_WORKERS"] = str(self.max_workers)
        if self.max_scorer_workers:
            env["MLFLOW_GENAI_EVAL_MAX_SCORER_WORKERS"] = str(self.max_scorer_workers)
        if self.judge_timeout_seconds:
            env["MLFLOW_GENAI_EVAL_LLM_TIMEOUT"] = str(self.judge_timeout_seconds)
        return env


@dataclass(frozen=True)
class PlatformConfig:
    """Unity Catalog data platform of the AI Marketplace (Databricks profile only)."""

    catalog: str
    schema_prefix: str = ""
    warehouse_id: str | None = None
    vector_search_endpoint: str = "lighthouse-vs"
    embedding_model: str = "embed-default"
    use_case: str = "claim_settlement_assistant"  # request tag lh_use_case of application calls
    environment: str = "dev"  # request tag lh_environment (dev | ci | prod)
    genie_space_id: str | None = None  # claims copilot portfolio tool (Genie)
    # Vendor ports (R13, ADR-021, docs/portability.md): chosen here, never in code.
    dialect: str = "databricks"  # PlatformStore SQL dialect (platform/dialect.py)
    usage_source: str = "databricks_system_table"  # UsageSource (platform/usage_source.py)
    usage_log: str | None = None  # usage_source kong_log: the file Kong writes one line per call to
    usage_collect_seconds: float = 15.0  # usage_source kong_log: the app reads it this often; 0 = only on request
    tool_provider: str = "databricks_managed_mcp"  # ToolProvider (agents/tools/providers.py)
    mcp_servers: Mapping[str, str] = field(default_factory=dict)  # tool -> MCP URL (tool_provider mcp_servers)
    identity: str = "databricks_apps"  # Identity (api/identity.py): who pressed the button
    identity_header: str | None = None  # identity oidc_header: the proxy's user header
    dataset_store: str = "unity_catalog"  # DatasetStore: unity_catalog (MLflow datasets in UC) | platform (own tables)
    scorer_store: str = "none"  # ScorerStore (platform/scorer_store.py): local | s3 | uc_volume | none
    scorer_root: str | None = None  # folder, s3://bucket/prefix or /Volumes/<catalog>/<schema>/<volume>
    database_url: str | None = None  # dialect postgres: SQLAlchemy URL of the platform database


OPS_STORE_KINDS = {"none", "postgres", "lakebase"}


@dataclass(frozen=True)
class OpsStoreConfig:
    """Operational store for background jobs (ADR-048, QD-2): Postgres with our `job` tables and PgQueuer's queue.

    ``none`` reports SKIPPED and jobs run in-process (QD-9); ``postgres`` connects with ``url``; ``lakebase`` uses the
    database resource bound to the app (PGHOST, PGDATABASE, PGUSER, PGPORT) with a short-lived OAuth token.
    """

    kind: str = "none"
    url: str | None = None  # kind postgres: SQLAlchemy or libpq URL (no secrets committed)
    schema: str = "lighthouse_ops"  # our tables and PgQueuer's, one schema
    prefix: str = "lh_"  # PgQueuer's table prefix
    lakebase_instance: str | None = None  # kind lakebase: instance name for the database credential
    host: str | None = None  # kind lakebase outside the app (laptop, notebook, job); else PGHOST
    database: str | None = None  # kind lakebase: else PGDATABASE, else databricks_postgres
    user: str | None = None  # kind lakebase: the identity the token is for; else PGUSER


@dataclass(frozen=True)
class PromptIndexConfig:
    """The index of prompts and experiments in the operational store (PF12, ADR-063).

    On while an operational store is configured; ``enabled: false`` switches it off. ``check_seconds`` is how often the
    worker's schedule checks the index against MLflow (0 or less: no schedule; a change made in Nebula is still indexed
    at once, and a check can be asked for)."""

    enabled: bool = True
    check_seconds: float = 300.0


@dataclass(frozen=True)
class JobsConfig:
    """Fair use of background jobs (spec-async-jobs QD-6): running at once per person and per organization for each
    kind, and waiting per person; ``kinds`` overrides the first two for one kind ({kind: {per_person, per_org}})."""

    per_person: int = 2
    per_org: int = 8
    queued_per_person: int = 20
    kinds: tuple[tuple[str, dict], ...] = ()
    # Q9: an upload, preview or people file up to these sizes is answered at once; above either, it becomes a job
    inline_records: int = 200
    inline_bytes: int = 256 * 1024

    def inline(self, records: int, size: int = 0) -> bool:
        """Small enough to answer inside the request (Q9)."""
        return records <= self.inline_records and size <= self.inline_bytes


WORKER_MODES = {"embedded", "service", "off"}


@dataclass(frozen=True)
class WorkerConfig:
    """Where and how background jobs run (spec-async-jobs QD-8, ADR-048 settings).

    ``embedded``: inside the API process, with an idle stop so Lakebase can scale to zero; ``service``: its own process
    (``python -m lighthouse_worker``); ``off``: this process runs no jobs (another one does)."""

    mode: str = "embedded"
    dequeue_timeout: float = 5.0  # seconds between polls when no NOTIFY arrives (ADR-048)
    heartbeat_timeout: float = 30.0  # a lost worker's job is picked again after this (ADR-048)
    batch_size: int = 4
    max_concurrent: int = 8  # jobs at once in one worker
    idle_stop: float = 300.0  # embedded: stop polling after this many quiet seconds (0: never)
    cancel_check: float = 2.0  # seconds between checks for a cancel asked on a running job
    health_port: int = 8790  # service mode: /health and /metrics (0: none)
    health_host: str = "127.0.0.1"  # where they listen; no sign-in, so a container sets 0.0.0.0 on a private network
    schedules: bool = True  # false: this worker runs jobs only, never the schedules (a test bench on its own schema)


ACCESS_MODES = {"off", "audit", "enforce"}


MODEL_REGISTER_MODES = ("off", "warn", "enforce")


@dataclass(frozen=True)
class ModelRegisterConfig:
    """Which models may be used (MM8, MG-D2). ``off`` checks nothing; ``warn`` shows and logs what would be refused;
    ``enforce`` refuses it. Deployment configuration, like the access mode."""

    mode: str = "off"


@dataclass(frozen=True)
class AccessConfig:
    """Access control (ADR-028): rollout mode and the role catalog. ``off`` until AC5 enforces."""

    mode: str = "off"  # off | audit | enforce
    roles_file: str | None = None  # default config/access/roles.yaml
    session_hours: float = 8.0  # absolute session lifetime
    idle_minutes: float = 60.0  # a session unused this long ends
    bootstrap_superadmins: tuple[str, ...] = ()  # "email:<addr>" or "<issuer>|<subject>": first superadmin
    personas_file: str | None = None  # identity dev: default config/access/dev_personas.yaml
    groups_claim: str = "groups"  # identity oidc / oidc_header: claim holding the groups
    trust_unsigned_headers: bool = False  # identity oidc_header: accept plain headers (no ALB JWT)
    alb_region: str | None = None  # identity oidc_header: region of the ALB signing keys
    alb_arn: str | None = None  # identity oidc_header: the one load balancer whose tokens are trusted (X-74)
    oidc_issuer: str | None = None  # identity oidc (AC4)
    oidc_client_id: str | None = None
    oidc_client_secret_env: str | None = None  # name of the env var holding the client secret
    oidc_redirect_uri: str | None = None
    oidc_scopes: str = "openid email profile"
    identity: str | None = None  # sign-in provider when the profile has no platform section
    seed_group_mappings: bool = False  # local only: write the personas file's orgs + group mappings for the IdP issuer
    store: str = "platform"  # where people, bindings, sessions and the audit live: platform | ops (PF8, ADR-047)


@dataclass(frozen=True)
class TraceStorageConfig:
    """Unity Catalog tables for the experiment's traces (Databricks only, ADR-017)."""

    catalog: str
    schema: str
    table_prefix: str | None = None  # default: lh_<experiment name>


@dataclass(frozen=True)
class Profile:
    name: str
    environment: str
    tracking_uri: str
    experiment: str
    prompt_name: str
    gateway: GatewayConfig
    models: Mapping[str, ModelRoute]
    default_app_model: str
    default_judge_model: str
    source: Path
    evaluation: EvaluationConfig = field(default_factory=EvaluationConfig)
    registry_uri: str | None = None
    platform: PlatformConfig | None = None
    trace_storage: "TraceStorageConfig | None" = None
    experiment_per_use_case: bool = False  # evaluations log to <experiment>-<use case> (ADR-030, US2)
    access: AccessConfig = field(default_factory=AccessConfig)
    ops_store: OpsStoreConfig = field(default_factory=OpsStoreConfig)
    prompt_index: PromptIndexConfig = field(default_factory=PromptIndexConfig)
    jobs: JobsConfig = field(default_factory=JobsConfig)
    worker: WorkerConfig = field(default_factory=WorkerConfig)
    catalog: Any = field(default=None, repr=False, compare=False)  # models saved in the app (platform/live.py, ADR-041)
    connection: Any = field(default=None, repr=False, compare=False)  # the Kong connection saved in the app (ADR-042)
    notices: Any = field(default=None, repr=False, compare=False)  # lifecycle notices of models (MM1, revision 0038)
    register: Any = field(default=None, repr=False, compare=False)  # which models may be used (MM8, revision 0039)
    parameters: Any = field(default=None, repr=False, compare=False)  # what models are measured against (MM10, 0040)
    model_register: ModelRegisterConfig = field(default_factory=ModelRegisterConfig)

    def model(self, alias: str | None = None) -> ModelRoute:
        alias = current_model_name(alias or self.default_app_model)
        try:
            return self.models[alias]
        except KeyError:
            raise ConfigurationError(
                f"Model '{alias}' is not defined in profile '{self.name}'. Available: {sorted(self.models)}"
            ) from None

    def base_url_for(self, route: ModelRoute) -> str:
        base = require(self.gateway.base_url, "gateway.base_url").rstrip("/")
        return f"{base}/{route.route}" if route.route else base

    def lineage(self, route: ModelRoute) -> dict[str, str]:
        """Log-safe description of where a model call goes (no secrets)."""
        if route.kind == "mock":
            return {
                "environment": self.environment,
                "gateway": "none",
                "model_alias": route.alias,
                "gateway_route": "mock",
            }
        if route.kind == "mlflow_uri":
            return {
                "environment": self.environment,
                "gateway": "mlflow",
                "model_alias": route.alias,
                "gateway_route": str(route.model_uri),
            }
        return {
            "environment": self.environment,
            "gateway": self.gateway.kind,
            "model_alias": route.alias,
            "gateway_route": route.route or str(route.upstream_model),
        }


def workspace_host(profile: "Profile", env: Mapping[str, str] | None = None, required: bool = True) -> str:
    """The Databricks workspace URL, independent of which gateway (or none) serves the models.

    Managed MCP, Vector Search and Genie live on the workspace host, not on a gateway. The host is the
    profile's gateway base URL without its known path suffix (Unity Gateway ``/ai-gateway/...``, direct
    serving ``/serving-endpoints``); a base URL without either (Kong, empty) falls back to DATABRICKS_HOST.
    """
    base = str(profile.gateway.base_url or "")
    for marker in ("/ai-gateway", "/serving-endpoints"):
        if marker in base:
            return base.split(marker)[0].rstrip("/")
    env = os.environ if env is None else env
    host = (env.get("DATABRICKS_HOST") or "").strip().rstrip("/")
    if not host:
        if not required:
            return ""
        raise ConfigurationError("The workspace host is not known: set DATABRICKS_HOST")
    return host if host.startswith("http") else f"https://{host}"


def _section(data: Mapping, key: str, source: Path) -> Mapping:
    value = data.get(key)
    if not isinstance(value, Mapping):
        raise ConfigurationError(f"Profile {source.name} is missing the '{key}' section")
    return value


def _gateway_admin(raw: Any, environment: str) -> GatewayAdminConfig:
    raw = raw or {}
    if not isinstance(raw, Mapping):
        raise ConfigurationError("gateway.admin must be a mapping")
    kind = str(raw.get("kind") or "none")
    if kind not in GATEWAY_ADMIN_KINDS:
        raise ConfigurationError(f"gateway.admin.kind must be one of {sorted(GATEWAY_ADMIN_KINDS)}")
    if kind != "none" and not raw.get("url"):
        raise ConfigurationError("gateway.admin.url is required when gateway.admin.kind is not 'none'")
    named = str(raw.get("environment") or environment).lower()
    if not re.match(r"^[a-z0-9][a-z0-9-]{0,39}$", named):
        raise ConfigurationError("gateway.admin.environment must be lowercase letters, digits and '-' (at most 40)")
    try:
        check = float(raw.get("check_seconds", 60))
    except (TypeError, ValueError) as exc:
        raise ConfigurationError("gateway.admin.check_seconds must be a number") from exc
    if check != 0 and not 5 <= check < float("inf"):
        raise ConfigurationError("gateway.admin.check_seconds must be 0 (off) or at least 5")
    models = raw.get("models") or []
    if not isinstance(models, list) or not all(isinstance(m, str) and m.strip() for m in models):
        raise ConfigurationError("gateway.admin.models must be a list of model names")
    return GatewayAdminConfig(
        models=tuple(models),
        kind=kind,
        url=str(raw["url"]).rstrip("/") if raw.get("url") else None,
        token_env=raw.get("token_env") or None,
        workspace=raw.get("workspace") or None,
        environment=named,
        check_seconds=check,
    )


def _parse(name: str, data: Mapping, source: Path) -> Profile:
    mlflow_cfg = _section(data, "mlflow", source)
    registry = _section(data, "registry", source)
    gateway = _section(data, "gateway", source)
    auth = gateway.get("auth") or {"type": "none"}
    gateway_kind = gateway.get("kind")
    if gateway_kind not in GATEWAY_KINDS:
        raise ConfigurationError(f"gateway.kind must be one of {sorted(GATEWAY_KINDS)}")
    if auth.get("type") not in AUTH_TYPES:
        raise ConfigurationError(f"gateway.auth.type must be one of {sorted(AUTH_TYPES)}")

    models: dict[str, ModelRoute] = {}
    for alias, spec in _section(data, "models", source).items():
        spec = spec or {}
        kind = spec.get("kind", "gateway")
        if kind not in MODEL_KINDS:
            raise ConfigurationError(f"models.{alias}.kind must be one of {sorted(MODEL_KINDS)}")
        if kind == "gateway" and not (spec.get("route") or "upstream_model" in spec):
            raise ConfigurationError(f"models.{alias} needs a 'route' or 'upstream_model'")
        if kind == "mlflow_uri" and not spec.get("model_uri"):
            raise ConfigurationError(f"models.{alias} (kind mlflow_uri) needs 'model_uri'")
        task = spec.get("task", "chat")
        if task not in MODEL_TASKS:
            raise ConfigurationError(f"models.{alias}.task must be one of {sorted(MODEL_TASKS)}")
        models[alias] = ModelRoute(
            alias=alias,
            kind=kind,
            route=spec.get("route"),
            upstream_model=spec.get("upstream_model"),
            params=dict(spec.get("params") or {}),
            model_uri=spec.get("model_uri"),
            task=task,
        )

    defaults = data.get("defaults") or {}
    evaluation = data.get("evaluation") or {}
    platform = data.get("platform")
    platform_config = None
    if platform is not None:
        if not isinstance(platform, Mapping) or not platform.get("catalog"):
            raise ConfigurationError(f"Profile {source.name}: platform.catalog is required")
        platform_config = PlatformConfig(
            catalog=str(platform["catalog"]),
            schema_prefix=str(platform.get("schema_prefix") or ""),
            warehouse_id=str(platform["warehouse_id"]) if platform.get("warehouse_id") else None,
            vector_search_endpoint=str(platform.get("vector_search_endpoint") or "lighthouse-vs"),
            embedding_model=str(platform.get("embedding_model") or "embed-default"),
            use_case=str(platform.get("use_case") or "claim_settlement_assistant"),
            environment=str(platform.get("environment") or "dev"),
            genie_space_id=str(platform.get("genie_space_id") or "") or None,
            dialect=str(platform.get("dialect") or "databricks"),
            usage_source=str(platform.get("usage_source") or "databricks_system_table"),
            usage_log=platform.get("usage_log") or None,
            usage_collect_seconds=float(platform.get("usage_collect_seconds", 15)),
            tool_provider=str(platform.get("tool_provider") or "databricks_managed_mcp"),
            mcp_servers={str(k): str(v) for k, v in dict(platform.get("mcp_servers") or {}).items() if v},
            identity=str(platform.get("identity") or "databricks_apps"),
            identity_header=str(platform.get("identity_header") or "") or None,
            dataset_store=str(platform.get("dataset_store") or "unity_catalog"),
            scorer_store=str(platform.get("scorer_store") or "none"),
            scorer_root=str(platform.get("scorer_root") or "") or None,
            database_url=str(platform.get("database_url") or "") or None,
        )
    access = data.get("access") or {}
    if not isinstance(access, Mapping):
        raise ConfigurationError(f"Profile {source.name}: access must be a mapping")
    access_mode = str(access.get("mode") or "off").lower()
    if access_mode not in ACCESS_MODES:
        raise ConfigurationError(f"Profile {source.name}: access.mode must be one of {sorted(ACCESS_MODES)}")
    profile = Profile(
        name=name,
        access=_access_config(access, access_mode),
        environment=str(data.get("environment", name)),
        tracking_uri=mlflow_cfg.get("tracking_uri"),
        registry_uri=mlflow_cfg.get("registry_uri"),
        experiment=mlflow_cfg.get("experiment"),
        experiment_per_use_case=str(mlflow_cfg.get("experiment_per_use_case") or "").lower() == "true",
        trace_storage=(
            TraceStorageConfig(
                catalog=str(mlflow_cfg["trace_storage"]["catalog"]),
                schema=str(mlflow_cfg["trace_storage"]["schema"]),
                table_prefix=str(mlflow_cfg["trace_storage"].get("table_prefix") or "") or None,
            )
            if isinstance(mlflow_cfg.get("trace_storage"), Mapping)
            else None
        ),
        prompt_name=registry.get("prompt_name"),
        gateway=GatewayConfig(
            kind=gateway_kind,
            base_url=gateway.get("base_url"),
            auth=AuthConfig(type=auth["type"], header=auth.get("header"), env=auth.get("env")),
            timeout_seconds=float(gateway.get("timeout_seconds", 120)),
            max_retries=int(gateway.get("max_retries", 1)),
            admin=_gateway_admin(gateway.get("admin"), str(data.get("environment") or name)),
        ),
        models=models,
        default_app_model=defaults.get("app_model", "mock"),
        default_judge_model=defaults.get("judge_model", ""),
        source=source,
        evaluation=EvaluationConfig(
            max_workers=int(evaluation["max_workers"]) if evaluation.get("max_workers") else None,
            max_scorer_workers=(
                int(evaluation["max_scorer_workers"]) if evaluation.get("max_scorer_workers") else None
            ),
            judge_timeout_seconds=(
                int(evaluation["judge_timeout_seconds"]) if evaluation.get("judge_timeout_seconds") else None
            ),
        ),
        platform=platform_config,
        ops_store=_ops_store_config(data.get("ops_store"), source.name),
        prompt_index=_prompt_index_config(data.get("prompt_index"), source.name),
        jobs=_jobs_config(data.get("jobs"), source.name),
        worker=_worker_config(data.get("worker"), source.name),
        model_register=_model_register_config(data.get("model_register"), source.name),
    )
    profile.model(profile.default_app_model)  # fail fast on a dangling default
    if profile.default_judge_model:
        profile.model(profile.default_judge_model)
    return profile


def _ops_store_config(raw: Any, source_name: str) -> OpsStoreConfig:
    if raw is None:
        return OpsStoreConfig()
    if not isinstance(raw, Mapping):
        raise ConfigurationError(f"Profile {source_name}: ops_store must be a mapping")
    kind = str(raw.get("kind") or "none").lower()
    if kind not in OPS_STORE_KINDS:
        raise ConfigurationError(f"Profile {source_name}: ops_store.kind must be one of {sorted(OPS_STORE_KINDS)}")
    url = str(raw.get("url") or "") or None
    if kind == "postgres" and not url:
        raise ConfigurationError(f"Profile {source_name}: ops_store.kind postgres needs ops_store.url")
    return OpsStoreConfig(
        kind=kind,
        url=url,
        schema=str(raw.get("schema") or "lighthouse_ops"),
        prefix=str(raw.get("prefix") or "lh_"),
        lakebase_instance=str(raw.get("lakebase_instance") or "") or None,
        host=str(raw.get("host") or "") or None,
        database=str(raw.get("database") or "") or None,
        user=str(raw.get("user") or "") or None,
    )


def _prompt_index_config(raw: Any, source_name: str) -> PromptIndexConfig:
    if raw is None:
        return PromptIndexConfig()
    if not isinstance(raw, Mapping):
        raise ConfigurationError(f"Profile {source_name}: prompt_index must be a mapping")
    enabled = str(raw.get("enabled", "true")).strip().lower() not in ("0", "false", "no", "off")
    try:
        seconds = float(raw.get("check_seconds", 300) if raw.get("check_seconds") not in (None, "") else 300)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(f"Profile {source_name}: prompt_index.check_seconds must be a number") from exc
    return PromptIndexConfig(enabled=enabled, check_seconds=seconds)


def _model_register_config(raw: Any, source_name: str) -> ModelRegisterConfig:
    if raw is None:
        return ModelRegisterConfig()
    if not isinstance(raw, Mapping):
        raise ConfigurationError(f"Profile {source_name}: model_register must be a mapping")
    mode = str(raw.get("mode") or "off").lower()
    if mode not in MODEL_REGISTER_MODES:
        raise ConfigurationError(
            f"Profile {source_name}: model_register.mode must be one of {list(MODEL_REGISTER_MODES)}"
        )
    return ModelRegisterConfig(mode=mode)


def _jobs_config(raw: Any, source_name: str) -> JobsConfig:
    if raw is None:
        return JobsConfig()
    if not isinstance(raw, Mapping):
        raise ConfigurationError(f"Profile {source_name}: jobs must be a mapping")

    def positive(value: Any, name: str, default: int) -> int:
        if value is None:
            return default
        try:
            number = int(value)
        except (TypeError, ValueError):
            number = 0
        if number < 1:
            raise ConfigurationError(f"Profile {source_name}: {name} must be a whole number of at least 1")
        return number

    kinds = raw.get("kinds") or {}
    if not isinstance(kinds, Mapping):
        raise ConfigurationError(f"Profile {source_name}: jobs.kinds must map a kind to its limits")
    per_kind = []
    for kind, limits in sorted(kinds.items()):
        if not isinstance(limits, Mapping) or set(limits) - {"per_person", "per_org"}:
            raise ConfigurationError(f"Profile {source_name}: jobs.kinds.{kind} takes per_person and per_org")
        per_kind.append((str(kind), {k: positive(v, f"jobs.kinds.{kind}.{k}", 1) for k, v in limits.items()}))
    defaults = JobsConfig()
    inline = raw.get("inline") or {}
    if not isinstance(inline, Mapping) or set(inline) - {"records", "bytes"}:
        raise ConfigurationError(f"Profile {source_name}: jobs.inline takes records and bytes")
    return JobsConfig(
        per_person=positive(raw.get("per_person"), "jobs.per_person", defaults.per_person),
        per_org=positive(raw.get("per_org"), "jobs.per_org", defaults.per_org),
        queued_per_person=positive(raw.get("queued_per_person"), "jobs.queued_per_person", defaults.queued_per_person),
        kinds=tuple(per_kind),
        inline_records=positive(inline.get("records"), "jobs.inline.records", defaults.inline_records),
        inline_bytes=positive(inline.get("bytes"), "jobs.inline.bytes", defaults.inline_bytes),
    )


def _worker_config(raw: Any, source_name: str) -> WorkerConfig:
    if raw is None:
        return WorkerConfig()
    if not isinstance(raw, Mapping):
        raise ConfigurationError(f"Profile {source_name}: worker must be a mapping")
    unknown = set(raw) - {f.name for f in fields(WorkerConfig)}
    if unknown:
        raise ConfigurationError(f"Profile {source_name}: worker has unknown settings {sorted(unknown)}")
    defaults, values = WorkerConfig(), {}
    mode = str(raw.get("mode") or defaults.mode).lower()
    if mode not in WORKER_MODES:
        raise ConfigurationError(f"Profile {source_name}: worker.mode must be one of {sorted(WORKER_MODES)}")
    for name in ("dequeue_timeout", "heartbeat_timeout", "idle_stop", "cancel_check"):
        try:
            values[name] = float(raw.get(name, getattr(defaults, name)))
        except (TypeError, ValueError):
            values[name] = -1.0
        if values[name] < 0 or (values[name] == 0 and name != "idle_stop"):
            raise ConfigurationError(f"Profile {source_name}: worker.{name} must be a positive number of seconds")
    for name in ("batch_size", "max_concurrent", "health_port"):
        try:
            values[name] = int(raw.get(name, getattr(defaults, name)))
        except (TypeError, ValueError):
            values[name] = -1
        if values[name] < (0 if name == "health_port" else 1):
            raise ConfigurationError(f"Profile {source_name}: worker.{name} must be a whole number")
    if values["max_concurrent"] < values["batch_size"]:
        raise ConfigurationError(f"Profile {source_name}: worker.max_concurrent must be at least worker.batch_size")
    if values["heartbeat_timeout"] <= values["dequeue_timeout"]:
        raise ConfigurationError(f"Profile {source_name}: worker.heartbeat_timeout must be longer than dequeue_timeout")
    if 0 < values["idle_stop"] < 60:  # a retry waits up to 60 s: a shorter idle stop could end before it is due
        raise ConfigurationError(f"Profile {source_name}: worker.idle_stop must be 0 (never) or at least 60 seconds")
    host = str(raw.get("health_host", defaults.health_host) or "").strip()
    if not host or any(c.isspace() for c in host):
        raise ConfigurationError(f"Profile {source_name}: worker.health_host must be a host name or address")
    schedules = raw.get("schedules", defaults.schedules)
    if not isinstance(schedules, bool):
        raise ConfigurationError(f"Profile {source_name}: worker.schedules must be true or false")
    return WorkerConfig(mode=mode, health_host=host, schedules=schedules, **values)


_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def apply_env_overrides(pairs: list[str] | None, env: dict | None = None) -> list[str]:
    """Apply ``KEY=VALUE`` overrides (e.g. from job parameters) to the environment.

    Serverless job tasks cannot set environment variables portably, so bundles pass
    profile inputs as ``--env`` arguments. Only non-secret values belong here; secrets
    come from workspace auth or secret scopes. Returns the names set (never values).
    """
    env = os.environ if env is None else env
    names = []
    for pair in pairs or []:
        key, sep, value = pair.partition("=")
        if not sep or not _ENV_NAME.match(key):
            raise ConfigurationError(f"--env expects KEY=VALUE, got '{key}'")
        env[key] = value
        names.append(key)
    return names


@contextmanager
def scoped_environment(values: Mapping[str, str]) -> Iterator[None]:
    """Set environment variables for a block, then restore the previous values."""
    previous = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def load_dotenv(path: Path | None = None, env: dict | None = None) -> None:
    """Load KEY=VALUE lines into the environment without overriding existing values."""
    path = path or PROJECT_ROOT / ".env"
    env = os.environ if env is None else env
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _apply_workspace(profile: Profile, workspace_file: Path | None) -> Profile:
    """Databricks profiles take their per-workspace values from config/workspace.yaml (D-7).

    Values still holding the shipped ``<placeholder>`` leave the profile as it is, so a workspace
    that has not been filled in behaves as before. Local profiles never read the file.
    """
    if profile.environment != "databricks":
        return profile
    from .platform.workspace_config import filled_model_routes, load_optional_workspace_config

    workspace = load_optional_workspace_config(workspace_file)
    if workspace is None:
        return profile
    experiment = profile.experiment if workspace.is_placeholder(workspace.experiment) else workspace.experiment
    models = dict(profile.models)
    for alias, service in filled_model_routes(workspace).items():
        if alias in models and models[alias].kind == "gateway":
            models[alias] = replace(models[alias], upstream_model=service)
    return replace(profile, experiment=experiment, models=models)


def _access_config(access: Mapping[str, Any], mode: str) -> AccessConfig:
    text = lambda key: str(access.get(key) or "") or None
    boot = access.get("bootstrap_superadmins") or ()
    if isinstance(boot, str):
        boot = [b for b in boot.split(",")]
    return AccessConfig(
        mode=mode,
        roles_file=text("roles_file"),
        session_hours=float(access.get("session_hours") or 8),
        idle_minutes=float(access.get("idle_minutes") or 60),
        bootstrap_superadmins=tuple(str(b).strip() for b in boot if str(b).strip()),
        personas_file=text("personas_file"),
        groups_claim=str(access.get("groups_claim") or "groups"),
        trust_unsigned_headers=str(access.get("trust_unsigned_headers") or "").lower() in ("1", "true", "yes"),
        alb_region=text("alb_region"),
        alb_arn=text("alb_arn"),
        oidc_issuer=text("oidc_issuer"),
        oidc_client_id=text("oidc_client_id"),
        oidc_client_secret_env=text("oidc_client_secret_env"),
        oidc_redirect_uri=text("oidc_redirect_uri"),
        oidc_scopes=str(access.get("oidc_scopes") or "openid email profile"),
        identity=text("identity"),
        seed_group_mappings=str(access.get("seed_group_mappings") or "").lower() in ("1", "true", "yes"),
        store=_access_store(access.get("store")),
    )


ACCESS_STORES = ("platform", "ops")


def _access_store(value: Any) -> str:
    store = str(value or "platform").strip().lower()
    if store not in ACCESS_STORES:
        raise ConfigurationError(f"access.store must be one of {list(ACCESS_STORES)}, not {store!r}")
    return store


def load_profile(
    name: str | None = None,
    env: Mapping[str, str] | None = None,
    profile_dir: Path | None = None,
    workspace_file: Path | None = None,
) -> Profile:
    """Load a profile by name (or path). Falls back to $LIGHTHOUSE_PROFILE, then 'local'.

    The profile directory defaults to the repository's config/profiles and can be
    overridden with $LIGHTHOUSE_PROFILE_DIR (e.g. for an installed wheel). Databricks profiles
    also read ``config/workspace.yaml`` (or ``workspace_file``) for per-workspace values.
    """
    env = os.environ if env is None else env
    profile_dir = profile_dir or Path(env.get("LIGHTHOUSE_PROFILE_DIR") or PROFILE_DIR)
    name = name or env.get(PROFILE_ENV_VAR) or "local"
    source = Path(name) if name.endswith((".yaml", ".yml")) else profile_dir / f"{name}.yaml"
    if not source.is_file():
        available = sorted(p.stem for p in profile_dir.glob("*.yaml"))
        raise ConfigurationError(f"Profile '{name}' not found. Available: {available}")
    try:
        raw = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"Profile {source.name} is not valid YAML") from exc
    if not isinstance(raw, Mapping):
        raise ConfigurationError(f"Profile {source.name} must be a mapping")
    raw = _extend(raw, source, profile_dir, env)
    return _apply_workspace(_parse(source.stem, _interpolate(raw, env), source), workspace_file)


def _deep_merge(base: Mapping, override: Mapping) -> dict:
    merged = dict(base)
    for key, value in override.items():
        merged[key] = (
            _deep_merge(base[key], value)
            if isinstance(value, Mapping) and isinstance(base.get(key), Mapping)
            else value
        )
    return merged


def _extend(raw: Mapping, source: Path, profile_dir: Path, env: Mapping[str, str], depth: int = 0) -> Mapping:
    """``extends: <profile>``: start from that profile and override with this one (nested keys merge)."""
    parent = raw.get("extends")
    if not parent:
        return raw
    if depth > 3:
        raise ConfigurationError(f"Profile {source.name}: 'extends' nests too deeply")
    base_path = profile_dir / f"{parent}.yaml"
    if not base_path.is_file():
        raise ConfigurationError(f"Profile {source.name} extends unknown profile '{parent}'")
    base = yaml.safe_load(base_path.read_text(encoding="utf-8")) or {}
    base = _extend(base, base_path, profile_dir, env, depth + 1)
    return _deep_merge(base, {k: v for k, v in raw.items() if k != "extends"})
