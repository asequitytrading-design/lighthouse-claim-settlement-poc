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
            archive.writestr(name, "ok\n")
    return zipfile.ZipFile(io.BytesIO(buffer.getvalue()))


def test_doctor_out_is_excluded_from_the_archive():
    assert "doctor-out" in module.EXCLUDE


def test_internal_design_and_plan_documents_are_excluded():
    assert "docs/superpowers" in module.EXCLUDE


def test_scan_flags_doctor_output_in_a_zip():
    found = module.scan(_zip(["p/doctor-out/doctor-report.md", "p/workspace.suggested.yaml", "p/README.md"]), [])
    assert len(found) == 2 and all("doctor output" in line for line in found)


def test_scan_passes_a_clean_zip():
    assert module.scan(_zip(["p/README.md", "p/config/workspace.yaml"]), []) == []
