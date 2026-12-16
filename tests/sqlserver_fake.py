"""A controlled fake DB-API layer for the REAL SQL Server adapters (``app.writer.sqlserver``).

TEST DOUBLE of the database driver only. The adapter code under test is the production code: it builds its own statements,
and this fake understands exactly the fixed statement shapes the adapters may send and nothing else. A statement it does not
recognise raises, so a test fails if the adapter ever sends something new. Every statement and its parameters are recorded,
so a test can assert what was (and was not) sent. Nothing here touches a network, a file or a real database.
"""

from __future__ import annotations

import copy
from decimal import Decimal
import re
import time
from typing import Any, Callable

WRITER = "TESTHOST\\dq_writer_test"
VERIFIER = "TESTHOST\\dq_verifier_test"


class FakeDriverError(Exception):
    pass


def _eq(a, b):
    if isinstance(a, Decimal) and isinstance(b, str):
        return a == Decimal(b)
    return a == b


class FakeSql:
    """One in-memory table (rows keyed by the key's text form) plus the facts the identity query reports."""

    def __init__(self, database: str, schema: str, table: str, key_column: str, rows: dict[str, dict[str, Any]]) -> None:
        self.database, self.schema, self.table, self.key_column = database, schema, table, key_column
        self.rows = {k: dict(v) for k, v in rows.items()}
        self.duplicates: set[str] = set()
        self.log: list[tuple[str, str, tuple[Any, ...]]] = []     # (login, sql, params)
        self.commits = 0
        self.rollbacks = 0
        # fault injection
        self.fail_update = False
        self.update_affects = 1             # rows an UPDATE reports
        self.commit_raises = False
        self.commit_applies_then_raises = False
        self.rollback_raises = False
        self.connect_raises = False
        self.update_delay = 0.0
        self.after_commit: Callable[["FakeSql"], None] | None = None
        self.before_update: Callable[["FakeSql"], None] | None = None

    # ---- what a test can look at
    def snapshot(self) -> dict[str, dict[str, Any]]:
        return copy.deepcopy(self.rows)

    def statements(self, login: str | None = None) -> list[str]:
        return [s for who, s, _ in self.log if login is None or who == login]

    def writes(self) -> list[str]:
        return [s for _, s, _ in self.log if s.lstrip().upper().startswith(("UPDATE", "INSERT", "DELETE"))]

    # ---- connection factory
    def connector(self, login: str, *, effective: str | None = None, db: str | None = None, sysadmin: int = 0, owner: int = 0,
                  table_update: int = 0, table_insert: int = 0, table_delete: int = 0) -> Callable[[str], "FakeConnection"]:
        identity = (db or self.database, login, effective or login, sysadmin, owner, table_update, table_insert, table_delete)

        def connect(database: str) -> "FakeConnection":
            if self.connect_raises:
                raise FakeDriverError("secret-server-detail: login failed for user 'x' password=hunter2")
            return FakeConnection(self, login, identity if db is None else (db,) + identity[1:], database)

        return connect


class FakeConnection:
    def __init__(self, server: FakeSql, login: str, identity: tuple[Any, ...], database: str) -> None:
        self.server, self.login, self.identity, self.database = server, login, identity, database
        self.timeout = 0
        self._staged: dict[str, dict[str, Any]] | None = None
        self.closed = False

    def cursor(self) -> "FakeCursor":
        return FakeCursor(self)

    def commit(self) -> None:
        s = self.server
        if s.commit_raises:
            raise FakeDriverError("connection dropped during COMMIT secret-detail")
        if s.commit_applies_then_raises:
            if self._staged is not None:
                s.rows = self._staged
                s.commits += 1
            self._staged = None
            raise FakeDriverError("response lost after COMMIT")
        if self._staged is not None:
            s.rows = self._staged
            s.commits += 1
            self._staged = None
            if s.after_commit:
                s.after_commit(s)

    def rollback(self) -> None:
        if self.server.rollback_raises:
            raise FakeDriverError("rollback failed")
        self.server.rollbacks += 1
        self._staged = None

    def close(self) -> None:
        self.closed = True


