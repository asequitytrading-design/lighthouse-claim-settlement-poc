"""Agents in the AI gateway (ADR-039): Kong Admin API adapter, sync and repair, keys, API rules."""

import json
import logging
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.parse import unquote

import httpx
import pytest

from lighthouse_poc.config import GatewayAdminConfig, _gateway_admin
from lighthouse_poc.exceptions import (
    ConfigurationError,
    GatewayAdminError,
    GatewayAdminNotAllowed,
    GatewayAdminOff,
    GatewayAdminUnreachable,
    GatewayRegistryUnavailable,
)
from lighthouse_poc.platform.agent_registry import DEFAULT_AGENT
from lighthouse_poc.platform.dialect import PostgresDialect
from lighthouse_poc.platform.gateway_admin import GatewayIdentity, KongGatewayAdmin, NoGatewayAdmin
from lighthouse_poc.platform.gateway_agents import GatewayAgents

LOG = logging.getLogger("test-gateway")
NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)


class FakeKong:
    """The Admin API parts we use, with Kong's own answers (pages of two, 404 for unknown consumers)."""

    def __init__(self):
        self.consumers, self.keys, self.calls, self.fail, self.ids = {}, {}, [], None, 0
        self.acls = {}  # id -> {group, consumer, tags}
        self.routes = {
            r: [
                {
                    "id": f"ai-{r}",
                    "name": "ai-proxy",
                    "tags": None,
                    "config": {"model": {"name": m, "options": {"upstream_url": "http://up"}}},
                }
            ]
            for r, m in (("small", "m4"), ("medium", "m9"), ("judge", "g4"))
        }

    def _id(self):
        self.ids += 1
        return f"id-{self.ids}"

    def route(self, method, route, plugin, body):
        """GET / POST / PATCH of a route's plugins; Kong merges a PATCH and allows one plugin of a kind."""
        if route not in self.routes:
            return httpx.Response(404, json={"message": "Not found"})
        if method == "GET":
            return httpx.Response(200, json={"data": self.routes[route]})
        if method == "POST":
            if any(p["name"] == body["name"] for p in self.routes[route]):
                return httpx.Response(409, json={"message": "unique"})
            self.routes[route].append({"id": self._id(), "enabled": True, **body})
            return httpx.Response(201, json=self.routes[route][-1])
        row = next(p for p in self.routes[route] if p["id"] == plugin[0])

        def merge(old, new):
            for k, v in new.items():
                old[k] = merge(old[k], v) if isinstance(v, dict) and isinstance(old.get(k), dict) else v
            return old

        return httpx.Response(200, json=merge(row, body))

    def group(self, method, consumer, ref, body):
        if method == "GET":
            return httpx.Response(
                200, json={"data": [g for g in self.acls.values() if g["consumer"]["id"] == consumer]}
            )
        if method == "POST":
            row = {"id": self._id(), "consumer": {"id": consumer}, **body}
            self.acls[row["id"]] = row
            return httpx.Response(201, json=row)
        return httpx.Response(204 if self.acls.pop(ref[0], None) else 404)

    def may_call(self, agent_id, route):
        """What Kong decides: the route's deny list against the consumer's groups."""
        consumer = self.consumers[f"nebula:local:{agent_id}"]["id"]
        groups = {g["group"] for g in self.acls.values() if g["consumer"]["id"] == consumer}
        acl = next((p for p in self.routes[route] if p["name"] == "acl"), None)
        return not (acl and acl["enabled"] and groups & set(acl["config"]["deny"]))

    def model(self, route):
        return self.routes[route][0]["config"]["model"]["name"]

    def client(self, **kw):
        return httpx.Client(base_url="http://kong.test", transport=httpx.MockTransport(self.handle), **kw)

    def handle(self, request):
        raw = request.url.raw_path.decode().split("?")[0]
        parts = [unquote(p) for p in raw.strip("/").split("/")]
        self.calls.append((request.method, *parts))
        if self.fail:
            if isinstance(self.fail, Exception):
                raise self.fail
            return httpx.Response(self.fail, json={"message": "no"})
        body = json.loads(request.content) if request.content else {}
        if parts[0] == "routes":
            return self.route(request.method, parts[1], parts[3:], body)
        if len(parts) == 1:
            store = {"consumers": self.consumers, "key-auths": self.keys, "acls": self.acls}[parts[0]]
            wanted = set(request.url.params["tags"].split(","))
            rows = [r for r in store.values() if wanted <= set(r["tags"] or [])]
            at = int(request.url.params.get("offset", 0))
            return httpx.Response(
                200, json={"data": rows[at : at + 2], **({"offset": str(at + 2)} if at + 2 < len(rows) else {})}
            )
        name = parts[1]
        found = self.consumers.get(name)
        if len(parts) == 2 and request.method == "PUT":
            self.consumers[name] = {"id": found["id"] if found else self._id(), "username": name, **body}
            return httpx.Response(200, json=self.consumers[name])
        if found is None:
            return httpx.Response(404, json={"message": "Not found"})
        if len(parts) == 2 and request.method == "DELETE":
            del self.consumers[name]
            self.keys = {k: v for k, v in self.keys.items() if v["consumer"]["id"] != found["id"]}
            self.acls = {k: v for k, v in self.acls.items() if v["consumer"]["id"] != found["id"]}
            return httpx.Response(204)
        if parts[2] == "acls":
            return self.group(request.method, found["id"], parts[3:], body)
        if request.method == "POST":
            row = {"id": self._id(), "created_at": 1797500000 + self.ids, "consumer": {"id": found["id"]}, **body}
            self.keys[row["id"]] = row
            return httpx.Response(201, json=row)
        if request.method == "DELETE":
            self.keys.pop(parts[3], None)
            return httpx.Response(204)
        return httpx.Response(200, json={"data": [k for k in self.keys.values() if k["consumer"]["id"] == found["id"]]})

    def works(self, key):
        return any(k["key"] == key for k in self.keys.values())


