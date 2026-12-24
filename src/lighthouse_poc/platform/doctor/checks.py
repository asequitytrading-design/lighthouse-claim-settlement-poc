"""Environment checks: ``config/workspace.yaml`` against the workspace the doctor runs in.

Each check compares one kind of value (host, app, Lakebase, experiment, secret, gateway) and
returns findings that say what is in the file (with ``file:line``), what the workspace shows, and
what to replace. A value still holding the shipped ``<placeholder>`` is always a difference, even
when the workspace cannot be reached. Capabilities (can I create schemas, is Vector Search on?) are
the access check's job, not repeated here. Checks do not catch errors: the runner turns a failing
check into a finding and logs it.
"""

from __future__ import annotations

from typing import Protocol

from ..workspace_config import WorkspaceConfig
from .findings import MISSING, OK, UNKNOWN, DoctorFinding
from .probe import ProbeError, WorkspaceProbe

CONFIG_FILE = "config/workspace.yaml"


class Check(Protocol):
    item: str

    def run(self, config: WorkspaceConfig, probe: WorkspaceProbe, found: dict[str, str]) -> list[DoctorFinding]: ...
    def failed(self, config: WorkspaceConfig, error: Exception) -> DoctorFinding: ...


def finding(
    config: WorkspaceConfig,
    key: str,
    item: str,
    status: str,
    value: str,
    found_text: str = "",
    replace_with: str = "",
    ask: str = "",
) -> DoctorFinding:
    return DoctorFinding(
        item=item,
        file=CONFIG_FILE,
        line=config.field_lines.get(key),
        value_in_file=value,
        found_in_workspace=found_text,
        replace_with=replace_with,
        status=status,
        ask=ask,
    )


class _Check:
    item = ""
    attr = ""  # WorkspaceConfig attribute (also the key in field_lines)
    denied_ask = ""

    def run(self, config, probe, found):  # pragma: no cover (interface)
        raise NotImplementedError

    def failed(self, config: WorkspaceConfig, error: Exception) -> DoctorFinding:
        value = getattr(config, self.attr, "")
        if config.is_placeholder(value):  # a placeholder is a difference whatever the probe says
            return self.placeholder(config)
        if isinstance(error, ProbeError) and error.kind == "denied":
            return finding(config, self.attr, self.item, MISSING, value, "not readable (denied)", ask=self.denied_ask)
        return finding(config, self.attr, self.item, UNKNOWN, value, f"could not check ({type(error).__name__})")

    def placeholder(self, config: WorkspaceConfig, replace_with: str = "", note: str = "") -> DoctorFinding:
        return finding(
            config,
            self.attr,
            self.item,
            MISSING,
            getattr(config, self.attr),
            note or "value is still the shipped placeholder",
            replace_with or "your workspace's value",
        )


class HostCheck(_Check):
    item, attr = "workspace host", "host"
    denied_ask = "Allow the setup user to sign in to the workspace"

    def run(self, config, probe, found):
        actual = probe.host()
        found["host"] = actual
        if config.is_placeholder(config.host):
            return [self.placeholder(config, actual)]
        if config.host.rstrip("/").lower() != actual.lower():
            return [finding(config, "host", self.item, MISSING, config.host, f"you are signed in to {actual}", actual)]
        return [finding(config, "host", self.item, OK, config.host, "matches the signed-in workspace")]


class AppCheck(_Check):
    item, attr = "databricks app", "app_name"
    denied_ask = "Allow the setup user to read Databricks Apps (and create one)"

    def run(self, config, probe, found):
        if config.is_placeholder(config.app_name):
            return [self.placeholder(config, "a free app name, e.g. lighthouse-demo-<you>")]
        exists = probe.app_exists(config.app_name)
        note = "app exists" if exists else "name is free; the bundle deploy creates the app"
        return [finding(config, "app_name", self.item, OK, config.app_name, note)]


class LakebaseCheck(_Check):
    item, attr = "lakebase project", "lakebase_project"
    denied_ask = "Enable Lakebase and allow the setup user to list and create projects"

    def run(self, config, probe, found):
        projects = probe.lakebase_projects()
        if len(projects) == 1:
            found["lakebase_project"] = projects[0]
        if config.is_placeholder(config.lakebase_project):
            return [self.placeholder(config, projects[0] if len(projects) == 1 else "an existing project name")]
        if config.lakebase_project in projects:
            return [finding(config, self.attr, self.item, OK, config.lakebase_project, "project exists")]
        return [
            finding(
                config,
                self.attr,
                self.item,
                UNKNOWN,
                config.lakebase_project,
                "project not found; the setup creates it",
                ask=f"If creation fails: create Lakebase project '{config.lakebase_project}' and grant CAN MANAGE",
            )
        ]


