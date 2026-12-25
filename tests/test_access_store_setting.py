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
