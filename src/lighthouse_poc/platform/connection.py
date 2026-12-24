"""SQLAlchemy engine for a Databricks SQL warehouse, authenticated by databricks-sdk.

databricks-sdk unified auth covers every place the platform tooling runs: a notebook or job
(runtime identity), a developer laptop (CLI profile, OAuth U2M) and CI (service principal,
OAuth M2M). No personal access token is stored or put in the connection URL.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable

from ..telemetry import instrument_engine
from ..exceptions import ConfigurationError

HTTP_PATH = "/sql/1.0/warehouses/{warehouse_id}"


@dataclass(frozen=True)
class WarehouseTarget:
    host: str  # hostname without scheme
    warehouse_id: str
    catalog: str

    @property
    def http_path(self) -> str:
        return HTTP_PATH.format(warehouse_id=self.warehouse_id)

    def url(self) -> str:
        return f"databricks://{self.host}?http_path={self.http_path}&catalog={self.catalog}"


def resolve_warehouse(workspace_client: Any, warehouse_id: str | None) -> str:
    """The configured warehouse, else a running one, else the first available."""
    if warehouse_id:
        return warehouse_id
    warehouses = list(workspace_client.warehouses.list())
    if not warehouses:
        raise ConfigurationError("No SQL warehouse in this workspace; create one or set DATABRICKS_WAREHOUSE_ID")
    running = [w for w in warehouses if str(getattr(w, "state", "")).endswith("RUNNING")]
    return (running or warehouses)[0].id


# A test query before every read cost each read a second round trip to the warehouse (X-108). A connection is now
# tested only after it sat unused: one that was just used is taken as alive, and a read that finds it dead is retried.
PING_AFTER_IDLE_SECONDS = 120
POOL_SIZE = 10  # one page starts about 16 calls; 5 kept connections made the rest open new ones
POOL_RECYCLE_SECONDS = 1800
_LOST = (
    "invalid sessionhandle",
    "invalid session",
    "session is closed",
    "session handle",
    "connection closed",
    "connection is closed",
    "connection reset",
    "broken pipe",
    "server closed the connection",
    "eof occurred",
)


def lost_connection(exc: BaseException) -> bool:
    """Whether an error says the connection (or warehouse session) is gone, not that the statement is wrong."""
    if getattr(exc, "connection_invalidated", False):
        return True
    text = str(getattr(exc, "orig", None) or exc).lower()
    return any(sign in text for sign in _LOST)


def ping_idle_connections(engine: Any, idle_seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
    """Test a pooled connection on checkout only when it was unused for ``idle_seconds``; a dead one is replaced."""
    from sqlalchemy import event
    from sqlalchemy.exc import DisconnectionError, InvalidRequestError

    def used(dbapi_connection, record):
        record.info["lh_used"] = clock()

    def check(dbapi_connection, record, proxy):
        last = record.info.get("lh_used")
        if last is None or clock() - last < idle_seconds:
            return
        try:
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("SELECT 1")
                cursor.fetchall()
            finally:
                cursor.close()
        except Exception as exc:
            raise DisconnectionError("idle connection is gone") from exc  # the pool opens a new one

    try:
        event.listen(engine, "checkin", used)
        event.listen(engine, "checkout", check)
    except InvalidRequestError:  # not an SQLAlchemy engine (an injected builder)
        pass


class WarehouseEngineFactory:
    """Builds the engine; the workspace client and engine builder are injectable for tests."""

    def __init__(
        self, logger: logging.Logger, workspace_client: Any = None, create_engine: Callable[..., Any] | None = None
    ):
        self._logger = logger
        self._client = workspace_client
        self._create_engine = create_engine

    def _workspace(self):
        if self._client is None:
            from databricks.sdk import WorkspaceClient

            self._client = WorkspaceClient()
        return self._client

    def target(self, catalog: str, warehouse_id: str | None = None) -> WarehouseTarget:
        client = self._workspace()
        host = client.config.host.replace("https://", "").replace("http://", "").rstrip("/")
        return WarehouseTarget(host=host, warehouse_id=resolve_warehouse(client, warehouse_id), catalog=catalog)

    def engine(self, catalog: str, warehouse_id: str | None = None):
        target = self.target(catalog, warehouse_id)
        config = self._workspace().config
        create_engine = self._create_engine
        if create_engine is None:
            from sqlalchemy import create_engine
        self._logger.info("warehouse_engine_created", extra={"warehouse_id": target.warehouse_id, "catalog": catalog})
        # credentials_provider: a zero-argument callable returning a header factory;
        # Config.authenticate refreshes OAuth tokens as needed.
        engine = create_engine(
            target.url(),
            connect_args={"credentials_provider": lambda: config.authenticate},
            pool_size=POOL_SIZE,
            max_overflow=POOL_SIZE,
            pool_recycle=POOL_RECYCLE_SECONDS,
        )
        ping_idle_connections(engine, PING_AFTER_IDLE_SECONDS)
        return instrument_engine(engine)