class ConversationStoreCheck(_Check):
    """Where this app keeps conversations (PF7): Lakebase found, or why not. Reads the app's own settings
    (``LIGHTHOUSE_SESSION_STORE`` and the Lakebase host settings); finding the host may ask the workspace for the
    project's endpoint, as the app does at start. With Lakebase it connects read-only to name the step that fails
    (X-103); it creates nothing and never reads a conversation. Only the app's own Doctor
    run adds it (``app_checks``): in a notebook or a terminal the app's settings are not there to read."""

    item, attr = "conversation store", "lakebase_project"
    denied_ask = "Allow the app to read the Lakebase project's endpoints"

    def __init__(self, env=None, resolve=None, diagnose=None):
        import os

        self._env = os.environ if env is None else env
        self._resolve = resolve
        self._diagnose = diagnose

    def run(self, config, probe, found):
        from ...exceptions import ConfigurationError
        from ...sessions.postgres import lakebase_target

        wanted = (self._env.get("LIGHTHOUSE_SESSION_STORE") or "sqlite").lower()
        if wanted == "sqlite":
            return [
                finding(
                    config,
                    self.attr,
                    self.item,
                    UNKNOWN,
                    "sqlite",
                    "conversations are kept on the app's own disk and are lost when the app restarts",
                    ask="Set lakebase.session_store: lakebase in config/environments/<env>.yaml and deploy again",
                )
            ]
        if wanted != "lakebase":
            return [finding(config, self.attr, self.item, OK, wanted, f"{wanted} (set by LIGHTHOUSE_SESSION_STORE)")]
        try:
            target = lakebase_target(self._env, self._resolve)
        except ConfigurationError as exc:
            return [
                finding(
                    config,
                    self.attr,
                    self.item,
                    MISSING,
                    "lakebase",
                    f"Lakebase not found, so the app keeps conversations in SQLite: {exc}",
                    ask="Name the Lakebase project (lakebase.project) and let the app read its endpoints",
                )
            ]
        from ...sessions.lakebase_probe import diagnose

        try:
            database, failed = (self._diagnose or diagnose)(self._env)
        except ConfigurationError as exc:
            database, failed = target.database, exc
        if failed:
            return [
                finding(
                    config,
                    self.attr,
                    self.item,
                    MISSING,
                    "lakebase",
                    f"database {database}: {failed}",
                    ask="Fix the named Lakebase step, then restart the app",
                )
            ]
        # the Doctor's own connection succeeded; the running app may still hold an earlier fallback
        return [
            finding(
                config,
                self.attr,
                self.item,
                OK,
                "lakebase",
                f"Lakebase host found from {target.host_from}, database {database} reached; whether the app "
                "connected at start: /api/health/deep, conversation_store (in_use, fallback, step, reason)",
            )
        ]


class ExperimentCheck(_Check):
    item, attr = "mlflow experiment", "experiment"
    denied_ask = "Grant CAN MANAGE on the workspace folder that should hold the experiment"

    def run(self, config, probe, found):
        path = config.experiment
        if config.is_placeholder(path):
            return [self.placeholder(config, "/Shared/<experiment-name> or a folder you own")]
        if probe.experiment_exists(path):
            return [finding(config, self.attr, self.item, OK, path, "experiment exists")]
        parent = path.rsplit("/", 1)[0] or "/"
        if probe.folder_exists(parent):
            return [
                finding(
                    config,
                    self.attr,
                    self.item,
                    UNKNOWN,
                    path,
                    f"will be created in {parent}",
                    ask=f"If creation fails: grant CAN MANAGE on {parent}",
                )
            ]
        return [
            finding(
                config,
                self.attr,
                self.item,
                MISSING,
                path,
                f"folder {parent} not found or not visible",
                "a folder you own",
                f"Grant CAN MANAGE on workspace folder {parent}, or name a folder you own",
            )
        ]


