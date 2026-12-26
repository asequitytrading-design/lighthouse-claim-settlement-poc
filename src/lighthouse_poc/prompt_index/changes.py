"""The one way to change a prompt or an experiment in MLflow (PF12, ADR-063).

Every place that writes to MLflow wraps the write::

    with changing(name):
        client.set_prompt_alias(name, alias, version)

``changing`` sets the prompt's mark in the index, lets the write run, reads that prompt again and clears the mark. If the
index cannot be written, the change itself still succeeds and the next check repairs the index from the mark (a failure
only costs a page being a few minutes old). A test (``tests/test_prompt_index_writes.py``) fails on a write to a prompt or an
experiment that is not inside ``changing`` or ``changing_experiment``.

A process installs the indexer once (``install``); without one (a test, a profile with no operational store) the helpers
do nothing.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import TYPE_CHECKING, Iterator

from ..logging_config import get_logger

if TYPE_CHECKING:  # the indexer imports approval, which imports this module
    from .indexer import PromptIndexer

_lock = threading.Lock()
_installed: "PromptIndexer | None" = None
LOG = get_logger("lighthouse_poc.prompt_index")


def install(indexer: "PromptIndexer | None") -> None:
    """Set (or with ``None`` remove) this process's indexer."""
    global _installed
    with _lock:
        _installed = indexer


def installed() -> "PromptIndexer | None":
    return _installed


@contextmanager
def changing(name: str) -> Iterator[None]:
    """A prompt is being changed in MLflow: mark it, let the write run, read it again, clear the mark."""
    indexer = _installed
    if indexer is None or not indexer.index.enabled:
        yield
        return
    try:
        indexer.index.mark(name)
    except Exception as exc:  # the change goes on; the check reads the prompt again
        LOG.warning("prompt_index_mark_failed", extra={"error_type": type(exc).__name__})
    try:
        yield
    finally:  # also when the write failed half way: what MLflow holds now is what the index should say
        indexer.settle(name)


@contextmanager
def changing_experiment(experiment_id: str | None = None) -> Iterator[None]:
    """An experiment is being created, renamed or tagged: read it afterwards (all of them when its ID is not known yet)."""
    indexer = _installed
    if indexer is None or not indexer.index.enabled:
        yield
        return
    try:
        yield
    finally:
        indexer.settle_experiment(experiment_id)


def ensure_experiment(name: str, **kwargs):
    """``mlflow.set_experiment`` that tells the index when it creates the experiment (a new one is a write)."""
    import mlflow

    existing = None
    try:
        existing = mlflow.get_experiment_by_name(name)
    except Exception:  # not readable now: set_experiment will say what is wrong
        pass
    if existing is not None:
        return mlflow.set_experiment(name, **kwargs)
    with changing_experiment():  # the experiment is new: read the list again afterwards
        return mlflow.set_experiment(name, **kwargs)
