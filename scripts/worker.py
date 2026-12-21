"""Job entry point for the worker (Databricks spark_python_task or plain python; spec-async-jobs Q3b).

  python scripts/worker.py [--env KEY=VALUE ...] run   [--profile P]              the worker service (python -m lighthouse_worker)
  python scripts/worker.py [--env KEY=VALUE ...] probe [--profile P] [--spaced N] [--burst N]   the self-test

For runtimes where the package is not installed (the bundle syncs src/ next to this file). Databricks serverless runs
scripts in an IPython runner that already has an event loop, so the worker runs in its own thread with its own loop.
"""

import os
import sys
import threading
from pathlib import Path

try:
    PROJECT = Path(__file__).resolve().parents[1]
except NameError:  # some job runtimes execute scripts without __file__
    PROJECT = Path(sys.argv[0]).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))


def _split(argv: list[str]) -> tuple[str, list[str]]:
    rest = list(argv)
    while len(rest) >= 2 and rest[0] == "--env":
        key, _, value = rest[1].partition("=")
        os.environ[key] = value
        rest = rest[2:]
    if not rest or rest[0] not in ("run", "probe"):
        raise SystemExit("usage: worker.py [--env KEY=VALUE ...] run|probe [options]")
    return rest[0], rest[1:]


def main(argv: list[str]) -> int:
    action, rest = _split(argv)
    if action == "run":
        from lighthouse_worker.main import main as run
    else:
        from lighthouse_worker.probe import main as run
    result: list[int] = []
    thread = threading.Thread(target=lambda: result.append(run(rest)), name="lighthouse-worker")
    thread.start()
    thread.join()
    return result[0] if result else 1


if __name__ == "__main__":
    # Exit only on failure: on Databricks serverless even sys.exit(0) marks the task as failed.
    exit_code = main(sys.argv[1:])
    if exit_code:
        sys.exit(exit_code)
