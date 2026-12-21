"""Where scorer files live (ScorerStore port, US3, ADR-030; docs/portability.md port 16).

A scorer version is one small YAML file, kept outside git and outside the deployed package, so a scorer
changes without a release. A file is written once and never changed or deleted. Chosen per profile:

  platform.scorer_store: local       folder (``platform.scorer_root``, relative to the project)
                         s3          s3://bucket/prefix   (AWS credentials from the environment or role)
                         uc_volume   /Volumes/<catalog>/<schema>/<volume>[/folder]
                         none        scorers cannot be saved or read here

Keys are ``<org>/<use case>/scorers/<name>/v<N>.yaml``, relative to the root: the tables hold the key
only, so the files can move to other storage without changing a row.
"""

from __future__ import annotations

import io
import os
import re
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from ..config import PROJECT_ROOT, PlatformConfig
from ..exceptions import ConfigurationError, LighthouseError

_KEY = re.compile(
    r"^[a-z0-9][a-z0-9_-]{0,99}/[a-z0-9][a-z0-9_-]{0,99}/scorers/[a-z][a-z0-9_]{0,63}/v[1-9][0-9]{0,5}\.yaml$"
)


class ScorerStoreUnavailable(LighthouseError):
    """The storage is not configured, not reachable or refuses access."""


class ScorerFileExists(LighthouseError):
    """This version's file exists already; files are never overwritten."""


class ScorerFileMissing(LighthouseError):
    """A recorded version has no file in the storage."""


def scorer_key(org_id: str, use_case_id: str, name: str, version: int) -> str:
    return _checked(f"{org_id}/{use_case_id}/scorers/{name}/v{version}.yaml")


def _checked(key: str) -> str:
    """No key leaves the root (``..``, absolute paths), whoever made it."""
    if not _KEY.fullmatch(key):
        raise ValueError("a scorer name has lower-case letters, digits and underscores and starts with a letter")
    return key


class ScorerStore(ABC):
    """Port: write once, read. Raises the typed errors above, never a vendor error."""

    kind: str = "abstract"

    def create(self, key: str, content: bytes) -> None:
        """Write a new file; ScorerFileExists when the key is taken (also by a concurrent writer)."""
        self._create(_checked(key), content)

    def read(self, key: str) -> bytes:
        return self._read(_checked(key))

    @abstractmethod
    def _create(self, key: str, content: bytes) -> None: ...

    @abstractmethod
    def _read(self, key: str) -> bytes: ...


class NoScorerStore(ScorerStore):
    kind = "none"

    def _create(self, key: str, content: bytes) -> None:
        raise ScorerStoreUnavailable("platform.scorer_store is none in this profile")

    def _read(self, key: str) -> bytes:
        raise ScorerStoreUnavailable("platform.scorer_store is none in this profile")


class LocalScorerStore(ScorerStore):
    kind = "local"

    def __init__(self, root: str | Path):
        self.root = Path(root) if Path(root).is_absolute() else PROJECT_ROOT / root

    def _create(self, key: str, content: bytes) -> None:
        target = self.root / key
        temporary = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
                temporary = f.name
                f.write(content)
            os.link(temporary, target)  # appears complete or not at all; fails when it exists
        except FileExistsError as exc:
            raise ScorerFileExists(key) from exc
        except OSError as exc:
            raise ScorerStoreUnavailable(f"cannot write to the scorer folder ({type(exc).__name__})") from exc
        finally:
            if temporary:
                Path(temporary).unlink(missing_ok=True)

    def _read(self, key: str) -> bytes:
        try:
            return (self.root / key).read_bytes()
        except FileNotFoundError as exc:
            raise ScorerFileMissing(key) from exc
        except OSError as exc:
            raise ScorerStoreUnavailable(f"cannot read the scorer folder ({type(exc).__name__})") from exc


