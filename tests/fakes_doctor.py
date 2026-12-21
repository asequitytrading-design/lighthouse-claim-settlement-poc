"""Test doubles for the doctor: an in-memory WorkspaceProbe and a workspace.yaml writer."""

from pathlib import Path

HOST = "https://adb-1.azuredatabricks.net"

WORKSPACE_YAML = """\
host: {host}
app_name: my-app
lakebase:
  project: my-project
  branch: main
  database: my-db
experiment: /Shared/my-experiment
secrets:
  scope: my-scope
  key: my-key
gateway:
  base_url: https://gateway.invalid/ai
model_routes:
  small: route-small
  medium: route-medium
services:
  vector_index: vector_search
"""


def write_workspace(directory: Path, **replacements: str) -> Path:
    text = WORKSPACE_YAML.format(host=replacements.pop("host", HOST))
    for old, new in replacements.items():
        text = text.replace(old, new)
    path = directory / "workspace.yaml"
    path.write_text(text, encoding="utf-8")
    return path


class FakeWorkspaceProbe:
    """Settable answers; ``errors`` maps a method name to an exception it raises."""

    def __init__(
        self,
        host=HOST,
        apps=("my-app",),
        projects=("my-project",),
        experiments=("/Shared/my-experiment",),
        folders=("/Shared",),
        secrets=None,
        reachable=True,
        routes=("route-small", "route-medium"),
        errors=None,
        endpoints=("databricks-gpt-oss-20b",),
    ):
        self._host, self.apps, self.projects = host, set(apps), list(projects)
        self.endpoints = list(endpoints)
        self.experiments, self.folders = set(experiments), set(folders)
        self.secrets = {"my-scope": ["my-key"]} if secrets is None else secrets
        self.reachable, self.routes, self.errors = reachable, routes, errors or {}

    def _maybe(self, method: str) -> None:
        if method in self.errors:
            raise self.errors[method]

    def host(self):
        self._maybe("host")
        return self._host

    def app_exists(self, name):
        self._maybe("app_exists")
        return name in self.apps

    def lakebase_projects(self):
        self._maybe("lakebase_projects")
        return list(self.projects)

    def experiment_exists(self, path):
        self._maybe("experiment_exists")
        return path in self.experiments

    def folder_exists(self, path):
        self._maybe("folder_exists")
        return path in self.folders

    def secret_present(self, scope, key):
        self._maybe("secret_present")
        return scope in self.secrets, key in self.secrets.get(scope, [])

    def gateway_reachable(self, base_url):
        self._maybe("gateway_reachable")
        return self.reachable

    def gateway_routes(self, base_url):
        self._maybe("gateway_routes")
        return None if self.routes is None else list(self.routes)

    def serving_endpoints(self):
        self._maybe("serving_endpoints")
        return list(self.endpoints)
