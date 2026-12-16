"""Phase 9.12: the deployed-release comparison tool, against real builds of the current source."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "scripts" / "compare_release_manifest.py"


def tool():
    spec = importlib.util.spec_from_file_location("compare_release_manifest", TOOL)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def build_manifest(tmp_path: Path) -> Path:
    module = tool()
    builder = module.load_builder()
    out = tmp_path / "release"
    builder.build(out)
    return out / "MANIFEST.sha256"


def run(manifest: Path, *extra: str):
    return subprocess.run([sys.executable, "-I", str(TOOL), "--deployed", str(manifest), *extra], capture_output=True, text=True, timeout=120)


def test_a_release_built_from_the_current_source_is_reported_identical(tmp_path):
    manifest = build_manifest(tmp_path)
    r = run(manifest)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "VERDICT: IDENTICAL-ENTRIES" in r.stdout and "zip container only" in r.stdout and "CHANGED" not in r.stdout


def test_a_changed_entry_is_named_with_its_repository_file(tmp_path):
    manifest = build_manifest(tmp_path)
    lines = manifest.read_text().splitlines()
    i = next(n for n, l in enumerate(lines) if l.endswith("  ecommerce_service/tls.py"))
    lines[i] = "0" * 64 + "  ecommerce_service/tls.py"
    old = tmp_path / "old.sha256"
    old.write_text("\n".join(lines) + "\n")
    r = run(old)
    assert r.returncode == 1
    assert "CHANGED: ecommerce_service/tls.py   <- app/ecommerce_service/tls.py" in r.stdout and "VERDICT: SOURCE-DIFFERS" in r.stdout


def test_added_and_removed_entries_are_reported(tmp_path):
    manifest = build_manifest(tmp_path)
    lines = manifest.read_text().splitlines()
    lines = [l for l in lines if not l.endswith("  ecommerce_service/replay.py")] + ["a" * 64 + "  ecommerce_service/old_module.py"]
    old = tmp_path / "old.sha256"
    old.write_text("\n".join(lines) + "\n")
    r = run(old)
    assert r.returncode == 1
    assert "ADDED (current source only): ecommerce_service/replay.py" in r.stdout and "REMOVED (deployed only): ecommerce_service/old_module.py" in r.stdout


def test_an_unreadable_or_malformed_manifest_is_a_usage_error_and_nothing_is_built(tmp_path):
    bad = tmp_path / "bad.sha256"
    bad.write_text("not a manifest line\n")
    r = run(bad)
    assert r.returncode == 2 and "cannot read the deployed manifest" in r.stderr and "VERDICT" not in r.stdout
    assert run(tmp_path / "missing.sha256").returncode == 2


def test_the_tool_reports_whether_the_wheel_file_hash_matches(tmp_path):
    manifest = build_manifest(tmp_path)
    r = run(manifest, "--deployed-wheel-sha256", "7da782b2d44b4c898386b486a76dfafb6be5d0638e7457dde37c76da1f7af696")
    assert "deployed wheel SHA-256:" in r.stdout and "different file" in r.stdout


def test_the_tool_never_writes_inside_the_repository_or_changes_a_release():
    text = TOOL.read_text(encoding="utf-8")
    for forbidden in ("shutil.rmtree", "os.remove", "unlink(", "write_text(", "write_bytes(", "subprocess", "os.system", "icacls"):
        assert forbidden not in text, forbidden
