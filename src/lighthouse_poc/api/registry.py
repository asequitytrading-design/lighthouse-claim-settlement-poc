"""The Prompt Registry service lives in core (``lighthouse_poc.prompt_service``, Q12: core never imports the API);
the API keeps these names for its routes."""

from ..prompt_service import PUBLISHED_ALIAS, PromptRegistryService, short_name

__all__ = ["PUBLISHED_ALIAS", "PromptRegistryService", "short_name"]
