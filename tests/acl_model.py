"""A small MODEL of NTFS/icacls semantics plus an evaluator for the plan in Set-EcommerceServiceAcls.ps1.

This is NOT Windows and NOT PowerShell. The evaluator reads the script's own ``Invoke-Acl @(...)`` lines (expanding its ``foreach`` loops and
substituting parameters) so that the tests exercise the commands the script really contains; the model applies them to an in-memory tree with
the canonical ACE order (explicit deny, explicit allow, then inherited entries nearest parent first, deny before allow). Real behaviour
still has to be confirmed on Windows (tests/test_p93_windows_acl.py)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "windows" / "Set-EcommerceServiceAcls.ps1"
# "S" is SYNCHRONIZE (0x100000). Windows needs it to OPEN a file or directory, and icacls' simple right W includes it: a deny of (W,D,DC) is the access mask
# 0x110156 and therefore also denies SYNCHRONIZE, which blocks reading even where an allow of RX (0x1200A9) exists. P = WRITE_DAC and WRITE_OWNER.
RIGHTS = {"F": {"R", "X", "W", "D", "DC", "P", "S"}, "M": {"R", "X", "W", "D", "S"}, "RX": {"R", "X", "S"}, "R": {"R", "S"}, "W": {"W", "S"},
          "D": {"D"}, "DC": {"DC"}, "S": {"S"}}
SYSTEM, ADMINS = "*S-1-5-18", "*S-1-5-32-544"


# ------------------------------------------------------------------------------------------------ the model
@dataclass
class Ace:
    kind: str                    # allow | deny
    sid: str
    rights: frozenset
    oi: bool = False
    ci: bool = False


@dataclass
class Node:
    path: str
    is_dir: bool
    explicit: list = field(default_factory=list)
    protected: bool = False
    children: list = field(default_factory=list)
    parent: "Node | None" = None


class Tree:
    def __init__(self) -> None:
        self.nodes: dict[str, Node] = {}

    def add(self, path: str, is_dir: bool, *aces: Ace, protected: bool = False) -> Node:
        node = Node(path, is_dir, list(aces), protected)
        parent_path = path.rsplit("\\", 1)[0] if "\\" in path else None
        if parent_path in self.nodes:
            node.parent = self.nodes[parent_path]
            node.parent.children.append(node)
        self.nodes[path.lower()] = node
        self.nodes[path] = node
        return node

    def get(self, path: str) -> Node:
        return self.nodes[path] if path in self.nodes else self.nodes[path.lower()]

    def descendants(self, node: Node):
        for child in node.children:
            yield child
            yield from self.descendants(child)

    # effective ACL in canonical order: [(ace, inherited, depth)]
    def effective(self, node: Node):
        entries = [(a, False, 0) for a in node.explicit]
        depth, cur, below = 1, node.parent, node
        while cur is not None and not below.protected:
            for a in cur.explicit:
                if (a.ci if node.is_dir else a.oi) or (a.ci and node.is_dir):
                    entries.append((a, True, depth))
            below, cur, depth = cur, cur.parent, depth + 1
        entries.sort(key=lambda e: (e[1], e[2], e[0].kind != "deny"))
        return entries

    def allowed(self, node: Node, token: set[str], right: str) -> bool:
        """Reading or executing means OPENING the object, and an open needs SYNCHRONIZE as well: a deny of S alone blocks it."""
        if right in ("R", "X"):
            return self._granted(node, token, right) and self._granted(node, token, "S")
        return self._granted(node, token, right)

    def _granted(self, node: Node, token: set[str], right: str) -> bool:
        granted = False
        for ace, _inh, _d in self.effective(node):
            if ace.sid in token and right in ace.rights:
                if ace.kind == "deny":
                    return False
                granted = True
        return granted

    def snapshot(self, nodes=None) -> dict:
        return {n.path: (n.protected, tuple(sorted((a.kind, a.sid, tuple(sorted(a.rights)), a.oi, a.ci) for a in n.explicit)))
                for n in (nodes or {id(v): v for v in self.nodes.values()}.values())}


def parse_rights(spec: str) -> tuple[frozenset, bool, bool]:
    oi = "(OI)" in spec
    ci = "(CI)" in spec
    body = re.sub(r"\((OI|CI|IO|NP)\)", "", spec)
    tokens = [t for t in re.split(r"[(),]", body) if t]
    rights: set[str] = set()
    for t in tokens:
        rights |= RIGHTS[t]
    return frozenset(rights), oi, ci


def split_principal(arg: str) -> tuple[str, str]:
    sid, _, spec = arg.partition(":")
    return sid, spec


def run_icacls(tree: Tree, args: list[str]) -> None:
    path, verb, rest = args[0], args[1], args[2:]
    flags = {a for a in rest if a in {"/T", "/C"}}
    rest = [a for a in rest if a not in flags]
    wildcard = path.endswith("\\*")
    targets = [tree.get(path[:-2])] if wildcard else [tree.get(path)]
    if wildcard and "/T" in flags:
        targets = list(tree.descendants(targets[0]))
    elif wildcard:
        targets = list(targets[0].children)
    for node in targets:
        if verb == "/reset":
            node.explicit, node.protected = [], False
        elif verb == "/inheritance:r":
            node.protected = True
        elif verb in ("/grant:r", "/grant"):
            for arg in rest:
                sid, spec = split_principal(arg)
                rights, oi, ci = parse_rights(spec)
                if verb == "/grant:r":
                    node.explicit = [a for a in node.explicit if not (a.kind == "allow" and a.sid == sid)]
                ace = Ace("allow", sid, rights, oi, ci)
                if ace not in node.explicit:
                    node.explicit.append(ace)
        elif verb == "/deny":
            for arg in rest:
                sid, spec = split_principal(arg)
                rights, oi, ci = parse_rights(spec)
                ace = Ace("deny", sid, rights, oi, ci)
                if ace not in node.explicit:                    # the same entry merges on Windows, it is not duplicated
                    node.explicit.append(ace)
        elif verb == "/remove:d":
            node.explicit = [a for a in node.explicit if not (a.kind == "deny" and a.sid == rest[0])]
        else:
            raise AssertionError(f"unmodelled icacls verb {verb}")


# ------------------------------------------------------------------------------------- the script evaluator
def _split_top(text: str) -> list[str]:
    parts, depth, quote, cur = [], 0, "", ""
    for ch in text:
        if quote:
            cur += ch
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote, cur = ch, cur + ch
        elif ch == "(":
            depth, cur = depth + 1, cur + ch
        elif ch == ")":
            depth, cur = depth - 1, cur + ch
        elif ch == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur.strip())
    return parts


def _value(expr: str, env: dict[str, str]) -> str:
    expr = expr.strip()
    if expr.startswith("(Join-Path"):
        a, b = expr[len("(Join-Path"):-1].split()
        return _value(a, env).rstrip("\\") + "\\" + _value(b, env)
    if expr.startswith("'"):
        return expr[1:-1]
    if expr.startswith('"'):
        return re.sub(r"\$\{(\w+)\}", lambda m: env[m.group(1)], expr[1:-1])
    if expr.startswith("$"):
        return env[expr[1:]]
    raise AssertionError(f"unsupported expression {expr!r}")


def plan(env: dict[str, str]) -> list[list[str]]:
    """The icacls argument lists the script issues, in order, for the parameters in ``env``."""
    lines = SCRIPT.read_text(encoding="utf-8").splitlines()
    out: list[list[str]] = []
    loop: tuple[str, list[str]] | None = None
    body: list[str] = []
    pki_files = None
    for raw in lines:
        line = raw.strip()
        m = re.match(r"\$PkiFiles = (.+)$", line)
        if m:
            env = {**env, "PkiFiles": ",".join(_value(x, env) for x in _split_top(m.group(1)))}
        m = re.match(r"foreach \(\$(\w+) in (.+)\) \{$", line)
        if m and "Test-Path" not in line and "PkiFiles" not in m.group(2):
            loop, body = (m.group(1), [_value(x, env) for x in _split_top(m.group(2))]), []
            continue
        if loop and line == "}":
            for item in loop[1]:
                for b in body:
                    out.append([_value(x, {**env, loop[0]: item}) for x in _split_top(re.match(r"Invoke-Acl @\((.*)\)$", b).group(1))])
            loop = None
            continue
        m = re.match(r"Invoke-Acl @\((.*)\)$", line)
        if m:
            if loop:
                body.append(line)
            else:
                out.append([_value(x, env) for x in _split_top(m.group(1))])
    return out


def quote(args: list[str]) -> str:
    return "icacls " + " ".join('"' + a + '"' if re.search(r"\s", a) else a for a in args)


def apply_plan(tree: Tree, env: dict[str, str]) -> list[list[str]]:
    commands = plan(env)
    for c in commands:
        run_icacls(tree, c)
    return commands
