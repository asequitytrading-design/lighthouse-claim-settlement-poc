"""MLflow Prompt Registry adapter."""

import logging
from dataclasses import dataclass

import mlflow

from .exceptions import PromptRegistryError
from .prompt_index.changes import changing


@dataclass(frozen=True)
class PromptReference:
    name: str
    version: str
    uri: str


def _reference(name: str, version) -> PromptReference:
    return PromptReference(name, str(version), f"prompts:/{name}/{version}")


class MLflowPromptRegistry:
    lists_aliases = True  # ``versions`` answers each version with its aliases: no extra call for the published one

    def __init__(self, logger: logging.Logger):
        self._logger = logger

    def register(self, name: str, template: str, change_note: str, tags=None) -> PromptReference:
        try:
            with changing(name):
                prompt = mlflow.genai.register_prompt(
                    name=name, template=template, commit_message=change_note, tags=tags or {}
                )
            result = _reference(name, prompt.version)
            self._logger.info("prompt_registered", extra={"prompt_name": name, "prompt_version": result.version})
            return result
        except Exception as exc:
            self._logger.exception("prompt_registration_failed", extra={"prompt_name": name})
            raise PromptRegistryError(f"Could not register {name}") from exc

    def latest(self, name: str):
        """Highest registered version, or None when the prompt does not exist yet.

        Uses search_prompt_versions rather than the ``@latest`` alias: Unity Catalog has no
        implicit ``latest`` alias and answers NOT_FOUND, which is indistinguishable from a
        missing prompt. A missing prompt raises RESOURCE_DOES_NOT_EXIST (MLflow server) or
        NOT_FOUND (Unity Catalog) from the search itself.
        """
        versions = self.versions(name)
        return self.load(name, str(versions[0].version)) if versions else None

    def versions(self, name: str, strict: bool = False) -> list:
        """All registered versions, newest first; empty when the prompt does not exist.

        Entries are MLflow PromptVersion objects (version, commit_message, aliases,
        creation_timestamp, tags). Alias data depends on the backend returning it.

        ``strict`` is for the prompt index (PF12): a version whose details or aliases could not be read raises
        ``PromptRegistryError`` instead of being returned without them (a page may show a version without its
        aliases; the index must not store "not published" for a read that failed).
        """
        try:
            client = mlflow.MlflowClient()
            versions, token = [], None
            while True:
                page = client.search_prompt_versions(name, page_token=token)
                versions.extend(page)
                token = getattr(page, "token", None)
                if not token:
                    break
        except Exception as exc:
            from mlflow.exceptions import MlflowException

            if isinstance(exc, MlflowException) and exc.error_code in {"RESOURCE_DOES_NOT_EXIST", "NOT_FOUND"}:
                return []
            self._logger.exception("prompt_versions_lookup_failed", extra={"prompt_name": name})
            raise PromptRegistryError(f"Could not list versions of {name}") from exc
        return sorted(self._completed(client, name, versions, strict), key=lambda v: int(v.version), reverse=True)

    def _completed(self, client, name: str, versions: list, strict: bool = False) -> list:
        """The search results with what they lack, in as few calls as possible (X-111).

        A search answers a version's template and tags but, on the MLflow server, no aliases: those come from one
        read of the prompt's alias map. A version is fetched by itself only when the search left out its template
        or tags, or when the alias map cannot be read.
        """
        if not versions or getattr(client, "get_prompt_version", None) is None:
            return versions
        aliases: dict[str, list[str]] | None = {}
        if any(getattr(v, "aliases", None) for v in versions):
            aliases = None  # the search filled them in
        else:
            aliases = self._alias_map(client, name)
            if aliases is None:
                return self._with_details(client, name, versions, strict)
        completed = []
        for version in versions:
            if aliases is not None:
                version.aliases = aliases.get(str(version.version), [])
            if not getattr(version, "template", None) or not getattr(version, "tags", None):
                found = self._with_details(client, name, [version], strict)[0]
                if aliases is not None and not getattr(found, "aliases", None):
                    found.aliases = version.aliases
                version = found
            completed.append(version)
        return completed

    def _alias_map(self, client, name: str) -> dict[str, list[str]] | None:
        """``{version: [alias]}`` of one prompt, or None when the backend cannot answer it in one call."""
        try:
            found = client._get_registry_client().get_registered_model(name).aliases
            by_version: dict[str, list[str]] = {}
            for alias, version in dict(found).items():
                by_version.setdefault(str(version), []).append(alias)
            return by_version
        except Exception as exc:  # Unity Catalog may answer prompts only through the version calls
            self._logger.info("prompt_alias_map_unread", extra={"prompt_name": name, "error_type": type(exc).__name__})
            return None

    def _with_details(self, client, name: str, versions: list, strict: bool = False) -> list:
        """search_prompt_versions omits aliases (MLflow server); fetch each version fully. Not strict: a version that
        cannot be fetched keeps its search entry (aliases are a display detail); strict: the failure is raised."""
        getter = getattr(client, "get_prompt_version", None)
        if getter is None:
            return versions
        detailed = []
        for version in versions:
            try:
                detailed.append(getter(name, version.version))
            except Exception as exc:  # keep the search entry; aliases are a display detail
                if strict:
                    raise PromptRegistryError(f"Could not read version {version.version} of {name}") from exc
                self._logger.warning(
                    "prompt_version_details_failed",
                    exc_info=True,
                    extra={"prompt_name": name, "prompt_version": str(version.version)},
                )
                detailed.append(version)
        return detailed

    def delete_version(self, name: str, version: str) -> None:
        """Remove one version from the registry (its text, tags and the version itself). The caller checks
        first that nothing relies on it; the registry refuses to delete a version that still has an alias."""
        try:
            with changing(name):
                mlflow.MlflowClient().delete_prompt_version(name, str(version))
        except Exception as exc:
            self._logger.exception(
                "prompt_version_delete_failed", extra={"prompt_name": name, "prompt_version": str(version)}
            )
            raise PromptRegistryError(f"Could not delete {name} version {version}") from exc
        self._logger.info("prompt_version_deleted", extra={"prompt_name": name, "prompt_version": str(version)})

    def delete_alias(self, name: str, alias: str) -> None:
        try:
            with changing(name):
                mlflow.MlflowClient().delete_prompt_alias(name, alias)
        except Exception as exc:
            self._logger.exception("prompt_alias_delete_failed", extra={"prompt_name": name})
            raise PromptRegistryError(f"Could not remove @{alias} from {name}") from exc

    def delete_prompt(self, name: str) -> None:
        """Remove the prompt itself; its versions must be deleted first."""
        try:
            with changing(name):
                mlflow.MlflowClient().delete_prompt(name)
        except Exception as exc:
            self._logger.exception("prompt_delete_failed", extra={"prompt_name": name})
            raise PromptRegistryError(f"Could not delete {name}") from exc
        self._logger.info("prompt_deleted", extra={"prompt_name": name})

    def prompt_tags(self, name: str) -> dict:
        """Tags of the prompt itself (not of a version); empty when it has none or does not exist."""
        try:
            return dict(getattr(mlflow.MlflowClient().get_prompt(name), "tags", None) or {})
        except Exception:
            self._logger.warning("prompt_tags_lookup_failed", exc_info=True, extra={"prompt_name": name})
            return {}

    def set_prompt_tag(self, name: str, key: str, value: str) -> None:
        try:
            with changing(name):
                mlflow.MlflowClient().set_prompt_tag(name, key, value)
        except Exception as exc:
            self._logger.exception("prompt_tag_failed", extra={"prompt_name": name})
            raise PromptRegistryError(f"Could not tag {name}") from exc

    def load_alias(self, name: str, alias: str):
        try:
            prompt = mlflow.genai.load_prompt(name_or_uri=f"prompts:/{name}@{alias}")
        except Exception as exc:
            self._logger.exception(
                "prompt_alias_load_failed", extra={"prompt_name": name, "prompt_version": f"@{alias}"}
            )
            raise PromptRegistryError(f"Could not load {name}@{alias}") from exc
        self._logger.info("prompt_loaded", extra={"prompt_name": name, "prompt_version": str(prompt.version)})
        return prompt

    def register_if_changed(
        self, name: str, template: str, change_note: str, tags=None
    ) -> tuple[PromptReference, bool]:
        """Register a new version only when the template differs from the latest one.

        Versions are immutable, so repeated CI deploys of an unchanged template reuse the
        existing version instead of creating identical versions.
        """
        current = self.latest(name)
        if current is not None and current.template == template:
            ref = _reference(name, current.version)
            self._logger.info("prompt_unchanged", extra={"prompt_name": name, "prompt_version": ref.version})
            return ref, False
        return self.register(name, template, change_note, tags), True

    def load(self, name: str, version: str):
        try:
            prompt = mlflow.genai.load_prompt(name_or_uri=f"prompts:/{name}/{version}")
            self._logger.info("prompt_loaded", extra={"prompt_name": name, "prompt_version": version})
            return prompt
        except Exception as exc:
            self._logger.exception("prompt_load_failed", extra={"prompt_name": name, "prompt_version": version})
            raise PromptRegistryError(f"Could not load {name} version {version}") from exc
