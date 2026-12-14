"""WorkspaceProbe: the doctor's only door to the workspace (Databricks SDK today, docs/portability.md).

Every method is a cheap read. A secret is only ever checked for existence (``secret_present``
returns two booleans), never read. Failures surface as ``ProbeError`` with a ``kind`` (denied,
missing, limit, other) so a check can turn them into MISSING or UNKNOWN with the right request;
"does not exist" answers are returned as ``False`` where that is the useful result.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Callable, Protocol

from ...exceptions import LighthouseError
from ..access_check import _kind as classify_error

HttpGet = Callable[[str], "tuple[int, str]"]


class ProbeError(LighthouseError):
    """A workspace read failed; ``kind`` is denied | missing | limit | other."""

    def __init__(self, kind: str, what: str):
        super().__init__(f"{what}: {kind}")
        self.kind = kind


class WorkspaceProbe(Protocol):
    def host(self) -> str: ...
    def app_exists(self, name: str) -> bool: ...
    def lakebase_projects(self) -> list[str]: ...
    def experiment_exists(self, path: str) -> bool: ...
    def folder_exists(self, path: str) -> bool: ...
    def secret_present(self, scope: str, key: str) -> tuple[bool, bool]: ...
    def gateway_reachable(self, base_url: str) -> bool: ...
    def gateway_routes(self, base_url: str) -> list[str] | None: ...
    def serving_endpoints(self) -> list[str]: ...


def default_http_get(url: str, timeout: float = 10.0) -> tuple[int, str]:
    """GET without credentials: (status, body). Any HTTP answer, even 401, means the host is up."""
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("only http(s) URLs are probed")
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:      # noqa: S310 (scheme checked above)
            return response.status, response.read(100_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""


class SdkWorkspaceProbe:
    def __init__(self, client: Any, http_get: HttpGet = default_http_get):
        self._w = client
        self._http_get = http_get

    def host(self) -> str:
        return str(self._w.config.host).rstrip("/")

    def app_exists(self, name: str) -> bool:
        return self._exists(lambda: self._w.apps.get(name), f"app {name}")

    def lakebase_projects(self) -> list[str]:
        return [p.name.rsplit("/", 1)[-1] for p in self._read(lambda: list(self._w.postgres.list_projects()),
                                                              "lakebase projects")]

    def experiment_exists(self, path: str) -> bool:
        return self._exists(lambda: self._w.experiments.get_by_name(path), f"experiment {path}")

    def folder_exists(self, path: str) -> bool:
        return self._exists(lambda: self._w.workspace.get_status(path), f"folder {path}")

    def secret_present(self, scope: str, key: str) -> tuple[bool, bool]:
        """(scope exists, key exists in it). Only key names are listed; values are never read."""
        scopes = self._read(lambda: [s.name for s in self._w.secrets.list_scopes()], "secret scopes")
        if scope not in scopes:
            return False, False
        keys = self._read(lambda: [s.key for s in self._w.secrets.list_secrets(scope)], f"secret scope {scope}")
        return True, key in keys

    def gateway_reachable(self, base_url: str) -> bool:
        try:
            self._http_get(base_url)
        except (OSError, ValueError):
            return False
        return True

    def gateway_routes(self, base_url: str) -> list[str] | None:
        """Route names when the gateway lists them without credentials, else None (not verifiable)."""
        try:
            status, body = self._http_get(base_url.rstrip("/") + "/models")
            if status != 200:
                return None
            return [str(item["id"]) for item in json.loads(body)["data"]]
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def serving_endpoints(self) -> list[str]:
        """Names of the serving endpoints visible to the caller (direct model calls, ADR-027)."""
        return [str(e.name) for e in self._read(lambda: list(self._w.serving_endpoints.list()), "serving endpoints")]

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _read(call: Callable[[], Any], what: str) -> Any:
        try:
            return call()
        except Exception as exc:
            raise ProbeError(classify_error(exc), what) from exc

    def _exists(self, call: Callable[[], Any], what: str) -> bool:
        try:
            self._read(call, what)
        except ProbeError as error:
            if error.kind == "missing":
                return False
            raise
        return True