class FakeCursor:
    def __init__(self, conn: FakeConnection) -> None:
        self.conn, self.rowcount, self.description = conn, -1, None
        self._result: list[tuple[Any, ...]] = []

    def fetchone(self):
        return self._result[0] if self._result else None

    def fetchall(self):
        return list(self._result)

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        s = self.conn.server
        s.log.append((self.conn.login, sql, tuple(params)))
        text = " ".join(sql.split())
        if text.startswith("SET "):
            self._result = []
            return
        if text.startswith("SELECT DB_NAME(), ORIGINAL_LOGIN()"):
            self._result = [self.conn.identity]
            return
        m = re.fullmatch(r"SELECT (.+) FROM \[(\w+)\]\.\[(\w+)\] WITH \(UPDLOCK, ROWLOCK, HOLDLOCK\) WHERE \[(\w+)\] = \?", text)
        if m:
            cols = re.findall(r"\[(\w+)\]", m.group(1))
            self._result = self._select(cols, params[0], m.group(2), m.group(3), m.group(4))
            return
        m = re.fullmatch(r"SELECT \* FROM \[(\w+)\]\.\[(\w+)\] WHERE \[(\w+)\] = \?", text)
        if m:
            sample = next(iter(s.rows.values()))
            cols = list(sample)
            self.description = [(c,) for c in cols]
            self._result = self._select(cols, params[0], m.group(1), m.group(2), m.group(3))
            return
        m = re.fullmatch(r"UPDATE \[(\w+)\]\.\[(\w+)\] SET (.+?) WHERE \[(\w+)\] = \? AND (.+)", text)
        if m:
            self._update(m, params)
            return
        raise AssertionError("the fake does not understand this statement shape: " + text[:120])

    # ------------------------------------------------------------------------------------------
    def _check_object(self, schema: str, table: str, key: str) -> None:
        s = self.conn.server
        assert (schema, table, key) == (s.schema, s.table, s.key_column), "statement names a different object"

    def _select(self, cols: list[str], key: Any, schema: str, table: str, keycol: str) -> list[tuple[Any, ...]]:
        s = self.conn.server
        self._check_object(schema, table, keycol)
        source = self.conn._staged if self.conn._staged is not None else s.rows
        row = source.get(str(key))
        if row is None:
            return []
        found = [tuple(row.get(c) for c in cols)]
        if str(key) in s.duplicates:
            found.append(found[0])
        return found

    def _update(self, m: re.Match[str], params: tuple[Any, ...]) -> None:
        s = self.conn.server
        schema, table, set_part, keycol, guard = m.groups()
        self._check_object(schema, table, keycol)
        if s.update_delay:
            time.sleep(s.update_delay)
        if s.before_update:
            s.before_update(s)
        if s.fail_update:
            raise FakeDriverError("statement failed: secret-detail")
        set_cols = re.findall(r"\[(\w+)\] = \?", set_part)
        assert re.fullmatch(r"(\[\w+\] = \?)(, \[\w+\] = \?)*", set_part), "SET clause is not the fixed shape"
        values = list(params[:len(set_cols)])
        key = params[len(set_cols)]
        rest = list(params[len(set_cols) + 1:])
        guards = guard.split(" AND ")
        wants: list[tuple[str, Any]] = []
        for g in guards:
            mg = re.fullmatch(r"\[(\w+)\] (= \?|IS NULL)", g)
            assert mg, "guard is not the fixed shape: " + g
            wants.append((mg.group(1), None if mg.group(2) == "IS NULL" else rest.pop(0)))
        assert not rest, "unused parameters"
        if self.conn._staged is None:
            self.conn._staged = copy.deepcopy(s.rows)
        row = self.conn._staged.get(str(key))
        if row is None or any(not _eq(row.get(c), v) for c, v in wants):
            self.rowcount = 0
            return
        for c, v in zip(set_cols, values):
            row[c] = Decimal(v) if isinstance(row.get(c), Decimal) and isinstance(v, str) else v
        self.rowcount = s.update_affects
