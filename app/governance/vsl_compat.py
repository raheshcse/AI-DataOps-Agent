"""The one place that knows which vsl-core / vsl-langgraph this application needs and which VSL internals it touches.

* ``REQUIRED_CORE`` / ``REQUIRED_ADAPTER``: the versions the application is built and tested against (also pinned in
  ``requirements.txt``). ``core_missing_features`` lets ``GovernanceRecorder`` refuse a Core that cannot record or judge
  enforcement, so no protected action can run on it.
* ``compute_entry_hash`` / ``GENESIS_HASH``: the read-only Ledger Explorer (``ledger_view``) must verify the hash chain
  without opening the ledger through ``JsonlLedgerStore`` (its constructor creates a missing file) and must report WHICH record
  fails first. ``VerbaLedger.verify_integrity()`` gives neither, and vsl-core has no public function that computes an entry's
  hash, so the private ``vsl_core.ledger._compute_entry_hash`` is imported here and nowhere else. Its behaviour is pinned by
  ``tests/test_governance_vsl_contract.py`` against a frozen vector and a historical ledger fixture, so a vsl-core release that
  changes it fails a test instead of silently mis-verifying a ledger.
* ``enforcement_by_decision``: vsl-core's own (public) ``VerbaLedger.enforcement_by_decision`` over entries already read.
"""

from __future__ import annotations

from importlib import metadata
from typing import Any, Iterable, Iterator

from vsl_core.ledger import GENESIS_HASH, LedgerEntry, VerbaLedger
from vsl_core.ledger import _compute_entry_hash as _core_compute_entry_hash  # PRIVATE: the only import of it (see module docstring)

REQUIRED_CORE = "0.4.0"
REQUIRED_ADAPTER = "0.2.0"
CORE_DISTRIBUTION = "super-semantics-vsl"
ADAPTER_DISTRIBUTION = "vsl-langgraph"

__all__ = ["GENESIS_HASH", "REQUIRED_ADAPTER", "REQUIRED_CORE", "compute_entry_hash", "core_missing_features",
           "enforcement_by_decision", "installed_versions"]


def compute_entry_hash(entry: LedgerEntry) -> str:
    """The hash vsl-core stores in ``entry.entry_hash`` (see the module docstring for why this wrapper exists)."""
    return _core_compute_entry_hash(entry)


def core_missing_features(ledger: Any) -> tuple[str, ...]:
    """Names of the VerbaLedger capabilities this application needs that ``ledger`` does not have (empty = fine)."""
    needed = ("write_gate_decision", "write_action", "enforcement", "enforcement_by_decision")
    return tuple(name for name in needed if not callable(getattr(ledger, name, None)))


def installed_versions() -> dict[str, str]:
    """Installed version of each VSL distribution (``unknown`` when it cannot be read)."""
    found: dict[str, str] = {}
    for dist in (CORE_DISTRIBUTION, ADAPTER_DISTRIBUTION):
        try:
            found[dist] = metadata.version(dist)
        except metadata.PackageNotFoundError:
            found[dist] = "unknown"
    return found


class _EntriesView:
    """Just enough of vsl-core's ``LedgerStore`` for its read-only ``enforcement`` methods, over entries already read."""

    def __init__(self, entries: Iterable[LedgerEntry]) -> None:
        self._entries = list(entries)

    def all_entries(self) -> Iterator[LedgerEntry]:
        return iter(self._entries)


def enforcement_by_decision(entries: Iterable[LedgerEntry]) -> dict[str, str]:
    """``decision_id -> BEFORE_ACTION | AFTER_ACTION | NOT_OBSERVED``, judged by vsl-core from the record order alone.

    Decisions with neither a gate record nor an action record are absent. A decision recorded before action records existed
    is simply absent or ``NOT_OBSERVED``: that means "the ledger cannot tell", never "violated".
    """
    judged = VerbaLedger(_EntriesView(entries)).enforcement_by_decision()  # type: ignore[arg-type]
    return {decision: verdict.value for decision, verdict in judged.items()}
