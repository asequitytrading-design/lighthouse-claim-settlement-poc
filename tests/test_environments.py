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

ENVS = sorted(
    p.stem
    for p in (ROOT / "config" / "environments").glob("*.yaml")
    if not p.stem.startswith("_") and not p.stem.endswith(".local")
)


@pytest.fixture
def no_local_files(monkeypatch, tmp_path):
    """Load as CI does: no git-ignored <env>.local.yaml (the developer's own copy is not read)."""
    monkeypatch.setattr(lh_env, "local_path", lambda name: tmp_path / f"{name}.local.yaml")
    return tmp_path


@pytest.mark.parametrize("name", ENVS)
def test_every_environment_file_is_complete(name):
    assert lh_env.load_env(name, with_local=False)["env"] == name


def test_dev_and_local_exist():
    assert {"dev", "local"} <= set(ENVS)


def test_template_is_rejected_until_filled():
    data = yaml.safe_load((ROOT / "config" / "environments" / "_template.yaml").read_text())
    assert any("placeholder" in p for p in lh_env.validate(data, "<name>"))


def test_committed_files_match_the_dev_environment(monkeypatch):
    """The tracked, generated files are dev in its committed form (placeholders for the workspace's
    identifiers): what the client VM gets from the zip. Fails after a local render: run lh_env.py clean."""
    monkeypatch.setattr(lh_env, "read_dotenv_value", lambda key: "")
    dev = lh_env.committed_form("dev")
    assert (ROOT / "config" / "active_env").read_text().strip() == "dev"
    for path, content in lh_env.plan(dev):
        if ".databricks" in path.parts:
            continue
        assert path.read_text(encoding="utf-8") == content, (
            f"{path.relative_to(ROOT)}: run `python scripts/lh_env.py clean`"
        )


def test_workspace_file_round_trips_through_the_loader(tmp_path):
    from lighthouse_poc.platform.workspace_config import load_workspace_config

    local = lh_env.load_env("local")
    target = tmp_path / "workspace.yaml"
    target.write_text(lh_env.render_workspace_yaml(local))
    config = load_workspace_config(target)
    assert config.host == local["workspace"]["host"]
    assert config.model_routes["medium"] == local["models"]["medium"]


def test_bundle_variables_cover_the_variables_the_bundle_reads():
    bundle = yaml.safe_load((ROOT / "databricks.yml").read_text())
    variables = lh_env.bundle_variables(lh_env.load_env("dev", with_local=False))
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
    data = lh_env.load_env("dev", with_local=False)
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
    again = lh_env.patch_notebook(text, lh_env.render_notebook_block(lh_env.load_env("dev", with_local=False)))
    assert again == text and json.dumps(lh_env.load_env("dev", with_local=False)["models"]["small"]) in text


def test_no_workspace_host_in_the_environment_files_and_it_comes_from_the_shell(monkeypatch):
    for name in ENVS:
        assert "https://dbc-" not in (ROOT / "config" / "environments" / f"{name}.yaml").read_text()
    monkeypatch.setenv("DATABRICKS_HOST", "https://example.cloud.databricks.com/")
    assert lh_env.load_env("dev", with_local=False)["workspace"]["host"] == "https://example.cloud.databricks.com"
    monkeypatch.delenv("DATABRICKS_HOST")
    assert lh_env.load_env("dev", with_local=False)["workspace"]["host"] == lh_env.HOST_PLACEHOLDER


def test_app_yaml_has_the_same_environment_as_the_bundle_app(monkeypatch):
    """The UI Deploy button (app.yaml) and `bundle deploy` (resources/lighthouse.yml) must run the same app."""
    monkeypatch.delenv("DATABRICKS_HOST", raising=False)
    dev = lh_env.load_env("dev", with_local=False)
    variables = lh_env.bundle_variables(dev)
    bundle_app = yaml.safe_load((ROOT / "resources" / "lighthouse.yml").read_text())["resources"]["apps"][
        "lighthouse_demo"
    ]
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


# ------------------------------------------------------------------ workspace identifiers stay out of git
def test_the_workspace_identifiers_are_placeholders_in_every_committed_file(monkeypatch):
    dev = lh_env.committed_form("dev")
    for key in lh_env.LOCAL_ONLY:
        assert lh_env.is_placeholder(str(lh_env.get(dev, key))), f"{key} must be a <placeholder> in dev.yaml"
    if not (ROOT / "RELEASE_NOTES.md").exists():  # the client package has no .gitignore
        assert "config/environments/*.local.yaml" in (ROOT / ".gitignore").read_text()


