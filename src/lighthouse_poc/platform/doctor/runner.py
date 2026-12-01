"""DoctorRunner: workspace config, environment checks, access check and code scan in one run.

Every part runs even when another fails; a part that breaks becomes an UNKNOWN finding (error type
only, never the message) and one log line, so the report is always complete. Read-only.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable

from ...exceptions import ConfigurationError
from ..workspace_config import WorkspaceConfig
from .checks import CONFIG_FILE, Check, default_checks
from .code_scan import CodeScanner
from .findings import MISSING, UNKNOWN, DoctorFinding
from .probe import WorkspaceProbe


@dataclass
class DoctorResult:
    findings: list[DoctorFinding] = field(default_factory=list)
    found: dict[str, str] = field(default_factory=dict)      # values found in the workspace (suggested file)
    user: str = ""


class DoctorRunner:
    def __init__(self, config_loader: Callable[[], WorkspaceConfig], probe: WorkspaceProbe, access,
                 scanner: CodeScanner, logger: logging.Logger, checks: list[Check] | None = None):
        self._load, self._probe, self._access = config_loader, probe, access
        self._scanner, self._logger = scanner, logger
        self._checks = checks if checks is not None else default_checks()

    def run(self) -> DoctorResult:
        result = DoctorResult()
        try:
            config = self._load()
        except ConfigurationError as exc:
            config = None
            result.findings.append(DoctorFinding(
                item="workspace config", file=CONFIG_FILE, found_in_workspace=str(exc), status=MISSING,
                replace_with="copy config/workspace.yaml from the repository and fill it in"))
        if config is not None:
            for check in self._checks:
                try:
                    result.findings += check.run(config, self._probe, result.found)
                except Exception as exc:                      # a check that breaks never hides the others
                    self._logger.warning("doctor_check_error", extra={"check": type(check).__name__,
                                                                      "error_type": type(exc).__name__})
                    result.findings.append(check.failed(config, exc))
        if self._access is not None:
            try:
                result.findings += [DoctorFinding.from_access(r) for r in self._access.run()]
                result.user = getattr(self._access, "user", "") or ""
            except Exception as exc:
                self._logger.warning("doctor_check_error", extra={"check": "access", "error_type": type(exc).__name__})
                result.findings.append(DoctorFinding(item="access check", status=UNKNOWN,
                                                     found_in_workspace=f"could not run ({type(exc).__name__})"))
        try:
            result.findings += self._scanner.scan()
        except Exception as exc:
            self._logger.warning("doctor_check_error", extra={"check": "code_scan", "error_type": type(exc).__name__})
            result.findings.append(DoctorFinding(item="code scan", status=UNKNOWN,
                                                 found_in_workspace=f"could not run ({type(exc).__name__})"))
        missing = sum(1 for f in result.findings if f.status == MISSING)
        self._logger.info("doctor_completed", extra={"kpi_name": "doctor_missing_count", "kpi_value": missing})
        return result
