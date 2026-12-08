"""Local VSL ledger recording, suspension state and the human re-enablement primitive.

By default the ledger is a hash-chained JSONL file (``vsl_core.ledger.JsonlLedgerStore``) under ``data/``
(git-ignored); ``LEDGER_BACKEND=immudb`` adds verified replication to immudb (see ``open_ledger``). Every causal link uses ``caused_by``. Any failure to read, verify or write the ledger raises
``GovernanceLedgerError``; the workflow treats that as "no protected action".

Known limits (also in docs/vsl-governance.md): ``verify_integrity()`` cannot detect truncation or replacement
with an older consistent chain; suspension is rehydrated from the ledger, so deleting or truncating the file
loses it; the file is single-host with no durability claim beyond ``fsync``.
"""

from __future__ import annotations

import os
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping

from vsl_core.exceptions import AutomationDeniedException
from vsl_core.governance import GovernanceAuthority, request_re_enablement
from vsl_core.identity import Evidence, Instance
from vsl_core.ledger import (
    JsonlLedgerStore,
    LedgerEntry,
    LedgerEntryType,
    VerbaLedger,
    VerificationResult,
    _CrossProcessFileLock,  # the SAME sibling ``.lock`` file JsonlLedgerStore.append holds; see SerialisedJsonlLedgerStore
)

from app.governance.vsl_compat import REQUIRED_CORE, core_missing_features

DEFAULT_LEDGER_PATH = Path(__file__).resolve().parents[2] / "data" / "governance_ledger.jsonl"
IDENTITY_KEY = "dataops-agent-governance"


class GovernanceConfigError(Exception):
    """Invalid governance configuration; no protected action may run."""


class GovernanceLedgerError(Exception):
    """The ledger could not be read, verified or written; no protected action may run."""


class SerialisedJsonlLedgerStore(JsonlLedgerStore):
    """``JsonlLedgerStore`` whose READS are serialised with its appends across every store instance on the same file.

    Why: vsl-core's ``append`` holds a cross-process file lock, but ``all_entries`` and ``last_entry`` (and therefore
    ``VerbaLedger.write``'s pre-append tail check and ``verify_integrity``) take only a per-object thread lock. When
    several store objects share one file, which is exactly what concurrent workers resuming one approval are, a reader can
    observe another writer's line half-written (a write(2) is not atomic with respect to concurrent reads once a line
    crosses a page boundary). The reader then fails with ``JSONDecodeError`` and, because any ledger failure must stop a
    protected action, a worker that had ALREADY executed reports ``governance_error`` instead of ``executed``.

    The fix is to make a read and an append mutually exclusive on the same lock file. Nothing about the chain, the entry
    format or the append path changes. The lock is re-entrant per thread because ``append`` itself calls ``last_entry``.
    """

    def __init__(self, path: Path | str, *, fsync: bool = False) -> None:
        super().__init__(path, fsync=fsync)
        self._held = threading.local()

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        depth = getattr(self._held, "depth", 0)
        if depth:                                    # this thread already holds the file lock (inside append)
            self._held.depth = depth + 1
            try:
                yield
            finally:
                self._held.depth = depth
            return
        with self._lock, _CrossProcessFileLock(self.path):
            self._held.depth = 1
            try:
                yield
            finally:
                self._held.depth = 0

    def all_entries(self) -> Iterator[LedgerEntry]:
        with self._exclusive():
            entries = list(super().all_entries())    # read the whole file while no append can be mid-write
        yield from entries

    def last_entry(self) -> LedgerEntry | None:
        with self._exclusive():
            return super().last_entry()

    def append(self, entry: LedgerEntry) -> LedgerEntry:
        with self._exclusive():
            return self._append_locked(entry)


LEDGER_BACKENDS = ("jsonl", "immudb")


def ledger_backend(env: Mapping[str, str] | None = None) -> str:
    """``LEDGER_BACKEND``: ``jsonl`` (default) or ``immudb`` (the same JSONL file plus verified replication to immudb)."""
    value = ((env if env is not None else os.environ).get("LEDGER_BACKEND") or "jsonl").strip().casefold()
    if value not in LEDGER_BACKENDS:
        raise GovernanceConfigError(f"LEDGER_BACKEND must be one of {', '.join(LEDGER_BACKENDS)}")
    return value


