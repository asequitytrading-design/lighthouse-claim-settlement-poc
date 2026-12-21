"""What the access layer read for this request, kept for this request only (item PF1, ADR-046, PD-2).

One request asks the store for the same person, the same bindings and the same organization several times (the
session lookup, the route's permission check, ``/api/me``, the organization and prompt scope). A ``RequestScope`` keeps
those reads for the rest of the request, and nothing longer:

- it lives in a context variable that the API's access middleware opens around one request and closes when the handler
  has returned, so it never serves another request and a streaming response (which goes on after the handler) reads
  the store again;
- any write that can change what was read (a grant, a revoke, a suspension, an organization change) empties it, so a
  request that changes access sees the change at once;
- there is no time to live: it is not a cache between requests, so a revoked session, a suspended person or a role
  granted a moment ago is seen by the very next request.

Outside a request (the CLI, the worker, tests of the store) there is no scope and every read goes to the store.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

_MISSING = object()


@dataclass
class RequestScope:
    data: dict[Any, Any] = field(default_factory=dict)
    open: bool = True

    def close(self) -> None:
        self.open = False
        self.data.clear()


_CURRENT: ContextVar[RequestScope | None] = ContextVar("access_request_scope", default=None)


@contextmanager
def request_scope() -> Iterator[RequestScope]:
    """Reuse reads inside this block (one request). A block inside another opens its own, empty scope."""
    scope = RequestScope()
    token = _CURRENT.set(scope)
    try:
        yield scope
    finally:
        scope.close()
        _CURRENT.reset(token)


def _live() -> RequestScope | None:
    scope = _CURRENT.get()
    return scope if scope is not None and scope.open else None


def reused(key: Any, read: Callable[[], Any]) -> Any:
    """``read()`` once per request for ``key``; the value is kept (also None, "not found") until a write or the end."""
    scope = _live()
    if scope is None:
        return read()
    found = scope.data.get(key, _MISSING)
    if found is _MISSING:
        found = scope.data[key] = read()
    return found


def remember(key: Any, value: Any) -> None:
    """A read that was made another way (the joined session lookup) fills the scope for the reads that follow."""
    scope = _live()
    if scope is not None:
        scope.data[key] = value


def forget_all() -> None:
    """Something that changes access was written: the next read goes to the store (emptied in place, so every task of
    the request sees it)."""
    scope = _CURRENT.get()
    if scope is not None:
        scope.data.clear()
