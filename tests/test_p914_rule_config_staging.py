"""Phase 9.14: ``ecommerce_check --verify`` failed with ``ECOM-RULE-CONFIG`` on the staged acceptance copy.

Root cause: the staged project held only ``app/`` and ``scripts/``. The rule file path is derived from the package location (``<root>/config/data_quality_rules.yaml``),
so on the staged copy it did not exist, ``_read_config`` raised ``DataQualityConfigError`` and ``open_context`` reported the generic ``ECOM-RULE-CONFIG``.
The rule file itself is valid and was not changed."""

from __future__ import annotations

import hashlib
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app.diagnostics.data_quality_engine import DEFAULT_CONFIG_PATH, DataQualityConfigError
from app.ecommerce.diagnostics import RuleConfigError, _read_config, open_context

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "config" / "data_quality_rules.yaml"


def load_script():
    spec = importlib.util.spec_from_file_location("ecommerce_config_check_under_test", ROOT / "scripts" / "ecommerce_config_check.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_repository_rule_file_validates_with_the_real_reader_and_keeps_its_invariants():
    config, digest = _read_config(DEFAULT_CONFIG_PATH)
    assert DEFAULT_CONFIG_PATH == RULES and digest == hashlib.sha256(RULES.read_bytes()).hexdigest()
    assert load_script()._invariants(config) == [("execution mode is read_only", True), ("OLIST-008 is a business_signal", True), ("OLIST-009 is present and disabled", True)]


def test_a_missing_rule_file_gives_the_safe_message_and_the_service_reports_the_generic_code(tmp_path):
    with pytest.raises(DataQualityConfigError, match=r"missing or not accessible"):
        _read_config(tmp_path / "config" / "data_quality_rules.yaml")


def test_open_context_keeps_the_generic_message_when_the_rule_file_is_missing(monkeypatch, tmp_path):
    monkeypatch.setattr("app.ecommerce.diagnostics.DEFAULT_CONFIG_PATH", tmp_path / "missing.yaml")
    with pytest.raises(RuleConfigError, match="the configuration failed validation"):
        open_context(conn=None)  # the file is read before the connection is touched


def test_a_staged_tree_without_config_resolves_a_missing_rule_file_and_with_it_validates(tmp_path):
    for name in ("app", "scripts"):
        shutil.copytree(ROOT / name, tmp_path / name, ignore=shutil.ignore_patterns("__pycache__"))
    probe = "from app.diagnostics.data_quality_engine import DEFAULT_CONFIG_PATH as p; from app.ecommerce.diagnostics import _read_config; print(p); _read_config(p)"
    cmd = [sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(tmp_path)!r}); {probe}"]
    missing = subprocess.run(cmd, capture_output=True, text=True, cwd=tmp_path)
    assert missing.returncode != 0 and "DataQualityConfigError" in missing.stderr and "missing or not accessible" in missing.stderr
    assert str(tmp_path / "config" / "data_quality_rules.yaml") in missing.stdout
    (tmp_path / "config").mkdir()
    shutil.copy2(RULES, tmp_path / "config" / "data_quality_rules.yaml")
    assert hashlib.sha256((tmp_path / "config" / "data_quality_rules.yaml").read_bytes()).hexdigest() == hashlib.sha256(RULES.read_bytes()).hexdigest()
    assert subprocess.run(cmd, capture_output=True, text=True, cwd=tmp_path).returncode == 0


def test_the_check_script_passes_on_the_repository_file_and_fails_clearly_on_a_missing_or_wrong_file(tmp_path, capsys):
    script = load_script()
    digest = hashlib.sha256(RULES.read_bytes()).hexdigest()
    assert script.run(RULES, expect_sha256="sha256:" + digest) == 0
    assert "RESULT: PASS" in capsys.readouterr().out
    assert script.run(RULES, expect_sha256="0" * 64) == 1
    assert "MISMATCH" in capsys.readouterr().out
    assert script.run(tmp_path / "nope.yaml") == 1
    assert "exists       : NO" in capsys.readouterr().out


def test_the_check_script_prints_the_safe_validation_message_and_fails_when_an_invariant_is_broken(tmp_path, capsys):
    script = load_script()
    text = RULES.read_text(encoding="utf-8")
    bad = tmp_path / "bad.yaml"
    bad.write_text(text.replace("mode: read_only", "mode: write"), encoding="utf-8")
    assert script.run(bad) == 1
    out = capsys.readouterr().out
    assert "validation   : FAIL - " in out and "RESULT: FAIL" in out
    broken = tmp_path / "broken.yaml"
    broken.write_text("version: [unclosed\n", encoding="utf-8")
    assert script.run(broken) == 1
    assert "validation   : FAIL - " in capsys.readouterr().out


def test_the_check_script_runs_no_sql_and_opens_no_connection():
    src = (ROOT / "scripts" / "ecommerce_config_check.py").read_text(encoding="utf-8")
    for banned in (".execute(", "make_engine", "create_engine", "verified_ecommerce_connection", "DB_PASSWORD", "getenv", "text("):
        assert banned not in src


def test_guard_target_and_preflight_are_untouched():
    pinned = {"app/ecommerce/guard.py": "3cdea612832e59a6c28032584ab9b4c74400ee006d482242503011702ae054ae",
              "app/ecommerce/target.py": "efbcaef4612b765e9b00bfcbd7558215a74ad66aa7c8f7d942eea679bc8eb2a6",
              "app/db/readonly_preflight.py": "48d898549a2e894b51db3718b89d67e102749d2d0efb137114f10c50468d9fbc"}
    for rel, expected in pinned.items():
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == expected, rel
