"""PF8: the access store's connection to the operational Postgres survives what Lakebase does to connections.

Lakebase restarts, scales to zero and ends credentials: every pooled connection is then gone. The first read after it
must not fail a person's request. Runs only against a local Postgres (LIGHTHOUSE_TEST_PG_URL); a small TCP proxy in the
test process stands in for the network and cuts every connection on demand.
"""

import logging
import os
import socket
import threading
import uuid
from dataclasses import replace

import pytest

URL = os.environ.get("LIGHTHOUSE_TEST_PG_URL")
pytestmark = pytest.mark.skipif(not URL, reason="LIGHTHOUSE_TEST_PG_URL not set (local Postgres only)")
LOG = logging.getLogger("test_postgres_access_sql")


class CuttableProxy:
    def __init__(self, host: str, port: int):
        self._target, self._sockets, self._lock = (host, port), [], threading.Lock()
        self._listener = socket.socket()
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(20)
        self.port = self._listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                client, _ = self._listener.accept()
            except OSError:
                return
            server = socket.create_connection(self._target)
            with self._lock:
                self._sockets += [client, server]
            for a, b in ((client, server), (server, client)):
                threading.Thread(target=self._pump, args=(a, b), daemon=True).start()

    @staticmethod
    def _pump(source, sink):
        try:
            while data := source.recv(65536):
                sink.sendall(data)
        except OSError:
            pass
        for sock in (source, sink):
            try:
                sock.close()
            except OSError:
                pass

    def cut(self):
        """Every open connection ends, as when the database restarts."""
        with self._lock:
            for sock in self._sockets:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                sock.close()
            self._sockets.clear()

    def close(self):
        self._listener.close()
        self.cut()


@pytest.fixture()
def access_sql():
    from sqlalchemy import make_url

    from lighthouse_poc.config import OpsStoreConfig
    from lighthouse_poc.platform.access_sql import ops_access_sql
    from lighthouse_poc.platform.ops_store import OpsMigrator, OpsStore, sqlalchemy_url

    base = make_url(sqlalchemy_url(URL))
    schema = f"t_as_{uuid.uuid4().hex[:8]}"
    OpsMigrator(OpsStore(OpsStoreConfig(kind="postgres", url=URL, schema=schema)), LOG).upgrade(queue=False)
    proxy = CuttableProxy(base.host or "127.0.0.1", base.port or 5432)
    via_proxy = base.set(host="127.0.0.1", port=proxy.port).render_as_string(hide_password=False)
    from lighthouse_poc.config import load_profile

    profile = load_profile("local-postgres")
    profile = replace(profile, ops_store=OpsStoreConfig(kind="postgres", url=via_proxy, schema=schema))
    query, execute = ops_access_sql(profile, LOG)
    yield query, execute, proxy, schema
    proxy.close()
    from sqlalchemy import create_engine, text

    engine = create_engine(sqlalchemy_url(URL))
    with engine.begin() as connection:
        connection.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
    engine.dispose()


def test_the_first_read_after_every_connection_was_cut_is_answered(access_sql):
    query, execute, proxy, schema = access_sql
    assert query(f"SELECT count(*) AS n FROM {schema}.principal")[0]["n"] == 0
    proxy.cut()  # a Lakebase restart or scale to zero
    assert query(f"SELECT count(*) AS n FROM {schema}.principal")[0]["n"] == 0  # not an error for the person asking


def test_a_write_after_every_connection_was_cut_is_applied_exactly_once(access_sql):
    query, execute, proxy, schema = access_sql
    insert = (
        f"INSERT INTO {schema}.organization (org_id, slug, name, status, created_by, created_at) "
        "VALUES ('o1', 'o1', 'One', 'active', 'test', now())"
    )
    assert execute(f"UPDATE {schema}.organization SET name = name") == 0  # a first use of the write connection
    proxy.cut()
    assert execute(insert) == 1  # the dead connection was replaced before the statement was sent
    assert query(f"SELECT count(*) AS n FROM {schema}.organization")[0]["n"] == 1


def test_an_error_that_is_not_a_lost_connection_is_raised_once_not_hidden(access_sql):
    from sqlalchemy.exc import ProgrammingError

    query, execute, proxy, schema = access_sql
    with pytest.raises(ProgrammingError):
        query(f"SELECT * FROM {schema}.no_such_table")


