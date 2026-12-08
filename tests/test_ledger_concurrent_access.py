"""Concurrent access to one JSONL ledger file from several store instances (the T-14 root cause).

Workers that resume one approval at the same time each own a ledger object over the SAME file. vsl-core's append is
serialised across instances, but its reads were not, so a reader could see another writer's line half-written, fail with
JSONDecodeError, and make a worker that had already executed report ``governance_error``. These tests pin the fix: reads
and appends are mutually exclusive across instances, and nothing about the chain changes.
"""
from __future__ import annotations

import collections
import threading

from vsl_core.ledger import LedgerEntryType, VerbaLedger

from app.governance import open_ledger
from app.governance.ledger import SerialisedJsonlLedgerStore


def test_open_ledger_returns_the_serialised_store(tmp_path):
    assert isinstance(open_ledger(tmp_path / "l.jsonl", fsync=False).store, SerialisedJsonlLedgerStore)


def test_readers_never_see_a_half_written_line_while_other_instances_append(tmp_path):
    path = tmp_path / "shared.jsonl"
    writers = [VerbaLedger(SerialisedJsonlLedgerStore(path)) for _ in range(3)]
    reader = VerbaLedger(SerialisedJsonlLedgerStore(path))
    stop, errors = threading.Event(), collections.Counter()

    def write(ledger):
        for i in range(250):
            try:
                ledger.write(LedgerEntryType.MONITOR, identity_key="k", payload={"pad": "x" * 1500, "i": i})
            except Exception as exc:  # noqa: BLE001 - any failure is the bug under test
                errors["write:" + type(exc).__name__] += 1

    def read():
        while not stop.is_set():
            try:
                reader.store.last_entry()
                list(reader.store.all_entries())
                reader.verify_integrity()
            except Exception as exc:  # noqa: BLE001
                errors["read:" + type(exc).__name__] += 1

    watcher = threading.Thread(target=read)
    watcher.start()
    threads = [threading.Thread(target=write, args=(w,)) for w in writers]
    [t.start() for t in threads]
    [t.join() for t in threads]
    stop.set()
    watcher.join()
    assert dict(errors) == {}
    assert reader.verify_integrity()
    assert len(list(reader.store.all_entries())) == 3 * 250        # every append landed exactly once, chain intact


def test_reads_inside_an_append_do_not_deadlock_and_a_second_instance_waits_its_turn(tmp_path):
    path = tmp_path / "reentrant.jsonl"
    ledger = VerbaLedger(SerialisedJsonlLedgerStore(path))
    done = threading.Event()

    def work():
        ledger.write(LedgerEntryType.MONITOR, identity_key="k", payload={"i": 1})       # append -> last_entry re-enters the lock
        VerbaLedger(SerialisedJsonlLedgerStore(path)).write(LedgerEntryType.MONITOR, identity_key="k", payload={"i": 2})
        done.set()

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    assert done.wait(20), "ledger access deadlocked"
    assert [e.payload["i"] for e in ledger.store.all_entries()] == [1, 2]