def _admin(kong, environment="local", **kw):
    return KongGatewayAdmin(
        GatewayAdminConfig(kind="kong", url="http://kong.test", environment=environment, **kw),
        LOG,
        client=kong.client(),
    )


class Table:
    """The gateway_agent rows behind the service's three statement shapes."""

    def __init__(self):
        self.rows, self.writes, self.broken = {}, 0, False

    def query(self, sql):
        return [dict(r) for r in self.rows.values()]

    def record(self, service):
        real = service._write

        def write(agent_id, known, **changes):
            if self.broken:
                raise RuntimeError("database down")
            before = self.rows.get(agent_id)
            real(agent_id, known, **changes)
            if not (known is not None and all(known.get(c) == v for c, v in changes.items())):
                self.writes += 1
                empty = dict.fromkeys(
                    (
                        "sync_status",
                        "sync_detail",
                        "key_ref",
                        "key_created_at",
                        "key_created_by",
                        "allowed_models",
                        "stopped_at",
                        "stopped_by",
                        "stop_reason",
                    )
                )
                self.rows[agent_id] = {"agent_id": agent_id, **empty, **(before or {}), **changes}

        service._write = write
        service._forget = lambda agent_id: self.rows.pop(agent_id, None)


def _agent(agent_id, **kw):
    return replace(DEFAULT_AGENT, agent_id=agent_id, display_name=agent_id.title(), is_default=False, **kw)


def _service(kong, agents, admin=None, source="registry", models=None):
    table, sql = Table(), []
    service = GatewayAgents(
        admin or _admin(kong),
        lambda: (list(agents), {"source": source}),
        table.query,
        sql.extend,
        lambda: "c.mkt.gateway_agent",
        PostgresDialect,
        LOG,
        clock=lambda: NOW,
        models=models,
    )
    table.record(service)
    return service, table, sql


