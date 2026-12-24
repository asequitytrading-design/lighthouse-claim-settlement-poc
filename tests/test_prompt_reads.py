"""X-111: a prompt list costs few registry calls, a change reloads only its prompt, the last list is shown while it
is read again."""

from __future__ import annotations

import collections
import logging
import threading
import time

import mlflow
import pytest
from mlflow.entities.model_registry.prompt_version import PromptVersion

from lighthouse_poc.config import load_profile
from lighthouse_poc.prompt_registry import MLflowPromptRegistry
from lighthouse_poc.prompt_service import PromptRegistryService

LOG = logging.getLogger("test.prompt_reads")


class Client:
    """Counts every registry call; ``search_aliases`` / ``tags`` say what a search fills in."""

    def __init__(self, names, versions=3, alias_map=True, tags=True):
        self.calls: collections.Counter = collections.Counter()
        self.names, self.count, self.has_map, self.tags = names, versions, alias_map, tags
        self.published = {name: "2" for name in names}

    def _version(self, name, number, aliases=()):
        return PromptVersion(
            name=name,
            version=number,
            template="hi {{ a }}",
            tags={"t": "1"} if self.tags else {},
            aliases=list(aliases),
        )

    def search_prompts(self, **_):
        self.calls["search_prompts"] += 1
        return [type("P", (), {"name": n})() for n in self.names]

    def search_prompt_versions(self, name, page_token=None):
        self.calls[f"search:{name}"] += 1
        return [self._version(name, n) for n in range(1, self.count + 1)]

    def _get_registry_client(self):
        client = self

        class Registered:
            def get_registered_model(self, name):
                client.calls[f"aliases:{name}"] += 1
                if not client.has_map:
                    raise RuntimeError("not supported")
                return type("M", (), {"aliases": {"champion": client.published[name]}})()

        return Registered()

    def get_prompt_version(self, name, number):
        self.calls[f"get:{name}"] += 1
        return self._version(name, number, ["champion"] if str(number) == self.published[name] else [])


def _service(client, monkeypatch, ttl=300.0):
    monkeypatch.setattr(mlflow, "MlflowClient", lambda *a, **k: client)
    registry = MLflowPromptRegistry(LOG)
    registry.load_alias = lambda name, alias: pytest.fail("the list already says which version is published")
    profile = load_profile("local", env={})
    return PromptRegistryService(profile, LOG, registry=registry, client=client, ttl=ttl)


def _names(service):
    return [service.profile.prompt_name, "second", "third"]


def _total(client):
    return sum(client.calls.values())


def test_a_list_costs_one_search_and_one_alias_read_per_prompt(monkeypatch):
    profile = load_profile("local", env={})
    client = Client([profile.prompt_name, "second", "third"])
    service = _service(client, monkeypatch)
    listed = service.list_prompts()
    assert [p["published_version"] for p in listed] == ["2"] * 3 and [p["versions"] for p in listed] == [3] * 3
    assert _total(client) == 1 + 2 * 3  # nine versions, and no call for any of them


@pytest.mark.parametrize("kwargs", [{"alias_map": False}, {"tags": False}])
def test_what_a_search_lacks_is_still_read_version_by_version(monkeypatch, kwargs):
    profile = load_profile("local", env={})
    client = Client([profile.prompt_name], **kwargs)
    listed = _service(client, monkeypatch).list_prompts()
    assert listed[0]["published_version"] == "2" and client.calls[f"get:{profile.prompt_name}"] == 3


def test_a_change_reloads_only_its_prompt_and_is_shown_at_once(monkeypatch):
    profile = load_profile("local", env={})
    client = Client([profile.prompt_name, "second"])
    service = _service(client, monkeypatch)
    service.list_prompts()
    client.calls.clear()
    client.published["second"] = "3"
    service.invalidate("second")
    listed = {p["name"]: p["published_version"] for p in service.list_prompts()}
    assert listed["second"] == "3"
    assert client.calls["search:second"] == 1 and client.calls[f"search:{profile.prompt_name}"] == 0


def test_an_old_list_is_shown_while_it_is_read_again(monkeypatch):
    profile = load_profile("local", env={})
    client = Client([profile.prompt_name])
    service = _service(client, monkeypatch, ttl=0.0)
    service.list_prompts()
    release, search = threading.Event(), client.search_prompts

    def slow(**kwargs):
        release.wait(5)
        client.published[profile.prompt_name] = "3"
        return search(**kwargs)

    client.search_prompts = slow
    started = time.monotonic()
    assert service.list_prompts()[0]["published_version"] == "2" and time.monotonic() - started < 1
    release.set()
    for _ in range(100):
        if not service._refreshing:
            break
        time.sleep(0.02)
    assert service._cache["prompts"][1][0]["published_version"] == "3"


def test_a_read_that_started_before_a_change_is_not_kept(monkeypatch):
    profile = load_profile("local", env={})
    name = profile.prompt_name
    client = Client([name])
    service = _service(client, monkeypatch)
    search = client.search_prompt_versions

    def changed_meanwhile(prompt, page_token=None):
        found = search(prompt, page_token)
        service.invalidate(prompt)  # a publish lands while this read is still running
        return found

    client.search_prompt_versions = changed_meanwhile
    service.versions(name)
    client.search_prompt_versions, client.published[name] = search, "3"
    assert "champion" in next(v for v in service.versions(name) if v["version"] == "3")["aliases"]