class SecretCheck(_Check):
    item, attr = "secret", "secret_scope"
    denied_ask = "Allow the setup user to list secret scopes (names only)"

    def run(self, config, probe, found):
        if config.is_not_used(config.secret_scope) or config.is_not_used(config.secret_key):
            return [
                finding(
                    config,
                    self.attr,
                    self.item,
                    OK,
                    config.secret_scope,
                    "not used: models are called with the workspace identity, no gateway key (ADR-027)",
                )
            ]
        if config.is_placeholder(config.secret_scope) or config.is_placeholder(config.secret_key):
            return [self.placeholder(config, "the scope and key that hold the gateway key")]
        scope_exists, key_exists = probe.secret_present(config.secret_scope, config.secret_key)
        if not scope_exists:
            return [
                finding(
                    config,
                    self.attr,
                    self.item,
                    MISSING,
                    config.secret_scope,
                    f"secret scope {config.secret_scope} not found",
                    "the scope that holds the gateway key",
                    f"Create secret scope '{config.secret_scope}' with key '{config.secret_key}' "
                    "(the administrator sets the value), or tell us the existing scope and key",
                )
            ]
        if not key_exists:
            return [
                finding(
                    config,
                    "secret_key",
                    self.item,
                    MISSING,
                    config.secret_key,
                    f"key {config.secret_key} not found in scope {config.secret_scope}",
                    "the key that holds the gateway key",
                    f"Add key '{config.secret_key}' to secret scope '{config.secret_scope}', or tell us its key",
                )
            ]
        return [
            finding(
                config,
                self.attr,
                self.item,
                OK,
                config.secret_scope,
                f"scope and key {config.secret_key} exist (value not read)",
            )
        ]


class GatewayCheck(_Check):
    item, attr = "gateway base URL", "gateway_base_url"
    denied_ask = "Allow outbound access to the gateway from this machine"

    def run(self, config, probe, found):
        url = config.gateway_base_url
        if config.is_not_used(url):
            return self._serving_endpoints(config, probe, url)
        if config.is_placeholder(url):
            return [self.placeholder(config, "the gateway URL reachable from this workspace")]
        if not probe.gateway_reachable(url):
            return [
                finding(
                    config,
                    self.attr,
                    self.item,
                    MISSING,
                    url,
                    "no answer from the gateway",
                    ask=f"Make the gateway {url} reachable from this machine and the workspace "
                    "(network allow-list or tunnel), or give us the URL to use",
                )
            ]
        results = [finding(config, self.attr, self.item, OK, url, "gateway answers")]
        routes = probe.gateway_routes(url)
        for logical, route in config.model_routes.items():
            if config.is_placeholder(route):
                continue  # reported by PlaceholderCheck
            key = f"model_routes.{logical}"
            if routes is None:
                results.append(
                    finding(
                        config,
                        key,
                        "model route",
                        UNKNOWN,
                        route,
                        f"{logical}: the gateway lists no routes without credentials; verified by the first call",
                        ask="If a call fails: confirm the route name for this logical model",
                    )
                )
            elif route in routes:
                results.append(finding(config, key, "model route", OK, route, f"{logical}: route is listed"))
            else:
                results.append(
                    finding(
                        config,
                        key,
                        "model route",
                        MISSING,
                        route,
                        f"{logical}: route not in the gateway's list",
                        ", ".join(routes[:5]),
                        f"Add a route for {logical} to the gateway, or tell us its route name",
                    )
                )
        return results

    def _serving_endpoints(self, config, probe, url):
        """No gateway (ADR-027): each filled model route must be a serving endpoint the caller can see."""
        results = [
            finding(
                config,
                self.attr,
                self.item,
                OK,
                url,
                "not used: models are called at serving endpoints, no gateway (ADR-027)",
            )
        ]
        try:
            names = probe.serving_endpoints()
        except (ProbeError, AttributeError) as error:
            reason = error.kind if isinstance(error, ProbeError) else "not supported by this probe"
            return results + [
                finding(
                    config,
                    "model_routes",
                    "serving endpoints",
                    UNKNOWN,
                    "",
                    f"could not list serving endpoints ({reason}); verified by the first call",
                    ask="Allow the setup user to see serving endpoints (Serving > endpoints)",
                )
            ]
        for logical, route in config.model_routes.items():
            if config.is_placeholder(route):
                continue  # reported by PlaceholderCheck
            key = f"model_routes.{logical}"
            if route in names:
                results.append(finding(config, key, "model route", OK, route, f"{logical}: serving endpoint exists"))
            else:
                results.append(
                    finding(
                        config,
                        key,
                        "model route",
                        MISSING,
                        route,
                        f"{logical}: no serving endpoint of that name",
                        ", ".join(sorted(names)[:5]),
                        f"Enable the endpoint for {logical} (Serving > endpoints), or tell us its name; "
                        "the app's service principal gets CAN_QUERY on it through the bundle",
                    )
                )
        return results