# ------------------------------------------------------------------ configuration
@pytest.mark.parametrize(
    "raw, message",
    [
        ({"kind": "apigee"}, "gateway.admin.kind"),
        ({"kind": "kong"}, "gateway.admin.url"),
        ({"kind": "kong", "url": "http://k", "environment": "Has Space"}, "environment"),
        ({"kind": "kong", "url": "http://k", "check_seconds": 1}, "check_seconds"),
        ({"kind": "kong", "url": "http://k", "check_seconds": "nan"}, "check_seconds"),
        ({"kind": "kong", "url": "http://k", "check_seconds": "soon"}, "check_seconds"),
    ],
)
def test_a_wrong_gateway_admin_section_is_refused(raw, message):
    with pytest.raises(ConfigurationError, match=message):
        _gateway_admin(raw, "local")


def test_no_admin_section_means_the_gateway_is_managed_elsewhere():
    assert _gateway_admin(None, "dev").kind == "none"
    service = GatewayAgents(NoGatewayAdmin(), None, None, None, None, None, LOG)
    assert not service.enabled and service.agent_saved(_agent("a")) == "off"
    for call in (
        service.check,
        lambda: service.issue_key(_agent("a"), "p"),
        lambda: service.remove_keys(_agent("a"), "p"),
    ):
        with pytest.raises(GatewayAdminOff):
            call()


# ------------------------------------------------------------------ Kong adapter
def test_kong_agents_are_listed_over_pages_and_only_ours():
    kong = FakeKong()
    admin = _admin(kong)
    for n in range(5):
        admin.put_agent(GatewayIdentity(f"agt_{n}", "agenticplatform"))
        admin.add_key(f"agt_{n}", f"k{n}")
    _admin(kong, "test").put_agent(GatewayIdentity("other_env", "agenticplatform"))
    kong.consumers["someone"] = {"id": "x", "username": "someone", "tags": ["theirs"]}
    listed = admin.agents()
    assert sorted(listed) == [f"agt_{n}" for n in range(5)] and all(len(s.keys) == 1 for s in listed.values())
    assert kong.consumers["nebula:local:agt_0"]["tags"] == [
        "managed-by:nebula",
        "nebula-env:local",
        "agent:agt_0",
        "org:agenticplatform",
    ]


@pytest.mark.parametrize(
    "fail, error",
    [
        (401, GatewayAdminNotAllowed),
        (403, GatewayAdminNotAllowed),
        (500, GatewayAdminUnreachable),
        (405, GatewayAdminError),
        (httpx.ConnectError("refused"), GatewayAdminUnreachable),
    ],
)
def test_kong_failures_are_typed_and_never_show_the_key(fail, error):
    kong = FakeKong()
    admin = _admin(kong)
    kong.fail = fail
    with pytest.raises(error) as caught:
        admin.add_key("a", "neb_secret")
    assert "neb_secret" not in str(caught.value) and caught.value.__cause__ is None


def test_the_paid_editions_token_and_workspace_are_used():
    seen = {}

    def handle(request):
        seen.update(path=request.url.path, token=request.headers.get("Kong-Admin-Token"))
        return httpx.Response(200, json={"data": []})

    config = GatewayAdminConfig(kind="kong", url="http://kong.test", token_env="KONG_TOKEN", workspace="ai")
    admin = KongGatewayAdmin(config, LOG, env={"KONG_TOKEN": "t0"})
    admin._client = httpx.Client(
        base_url="http://kong.test", transport=httpx.MockTransport(handle), headers=admin._http().headers
    )
    admin.agents()
    assert seen == {"path": "/ai/consumers", "token": "t0"}
    with pytest.raises(ConfigurationError, match="KONG_TOKEN"):
        KongGatewayAdmin(config, LOG, env={}).agents()


# ------------------------------------------------------------------ sync and repair
def test_check_adds_corrects_and_removes_until_both_sides_match():
    kong = FakeKong()
    service, table, _ = _service(
        kong, [_agent("a"), _agent("b", org_id="group-benefits"), _agent("old", status="retired")]
    )
    _admin(kong).put_agent(GatewayIdentity("old", "agenticplatform"))  # retired, still in the gateway
    _admin(kong).put_agent(GatewayIdentity("b", "wrong-org"))  # changed by hand
    first = service.check()
    assert (first.agents, first.added, first.corrected, first.removed, first.failed) == (2, 1, 1, 1, 0)
    assert "org:group-benefits" in kong.consumers["nebula:local:b"]["tags"]
    assert sorted(table.rows) == ["a", "b"] and table.writes == 2
    assert service.check().changes == 0 and table.writes == 2  # nothing to repair: no write
    del kong.consumers["nebula:local:a"]  # deleted by hand
    assert service.check().added == 1


