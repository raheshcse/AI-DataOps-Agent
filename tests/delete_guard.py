"""Static guard for destructive SQL in the persistence layer (Phase 9.3 follow-up D2).

Two exceptions exist, and only these:

1. the CF7-04 protective trigger, whose whole body aborts (``CREATE TRIGGER <n> BEFORE DELETE ON <t> BEGIN SELECT RAISE(ABORT,'<code>'); END``);
2. the TWO retention statements of ``app/persistence/diagnostic_runs.py``, matched by EXACT TEXT (whitespace folded), never by pattern;
3. the ONE reviewed DDL statement of migration 7 (``ALTER TABLE diagnostic_runs ADD COLUMN cancel_requested_at TEXT``), exact text, exactly once,
   in ``app/persistence/database.py`` only, bound to the name ``_MIGRATION_7_DDL``.

``violations(sources)`` takes ``{file name: source text}`` so the mutation tests can feed it altered copies of the real source. Any other
DELETE/DROP/TRUNCATE/ALTER, any altered, extended, commented or re-assembled approved statement, any third copy, and any dynamic way of building
SQL around the approved statements is a violation.
"""

from __future__ import annotations

import ast
import re

APPROVED_FILE = "diagnostic_runs.py"

# Copied here on purpose: the test pins the statements independently of the module under test.
APPROVED_DELETES = (
    "DELETE FROM diagnostic_runs WHERE status IN ('completed','failed') AND completed_at IS NOT NULL AND completed_at < ? "
    "AND run_id IN (SELECT run_id FROM diagnostic_runs WHERE status IN ('completed','failed') AND completed_at < ? "
    "ORDER BY completed_at, run_id LIMIT ?)",
    "DELETE FROM diagnostic_runs WHERE status IN ('completed','failed') AND requested_by = ? "
    "AND run_id IN (SELECT run_id FROM diagnostic_runs WHERE requested_by = ? AND status = ? "
    "ORDER BY completed_at DESC, run_id DESC LIMIT -1 OFFSET ?)",
)
APPROVED_NAMES = ("AGED_DELETE", "CAP_DELETE")
DDL_FILE = "database.py"
APPROVED_DDL = "ALTER TABLE diagnostic_runs ADD COLUMN cancel_requested_at TEXT"
DDL_NAME = "_MIGRATION_7_DDL"

DESTRUCTIVE = re.compile(r"\b(DROP|DELETE|TRUNCATE|ALTER)\b", re.I)
PROTECTIVE = re.compile(r"CREATE TRIGGER \w+ BEFORE DELETE ON \w+\s+BEGIN SELECT RAISE\(ABORT, '[a-z_]+'\); END;?", re.I)
SQL_VERB = re.compile(r"^\s*(SELECT|INSERT|UPDATE|CREATE|DROP|DELETE|ALTER|PRAGMA|BEGIN|COMMIT|ROLLBACK|WITH|REPLACE)\b"
                      r"|\bDELETE\s+FROM\b|\bDROP\s+(TABLE|INDEX|TRIGGER|VIEW)\b|\bTRUNCATE\b|\bALTER\s+TABLE\b", re.I)   # also catches a leading comment
FORBIDDEN_IMPORTS = ("sqlalchemy", "pyodbc", "app.db")
EXECUTE_NAMES = {"execute", "executemany", "executescript"}


def fold(text: str) -> str:
    return " ".join(text.split())


def _fold_constants(node: ast.AST) -> str | None:
    """The text a pure-constant string expression evaluates to (``"a" + "b"``), or None when it is not one."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _fold_constants(node.left), _fold_constants(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def violations(sources: dict[str, str]) -> list[str]:
    found: list[str] = []
    approved_seen: dict[str, int] = {text: 0 for text in APPROVED_DELETES}
    ddl_seen = 0
    ddl_named: str | None = None
    named: dict[str, str] = {}
    for name, text in sorted(sources.items()):
        tree = ast.parse(text)
        docstrings = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                      and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant) and isinstance(n.body[0].value.value, str)}
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                module = node.module if isinstance(node, ast.ImportFrom) else node.names[0].name
                if (module or "").startswith(FORBIDDEN_IMPORTS):
                    found.append(f"{name}: forbidden import {module}")
            if isinstance(node, ast.JoinedStr):
                for part in node.values:
                    if isinstance(part, ast.Constant) and isinstance(part.value, str) and DESTRUCTIVE.search(part.value):
                        found.append(f"{name}:{node.lineno}: destructive word inside an f-string")
            if isinstance(node, ast.BinOp):                                       # "DEL" + "ETE ..." re-assembled from pieces
                folded = _fold_constants(node)
                if folded is not None and DESTRUCTIVE.search(folded):
                    found.append(f"{name}:{node.lineno}: destructive SQL assembled from pieces")
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings and SQL_VERB.search(node.value):
                body = PROTECTIVE.sub("", node.value)
                if DESTRUCTIVE.search(body):
                    folded = fold(body)
                    if name == APPROVED_FILE and folded in approved_seen and body == node.value:
                        approved_seen[folded] += 1
                    elif name == DDL_FILE and folded == APPROVED_DDL and body == node.value and node.value == APPROVED_DDL:
                        ddl_seen += 1
                    else:
                        found.append(f"{name}:{node.lineno}: destructive SQL that is not an approved statement: {folded[:70]}")
            if name == DDL_FILE and isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                    and node.targets[0].id == DDL_NAME:
                ddl_named = _fold_constants(node.value)
            if name == APPROVED_FILE and isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                if node.targets[0].id in APPROVED_NAMES:
                    value = _fold_constants(node.value)
                    named[node.targets[0].id] = fold(value) if value is not None else ""
        if name == APPROVED_FILE:                                                  # how the statements may reach a cursor
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in EXECUTE_NAMES:
                    if node.func.attr == "executescript":
                        found.append(f"{name}:{node.lineno}: executescript is not allowed")
                        continue
                    arg = node.args[0] if node.args else None
                    ok = (isinstance(arg, ast.Constant) and isinstance(arg.value, str)) or (isinstance(arg, ast.Name) and arg.id in APPROVED_NAMES) \
                        or (isinstance(arg, ast.JoinedStr) and all(isinstance(v, ast.Constant) or "_COLUMNS" in ast.unparse(v) for v in arg.values))
                    if not ok:
                        found.append(f"{name}:{node.lineno}: SQL passed to execute is built dynamically ({ast.unparse(arg)[:50] if arg else 'nothing'})")
    if DDL_FILE in sources:
        if ddl_seen != 1:
            found.append(f"the approved migration DDL appears {ddl_seen} times (must be exactly 1)")
        if ddl_named != APPROVED_DDL:
            found.append(f"{DDL_NAME} is not the approved migration statement")
    if APPROVED_FILE in sources:
        for text, count in approved_seen.items():
            if count != 1:
                found.append(f"approved statement appears {count} times (must be exactly 1): {text[:60]}")
        for ident, expected in zip(APPROVED_NAMES, APPROVED_DELETES):
            if named.get(ident) != expected:
                found.append(f"{ident} is not the approved statement")
        if sum(approved_seen.values()) != 2:
            found.append("exactly two approved DELETE statements must exist")
    return found