class PlaceholderCheck(_Check):
    """Values no probe can verify but that must still be filled in; also fills the gaps when the
    workspace cannot be reached."""

    item = "workspace value"

    def run(self, config, probe, found):
        results = []
        for attr, label in (("lakebase_branch", "lakebase branch"), ("lakebase_database", "lakebase database")):
            if config.is_placeholder(getattr(config, attr)):
                results.append(
                    finding(
                        config,
                        attr,
                        label,
                        MISSING,
                        getattr(config, attr),
                        "value is still the shipped placeholder",
                        "your workspace's value",
                    )
                )
        for logical, route in config.model_routes.items():
            if config.is_placeholder(route):
                results.append(
                    finding(
                        config,
                        f"model_routes.{logical}",
                        "model route",
                        MISSING,
                        route,
                        f"{logical}: value is still the shipped placeholder",
                        "the route for this model",
                    )
                )
        for service, implementation in config.services.items():
            if config.is_placeholder(implementation) and not config.is_not_used(implementation):
                results.append(
                    finding(
                        config,
                        f"services.{service}",
                        f"service {service}",
                        MISSING,
                        implementation,
                        "value is still the shipped placeholder",
                        "the implementation this workspace runs",
                    )
                )
        return results

    def failed(self, config, error):  # never touches the workspace
        return finding(config, "host", self.item, UNKNOWN, "", f"could not check ({type(error).__name__})")


class ModelRegisterCheck(_Check):
    """The models the profile uses by default must be allowed by the register (MM8, MG-D2). ``off`` checks nothing; in
    ``warn`` and ``enforce`` a default app, judge or embeddings model that is not allowed is MISSING, because ``enforce``
    would stop the app's own calls. Reads the app's own live profile, so it belongs to the app's Doctor run only."""

    item, attr = "model register", "model_register"

    def __init__(self, profile):
        self._profile = profile

    def run(self, config, probe, found):
        from ..model_register import CANNOT_TELL, OFF, ModelPolicy

        mode = self._profile.model_register.mode
        if mode == OFF:
            return [
                finding(
                    config,
                    self.attr,
                    self.item,
                    OK,
                    "off",
                    "the register is not checked; the platform uses every model it has",
                )
            ]
        policy = ModelPolicy(self._profile)
        platform = self._profile.platform
        uses = [
            ("default app model", self._profile.default_app_model, "app"),
            ("default judge model", self._profile.default_judge_model, "judge"),
        ]
        if platform is not None and getattr(platform, "embedding_model", None):
            uses.append(("embeddings model", platform.embedding_model, "embedding"))
        results = []
        for label, key, role in uses:
            verdict = policy.verdict(key, role)
            if verdict.allowed:
                results.append(
                    finding(config, self.attr, f"{self.item}: {label}", OK, mode, f"{key} is allowed as {role}")
                )
            else:
                status = UNKNOWN if verdict.state == CANNOT_TELL else MISSING
                results.append(
                    finding(
                        config,
                        self.attr,
                        f"{self.item}: {label}",
                        status,
                        mode,
                        f"{key} is not allowed as {role}: {verdict.reason}",
                        ask="Have the model council allow it in Model Management, Register, or choose another default",
                    )
                )
        return results

    def failed(self, config, error):  # reads the app's own state only
        return finding(config, self.attr, self.item, UNKNOWN, "", f"could not check ({type(error).__name__})")


def app_checks(profile=None) -> list[Check]:
    """Checks that only mean something inside the running app (its own settings and live profile)."""
    return [ConversationStoreCheck(), *([ModelRegisterCheck(profile)] if profile is not None else [])]


def default_checks() -> list[Check]:
    return [
        HostCheck(),
        AppCheck(),
        LakebaseCheck(),
        ExperimentCheck(),
        SecretCheck(),
        GatewayCheck(),
        PlaceholderCheck(),
    ]
