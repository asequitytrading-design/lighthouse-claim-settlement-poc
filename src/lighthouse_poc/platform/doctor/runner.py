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
    found: dict[str, str] = field(default_factory=dict)  # values found in the workspace (suggested file)
    user: str = ""


class DoctorRunner:
    def __init__(
        self,
        config_loader: Callable[[], WorkspaceConfig],
        probe: WorkspaceProbe,
        access,
        scanner: CodeScanner,
        logger: logging.Logger,
        checks: list[Check] | None = None,
    ):
        self._load, self._probe, self._access = config_loader, probe, access
        self._scanner, self._logger = scanner, logger
        self._checks = checks if checks is not None else default_checks()

    # ------------------------------------------------------------------ parts (one per notebook cell)
    @property
    def checks(self) -> list[Check]:
        return list(self._checks)

    @property
    def access(self):
        return self._access

    def load_config(self) -> tuple[WorkspaceConfig | None, list[DoctorFinding]]:
        """``config/workspace.yaml``, or None plus one MISSING finding when it cannot be read."""
        try:
            return self._load(), []
        except ConfigurationError as exc:
            return None, [
                DoctorFinding(
                    item="workspace config",
                    file=CONFIG_FILE,
                    found_in_workspace=str(exc),
                    status=MISSING,
                    replace_with="copy config/workspace.yaml from the repository and fill it in",
                )
            ]

    def run_check(self, check: Check, config: WorkspaceConfig, found: dict[str, str]) -> list[DoctorFinding]:
        """One environment check; a check that breaks becomes a finding and one log line."""
        try:
            return check.run(config, self._probe, found)
        except Exception as exc:  # a check that breaks never hides the others
            self._logger.warning(
                "doctor_check_error", extra={"check": type(check).__name__, "error_type": type(exc).__name__}
            )
            return [check.failed(config, exc)]

    def run_access(self, *names: str) -> tuple[list[DoctorFinding], str]:
        """The access check (all areas, or only ``names``) and the account it ran as."""
        if self._access is None:
            return [], ""
        try:
            results = self._access.run_only(*names) if names else self._access.run()
        except ValueError:
            raise  # a wrong area name is a programming error
        except Exception as exc:
            self._logger.warning("doctor_check_error", extra={"check": "access", "error_type": type(exc).__name__})
            return [
                DoctorFinding(
                    item="access check", status=UNKNOWN, found_in_workspace=f"could not run ({type(exc).__name__})"
                )
            ], ""
        return [DoctorFinding.from_access(r) for r in results], getattr(self._access, "user", "") or ""

    def scan_code(self) -> list[DoctorFinding]:
        try:
            return self._scanner.scan()
        except Exception as exc:
            self._logger.warning("doctor_check_error", extra={"check": "code_scan", "error_type": type(exc).__name__})
            return [
                DoctorFinding(
                    item="code scan", status=UNKNOWN, found_in_workspace=f"could not run ({type(exc).__name__})"
                )
            ]

    # ------------------------------------------------------------------ the whole run
    def run(self) -> DoctorResult:
        result = DoctorResult()
        config, findings = self.load_config()
        result.findings += findings
        if config is not None:
            for check in self._checks:
                result.findings += self.run_check(check, config, result.found)
        access_findings, result.user = self.run_access()
        result.findings += access_findings
        result.findings += self.scan_code()
        missing = sum(1 for f in result.findings if f.status == MISSING)
        self._logger.info("doctor_completed", extra={"kpi_name": "doctor_missing_count", "kpi_value": missing})
        return result
