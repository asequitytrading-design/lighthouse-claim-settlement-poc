"""``/health`` and ``/metrics`` for the worker service (spec-async-jobs Q3): a few lines of HTTP, no web framework.

``/health`` answers 200 with the mode, whether the run loop polls and how many jobs run (a platform's liveness
probe); ``/metrics`` is Prometheus text with these counters and the jobs waiting in the queue by kind (Q14: the gauge
to scale workers on; read from the store on a thread of its own, so neither the event loop nor the job handlers' busy
thread pool keeps it waiting).
They have no sign-in, so they listen on ``worker.health_host`` (127.0.0.1 by default; a container sets 0.0.0.0 and
keeps the port off the public network).
"""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from .metrics import WorkerMetrics


async def serve_health(
    port: int,
    metrics: WorkerMetrics,
    describe: Callable[[], dict],
    host: str = "127.0.0.1",
    queued: Callable[[], dict[str, int]] | None = None,
):
    """Start the server; returns the ``asyncio.Server`` (close it on shutdown). ``queued``: jobs waiting by kind.

    The count runs on its own thread, not the default pool: that pool also runs the job handlers (CPUs + 4 threads,
    fewer than ``max_concurrent`` on a small machine), and the gauge matters most when every job thread is busy."""
    gauge = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lh-worker-gauge")

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request = (await asyncio.wait_for(reader.readline(), timeout=5)).decode("latin-1").split()
            path = request[1].split("?")[0] if len(request) > 1 else "/"
            if path == "/health":
                body = json.dumps(
                    {
                        "status": "ok",
                        **describe(),
                        "polling": metrics.polling,
                        "running": metrics.busy,
                        "idle_seconds": round(metrics.idle_for(), 1),
                    }
                ).encode()
                status, kind = "200 OK", "application/json"
            elif path == "/metrics":
                waiting = None
                if queued is not None:
                    try:
                        loop = asyncio.get_running_loop()
                        waiting = await asyncio.wait_for(loop.run_in_executor(gauge, queued), timeout=5)
                    except Exception:  # noqa: BLE001 - the store is away: the counters still answer, without the gauge
                        waiting = None
                body, status, kind = metrics.prometheus(waiting).encode(), "200 OK", "text/plain; version=0.0.4"
            else:
                body, status, kind = b'{"status": "not found"}', "404 Not Found", "application/json"
            writer.write(
                f"HTTP/1.1 {status}\r\nContent-Type: {kind}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
                + body
            )
            await writer.drain()
        except (asyncio.TimeoutError, ConnectionError):
            pass
        finally:
            writer.close()

    return await asyncio.start_server(handle, host, port)
