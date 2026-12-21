"""Doctor report: terminal table, ``doctor-report.md`` and ``workspace.suggested.yaml``.

Everything written for people passes through ``scrub``: e-mail addresses are shortened to
``name@…`` and Databricks tokens are cut, so a report can be forwarded to a client administrator.
The suggested YAML carries the values found in the workspace (never secret values: the doctor only
reads that a secret exists) and is written under the output directory only, never over a tracked file.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Mapping

import yaml

from .findings import MISSING, OK, UNKNOWN, DoctorFinding

REPORT_FILE = "doctor-report.md"
SUGGESTED_FILE = "workspace.suggested.yaml"
_EMAIL = re.compile(r"([A-Za-z0-9._%+-]+)@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_TOKEN = re.compile(r"\b(dapi|dose|dkea)[A-Za-z0-9_-]+|\bBearer\s+\S+")

MANUAL_STEPS = (
    'Install Python 3.12 and the Databricks CLI; unzip the hand-over; `pip install -e ".[platform,app]"`.',
    "Log in: `databricks auth login --host <client-workspace-url> --profile <name>` (you choose the profile).",
    "Fill `config/workspace.yaml` with the client's values (placeholders are reported as differences).",
    "Run: `lighthouse --profile databricks platform doctor --catalog <existing catalog> --prefix <prefix> "
    "--warehouse <warehouse id> --databricks-profile <name>`.",
    'Read `doctor-out/doctor-report.md`, send its "Ask your administrator" section, apply '
    "`doctor-out/workspace.suggested.yaml` to `config/workspace.yaml`, and run the doctor again until "
    "nothing is MISSING.",
)


def scrub(text: str) -> str:
    """Shorten e-mail addresses to ``name@…`` and cut Databricks tokens."""
    return _TOKEN.sub(lambda m: (m.group(1) + "…") if m.group(1) else "Bearer …", _EMAIL.sub(r"\1@…", text))


class DoctorReport:
    def __init__(self, findings: list[DoctorFinding], user_hint: str = ""):
        self.findings = list(findings)
        self.user_hint = user_hint

    @property
    def ok(self) -> bool:
        return not any(f.status == MISSING for f in self.findings)

    def counts(self) -> dict[str, int]:
        return {status: sum(1 for f in self.findings if f.status == status) for status in (OK, MISSING, UNKNOWN)}

    # ------------------------------------------------------------------ terminal
    def render(self, out: Callable[[str], None] = print) -> bool:
        """Print the table and the administrator requests; True when nothing is MISSING."""
        for f in self.findings:
            out(scrub(f"{f.status:<8} {f.item:<26} {self._where(f):<34} {self._values(f)}"))
        missing = [f for f in self.findings if f.status == MISSING and f.ask]
        unknown = [f for f in self.findings if f.status == UNKNOWN and f.ask]
        if missing:
            out("\nAsk the workspace administrator (the setup stops at these points):")
            for f in missing:
                out(scrub(f"  - {f.item}: {f.ask}"))
        if unknown:
            out("\nVerified when the step runs; if it fails, ask for:")
            for f in unknown:
                out(scrub(f"  - {f.item}: {f.ask}"))
        if self.ok:
            out("\nDoctor: nothing missing.")
        return self.ok

    @staticmethod
    def _where(f: DoctorFinding) -> str:
        return f"{f.file}:{f.line}" if f.file and f.line else f.file

    @staticmethod
    def _values(f: DoctorFinding) -> str:
        parts = []
        if f.value_in_file:
            parts.append(f"in file: {f.value_in_file}")
        if f.found_in_workspace:
            parts.append(f"found: {f.found_in_workspace}")
        if f.replace_with:
            parts.append(f"replace with: {f.replace_with}")
        return " | ".join(parts)

    # ------------------------------------------------------------------ files
    def write_markdown(self, directory: Path) -> Path:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        counts = self.counts()
        lines = [
            "# Workspace doctor report",
            "",
            f"Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}"
            + (f" · signed in as {self.user_hint}" if self.user_hint else ""),
            "",
            f"**{counts[MISSING]} MISSING · {counts[UNKNOWN]} UNKNOWN · {counts[OK]} OK**",
            "",
            "## Findings",
            "",
            "| Status | Item | File:line | Value in the file | Found in the workspace | Replace with |",
            "|---|---|---|---|---|---|",
        ]
        for f in self.findings:
            lines.append(
                "| "
                + " | ".join(
                    self._cell(v)
                    for v in (f.status, f.item, self._where(f), f.value_in_file, f.found_in_workspace, f.replace_with)
                )
                + " |"
            )
        missing = [f for f in self.findings if f.status == MISSING and f.ask]
        unknown = [f for f in self.findings if f.status == UNKNOWN and f.ask]
        lines += ["", "## Ask your administrator", ""]
        lines += [f"- **{f.item}**: {f.ask}" for f in missing] or ["Nothing is missing."]
        if unknown:
            lines += ["", "### Verified when the step runs (ask for these only if the step fails)", ""]
            lines += [f"- **{f.item}**: {f.ask}" for f in unknown]
        lines += ["", "## Run it yourself on the client workspace", ""]
        lines += [f"{i}. {step}" for i, step in enumerate(MANUAL_STEPS, start=1)]
        path = directory / REPORT_FILE
        path.write_text(scrub("\n".join(lines)) + "\n", encoding="utf-8")
        return path

    def write_suggested(self, directory: Path, found: Mapping[str, str]) -> Path:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        header = (
            "# Values the doctor found in the workspace. Review them and copy what applies into\n"
            "# config/workspace.yaml: the doctor never edits tracked files. No secret values here.\n"
        )
        path = directory / SUGGESTED_FILE
        path.write_text(header + yaml.safe_dump(dict(found), sort_keys=False), encoding="utf-8")
        return path

    @staticmethod
    def _cell(value: str) -> str:
        return str(value).replace("|", "\\|").replace("\n", " ")
