"""Hand-over zip hygiene: doctor output identifies the workspace and never ships."""

import importlib.util
import io
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_handover", ROOT / "scripts" / "build_handover.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def _zip(names):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            archive.writestr(f"{module.NAME}/{name}", "ok\n")
    return zipfile.ZipFile(io.BytesIO(buffer.getvalue()))


def test_doctor_out_is_excluded_from_the_archive():
    assert not module.shipped("doctor-out/doctor-report.md")


def test_internal_design_and_plan_documents_are_excluded():
    assert not module.shipped("docs/superpowers/plans/2026-12-01-workspace-doctor.md")
    assert not module.shipped("docs/superpowers/specs/2026-12-01-workspace-doctor-design.md")


def test_scan_flags_doctor_output_in_a_zip():
    found = module.scan(
        _zip(["doctor-out/doctor-report.md", "config/workspace.suggested.yaml", "RELEASE_NOTES.md"]), []
    )
    assert sum("doctor output" in line for line in found) == 2 and not any("RELEASE_NOTES" in line for line in found)


def test_scan_passes_a_clean_zip():
    assert module.scan(_zip(["RELEASE_NOTES.md", "config/workspace.yaml"]), []) == []
