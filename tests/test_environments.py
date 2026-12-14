"""config/environments/<env>.yaml -> generated files (scripts/lh_env.py)."""
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("lh_env", ROOT / "scripts" / "lh_env.py")
lh_env = importlib.util.module_from_spec(spec)
sys.modules["lh_env"] = lh_env
spec.loader.exec_module(lh_env)

ENVS = sorted(p.stem for p in (ROOT / "config" / "environments").glob("*.yaml") if not p.stem.startswith("_"))


@pytest.mark.parametrize("name", ENVS)
def test_every_environment_file_is_complete(name):
    assert lh_env.load_env(name)["env"] == name


def test_dev_and_local_exist():
    assert {"dev", "local"} <= set(ENVS)


def test_template_is_rejected_until_filled():
    data = yaml.safe_load((ROOT / "config" / "environments" / "_template.yaml").read_text())
    assert any("placeholder" in p for p in lh_env.validate(data, "<name>"))


def test_committed_files_match_the_dev_environment(monkeypatch):
    """The tracked, generated files are dev: what the client VM gets from the zip."""
    monkeypatch.delenv("DATABRICKS_HOST", raising=False)
    monkeypatch.setattr(lh_env, "read_dotenv_value", lambda key: "")
    dev = lh_env.load_env("dev")
    assert (ROOT / "config" / "active_env").read_text().strip() == "dev"
    for path, content in lh_env.plan(dev):
        if ".databricks" in path.parts:
            continue
        assert path.read_text(encoding="utf-8") == content, f"{path.relative_to(ROOT)}: run lh_env.py --env dev render"


def test_workspace_file_round_trips_through_the_loader(tmp_path):
    from lighthouse_poc.platform.workspace_config import load_workspace_config
    local = lh_env.load_env("local")
    target = tmp_path / "workspace.yaml"
    target.write_text(lh_env.render_workspace_yaml(local))
    config = load_workspace_config(target)
    assert config.host == local["workspace"]["host"]
    assert config.model_routes["claims-medium"] == local["models"]["medium"]


def test_bundle_variables_cover_the_variables_the_bundle_reads():
    bundle = yaml.safe_load((ROOT / "databricks.yml").read_text())
    variables = lh_env.bundle_variables(lh_env.load_env("dev"))
    assert set(variables) <= set(bundle["variables"])


def test_docker_environment_never_touches_tracked_files(monkeypatch):
    # the docker environment needs a host to render .env; only the paths matter here (CI has no host)
    monkeypatch.setenv("DATABRICKS_HOST", "https://example.cloud.databricks.com")
    paths = {p.relative_to(ROOT).as_posix() for p, _ in lh_env.plan(lh_env.load_env("local"))}
    assert paths == {".lighthouse/workspace.local.yaml", ".env"}


def test_token_never_comes_from_an_environment_file():
    for name in ENVS:
        assert "dapi" not in (ROOT / "config" / "environments" / f"{name}.yaml").read_text()


def test_unknown_values_are_reported():
    data = lh_env.load_env("dev")
    data["platform"]["gateway_usage_source"] = "kong"
    assert any("gateway_usage_source" in p for p in lh_env.validate(data, "dev"))


def test_migration_view_follows_the_usage_source_switch(monkeypatch):
    import importlib
    monkeypatch.setenv("LIGHTHOUSE_GATEWAY_USAGE_SOURCE", "none")
    mod = importlib.import_module("lighthouse_poc.platform.alembic.versions.0001_platform_baseline")
    mod = importlib.reload(mod)
    assert not mod.GATEWAY_USAGE_FROM_SYSTEM_TABLE
    monkeypatch.setenv("LIGHTHOUSE_GATEWAY_USAGE_SOURCE", "system_table")
    assert importlib.reload(mod).GATEWAY_USAGE_FROM_SYSTEM_TABLE


def test_notebook_block_is_between_markers_and_idempotent(monkeypatch):
    monkeypatch.delenv("DATABRICKS_HOST", raising=False)
    text = (ROOT / "notebooks" / "08_client_setup_standalone.py").read_text()
    again = lh_env.patch_notebook(text, lh_env.render_notebook_block(lh_env.load_env("dev")))
    assert again == text and json.dumps(lh_env.load_env("dev")["models"]["small"]) in text


def test_no_workspace_host_in_the_environment_files_and_it_comes_from_the_shell(monkeypatch):
    for name in ENVS:
        assert "https://dbc-" not in (ROOT / "config" / "environments" / f"{name}.yaml").read_text()
    monkeypatch.setenv("DATABRICKS_HOST", "https://example.cloud.databricks.com/")
    assert lh_env.load_env("dev")["workspace"]["host"] == "https://example.cloud.databricks.com"
    monkeypatch.delenv("DATABRICKS_HOST")
    assert lh_env.load_env("dev")["workspace"]["host"] == lh_env.HOST_PLACEHOLDER


def test_app_yaml_has_the_same_environment_as_the_bundle_app(monkeypatch):
    """The UI Deploy button (app.yaml) and `bundle deploy` (resources/lighthouse.yml) must run the same app."""
    monkeypatch.delenv("DATABRICKS_HOST", raising=False)
    dev = lh_env.load_env("dev")
    variables = lh_env.bundle_variables(dev)
    bundle_app = yaml.safe_load((ROOT / "resources" / "lighthouse.yml").read_text())["resources"]["apps"]["lighthouse_demo"]
    app_yaml = yaml.safe_load((ROOT / "app.yaml").read_text())
    assert app_yaml["command"] == bundle_app["config"]["command"]
    resolved = {}
    for item in bundle_app["config"]["env"]:
        if "value_from" in item:
            resolved[item["name"]] = ("from", item["value_from"])
            continue
        value = str(item["value"])
        value = re.sub(r"\$\{var\.(\w+)\}", lambda m: variables[m.group(1)], value)
        value = value.replace("${bundle.target}", dev["workspace"]["bundle_target"])
        resolved[item["name"]] = value
    actual = {i["name"]: ("from", i["valueFrom"]) if "valueFrom" in i else i["value"] for i in app_yaml["env"]}
    assert actual == resolved