def test_an_unreadable_registry_never_changes_the_gateway():
    kong = FakeKong()
    _admin(kong).put_agent(GatewayIdentity("a", "agenticplatform"))
    service, table, _ = _service(kong, [DEFAULT_AGENT], source="built-in")
    with pytest.raises(GatewayRegistryUnavailable):
        service.check()
    assert list(kong.consumers) == ["nebula:local:a"] and service.last.error == "registry_unavailable"


def test_an_agent_created_during_the_check_is_not_removed():
    """Saved in the registry, then written to the gateway: the gateway is listed first, so it is never a leftover."""
    kong, agents = FakeKong(), [_agent("a")]
    service, _, _ = _service(kong, agents)
    listed = service.admin.agents

    def list_then_create():
        found = listed()
        agents.append(_agent("new"))
        service.agent_saved(agents[-1])
        return found

    service.admin.agents = list_then_create
    service.check()
    assert "nebula:local:new" in kong.consumers


def test_a_save_stands_when_the_gateway_is_down_and_the_check_catches_up():
    kong = FakeKong()
    service, table, _ = _service(kong, [_agent("a")])
    kong.fail = 503
    assert service.agent_saved(_agent("a")) == "failed"
    assert table.rows["a"]["sync_status"] == "failed" and table.rows["a"]["sync_detail"] == "unreachable"
    with pytest.raises(GatewayAdminUnreachable):
        service.check()
    kong.fail = None
    service.check()
    assert table.rows["a"]["sync_status"] == "in_sync" and table.rows["a"]["sync_detail"] is None


# ------------------------------------------------------------------ keys
def test_a_key_is_shown_once_replaced_and_never_stored_or_logged(caplog):
    kong = FakeKong()
    service, table, sql = _service(kong, [_agent("a")])
    with caplog.at_level(logging.INFO, logger="test-gateway"):
        first = service.issue_key(_agent("a"), "p-dev")
        second = service.issue_key(_agent("a"), "p-dev")
    assert first.key.startswith("neb_") and not first.replaced and second.replaced and second.old_key_removed
    assert not kong.works(first.key) and kong.works(second.key) and len(kong.keys) == 1
    written = "\n".join(sql) + repr(second) + "".join(str(r.__dict__) for r in caplog.records)
    assert first.key not in written and second.key not in written
    assert table.rows["a"]["key_ref"] in kong.keys and table.rows["a"]["key_created_by"] == "p-dev"
    service.remove_keys(_agent("a"), "p-dev")
    assert not kong.keys and service.status_of([_agent("a")])[0]["key"] == "none"


def test_a_key_lost_in_the_gateway_is_reported_and_an_unrecorded_one_is_found():
    kong = FakeKong()
    service, table, _ = _service(kong, [_agent("a")])
    service.issue_key(_agent("a"), "p")
    kong.keys.clear()
    service.check()
    assert service.status_of([_agent("a")])[0]["key"] == "lost"
    table.broken = True
    issued = service.issue_key(_agent("a"), "p")  # the database is down: the key is shown
    table.broken = False
    assert kong.works(issued.key) and service.status_of([_agent("a")])[0]["key"] == "lost"
    service.check()
    assert service.status_of([_agent("a")])[0]["key"] == "active"


def test_retiring_an_agent_ends_its_access():
    kong = FakeKong()
    service, table, _ = _service(kong, [_agent("a")])
    issued = service.issue_key(_agent("a"), "p")
    assert (
        service.agent_retired("a") == "in_sync" and not kong.works(issued.key) and not kong.consumers and not table.rows
    )


