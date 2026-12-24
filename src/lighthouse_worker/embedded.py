"""The embedded worker (spec-async-jobs QD-8, ADR-048): the same engine in a thread of another process.

Used where only one process runs (one Databricks App on Free Edition, the client's single-app install). It starts on
the first enqueue (``JobService.on_enqueued(worker.wake)``), stops polling after ``worker.idle_stop`` quiet seconds so
Lakebase can scale to zero, and starts again on the next enqueue. A wake-up that arrives while it is stopping is not
lost: the loop runs again.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any, Callable

from lighthouse_poc.logging_config import get_logger

from .engines import IDLE, Engine


class EmbeddedWorker:
    def __init__(self, engine: Engine, logger: logging.Logger | None = None):
        self.engine = engine
        self.logger = logger or get_logger("lighthouse_poc.worker")
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._pending = False
        self._stop: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.runs = 0  # how many times the run loop was started (the idle stop's test reads it)

    @property
    def running(self) -> bool:
        with self._lock:
            return self._thread is not None

    def wake(self, _job: Any = None) -> None:
        """Start the run loop if it is stopped; otherwise tell the engine a job is waiting."""
        with self._lock:
            self._pending = True
            if self._thread is None:
                self._thread = threading.Thread(target=self._main, name="lighthouse-worker", daemon=True)
                self._thread.start()
                return
        self.engine.notify()

    def _main(self) -> None:
        while True:
            with self._lock:
                self._pending = False
            self.runs += 1
            ended = asyncio.run(self._run())
            with self._lock:
                if ended != IDLE or not self._pending:
                    self._thread = None
                    self.logger.info("embedded worker stopped", extra={"reason": ended})
                    return

    async def _run(self) -> str:
        self._loop, self._stop = asyncio.get_running_loop(), asyncio.Event()
        self.logger.info("embedded worker polling")
        return await self.engine.run(self._stop)

    def stop(self, timeout: float = 10.0) -> None:
        """Stop the run loop (the API's shutdown); running jobs finish or are picked again after the heartbeat."""
        with self._lock:
            thread, loop, stop = self._thread, self._loop, self._stop
            self._pending = False
        if thread is None:
            return
        if loop is not None and stop is not None:
            loop.call_soon_threadsafe(stop.set)
        thread.join(timeout)

    def attach(self, on_enqueued: Callable[[Callable[[Any], None]], None]) -> "EmbeddedWorker":
        """``worker.attach(service.on_enqueued)``: wake on every new job."""
        on_enqueued(self.wake)
        return self
