"""The Kong connection entered in the app (ADR-042): the form, the secrets, the checks, who may save."""

import logging
from dataclasses import replace

import httpx
import pytest

from lighthouse_poc.config import AuthConfig, GatewayAdminConfig, GatewayConfig, load_profile
from lighthouse_poc.exceptions import ConfigurationError, GatewayAdminNotAllowed
from lighthouse_poc.gateway import build_auth
from lighthouse_poc.platform.dialect import DatabricksDialect, PostgresDialect
from lighthouse_poc.platform.gateway_admin import FollowingGatewayAdmin, KongGatewayAdmin
from lighthouse_poc.platform.gateway_connection import COLUMNS, ConnectionInvalid, LiveConnection, LiveGateway
from lighthouse_poc.platform.gateway_probe import GatewayProbe, Route
from lighthouse_poc.platform.live import live_profile, live_stamp
from lighthouse_poc.platform.secret_box import SECRETS_ENV, SecretBox

LOG = logging.getLogger("test")
BOX = SecretBox({SECRETS_ENV: "x" * 40})
FILE = GatewayConfig(
    "kong",
    "http://127.0.0.1:8100/ai",
    AuthConfig("api_key_header", "apikey", "KONG_API_KEY"),
    admin=GatewayAdminConfig("kong", "http://127.0.0.1:8101", "KONG_TOKEN", None, "local", 60, ("m1",)),
)
FORM = {
    "base_url": "http://127.0.0.1:8100/ai",
    "key_header": "apikey",
    "key": "",
    "managed": True,
    "admin_url": "http://127.0.0.1:8101",
    "token": "",
    "workspace": "",
    "environment": "local",
    "models": "m1\nm2\n m1 ",
}
MOVED = {
    **FORM,
    "base_url": "https://kong.example.com/ai/",
    "key": "new-key",
    "admin_url": "https://admin.example.com",
    "token": "new-token",
}


class Table:
    def __init__(self):
        self.row = None

    def query(self, sql):
        return [self.row] if self.row else []

    def save(self, connection, draft):
        """What the statements store, without a database."""
        seen = {}

        class Spy:
            def literal(self, value):
                seen[len(seen)] = value
                return "?"

        connection._dialect = Spy()
        connection.statements(draft, "ada@example.com")
        self.row = dict(zip(COLUMNS, list(seen.values())[: len(COLUMNS)], strict=True))
        connection.refresh()


def _connection(box=BOX, file=FILE):
    table = Table()
    return LiveConnection(file, table.query, lambda t: f"c.m.{t}", PostgresDialect(), LOG, box=box), table


def _wrong(form, box=BOX):
    with pytest.raises(ConnectionInvalid) as exc:
        _connection(box)[0].draft(form)
    return exc.value.fields


# ------------------------------------------------------------------ form and secrets
@pytest.mark.parametrize(
    "change, field",
    [
        ({"base_url": "kong"}, "base_url"),
        ({"base_url": "ftp://h/ai"}, "base_url"),
        ({"base_url": "http://u:p@127.0.0.1:8100/ai"}, "base_url"),
        ({"base_url": "http://127.0.0.1:8100/ai?x=1"}, "base_url"),
        ({"base_url": "http://[x"}, "base_url"),
        ({"key_header": "a b"}, "key_header"),
        ({"key_header": "Host"}, "key_header"),
        ({"key": "a\nb"}, "key"),
        ({"admin_url": ""}, "admin_url"),
        ({"environment": "Prod 1"}, "environment"),
        ({"workspace": "../x"}, "workspace"),
        ({"models": "x" * 201}, "models"),
        ({"base_url": "http://127.0.0.1:9/ai"}, "key"),
        ({"base_url": "https://127.0.0.1:8100/ai"}, "key"),
        ({"admin_url": "http://other:8101"}, "token"),
    ],
)
def test_what_is_wrong_is_named_per_field(change, field):
    assert list(_wrong({**FORM, **change})) == [field]


def test_no_saved_connection_means_the_deployments_settings():
    connection, _ = _connection()
    assert connection.get() is FILE and LiveGateway(connection).base_url == FILE.base_url


def test_a_saved_connection_replaces_them_and_its_secrets_are_encrypted():
    connection, table = _connection()
    draft = connection.draft(MOVED)
    table.save(connection, draft)
    gateway = LiveGateway(connection)
    assert (gateway.base_url, gateway.admin.url, gateway.admin.models) == (
        "https://kong.example.com/ai",
        "https://admin.example.com",
        ("m1", "m2"),
    )
    assert build_auth(gateway.auth).headers() == {"apikey": "new-key"} and gateway.admin.token == "new-token"
    for shown in (str(table.row), repr(draft), repr(connection.get())):
        assert "new-key" not in shown and "new-token" not in shown
    table.save(connection, connection.draft({**MOVED, "key": "", "token": ""}))  # left empty: the stored ones stay
    assert build_auth(LiveGateway(connection).auth).headers() == {"apikey": "new-key"}
    assert LiveGateway(connection).admin.token == "new-token"