def test_writes_are_two_plain_statements_every_dialect_runs():
    kong, sql = FakeKong(), []
    service = GatewayAgents(
        _admin(kong),
        lambda: ([], {"source": "registry"}),
        lambda q: [],
        sql.extend,
        lambda: "c.mkt.gateway_agent",
        PostgresDialect,
        LOG,
        clock=lambda: NOW,
    )
    service.agent_saved(_agent("a"))
    assert sql[0].startswith("UPDATE c.mkt.gateway_agent SET sync_status = 'in_sync', sync_detail = NULL, updated_at")
    assert sql[1].startswith("INSERT INTO c.mkt.gateway_agent (agent_id, sync_status") and "WHERE NOT EXISTS" in sql[1]


# ------------------------------------------------------------------ API
def _app(kong, agents, people=None, usage_source="none", models=None, **more):
    """The routes alone, with the registry's own find / authorize / actor replaced by simple ones."""
    from fastapi import FastAPI, HTTPException, Request
    from fastapi import Path as PathParam
    from fastapi.testclient import TestClient

    from lighthouse_poc.api.errors import install_error_handlers
    from lighthouse_poc.api.gateway_agents import install_gateway_agents

    import lighthouse_poc.platform.ops_jobs  # noqa: F401 - registers platform.gateway_check
    from lighthouse_poc.jobs import REGISTRY, InMemoryJobQueue, InMemoryJobStore, JobService

    service, _, _ = _service(kong, agents, admin=None if kong else NoGatewayAdmin(), models=models)
    jobs = JobService(InMemoryJobStore(), InMemoryJobQueue(), REGISTRY, logger=LOG)
    services = SimpleNamespace(
        gateway_agents=service,
        job_service=jobs,
        enqueue_operation=lambda requester, kind, payload=None: jobs.enqueue(requester, kind, payload or {}),
        agent_registry=SimpleNamespace(entries=lambda: (agents, {"source": "registry"})),
        logger=LOG,
        profile=SimpleNamespace(
            platform=SimpleNamespace(usage_source=usage_source),
            gateway=SimpleNamespace(
                base_url="http://user:pw@localhost:8100/ai?x=1", auth=SimpleNamespace(header="apikey")
            ),
        ),
        **more,
    )

    def find(request: Request, agent_id: str):
        entry = next((a for a in agents if a.agent_id == agent_id), None)
        if entry is None:
            raise HTTPException(404, "unknown")
        return entry

    def authorize(request, permission, entry):
        assert permission == "agent.edit"
        if people == "viewer":
            raise HTTPException(403, "no")

    app = FastAPI()
    app.state.jobs = jobs
    install_error_handlers(app, LOG)
    install_gateway_agents(app, services, find, authorize, lambda r: "p-dev", PathParam(max_length=100))
    return TestClient(app, raise_server_exceptions=False)


def test_api_lists_states_and_shows_a_key_once():
    kong = FakeKong()
    client = _app(kong, [_agent("a"), _agent("gone", status="retired")])
    body = client.get("/api/platform/gateway/agents").json()
    assert body["agents"] == [
        {
            "agent_id": "a",
            "name": "A",
            "status": "waiting",
            "reason": None,
            "key": "none",
            "key_created_at": None,
            "calls": None,
            "errors": None,
            "prompt_seen": None,
            "prompt_behind": None,
            "models": None,
            "runs_in_app": True,
            "paused": False,
            "stopped_at": None,
            "stop_reason": None,
        }
    ]
    assert body["base_url"] == "http://localhost:8100/ai" and body["key_header"] == "apikey"
    made = client.post("/api/agents/marketplace/a/gateway-key")
    assert made.status_code == 201 and made.headers["cache-control"] == "no-store" and kong.works(made.json()["key"])
    assert made.json()["key"] not in client.get("/api/platform/gateway/agents").text
    assert client.post("/api/agents/marketplace/gone/gateway-key").status_code == 409
    started = client.post("/api/platform/gateway/check")  # Q6: a platform.gateway_check job
    assert started.status_code == 202 and started.json()["label"] == "AI gateway check"
    assert client.post("/api/platform/gateway/check").json()["job_id"] == started.json()["job_id"]  # clicked twice
    jobs = client.app.state.jobs
    jobs.claim(started.json()["job_id"])  # as the worker would run it
    jobs.succeed(started.json()["job_id"], result={"agents": 1, "added": 1, "corrected": 1, "removed": 0, "failed": 0})
    last = client.get("/api/platform/gateway/agents").json()["last_check"]
    assert last["error"] is None and last["changes"] == 2 and last["failed"] == 0  # the page reads the newest check
    timed_out = client.post("/api/platform/gateway/check").json()["job_id"]  # a new check once the last one ended
    jobs.claim(timed_out)
    jobs.fail(timed_out, "job_timed_out")
    last = client.get("/api/platform/gateway/agents").json()["last_check"]
    assert last["error"].startswith("The check took too long") and "refused" not in last["error"]  # not a refusal
    assert client.delete("/api/agents/marketplace/a/gateway-key").json() == {"agent_id": "a", "removed": True}


