"""WorkspaceProbe: the only doctor module that talks to the Databricks SDK (fake client here)."""

import json
from types import SimpleNamespace

import pytest

from lighthouse_poc.platform.doctor.probe import ProbeError, SdkWorkspaceProbe


class PermissionDenied(Exception):
    pass


class NotFound(Exception):
    pass


def _client(**parts):
    return SimpleNamespace(config=SimpleNamespace(host="https://adb-1.azuredatabricks.net/"), **parts)


def _probe(client, http=None):
    return SdkWorkspaceProbe(client, http_get=http or (lambda url: (200, "{}")))


def test_host_is_normalised():
    assert _probe(_client()).host() == "https://adb-1.azuredatabricks.net"


def test_app_exists_true_false_and_denied():
    def get(name):
        if name == "mine":
            return SimpleNamespace(name="mine")
        if name == "locked":
            raise PermissionDenied("permission denied")
        raise NotFound("app does not exist")

    probe = _probe(_client(apps=SimpleNamespace(get=get)))
    assert probe.app_exists("mine") is True
    assert probe.app_exists("free") is False
    with pytest.raises(ProbeError) as error:
        probe.app_exists("locked")
    assert error.value.kind == "denied"


def test_secret_present_never_returns_value():
    secrets = SimpleNamespace(
        list_scopes=lambda: [SimpleNamespace(name="scope-a")],
        list_secrets=lambda scope: [SimpleNamespace(key="gateway-key", value="topsecret-value")],
    )
    probe = _probe(_client(secrets=secrets))
    result = probe.secret_present("scope-a", "gateway-key")
    assert result == (True, True)
    assert "topsecret" not in repr(result)
    assert probe.secret_present("scope-a", "other") == (True, False)
    assert probe.secret_present("nope", "gateway-key") == (False, False)


def test_lakebase_projects_are_short_names():
    postgres = SimpleNamespace(list_projects=lambda: [SimpleNamespace(name="projects/lighthouse-demo")])
    assert _probe(_client(postgres=postgres)).lakebase_projects() == ["lighthouse-demo"]


def test_experiment_and_folder_visibility():
    experiments = SimpleNamespace(
        get_by_name=lambda path: (
            (_ for _ in ()).throw(NotFound("does not exist"))
            if path == "/Shared/none"
            else SimpleNamespace(experiment=path)
        )
    )
    workspace = SimpleNamespace(
        get_status=lambda path: (
            (_ for _ in ()).throw(NotFound("not found")) if path == "/Nowhere" else SimpleNamespace(path=path)
        )
    )
    probe = _probe(_client(experiments=experiments, workspace=workspace))
    assert probe.experiment_exists("/Shared/e") is True
    assert probe.experiment_exists("/Shared/none") is False
    assert probe.folder_exists("/Shared") is True
    assert probe.folder_exists("/Nowhere") is False


def test_gateway_reachable_any_http_answer_counts():
    assert _probe(_client(), http=lambda url: (401, "")).gateway_reachable("https://g.invalid") is True

    def down(url):
        raise OSError("connection refused")

    assert _probe(_client(), http=down).gateway_reachable("https://g.invalid") is False


def test_gateway_routes_parsed_when_listing_is_open():
    body = json.dumps({"data": [{"id": "small"}, {"id": "medium"}]})
    probe = _probe(_client(), http=lambda url: (200, body))
    assert probe.gateway_routes("https://g.invalid/ai") == ["small", "medium"]


def test_gateway_routes_none_when_listing_unavailable():
    assert _probe(_client(), http=lambda url: (401, "")).gateway_routes("https://g.invalid") is None
    assert _probe(_client(), http=lambda url: (200, "not json")).gateway_routes("https://g.invalid") is None