class S3ScorerStore(ScorerStore):
    kind = "s3"

    def __init__(self, root: str, client: Any = None):
        match = re.fullmatch(r"s3://([a-z0-9][a-z0-9.-]+)(?:/(.*))?", root)
        if not match:
            raise ConfigurationError("platform.scorer_root must be s3://bucket[/prefix] for scorer_store s3")
        self.bucket, self.prefix = match[1], (match[2] or "").strip("/")
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            try:
                import boto3
            except ImportError as exc:
                raise ConfigurationError("scorer_store s3 needs the boto3 package") from exc
            self._client = boto3.client("s3")
        return self._client

    def _path(self, key: str) -> str:
        return f"{self.prefix}/{key}" if self.prefix else key

    @staticmethod
    def _code(exc: Exception) -> str:
        return str((getattr(exc, "response", None) or {}).get("Error", {}).get("Code", ""))

    def _create(self, key: str, content: bytes) -> None:
        client = self.client
        try:
            client.put_object(
                Bucket=self.bucket, Key=self._path(key), Body=content, ContentType="application/yaml", IfNoneMatch="*"
            )  # only when the key is free
        except Exception as exc:
            if self._code(exc) in ("PreconditionFailed", "ConditionalRequestConflict", "412", "409"):
                raise ScorerFileExists(key) from exc
            raise ScorerStoreUnavailable(f"S3 write failed ({self._code(exc) or type(exc).__name__})") from exc

    def _read(self, key: str) -> bytes:
        client = self.client
        try:
            return client.get_object(Bucket=self.bucket, Key=self._path(key))["Body"].read()
        except Exception as exc:
            if self._code(exc) in ("NoSuchKey", "404"):
                raise ScorerFileMissing(key) from exc
            raise ScorerStoreUnavailable(f"S3 read failed ({self._code(exc) or type(exc).__name__})") from exc


class VolumeScorerStore(ScorerStore):
    """A Unity Catalog volume through the Files API (works in Databricks Apps, where /Volumes is not mounted)."""

    kind = "uc_volume"

    def __init__(self, root: str, files: Any = None):
        if not re.fullmatch(r"/Volumes(/[^/]+){3,}/?", root) or ".." in root.split("/"):
            raise ConfigurationError(
                "platform.scorer_root must be /Volumes/<catalog>/<schema>/<volume> for scorer_store uc_volume"
            )
        self.root, self._files = root.rstrip("/"), files

    @property
    def files(self) -> Any:
        if self._files is None:
            from databricks.sdk import WorkspaceClient

            self._files = WorkspaceClient().files
        return self._files

    def _create(self, key: str, content: bytes) -> None:
        from databricks.sdk.errors import ResourceConflict

        path = f"{self.root}/{key}"
        try:
            self.files.create_directory(path.rsplit("/", 1)[0])
            self.files.upload(path, io.BytesIO(content), overwrite=False)
        except ResourceConflict as exc:
            raise ScorerFileExists(key) from exc
        except Exception as exc:
            raise ScorerStoreUnavailable(f"volume write failed ({type(exc).__name__})") from exc

    def _read(self, key: str) -> bytes:
        from databricks.sdk.errors import NotFound

        try:
            return self.files.download(f"{self.root}/{key}").contents.read()
        except NotFound as exc:
            raise ScorerFileMissing(key) from exc
        except Exception as exc:
            raise ScorerStoreUnavailable(f"volume read failed ({type(exc).__name__})") from exc


SCORER_STORES = {store.kind: store for store in (LocalScorerStore, S3ScorerStore, VolumeScorerStore)}


def build_scorer_store(platform: PlatformConfig) -> ScorerStore:
    """The store of ``platform.scorer_store`` (docs/required-config.md)."""
    kind = platform.scorer_store
    if kind == NoScorerStore.kind:
        return NoScorerStore()
    if kind not in SCORER_STORES:
        raise ConfigurationError(f"platform.scorer_store must be one of {['none', *SCORER_STORES]}, not {kind!r}")
    if not platform.scorer_root:
        raise ConfigurationError(f"platform.scorer_root is required for scorer_store {kind}")
    return SCORER_STORES[kind](platform.scorer_root)
