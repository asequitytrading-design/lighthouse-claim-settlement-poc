"""The only way to call a model under assessment (MM10, MG-D8).

A model the register has not allowed may still be called by *its own assessment*. The assessment's job makes a grant: a
random secret whose hash is stored on the assessment row. The grant names the assessment and is held in a context variable
by the job that runs it (and handed to the evaluations it starts through the environment of their child process, where the
``lighthouse eval`` command adopts it). ``ModelPolicy`` asks :func:`allows` before it refuses a model; the answer is yes only when

- the assessment row is *running*, so the grant ends with the job (finished, failed or cancelled);
- the hash of the secret equals the stored hash;
- the model is one of the two the assessment is about, and
- the person calling is the one who started the assessment.

Nothing else sets the variable: the API never does, so the model stays closed to every other entry point.
Only its hash is kept on the assessment row; the secret itself travels in the payloads of the assessment's job and of the evaluations it starts, for the life of the job (no route shows a
payload, and an evaluation's result leaves it out), and is never logged.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Callable, Iterator

ENV = "LIGHTHOUSE_ASSESSMENT_GRANT"


@dataclass(frozen=True)
class Grant:
    assessment_id: str
    secret: str

    def encode(self) -> str:
        return f"{self.assessment_id}:{self.secret}"

    @staticmethod
    def decode(text: str) -> "Grant | None":
        assessment_id, _, secret = (text or "").partition(":")
        return Grant(assessment_id, secret) if assessment_id and secret else None


@dataclass(frozen=True)
class AssessmentState:
    """What the check needs of the assessment row."""

    status: str
    grant_hash: str
    models: tuple[str, ...]
    started_by: str


Lookup = Callable[[str], AssessmentState | None]
_ACTIVE: ContextVar[tuple[Grant, Lookup, str | None] | None] = ContextVar("lighthouse_assessment_grant", default=None)


def new_grant(assessment_id: str) -> Grant:
    return Grant(assessment_id, secrets.token_urlsafe(32))


def hash_of(grant: Grant) -> str:
    return hashlib.sha256(grant.secret.encode()).hexdigest()


@contextmanager
def holding(grant: Grant, lookup: Lookup, principal_id: str | None) -> Iterator[None]:
    """The code inside holds ``grant`` for the person ``principal_id`` (the job's)."""
    token = _ACTIVE.set((grant, lookup, principal_id))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def adopt_from_environment(lookup: Lookup, principal_id: str | None) -> bool:
    """For the child process of an evaluation the assessment started: hold the grant it was given. Returns whether it did."""
    grant = Grant.decode(os.environ.get(ENV, ""))
    if grant is None:
        return False
    _ACTIVE.set((grant, lookup, principal_id))
    return True


def environment_of(grant: Grant) -> dict[str, str]:
    return {ENV: grant.encode()}


def allows(model_key: str) -> bool:
    """Whether the grant held here lets ``model_key`` be called now."""
    held = _ACTIVE.get()
    if held is None:
        return False
    grant, lookup, principal_id = held
    try:
        state = lookup(grant.assessment_id)
    except Exception:  # an assessment that cannot be read opens nothing
        return False
    if state is None or state.status != "running":
        return False
    return (
        hmac.compare_digest(state.grant_hash or "", hash_of(grant))
        and model_key in state.models
        and (principal_id or "") == state.started_by
    )
