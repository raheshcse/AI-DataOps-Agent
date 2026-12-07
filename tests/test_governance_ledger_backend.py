"""Ledger store selection (LEDGER_BACKEND) and the vsl-core version guard. No immudb server is contacted."""

import pytest
from vsl_core.ledger import JsonlLedgerStore, VerbaLedger

from app.governance import GovernanceConfigError, GovernanceRecorder, open_ledger
from app.governance.ledger import LEDGER_BACKENDS, ledger_backend, local_ledger_path


def test_jsonl_is_the_default_and_the_explorer_can_find_its_file(tmp_path):
    ledger = open_ledger(tmp_path / "l.jsonl", fsync=False, env={})
    assert isinstance(ledger.store, JsonlLedgerStore)
    assert local_ledger_path(ledger) == tmp_path / "l.jsonl"


def test_only_open_source_backends_exist():
    assert LEDGER_BACKENDS == ("jsonl", "immudb")
    assert ledger_backend({"LEDGER_BACKEND": " IMMUDB "}) == "immudb"
    for bad in ("sqlite", "postgres", "memory"):
        with pytest.raises(GovernanceConfigError):
            ledger_backend({"LEDGER_BACKEND": bad})


def test_immudb_keeps_the_local_jsonl_file_and_needs_credentials(tmp_path, monkeypatch):
    from vsl_core import ImmuDBLedgerStore

    with pytest.raises(ValueError):  # no IMMUDB_USERNAME / IMMUDB_PASSWORD: no default credentials
        open_ledger(tmp_path / "l.jsonl", env={"LEDGER_BACKEND": "immudb"})
    monkeypatch.setenv("IMMUDB_USERNAME", "u")
    monkeypatch.setenv("IMMUDB_PASSWORD", "p")
    ledger = open_ledger(tmp_path / "l.jsonl", fsync=False, env={"LEDGER_BACKEND": "immudb"})
    assert isinstance(ledger.store, ImmuDBLedgerStore)
    assert local_ledger_path(ledger) == tmp_path / "l.jsonl"  # the Explorer and audit CLI read this file


@pytest.mark.parametrize("missing", ["write_gate_decision", "write_action", "enforcement", "enforcement_by_decision"])
def test_a_core_without_the_gate_decision_or_action_records_is_refused(tmp_path, missing):
    class OldLedger(VerbaLedger):  # what vsl-core before 0.4.0 looks like to the recorder (one capability absent)
        pass

    setattr(OldLedger, missing, None)
    with pytest.raises(GovernanceConfigError) as exc:
        GovernanceRecorder(OldLedger(JsonlLedgerStore(tmp_path / "l.jsonl")))
    assert missing in str(exc.value) and "0.4.0" in str(exc.value)
