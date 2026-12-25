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
