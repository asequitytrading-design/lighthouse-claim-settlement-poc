"""Code scan: workspace-specific literals outside ``config/workspace.yaml``.

A literal that belongs to one workspace (host, workspace or space ID, an e-mail address) must live
only in the workspace file, so moving to another workspace means editing one file. Hosts, IDs and
e-mail addresses are BLOCKING (status MISSING): they also must never be committed to this public
repository. Catalog names and ``system.ai.*`` model services are ADVISORY (status UNKNOWN) until
every consumer reads the workspace file.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import yaml

from ...exceptions import ConfigurationError
from ...logging_config import get_logger
from .findings import MISSING, UNKNOWN, DoctorFinding

LOGGER = get_logger(__name__)

SCAN_ROOTS = ("src", "config", "notebooks", "scripts", "web/src", "databricks.yml")
EXCLUDED_DIRS = {"docs", "tests", "seed", "node_modules", "__pycache__", "dist", "build", ".venv", "alembic/versions"}
EXCLUDED_FILES = {"config/workspace.yaml", "config/workspace.suggested.yaml", "config/doctor_allowlist.yaml"}
TEXT_SUFFIXES = {
    ".py",
    ".yaml",
    ".yml",
    ".json",
    ".toml",
    ".sql",
    ".sh",
    ".ps1",
    ".ts",
    ".tsx",
    ".js",
    ".html",
    ".cfg",
    ".txt",
    ".md",
}
MAX_BYTES = 1_000_000
RESERVED_DOMAINS = ("example.com", "example.org", "example.net", ".invalid", ".test", ".example", ".localhost")


@dataclass(frozen=True)
class _Rule:
    kind: str  # key used by the allow-list
    item: str  # report label
    pattern: re.Pattern
    status: str
    replace_with: str
    note: str = ""  # shown in 'found'; never a request for the administrator
    suffixes: tuple[str, ...] | None = None  # only these file types (None: every scanned type)
    skip_comments: bool = False  # advisory rules: a comment is not a consumer


RULES = (
    _Rule(
        "host",
        "workspace host",
        re.compile(
            r"https?://[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?:cloud\.databricks\.com|azuredatabricks\.net|"
            r"gcp\.databricks\.com)"
        ),
        MISSING,
        "move to config/workspace.yaml key host",
    ),
    _Rule(
        "id",
        "workspace or space ID",
        re.compile(r"(?i)\b(?:workspace|space)[_-]?id\b[\"']?\s*[:=]\s*[\"']?[0-9a-f]{6,}"),
        MISSING,
        "set it through config/workspace.yaml or the setup step, never in a tracked file",
    ),
    _Rule(
        "email",
        "e-mail address",
        re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"),
        MISSING,
        "remove it (use a role or the placeholder lighthouse-seed)",
    ),
    _Rule(
        "system_ai",
        "system.ai model service",
        re.compile(r"\bsystem\.ai\.[A-Za-z0-9_.-]+"),
        UNKNOWN,
        "move to config/workspace.yaml key model_routes.<logical-model>",
        "advisory until every consumer reads config/workspace.yaml",
        skip_comments=True,
    ),
    _Rule(
        "catalog",
        "catalog name",
        re.compile(r"(?:LIGHTHOUSE_CATALOG:-|\bcatalog:\s*)(?![$<\s])([A-Za-z_][\w-]*)"),
        UNKNOWN,
        "pass the existing catalog with --catalog (never hard-code it)",
        "advisory until every consumer takes the catalog from the command line",
        suffixes=(".yaml", ".yml", ".json", ".toml"),
        skip_comments=True,
    ),
)


class CodeScanner:
    """Walks tracked source files and reports workspace-specific literals (read-only)."""

    def __init__(self, root: Path, allowlist: Path | None = None):
        self.root = Path(root)
        self._allow = self._load_allowlist(allowlist)

    def scan(self) -> list[DoctorFinding]:
        findings: list[DoctorFinding] = []
        for path in self._files():
            relative = path.relative_to(self.root).as_posix()
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError as exc:
                LOGGER.warning("doctor_scan_unreadable", extra={"file": relative, "error_type": type(exc).__name__})
                continue
            for number, line in enumerate(text.splitlines(), start=1):
                comment = line.lstrip().startswith(("#", "//"))
                for rule in RULES:
                    if (rule.skip_comments and comment) or (rule.suffixes and path.suffix not in rule.suffixes):
                        continue
                    for match in rule.pattern.finditer(line):
                        value = match.group(0)
                        if self._ignored(rule, value, relative):
                            continue
                        findings.append(
                            DoctorFinding(
                                item=rule.item,
                                file=relative,
                                line=number,
                                value_in_file=value,
                                found_in_workspace=rule.note,
                                replace_with=rule.replace_with,
                                status=rule.status,
                            )
                        )
        return findings

    # ------------------------------------------------------------------ helpers
    def _files(self) -> Iterator[Path]:
        for entry in SCAN_ROOTS:
            base = self.root / entry
            candidates = [base] if base.is_file() else sorted(base.rglob("*")) if base.is_dir() else []
            for path in candidates:
                if not path.is_file() or path.suffix not in TEXT_SUFFIXES:
                    continue
                relative = path.relative_to(self.root).as_posix()
                if relative in EXCLUDED_FILES or self._excluded_dir(relative):
                    continue
                try:
                    if path.stat().st_size > MAX_BYTES:
                        continue
                except OSError:
                    continue
                yield path

    @staticmethod
    def _excluded_dir(relative: str) -> bool:
        padded = f"/{relative}/"
        return any(f"/{excluded}/" in padded for excluded in EXCLUDED_DIRS)

    def _ignored(self, rule: _Rule, value: str, relative: str) -> bool:
        if rule.kind == "email" and value.lower().endswith(RESERVED_DOMAINS):
            return True
        return any(
            fnmatch.fnmatch(relative, entry["path"]) and (not entry["kinds"] or rule.kind in entry["kinds"])
            for entry in self._allow
        )

    @staticmethod
    def _load_allowlist(path: Path | None) -> list[dict]:
        if path is None or not Path(path).is_file():
            return []
        try:
            data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ConfigurationError(f"Doctor allow-list {path} is not valid YAML") from exc
        entries = []
        for raw in data.get("allow") or []:
            if not isinstance(raw, dict) or not raw.get("path") or not raw.get("reason"):
                raise ConfigurationError(f"Doctor allow-list {path}: every entry needs 'path' and 'reason'")
            entries.append({"path": str(raw["path"]), "kinds": list(raw.get("kinds") or [])})
        return entries
