"""PF8: ``access.store`` says where people, bindings, sessions and the audit live; a wrong value or a missing operational
store is a configuration error that names the setting."""

import logging
from dataclasses import replace

import pytest

from lighthouse_poc.access.runtime import AccessRuntime
from lighthouse_poc.config import load_profile
from lighthouse_poc.exceptions import ConfigurationError

LOG = logging.getLogger("test_access_store_setting")


def test_the_store_defaults_to_the_platform_and_follows_the_environment(monkeypatch):
    monkeypatch.delenv("LIGHTHOUSE_ACCESS_STORE", raising=False)
    assert load_profile("local-postgres").access.store == "platform"
    assert load_profile("databricks").access.store == "platform"
    monkeypatch.setenv("LIGHTHOUSE_ACCESS_STORE", "ops")
    assert load_profile("local-postgres").access.store == "ops"


def test_an_unknown_store_is_refused_by_name(monkeypatch):
    monkeypatch.setenv("LIGHTHOUSE_ACCESS_STORE", "warehouse")
    with pytest.raises(ConfigurationError, match="access.store"):
        load_profile("local-postgres")


def test_ops_without_an_operational_store_says_what_to_set(monkeypatch):
    monkeypatch.setenv("LIGHTHOUSE_ACCESS_STORE", "ops")
    monkeypatch.setenv("LIGHTHOUSE_OPS_STORE", "none")
    profile = load_profile("local-postgres")
    assert profile.ops_store.kind == "none"
    with pytest.raises(ConfigurationError, match="ops_store.kind"):
        AccessRuntime.build(replace(profile), lambda: (lambda sql: [], lambda sql: None), LOG)


def test_the_access_runtime_on_the_operational_store_builds_inside_once_per_profile():
    """A job builds its access runtime inside ``once_per_profile`` (``dataset_jobs.access_admin``), which holds one
    non-reentrant lock: building the operational store's engine must not take it again (the job hung, found by running
    a people file as a background job)."""
    import threading
    from lighthouse_poc.platform.ops_jobs import once_per_profile

    profile = replace(
        load_profile("local-postgres"), access=replace(load_profile("local-postgres").access, store="ops")
    )
    profile = replace(
        profile, ops_store=replace(profile.ops_store, kind="postgres", url="postgresql+psycopg://u:p@127.0.0.1:1/x")
    )
    result: list = []

    def build():
        sql = (lambda q: [], lambda q: None)
        result.append(
            once_per_profile(profile, "test_access_runtime", lambda: AccessRuntime.build(profile, lambda: sql, LOG))
        )

    worker = threading.Thread(target=build, daemon=True)
    worker.start()
    worker.join(timeout=30)  # only ends a broken run
    assert not worker.is_alive(), "building the access runtime inside once_per_profile hung on its lock"
    assert result and result[0].store is not None


def test_an_unreachable_operational_store_is_a_typed_error_with_its_own_notice():
    """Nothing listens on the port: no database needed. The notice must say that sign-in is down, not blame the
    conversation storage (both errors name psycopg), and a missing table must stay a 'setup behind' notice."""
    from lighthouse_poc.api.errors import CATALOG
    from lighthouse_poc.config import OpsStoreConfig
    from lighthouse_poc.platform.access_sql import AccessStoreUnavailable, ops_access_sql

    profile = load_profile("local-postgres")
    profile = replace(profile, ops_store=OpsStoreConfig(kind="postgres", url="postgresql+psycopg://u:p@127.0.0.1:1/x"))
    query, execute = ops_access_sql(profile, LOG)
    for call in (lambda: query("SELECT 1"), lambda: execute("UPDATE t SET a = 1")):
        with pytest.raises(AccessStoreUnavailable) as raised:
            call()
        notice = CATALOG.classify(raised.value)
        assert (notice.code, notice.status) == ("access_store_unavailable", 503)
        assert "Sign-in" in notice.title and "conversation" not in notice.message
