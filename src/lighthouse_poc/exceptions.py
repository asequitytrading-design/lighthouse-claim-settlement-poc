"""Typed application failures."""


class LighthouseError(Exception):
    """Base failure."""


class ConfigurationError(LighthouseError):
    """Environment profile is missing, malformed or references unset variables."""


class DatasetStoreUnavailable(ConfigurationError):
    """This environment has no place for evaluation datasets (they need a Unity Catalog prompt
    name, catalog.schema.name; the open-source MLflow registry has none). Pages list what they can
    and say datasets are not available here (DatasetStore port; own dataset tables are item B6)."""


class PromptRegistryError(LighthouseError):
    """Prompt registry failed."""


class PromptVersionNotFound(LighthouseError):
    """The prompt has no version with this number (never registered, or deleted before retiring existed)."""


class PromptRetireRefused(LighthouseError):
    """A prompt or version is not retired while something relies on it: an agent that runs it, a saved
    configuration that pins it, an evaluation queued or running, the app itself; or it is retired already
    (retired is final, ADR-037). ``reasons`` name each of them; the message says what to do first."""

    def __init__(self, message: str, reasons: list[str], steps: list[str] | None = None):
        super().__init__(message)
        self.reasons, self.steps = reasons, steps or []


class ModelInvocationError(LighthouseError):
    """Model gateway call failed.

    ``category`` is a stable, log-safe label (auth, permission, not_found, rate_limit,
    timeout, connection, bad_request, upstream, empty_response, client_init, unknown).
    """

    def __init__(self, message: str, category: str = "unknown"):
        super().__init__(message)
        self.category = category


class GatewayAdminError(LighthouseError):
    """Nebula could not change or read the AI gateway's settings (GatewayAdmin port, ADR-039).

    ``code`` is a stable, log-safe label: off, unreachable, not_allowed, refused, registry_unavailable.
    """

    code = "refused"


class GatewayAdminOff(GatewayAdminError):
    """This environment does not manage its gateway (gateway.admin.kind: none)."""

    code = "off"


class GatewayAdminUnreachable(GatewayAdminError):
    """The gateway's Admin API did not answer, or answered with a server error."""

    code = "unreachable"


class GatewayAdminNotAllowed(GatewayAdminError):
    """The gateway's Admin API refused our account."""

    code = "not_allowed"


class GatewayRegistryUnavailable(GatewayAdminError):
    """The Agent Registry cannot be read, so nothing in the gateway is compared or changed."""

    code = "registry_unavailable"


class OutputValidationError(LighthouseError):
    """Output contract failed."""


class StudioNotPublished(LighthouseError):
    """The studio has no approved prompt version to work with."""


class AgentStopped(LighthouseError):
    """An administrator stopped the agent, or it is paused (AG7)."""


class EvaluationError(LighthouseError):
    """Evaluation failed."""
