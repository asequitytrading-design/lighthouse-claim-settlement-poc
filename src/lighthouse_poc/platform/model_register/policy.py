"""Whether a model may be used, and what happens when it may not (MM8, MG-D2 to MG-D4).

``ModelPolicy`` answers one question for a catalog model and a use (``app``, ``judge`` or ``embedding``): *allowed*, *not
allowed* or *cannot tell*, with the reason in words a person can act on. It is asked where a model is offered
(``OfferedModels``) and again where it is called (``build_chat_model``, ``build_embedding_model``, ``build_judge_binding``),
so the API, the CLI, jobs and agents cannot go round it.

The mode is deployment configuration (``model_register.mode`` in the profile), like access control:

- ``off`` (default): nothing is checked; the register is not even read. The platform behaves as before.
- ``warn``: the same questions are asked; what would be refused is logged (and shown in the Catalog), and the call goes on.
- ``enforce``: what is not allowed is refused. A register that cannot be read keeps its last known state (``ModelRegister``
  is a ``Live`` value); with no state at all, calls are refused.

What cannot be matched is not allowed (MG-D4): a catalog model without a register entry, version or platform. The built-in
test model that makes no model call is always allowed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ...exceptions import LighthouseError
from ...logging_config import get_logger
from .register import RegisterEntry

OFF, WARN, ENFORCE = "off", "warn", "enforce"
MODES = (OFF, WARN, ENFORCE)
ALLOWED, NOT_ALLOWED, CANNOT_TELL = "allowed", "not_allowed", "cannot_tell"
TASK_TYPE = {"chat": "chat", "embeddings": "embeddings"}  # catalog task -> register type
LOG = get_logger("lighthouse_poc.model_register")


class ModelRegisterUnreadable(LighthouseError):
    """The register (or the catalog it is matched against) cannot be read and there is no earlier state to go by
    (mode ``enforce``). Unlike :class:`ModelNotAllowed` this is a state of the system, not an answer about the model:
    the person is told to try again, not to ask for the model to be proposed."""

    def __init__(self, key: str, role: str, reason: str):
        super().__init__(f"The model register could not be read, so {key} was not checked for use as {role}: {reason}")
        self.key, self.role, self.reason = key, role, reason


class ModelNotAllowed(LighthouseError):
    """The register does not allow this model for this use (mode ``enforce``)."""

    def __init__(self, key: str, role: str, reason: str):
        super().__init__(f"The model {key} may not be used as {role}: {reason}")
        self.key, self.role, self.reason = key, role, reason


@dataclass(frozen=True)
class Verdict:
    state: str
    reason: str = ""
    register_id: str | None = None
    retry: bool = False  # cannot tell, and trying again may help (a table that did not answer)

    @property
    def allowed(self) -> bool:
        return self.state == ALLOWED


def _yes(entry: RegisterEntry | None = None) -> Verdict:
    return Verdict(ALLOWED, "", entry.register_id if entry else None)


def _no(reason: str, entry: RegisterEntry | None = None) -> Verdict:
    return Verdict(NOT_ALLOWED, reason, entry.register_id if entry else None)


class ModelPolicy:
    """Built from a (live) profile; cheap to make, reads what the profile already follows."""

    def __init__(self, profile: Any):
        self._profile = profile

    @property
    def mode(self) -> str:
        return getattr(getattr(self._profile, "model_register", None), "mode", OFF)

    # ---------------------------------------------------------------- the question
    def verdict(self, key: str, role: str) -> Verdict:
        """The answer for ``key`` used as ``role``, whatever the mode (the mode decides what is done with it)."""
        route = self._profile.models.get(key)
        if route is not None and route.kind == "mock":
            return _yes()
        if role in ("app", "embedding") and self._assessed(
            key
        ):  # MM10, MG-D8: a model under assessment, called by its own assessment
            return _yes()
        register = getattr(self._profile, "register", None)
        if self.mode == ENFORCE and not self._settle(register):
            return Verdict(CANNOT_TELL, "the register or the catalog could not be read", retry=True)
        entry = self._catalog_entry(key)
        if entry is None:
            return _no(f"{key} is not in the catalog, so no register entry can allow it")
        found = register.get() if register is not None else None
        if found is None:
            if register is None:
                return Verdict(CANNOT_TELL, "there is no register here")
            return Verdict(CANNOT_TELL, "the register could not be read", retry=True)
        if not entry.register_id:
            return _no(f"{key} names no register entry")
        approved = found.get(entry.register_id)
        if approved is None:
            return _no(f"its register entry ({entry.register_id}) no longer exists")
        if approved.status != "allowed":
            state = (
                "an approval the council has not confirmed yet" if approved.status == "to_confirm" else approved.status
            )
            waiting = " and waits for the council" if approved.status in ("proposed", "to_confirm") else ""
            return _no(f"its register entry ({approved.label()}) is {state}{waiting}", approved)
        wanted = TASK_TYPE.get(entry.task)
        if wanted != approved.type:
            return _no(f"its register entry is a {approved.type} model, {key} is a {entry.task} model", approved)
        if role not in approved.uses:
            return _no(f"the register does not allow {approved.label()} as {role}", approved)
        version = entry.model_version or ""
        if not approved.rule.matches(version):
            if approved.versions and not version:
                return _no(f"{key} names no version, and the register allows {approved.versions}", approved)
            if not approved.versions:
                return _no(f"{key} names version {version}, and the register entry has no version", approved)
            return _no(f"version {version} is outside what the register allows ({approved.versions})", approved)
        if approved.platforms:
            platform = (entry.platform or "").strip()
            allowed = {" ".join(p.split()).casefold() for p in approved.platforms}
            if not platform:
                return _no(
                    f"{key} names no platform, and the register allows {', '.join(approved.platforms)}", approved
                )
            if " ".join(platform.split()).casefold() not in allowed:
                return _no(
                    f"platform {platform} is not one the register allows ({', '.join(approved.platforms)})", approved
                )
        return _yes(approved)

    def model_verdict(self, key: str) -> Verdict:
        """One answer for the model across the uses its catalog entry says (for the Catalog's badge): the first use that is
        not allowed decides; *cannot tell* when the register cannot be read."""
        entry = self._catalog_entry(key)
        roles = entry.roles if entry is not None and entry.roles else ("app",)
        first_bad: Verdict | None = None
        for role in roles:
            found = self.verdict(key, role)
            if found.state == CANNOT_TELL:
                return found
            if not found.allowed and first_bad is None:
                first_bad = found
        return first_bad or _yes()

    # ---------------------------------------------------------------- what is done with it
    def offered(self, key: str, role: str | None = None) -> bool:
        """Whether people may be offered ``key`` (as ``role``, when the list is for one use: answers, judging, embeddings).
        Only ``enforce`` hides anything; without a role, a model allowed for some use of its catalog entry is offered."""
        if self.mode != ENFORCE:
            return True
        if role is not None:
            return self.verdict(key, role).allowed
        entry = self._catalog_entry(key)
        roles = entry.roles if entry is not None and entry.roles else ("app",)
        return any(self.verdict(key, r).allowed for r in roles)

    def require(self, key: str, role: str) -> None:
        """Called where a model is built for a call: refuse in ``enforce``, log in ``warn``, nothing in ``off``."""
        if self.mode == OFF:
            return
        found = self.verdict(key, role)
        if found.allowed:
            return
        refused = self.mode == ENFORCE
        LOG.warning(
            "model_call_refused" if refused else "model_call_not_allowed",
            extra={
                "model_key": key,
                "reason": f"{role}: {found.reason}",
                "kpi_name": "model_calls_refused" if refused else "model_calls_not_allowed_warned",
                "kpi_value": 1,
            },
        )
        if refused and found.state == CANNOT_TELL and found.retry:
            raise ModelRegisterUnreadable(key, role, found.reason)
        if refused:
            raise ModelNotAllowed(key, role, found.reason)

    # ---------------------------------------------------------------- internals
    @staticmethod
    def _assessed(key: str) -> bool:
        from ..model_assessment.grant import allows

        return allows(key)

    def _settle(self, register) -> bool:
        """In ``enforce`` the first answer waits for both tables: on a SQL warehouse they are read in the background, and
        answering from the files' catalog before it has been read would call an allowed model "not in the register"."""
        for live in (getattr(self._profile, "catalog", None), register):
            if live is not None and not live.settle():
                return False
        return True

    def _catalog_entry(self, key: str):
        from ..model_admin import catalog_entries

        return next((e for e in catalog_entries(self._profile) if e.key == key), None)


def require_model(profile: Any, key: str, role: str) -> None:
    """The check at a place that builds a model for a call. ``off`` costs one attribute read."""
    if getattr(getattr(profile, "model_register", None), "mode", OFF) == OFF:
        return
    ModelPolicy(profile).require(key, role)