def test_the_local_file_is_merged_over_the_environment(no_local_files):
    (no_local_files / "dev.local.yaml").write_text(
        "workspace:\n  catalog: my_catalog\n  warehouse_id: abc123\nlakebase:\n  project: my-lakebase\n"
    )
    dev = lh_env.load_env("dev")
    assert (dev["workspace"]["catalog"], dev["workspace"]["warehouse_id"], dev["lakebase"]["project"]) == (
        "my_catalog",
        "abc123",
        "my-lakebase",
    )
    assert dev["workspace"]["app_name"] == "lighthouse-demo-dev"  # everything else from dev.yaml
    app = lh_env.render_app_yaml(dev)
    assert '"my_catalog"' in app and '"my-lakebase"' in app


def test_without_the_local_file_the_error_says_where_the_values_go(no_local_files):
    with pytest.raises(lh_env.EnvError, match=r"workspace.catalog.*dev.local.yaml"):
        lh_env.load_env("dev")


def test_clean_writes_placeholders_and_keeps_ignored_outputs(no_local_files, monkeypatch):
    (no_local_files / "dev.local.yaml").write_text(
        "workspace:\n  catalog: my_catalog\n  warehouse_id: abc123\nlakebase:\n  project: my-lakebase\n"
    )
    out = no_local_files / "out"
    monkeypatch.setattr(
        lh_env,
        "plan",
        lambda d: [(out / "app.yaml", lh_env.render_app_yaml(d)), (out / ".databricks" / "x.json", "{}")],
    )
    monkeypatch.setenv("DATABRICKS_HOST", "https://example.cloud.databricks.com")
    lh_env.apply(lh_env.committed_form("dev"), False, tracked_only=True)
    assert not (out / ".databricks").exists()
    text = (out / "app.yaml").read_text()
    assert "my_catalog" not in text and "<catalog>" in text and "example.cloud" not in text


def test_the_operational_store_is_chosen_per_environment_and_never_empty():
    """Q3b with PF7/X-70: lakebase.ops_store picks the job store; no host is passed (found from the project)."""
    d = lh_env.load_env("dev", with_local=False)
    d["lakebase"].pop("ops_store", None)
    assert lh_env.bundle_variables(d)["ops_store"] == "none"
    assert dict(lh_env.app_env(d))["LIGHTHOUSE_OPS_STORE"] == "none"
    d["lakebase"]["ops_store"] = "lakebase"
    assert lh_env.bundle_variables(d)["ops_store"] == "lakebase"
    assert "ops_store_host" not in lh_env.bundle_variables(d)
    assert "LIGHTHOUSE_OPS_PGHOST" not in dict(lh_env.app_env(d))


def test_no_app_setting_is_ever_empty(monkeypatch):
    """X-70: Databricks Apps refuse an empty environment value at `bundle run`; features default to "default"."""
    monkeypatch.delenv("DATABRICKS_HOST", raising=False)
    dev = lh_env.load_env("dev", with_local=False)
    dev["features"] = ""
    pairs = dict(lh_env.app_env(dev))
    assert pairs["LIGHTHOUSE_FEATURES"] == "default"
    assert lh_env.bundle_variables(dev)["features"] == "default"
    assert all(str(v) != "" for v in pairs.values())
    bundle = yaml.safe_load((ROOT / "databricks.yml").read_text())
    assert bundle["variables"]["features"]["default"] == "default"


def test_an_empty_app_setting_is_refused_before_the_deploy(monkeypatch):
    monkeypatch.delenv("DATABRICKS_HOST", raising=False)
    dev = lh_env.load_env("dev", with_local=False)
    dev["workspace"]["platform_prefix"] = ""
    with pytest.raises(lh_env.EnvError, match="LIGHTHOUSE_PLATFORM_PREFIX"):
        lh_env.render_app_yaml(dev)


def test_handover_material_is_never_uploaded_with_the_app():
    """X-70: client zips and the Copilot kit under handover/ are not app code."""
    bundle = yaml.safe_load((ROOT / "databricks.yml").read_text())
    assert "handover/**" in bundle["sync"]["exclude"]


def test_the_setup_notebook_never_writes_an_empty_features_value():
    """X-70 self-review: notebook 08 writes the bundle's variable file; an empty features value fails the deploy."""
    text = (ROOT / "notebooks" / "08_client_setup_standalone.py").read_text()
    assert '"features": "default",' in text
    assert '"features": "",' not in text