def open_ledger(path: Path | str | None = None, *, fsync: bool = True,
                env: Mapping[str, str] | None = None) -> VerbaLedger:
    """Open the store ``LEDGER_BACKEND`` selects. The entries are the same in both; immudb only adds a replica."""
    backend = ledger_backend(env)
    target = Path(path) if path else DEFAULT_LEDGER_PATH
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if backend == "immudb":
            from vsl_core import ImmuDBConfig, ImmuDBLedgerStore

            return VerbaLedger(ImmuDBLedgerStore(target, ImmuDBConfig.from_env(), fsync=fsync))
        return VerbaLedger(SerialisedJsonlLedgerStore(target, fsync=fsync))
    except OSError as exc:
        raise GovernanceConfigError(f"cannot open the governance ledger at {target}: {type(exc).__name__}") from exc


def local_ledger_path(ledger: VerbaLedger) -> Path | None:
    """The local JSONL file behind ``ledger`` (the immudb store keeps one too), or None for a store without one."""
    store = ledger.store
    path = getattr(store, "path", None) or getattr(getattr(store, "local", None), "path", None)
    return Path(path) if path else None


def _short(text: str, limit: int = 500) -> str:
    return text if len(text) <= limit else text[:limit] + "..."


class GovernanceRecorder:
    """Writes the governance trail and answers 'is automation suspended?' from the ledger."""

    def __init__(self, ledger: VerbaLedger, *, instance: Instance | None = None) -> None:
        # Refuse a Core too old for the gate-decision and action records rather than fail on the first gate or after an effect.
        missing = core_missing_features(ledger)
        if missing:
            raise GovernanceConfigError(f"vsl-core {REQUIRED_CORE} or later is required (missing: {', '.join(missing)})")
        self.ledger = ledger
        self.instance = instance or Instance.new()
        self._suspended_locally = False  # set before the TERMINAL write so a failed write still blocks

    # ---- reading ---------------------------------------------------------------------------------------
    def _entries(self) -> list[LedgerEntry]:
        try:
            return list(self.ledger.store.all_entries())
        except AutomationDeniedException:
            raise
        except Exception as exc:  # noqa: BLE001 - a read failure must fail closed, as a ledger error
            raise GovernanceLedgerError(f"ledger unreadable: {type(exc).__name__}") from exc

    def verify_or_raise(self) -> None:
        try:
            ok = self.ledger.verify_integrity()
        except AutomationDeniedException:
            raise
        except Exception as exc:  # noqa: BLE001
            raise GovernanceLedgerError(f"ledger unreadable: {type(exc).__name__}") from exc
        if not ok:
            raise GovernanceLedgerError("ledger hash-chain integrity check failed")

    def get_entry(self, entry_id: str | None) -> LedgerEntry | None:
        """Read one entry back from the store (used to prove a record really persisted)."""
        if not entry_id:
            return None
        return next((e for e in self._entries() if e.entry_id == entry_id), None)

    def open_terminal_id(self) -> str | None:
        """Entry id of the latest TERMINAL with no HUMAN_AUTHORISED_TRANSITION caused_by it, else None."""
        entries = self._entries()
        cleared = {e.caused_by for e in entries if e.entry_type == LedgerEntryType.HUMAN_AUTHORISED_TRANSITION}
        open_ids = [e.entry_id for e in entries if e.entry_type == LedgerEntryType.TERMINAL and e.entry_id not in cleared]
        return open_ids[-1] if open_ids else None

    def is_suspended(self) -> tuple[bool, str | None]:
        terminal_id = self.open_terminal_id()
        return (terminal_id is not None or self._suspended_locally), terminal_id

    def mark_suspended_locally(self) -> None:
        self._suspended_locally = True

    # ---- writing ---------------------------------------------------------------------------------------
    def _write(self, kind: str, fn: Any, **kwargs: Any) -> LedgerEntry:
        try:
            return fn(identity_key=IDENTITY_KEY, instance_id=self.instance.instance_id, **kwargs)
        except AutomationDeniedException:
            raise
        except Exception as exc:  # noqa: BLE001 - any write failure must stop the protected action
            raise GovernanceLedgerError(f"ledger write failed ({kind}): {type(exc).__name__}") from exc

    def monitor(self, *, decision_id: str, drift: bool, caused_by: str | None = None, **payload: Any) -> LedgerEntry:
        return self._write("MONITOR", self.ledger.write_monitor, decision_id=decision_id, drift_detected=drift,
                           caused_by=caused_by, extra_payload=payload)

    def gate_decision(self, *, primitive_name: str, decision_id: str, caused_by: str | None = None,
                      allowed: bool | None = None, estimate: Any = None, gamma_threshold: float | None = None,
                      **payload: Any) -> LedgerEntry:
        """One gate's check in vsl-core's standard gate-decision shape (``primitive_name``, ``allowed``,
        ``rules_version``; for a PreNode also its Gamma and the bar it applied). A denial is drift for audit()."""
        return self._write("GATE_DECISION", self.ledger.write_gate_decision, primitive_name=primitive_name,
                           decision_id=decision_id, caused_by=caused_by, allowed=allowed, estimate=estimate,
                           gamma_threshold=gamma_threshold, extra_payload=payload)

    def action(self, *, action_name: str, decision_id: str, caused_by: str | None = None, **payload: Any) -> LedgerEntry:
        """Record that a guarded action actually ran (vsl-core ``write_action``). Call it from the code path that performs the
        effect, after the effect, under the SAME ``decision_id`` as the gate records, so ``enforcement`` can show an allowing
        gate decision came first. Never call it for an outcome in which nothing was done."""
        return self._write("ACTION", self.ledger.write_action, action_name=action_name, decision_id=decision_id,
                           caused_by=caused_by, extra_payload=payload)

    def enforcement(self, decision_id: str) -> str:
        """``BEFORE_ACTION`` / ``AFTER_ACTION`` / ``NOT_OBSERVED`` for one decision, computed by vsl-core from record order.
        ``NOT_OBSERVED`` means the ledger cannot tell (for example no action record); it is not a pass and not a violation."""
        try:
            return self.ledger.enforcement(decision_id).value
        except AutomationDeniedException:
            raise
        except Exception as exc:  # noqa: BLE001 - an unreadable ledger must fail closed, as a ledger error
            raise GovernanceLedgerError(f"ledger unreadable: {type(exc).__name__}") from exc

    def entry(self, entry_type: LedgerEntryType, *, decision_id: str | None, caused_by: str | None,
              **payload: Any) -> LedgerEntry:
        return self._write(entry_type.value, lambda **kw: self.ledger.write(entry_type, payload=payload, **kw),
                           decision_id=decision_id, caused_by=caused_by)

    def verification(self, *, decision_id: str, result: VerificationResult, caused_by: str, **payload: Any) -> LedgerEntry:
        return self._write("VERIFICATION", self.ledger.write_verification, decision_id=decision_id, result=result,
                           caused_by=caused_by, extra_payload=payload)

    # ---- human-authorised re-enablement (not callable by the agent graph) -----------------------------
    def re_enable(self, *, terminal_entry_id: str, authority: GovernanceAuthority, authorised_by: str,
                  evidence: Evidence) -> Instance:
        """Clear one open TERMINAL. Writes SPECIFICATION_UPDATE (when the terminal followed an INSUFFICIENT
        verification), HUMAN_AUTHORISED_TRANSITION (caused_by the TERMINAL) and RE_ENABLEMENT.

        Raises ``ValueError`` for an empty approver or evidence, and ``GovernanceLedgerError`` if the terminal
        is unknown or already cleared. Nothing is written before every check has passed.
        """
        entries = self._entries()
        by_id = {e.entry_id: e for e in entries}
        terminal = by_id.get(terminal_entry_id)
        if terminal is None or terminal.entry_type != LedgerEntryType.TERMINAL:
            raise GovernanceLedgerError("no such terminal entry")
        if any(e.entry_type == LedgerEntryType.HUMAN_AUTHORISED_TRANSITION and e.caused_by == terminal_entry_id
               for e in entries):
            raise GovernanceLedgerError("terminal already cleared")
        new_instance, transition = request_re_enablement(  # validates approver + evidence before any write
            self.instance, authority, authorised_by=authorised_by, evidence=evidence)
        decision_id = terminal.decision_id
        verification = by_id.get(terminal.caused_by) if terminal.caused_by else None
        if verification is not None and verification.entry_type == LedgerEntryType.VERIFICATION \
                and verification.payload.get("result") == VerificationResult.INSUFFICIENT.value:
            self.entry(LedgerEntryType.SPECIFICATION_UPDATE, decision_id=decision_id, caused_by=verification.entry_id,
                       proposal=_short(evidence.specification_update_proposal), authorised_by=authorised_by)
        hat = self.entry(LedgerEntryType.HUMAN_AUTHORISED_TRANSITION, decision_id=decision_id,
                         caused_by=terminal_entry_id, authority=authority.name, authorised_by=authorised_by,
                         root_cause=_short(evidence.root_cause_analysis),
                         evidence_hash=transition.authorisation_evidence_hash)
        self.entry(LedgerEntryType.RE_ENABLEMENT, decision_id=decision_id, caused_by=hat.entry_id,
                   new_instance_id=new_instance.instance_id, generation=new_instance.generation)
        self.instance = new_instance
        self._suspended_locally = False
        return new_instance


def new_decision_id() -> str:
    return "dec-" + uuid.uuid4().hex[:12]