# ----- Lakebase's connection rules, with no Databricks: an injected token provider and a recording stand-in for psycopg.connect
def _lakebase_access(monkeypatch):
    """The access engine on ``kind: lakebase`` whose every connection really goes to the local Postgres (password and
    SSL replaced), while what the engine sent is recorded."""
    import psycopg
    from sqlalchemy import make_url

    from lighthouse_poc.config import OpsStoreConfig, load_profile
    from lighthouse_poc.platform import ops_store
    from lighthouse_poc.platform.access_sql import ops_access_sql

    base = make_url(URL.replace("postgresql+psycopg", "postgresql"))
    real = psycopg.connect
    sent, tokens, clock = [], iter(f"token-{n}" for n in range(1, 99)), [1000.0]
    refuse = []

    def fake_connect(*args, **kwargs):
        sent.append(
            {
                "host": kwargs.get("host"),
                "user": kwargs.get("user"),
                "password": kwargs.get("password"),
                "sslmode": kwargs.get("sslmode"),
            }
        )
        if refuse:
            refuse.pop()
            raise psycopg.OperationalError("password authentication failed (the credential expired)")
        return real(
            host=base.host,
            port=base.port,
            dbname=base.database,
            user=base.username,
            password=base.password,
            sslmode="disable",
        )

    monkeypatch.setattr(psycopg, "connect", fake_connect)
    monkeypatch.setattr(ops_store.time, "monotonic", lambda: clock[0])
    provider_calls = []
    store = ops_store.OpsStore(
        OpsStoreConfig(
            kind="lakebase", host="direct.lakebase.example", database="db", user="app-sp", schema="lighthouse_ops"
        ),
        env={},
        token_provider=lambda: provider_calls.append(1) or next(tokens),
    )
    profile = replace(load_profile("local-postgres"), ops_store=store.config)
    monkeypatch.setattr(ops_store.OpsStore, "configured", classmethod(lambda cls, config, **kw: store))
    query, execute = ops_access_sql(profile, LOG)
    return query, store, sent, provider_calls, clock, refuse


def test_lakebase_connections_carry_the_credential_require_ssl_and_use_the_direct_host(monkeypatch):
    query, store, sent, provider_calls, clock, refuse = _lakebase_access(monkeypatch)
    query("SELECT 1 AS n")
    assert sent[0] == {"host": "direct.lakebase.example", "user": "app-sp", "password": "token-1", "sslmode": "require"}


def test_a_credential_is_reused_inside_its_window_and_asked_for_again_after_it(monkeypatch):
    from lighthouse_poc.platform.ops_store import TOKEN_REUSE_SECONDS

    query, store, sent, provider_calls, clock, refuse = _lakebase_access(monkeypatch)
    query("SELECT 1 AS n")
    from lighthouse_poc.platform import access_sql

    reads = access_sql._engines["access"][1]
    reads.dispose()  # a new connection soon after: same credential, no second request to Databricks
    clock[0] += 60
    query("SELECT 1 AS n")
    assert [s["password"] for s in sent] == ["token-1", "token-1"] and len(provider_calls) == 1
    reads.dispose()
    clock[0] += TOKEN_REUSE_SECONDS + 1  # the window is over: the next new connection gets a current credential
    query("SELECT 1 AS n")
    assert sent[-1]["password"] == "token-2" and len(provider_calls) == 2


def test_a_refused_connection_makes_the_next_attempt_ask_for_a_new_credential(monkeypatch):
    from lighthouse_poc.platform import access_sql
    from lighthouse_poc.platform.access_sql import AccessStoreUnavailable

    query, store, sent, provider_calls, clock, refuse = _lakebase_access(monkeypatch)
    query("SELECT 1 AS n")
    access_sql._engines["access"][1].dispose()
    refuse.append(True)  # the server rejects the stored credential (expired or revoked)
    with pytest.raises(AccessStoreUnavailable):
        query("SELECT 1 AS n")
    assert query("SELECT 1 AS n")[0]["n"] == 1  # the very next request asks again and works
    assert sent[-1]["password"] != sent[0]["password"] and len(provider_calls) == 2


def test_the_pooled_host_is_refused_for_the_access_store_too(monkeypatch):
    from lighthouse_poc.config import ConfigurationError, OpsStoreConfig, load_profile
    from lighthouse_poc.platform.access_sql import ops_access_sql

    profile = replace(
        load_profile("local-postgres"),
        ops_store=OpsStoreConfig(
            kind="lakebase", host="ep-x-pooler.lakebase.example", database="db", user="app", schema="lighthouse_ops"
        ),
    )
    with pytest.raises(ConfigurationError, match="direct host"):
        ops_access_sql(profile, LOG)
