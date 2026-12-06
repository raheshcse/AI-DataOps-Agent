"""V2: contract tests for the VSL versions and internals this application depends on.

* The installed vsl-core / vsl-langgraph are the pinned versions.
* The one private vsl-core function the Explorer needs (``vsl_core.ledger._compute_entry_hash``, reached only through
  ``app.governance.vsl_compat``) still computes the same hash: a frozen vector, plus a real historical ledger written by
  vsl-core 0.2.0 (the previous version) via the previous application code (``tests/fixtures/historical_ledger_core_0_2_0.jsonl``:
  a governed success, a rejected request and an invariant violation that left a TERMINAL open).
* That historical ledger stays readable, verifiable, auditable and appendable, and its history is never rewritten.
"""

import shutil
from pathlib import Path

import pytest
from vsl_core.ledger import JsonlLedgerStore, LedgerEntry, LedgerEntryType, VerbaLedger

from app.governance import GovernanceRecorder, audit_cli, open_ledger
from app.governance import ledger_view as lv
from app.governance.vsl_compat import (
    GENESIS_HASH,
    REQUIRED_ADAPTER,
    REQUIRED_CORE,
    compute_entry_hash,
    enforcement_by_decision,
    installed_versions,
)

FIXTURE = Path(__file__).parent / "fixtures" / "historical_ledger_core_0_2_0.jsonl"
# Computed with vsl-core 0.2.0 AND 0.4.0 from the entry below; both gave this value.
FROZEN_VECTOR = "8994b48d2d2df9154b1cac720876bc45f6b2043c3d2a28b7f4c813763b72242d"


@pytest.fixture()
def historical(tmp_path) -> Path:
    path = tmp_path / "historical.jsonl"
    shutil.copyfile(FIXTURE, path)  # tests only ever touch a copy
    return path


def test_the_installed_vsl_packages_are_the_pinned_versions():
    versions = installed_versions()
    assert versions == {"super-semantics-vsl": REQUIRED_CORE, "vsl-langgraph": REQUIRED_ADAPTER}
    reqs = (Path(__file__).parents[1] / "requirements.txt").read_text(encoding="utf-8").splitlines()
    assert f"super-semantics-vsl=={REQUIRED_CORE}" in reqs and f"vsl-langgraph=={REQUIRED_ADAPTER}" in reqs
    assert not [line for line in reqs if "git+" in line]  # no floating or git installs


def test_the_entry_hash_function_is_unchanged_against_a_frozen_vector():
    entry = LedgerEntry(entry_type=LedgerEntryType.MONITOR, identity_key="id-1", cluster_key=None, instance_id="inst-1",
                        decision_id="dec-1", caused_by="c-1", schema_version="1.0",
                        payload={"b": 2, "a": [1, "x"], "outcome": "o"}, timestamp=1700000000.5, entry_id="e-1",
                        sequence=3, prev_hash="0" * 64, entry_hash="")
    assert compute_entry_hash(entry) == FROZEN_VECTOR
    assert GENESIS_HASH == "0" * 64


def test_every_historical_entry_hash_is_reproduced_and_the_chain_links(historical):
    entries = list(JsonlLedgerStore(historical, fsync=False).all_entries())
    assert len(entries) == 20
    expected_prev = GENESIS_HASH
    for index, entry in enumerate(entries):
        assert entry.sequence == index and entry.prev_hash == expected_prev
        assert compute_entry_hash(entry) == entry.entry_hash
        expected_prev = entry.entry_hash


def test_the_historical_ledger_verifies_in_both_the_library_and_the_read_only_explorer(historical):
    assert VerbaLedger(JsonlLedgerStore(historical, fsync=False)).verify_integrity()
    result = lv.LedgerReader(historical).verify()
    assert result["status"] == "verified" and result["records_examined"] == 20


def test_the_historical_ledger_audits_exactly_as_it_should_and_has_no_enforcement_violation(historical):
    audit = VerbaLedger(JsonlLedgerStore(historical, fsync=False)).audit()
    # Its violation left a TERMINAL open after an INSUFFICIENT verification. vsl-core 0.2.0 and 0.4.0 give this same result.
    assert set(audit.checks_failed) == {"insufficient_verification_has_specification_update",
                                        "terminal_has_human_authorised_transition"}
    code, report = audit_cli.run_audit(historical, None)
    assert code == 1 and report["integrity"] and report["enforcement"]["passed"]  # failing only on the real open TERMINAL
    entries = list(JsonlLedgerStore(historical, fsync=False).all_entries())
    assert "AFTER_ACTION" not in enforcement_by_decision(entries).values()


def test_the_explorer_reads_the_historical_ledger(historical):
    snap, _ = lv.LedgerReader(historical).snapshot()
    summary = lv.summary(snap)
    assert summary["total_records"] == 20 and summary["enforcement"]["by_verdict"]["AFTER_ACTION"] == 0
    assert lv.trace(snap, decision_id=next(iter(snap.by_decision))) is not None


def test_the_recorder_reads_the_historical_ledger_and_finds_its_open_terminal(historical):
    recorder = GovernanceRecorder(open_ledger(historical, fsync=False))
    suspended, terminal_id = recorder.is_suspended()
    assert suspended and terminal_id  # suspension is rehydrated from the old ledger, as before the upgrade


def test_new_records_append_to_the_historical_ledger_without_rewriting_it(historical):
    before = historical.read_bytes()
    recorder = GovernanceRecorder(open_ledger(historical, fsync=False))
    gate = recorder.gate_decision(primitive_name="action_within_allowlist", decision_id="dec-new", allowed=True)
    recorder.action(action_name="rerun_pipeline", decision_id="dec-new", caused_by=gate.entry_id)
    after = historical.read_bytes()
    assert after.startswith(before) and len(after) > len(before)  # append-only: the old bytes are untouched
    ledger = VerbaLedger(JsonlLedgerStore(historical, fsync=False))
    assert ledger.verify_integrity() and lv.LedgerReader(historical).verify()["status"] == "verified"
    assert ledger.enforcement("dec-new").value == "BEFORE_ACTION"
    assert ledger.enforcement_by_decision().get("dec-new").value == "BEFORE_ACTION"
    assert len(list(ledger.store.all_entries())) == 22  # two records added, none duplicated


def test_a_tampered_historical_entry_is_detected_and_reported_at_its_position(historical):
    lines = historical.read_text(encoding="utf-8").splitlines()
    lines[9] = lines[9].replace("recovery_succeeded", "recovery_nothing_happened")
    historical.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = lv.LedgerReader(historical).verify()
    assert result["status"] == "failed" and result["first_failure"]["kind"] == "entry_hash_mismatch"
    assert result["first_failure"]["sequence"] == 9
    assert not VerbaLedger(JsonlLedgerStore(historical, fsync=False)).verify_integrity()