def test_api_refuses_without_the_permission_and_answers_politely():
    kong = FakeKong()
    assert _app(kong, [_agent("a")], "viewer").post("/api/agents/marketplace/a/gateway-key").status_code == 403
    assert not kong.consumers and not kong.keys
    off = _app(None, [_agent("a")])
    assert off.get("/api/platform/gateway/agents").json()["enabled"] is False
    assert off.post("/api/agents/marketplace/a/gateway-key").json()["detail"]["code"] == "gateway_admin_off"
    client = _app(kong, [_agent("a")])
    kong.fail = 503
    answer = client.post("/api/agents/marketplace/a/gateway-key")
    assert answer.status_code == 503 and answer.json()["detail"]["code"] == "gateway_admin_unreachable"


@pytest.mark.parametrize(
    "seen,published,expected",
    [
        (("intake", "3"), ("intake", "4"), "intake@4"),
        (("intake", "4"), ("intake", "4"), None),
        (("intake", "v4"), ("main.prompts.intake", 4), None),  # the same prompt, written another way
        (("main.prompts.intake", "4"), ("intake", "4"), None),
        (("intake", "5"), ("intake", "4"), "intake@4"),  # published version was taken back
        (("other", "4"), ("intake", "4"), "intake@4"),
        ((None, None), ("intake", "4"), None),
        (("intake", "3"), None, None),
    ],
)
def test_an_agent_on_another_prompt_than_the_published_one_is_named(seen, published, expected):
    from lighthouse_poc.api.gateway_agents import behind

    row = {"prompt_name": seen[0], "prompt_version": seen[1]}
    assert behind(row, published and {"prompt_name": published[0], "prompt_version": published[1]}) == expected


def test_the_list_compares_the_reported_prompt_and_survives_a_missing_table():
    kong, rows = (
        FakeKong(),
        {
            "usage": [{"agent_id": "a", "calls": 5, "errors": 1, "prompt_name": "p", "prompt_version": "3"}],
            "live": [{"agent_id": "a", "prompt_name": "p", "prompt_version": "4"}],
        },
    )

    def query(sql, ttl=0):
        if isinstance(rows[sql], Exception):
            raise rows[sql]
        return rows[sql]

    client = _app(
        kong,
        [_agent("a")],
        usage_source="kong_log",
        sql=SimpleNamespace(query=query),
        queries=SimpleNamespace(gateway_agent_usage=lambda: "usage", published_prompts=lambda: "live"),
    )
    read = lambda: client.get("/api/platform/gateway/agents").json()  # noqa: E731
    agent = read()["agents"][0]
    assert (agent["calls"], agent["errors"], agent["prompt_seen"], agent["prompt_behind"]) == (5, 1, "p@3", "p@4")
    assert read()["prompt_header"] == "X-Nebula-Prompt"
    rows["live"] = RuntimeError("no table")
    assert read()["agents"][0]["prompt_behind"] is None and read()["agents"][0]["calls"] == 5
    rows["usage"] = RuntimeError("no table")
    assert read()["agents"][0]["calls"] is None


def test_the_list_says_which_agents_run_inside_the_app():
    kong = FakeKong()
    agents = [_agent("inside"), _agent("outside", runtime="team.agents.triage")]
    service, _, _ = _service(kong, agents)
    assert {a["agent_id"]: a["runs_in_app"] for a in service.status_of(agents)} == {"inside": True, "outside": False}