def test_a_stored_secret_is_never_replaced_by_the_deployments(monkeypatch):
    monkeypatch.setenv("KONG_API_KEY", "deployment-key")
    connection, table = _connection()
    table.save(connection, connection.draft(MOVED))
    connection.box = SecretBox({SECRETS_ENV: "y" * 40})
    connection.refresh()
    with pytest.raises(ConfigurationError, match="cannot be read"):
        build_auth(connection.get().auth).headers()
    with pytest.raises(GatewayAdminNotAllowed):
        KongGatewayAdmin(connection.get().admin, LOG).about()


def test_the_deployments_key_stays_with_the_deployments_host():
    connection, table = _connection()
    table.save(connection, connection.draft(FORM))
    assert connection.get().auth.env == "KONG_API_KEY" and connection.get().admin.token_env == "KONG_TOKEN"
    connection.file = replace(FILE, base_url="http://elsewhere/ai", admin=replace(FILE.admin, url="http://elsewhere:1"))
    connection.refresh()
    assert connection.get().auth == AuthConfig("stored", "apikey") and connection.get().admin.token_env is None


def test_no_token_is_remembered_as_none():
    connection, table = _connection()
    table.save(connection, connection.draft({**FORM, "no_token": True, "admin_url": "http://other:8101"}))
    admin = connection.get().admin
    assert (admin.url, admin.token_env, admin.token_stored, admin.token) == ("http://other:8101", None, False, None)


@pytest.mark.parametrize("env", [{}, {SECRETS_ENV: "short"}])
def test_without_a_secrets_key_nothing_secret_is_stored(env):
    box = SecretBox(env)
    assert not box.ready and box.open("x") is None
    assert SECRETS_ENV in _wrong({**FORM, "key": "k"}, box)["key"]
    _connection(box)[0].draft(FORM)  # the other fields can still change
    with pytest.raises(ConfigurationError):
        box.seal("k")


@pytest.mark.parametrize("dialect", [DatabricksDialect(), PostgresDialect()])
def test_statements_hold_no_plain_secret(dialect):
    connection, _ = _connection()
    connection._dialect = dialect
    sql = "\n".join(connection.statements(connection.draft(MOVED), "o'neil@example.com"))
    assert "new-key" not in sql and "new-token" not in sql and dialect.literal("o'neil@example.com") in sql


def test_the_admin_follows_the_settings_in_force():
    now, made = [FILE.admin], []
    admin = FollowingGatewayAdmin(lambda: now[0], LOG, lambda c: made.append(c) or KongGatewayAdmin(c, LOG))
    assert admin.enabled and admin.environment == "local" and len(made) == 1
    now[0] = replace(FILE.admin, environment="other")
    assert admin.environment == "other" and len(made) == 2
    now[0] = replace(FILE.admin, kind="none")
    assert FollowingGatewayAdmin(lambda: now[0], LOG).enabled is False


def test_only_kong_has_a_connection_to_enter():
    kong = live_profile(load_profile("local-postgres"), LOG, sql=(lambda sql: [], None))
    assert kong.connection is not None and kong.gateway.kind == "kong" and len(live_stamp(kong)) == 2
    other = live_profile(load_profile("databricks-serving"), LOG, sql=(lambda sql: [], None))
    assert other.connection is None


# ------------------------------------------------------------------ the checks
class Kong:
    """Kong as the probe sees it: the proxy and the Admin API."""

    def __init__(
        self,
        keys=("good",),
        routes=("small", "judge"),
        open_=(),
        database="postgres",
        refuse=(),
        agents=(),
        separate=False,
    ):
        self.keys, self.routes, self.open, self.database = set(keys), routes, open_, database
        self.refuse, self.agent_names, self.separate, self.consumers, self.calls = refuse, agents, separate, {}, []

    def proxy(self, request):
        route = request.url.path.split("/")[2]
        kong = {"server": "kong/3.9"}
        if route not in self.routes:
            return httpx.Response(404, json={"message": "no Route matched with those values"}, headers=kong)
        if route not in self.open and request.headers.get("apikey") not in self.keys:
            return httpx.Response(401, json={}, headers=kong)
        return httpx.Response(400, json={"error": "request body doesn't contain valid prompts"}, headers=kong)

    def admin(self, request):
        method, path = request.method, request.url.path
        self.calls.append((method, path))
        if method in self.refuse:
            return httpx.Response(403, json={})
        if path == "/":
            return httpx.Response(
                200,
                json={
                    "version": "3.9.3",
                    "edition": "community",
                    "configuration": {"database": self.database, "pg_password": "secret"},
                },
            )
        if method == "PUT":
            self.consumers[path.split("/")[-1]] = None
        if method == "POST" and path.endswith("/key-auth"):
            import json

            self.consumers[path.split("/")[-2]] = key = json.loads(request.content)["key"]
            if not self.separate:
                self.keys.add(key)
        if method == "DELETE":
            self.consumers.pop(path.split("/")[-1], None)
            return httpx.Response(204)
        if path == "/consumers" and method == "GET":
            return httpx.Response(
                200, json={"data": [{"id": a, "username": f"nebula:local:{a}", "tags": []} for a in self.agent_names]}
            )
        if path == "/plugins":
            return httpx.Response(200, json={"data": [{"name": "file-log", "enabled": True}]})
        if path.startswith("/routes/"):
            return httpx.Response(200, json={"data": [{"name": "ai-proxy", "config": {"model": {"name": "m1"}}}]})
        return httpx.Response(200, json={"id": "1", "data": []})

    def probe(self, key="good", **options):
        config = replace(FILE, auth=AuthConfig("stored", "apikey", value=key))
        admin = KongGatewayAdmin(
            config.admin, LOG, client=httpx.Client(base_url=config.admin.url, transport=httpx.MockTransport(self.admin))
        )
        return GatewayProbe(
            config,
            [Route("small"), Route("judge")],
            LOG,
            admin=admin,
            patience=0.02,
            client=lambda: httpx.Client(transport=httpx.MockTransport(self.proxy)),
            **options,
        )


def _run(kong, **options):
    probe = kong.probe(**options)
    return probe, {c.name: c for c in probe.run()}


def test_a_working_connection_passes_and_leaves_nothing_behind():
    kong = Kong()
    probe, seen = _run(kong)
    assert probe.passed and {c.status for c in seen.values()} == {"ok"} and "New keys" in seen
    assert not kong.consumers and "secret" not in str(seen)


def test_a_refused_key_fails():
    probe, seen = _run(Kong(), key="bad")
    assert not probe.passed and seen["Platform key"].status == "failed"


def test_a_key_that_cannot_be_read_fails():
    probe, seen = _run(Kong(), key=None)
    assert not probe.passed and "no key" in seen["Platform key"].detail


def test_missing_routes_and_routes_without_a_key_are_warnings():
    probe, seen = _run(Kong(routes=("small",), open_=("small",)))
    assert probe.passed and "judge" in seen["Model routes"].detail and seen["Model routes"].status == "warning"
    assert seen["Calls without a key"].status == "warning"


def test_two_different_kongs_are_noticed():
    probe, seen = _run(Kong(separate=True))
    assert probe.passed and seen["New keys"].status == "warning"


def test_a_kong_without_a_database_fails_before_any_change():
    kong = Kong(database="off")
    probe, seen = _run(kong)
    assert (
        not probe.passed and "no database" in seen["Changes in Kong"].detail and {m for m, _ in kong.calls} == {"GET"}
    )


@pytest.mark.parametrize("refuse", [("GET",), ("PUT",), ("POST",), ("DELETE",)])
def test_a_token_that_may_not_do_it_all_fails(refuse):
    assert not _run(Kong(refuse=refuse))[0].passed


def test_another_nebulas_name_is_refused_before_its_agents_could_be_removed():
    kong = Kong(agents=("theirs",))
    probe, seen = _run(kong, known_agents={"ours"}, new_target=True)
    assert not probe.passed and seen["Environment name"].status == "failed" and {m for m, _ in kong.calls} == {"GET"}
    assert _run(Kong(agents=("ours",)), known_agents={"ours"}, new_target=True)[0].passed
    assert _run(Kong(agents=("retired",)), known_agents={"ours"})[0].passed  # our own Kong: the check cleans up


@pytest.mark.parametrize(
    "answer, words",
    [
        (httpx.Response(200, text="<html>"), "does not look like Kong"),
        (httpx.Response(302, headers={"location": "http://169.254.169.254"}), "redirect"),
    ],
)
def test_something_else_than_kong_fails_and_gets_no_second_call(answer, words):
    calls = []
    probe = Kong().probe()
    probe._client = lambda: httpx.Client(transport=httpx.MockTransport(lambda r: calls.append(1) or answer))
    assert words in probe.run()[0].detail and not probe.passed and len(calls) == 1


@pytest.mark.parametrize(
    "url",
    ["http://169.254.169.254/latest", "http://[fe80::1]/ai", "http://0.0.0.0/ai", "http://[::ffff:169.254.169.254]/ai"],
)
def test_metadata_addresses_are_never_asked(url):
    probe = Kong().probe()
    probe.config = replace(probe.config, base_url=url, admin=replace(probe.config.admin, kind="none"))
    probe._client = lambda: pytest.fail("called")
    probe.run()
    assert not probe.passed


# ------------------------------------------------------------------ the API
def test_only_platform_administrators_see_test_and_save_it():
    from test_access_enforcement import Person
    from test_access_enforcement import _app as app

    application, _, _ = app()
    path = "/api/platform/gateway/connection"
    for who, status in (
        ("gb-admin", 403),
        ("ap-developer", 403),
        ("auditor", 403),
        ("ap-admin", 409),
        ("platform-admin", 409),
    ):
        person = Person(application, who)
        head = {"x-lighthouse-csrf": person.client.cookies.get("lh_csrf")}
        assert person.get(path).status_code == status, who  # 409: no platform tables here
        assert person.post(path + "/test", FORM).status_code == status
        assert person.client.put(path, json=FORM, headers=head).status_code == status
        assert person.client.delete(path, headers=head).status_code == status
