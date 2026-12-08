r"""Reconstruct the simulation MCP tool catalogue snapshot from a historical commit's own code.

    python -m scripts.reconstruct_sim_mcp_catalogue --check            # compare tests/data/sim_mcp_catalogue.json
    python -m scripts.reconstruct_sim_mcp_catalogue --output out.json  # write a fresh reconstruction

The original ``tests/data/sim_mcp_catalogue.json`` was never committed and could not be recovered. The committed
snapshot is a RECONSTRUCTION, not the original file; see tests/data/README.md for its provenance.

How it works: ``git archive <rev>`` exports that commit into a temporary folder, and a child interpreter started with
``-I`` (isolated: the current checkout is not importable) lists the tools of that commit's simulation MCP server
through the official MCP client. The fields rendered are exactly those tests/test_simulation_catalogue_intact.py
compares. No database, network or service is touched: a tool listing never builds a service, and the child process
fails if it tries to. Needs git and the pinned requirements (mcp, pydantic).

CANONICAL FORM (what --check compares, byte for byte): UTF-8 without BOM; json.dumps with indent=2, sort_keys=True
(object keys sorted at every level, so tool order and field order never vary) and ensure_ascii=False; LF line endings
on every platform; exactly one final newline. Output is written as bytes, never through text mode, because text mode
turns "\n" into "\r\n" on Windows. On a mismatch, --check says whether it is line endings only, other formatting
only, or a real difference in catalogue content, and if so which tools and fields.

Exit codes: 0 ok (or --check matches), 1 --check differs, 2 could not run.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REV = "c0799f2"  # parent of 4bdc867, the first commit with Ecommerce code: the last pre-Ecommerce state
DEFAULT_OUTPUT = ROOT / "tests" / "data" / "sim_mcp_catalogue.json"

# Runs inside the exported tree only. argv: <tree> <output>
_CHILD = r'''
import asyncio, json, sys
from pathlib import Path
tree, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2])
sys.path.insert(0, str(tree))
import app
assert Path(app.__file__).resolve().is_relative_to(tree), app.__file__
from mcp import Client
from app.mcp_server import ServiceProvider, create_server
from app.mcp_server.server import SERVER_NAME

def no_service():
    raise AssertionError("listing tools must not build a service")

async def go():
    async with Client(create_server(ServiceProvider(no_service))) as client:
        return (await client.list_tools()).tools

tools = asyncio.run(go())
catalogue = {"server_name": SERVER_NAME, "tools": {
    t.name: {"description": t.description, "read_only_hint": t.annotations.read_only_hint,
             "destructive_hint": t.annotations.destructive_hint, "input_schema": t.input_schema,
             "output_schema": t.output_schema}
    for t in sorted(tools, key=lambda t: t.name)}}
# Bytes, not write_text(): text mode would turn "\n" into "\r\n" on Windows (see CANONICAL FORM in the docstring).
out.write_bytes((json.dumps(catalogue, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8"))
'''


def canonical(obj: object) -> bytes:
    """The canonical serialisation; must match _CHILD exactly."""
    return (json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def describe_difference(committed: bytes, rebuilt: bytes) -> str:
    """Say what kind of difference it is, so a formatting slip is never mistaken for a catalogue change (or the reverse)."""
    if committed.replace(b"\r\n", b"\n") == rebuilt:
        return "line endings only (the committed file has CRLF; the canonical form is LF): content is identical"
    try:
        old, new = json.loads(committed.decode("utf-8")), json.loads(rebuilt.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return f"the committed file is not valid UTF-8 JSON ({exc})"
    if old == new:
        return "formatting only (indentation, key order, escaping or final newline): content is identical"
    lines = []
    if old.get("server_name") != new.get("server_name"):
        lines.append(f"server_name: {old.get('server_name')!r} != {new.get('server_name')!r}")
    old_tools, new_tools = old.get("tools", {}), new.get("tools", {})
    lines += [f"tool only in the committed file: {n}" for n in sorted(set(old_tools) - set(new_tools))]
    lines += [f"tool only in the reconstruction: {n}" for n in sorted(set(new_tools) - set(old_tools))]
    for name in sorted(set(old_tools) & set(new_tools)):
        fields = sorted(k for k in set(old_tools[name]) | set(new_tools[name]) if old_tools[name].get(k) != new_tools[name].get(k))
        if fields:
            lines.append(f"{name}: {', '.join(fields)} differ")
    return "CATALOGUE CONTENT differs:\n  " + "\n  ".join(lines)


def reconstruct(rev: str) -> bytes:
    archive = subprocess.run(["git", "archive", "--format=tar", rev], cwd=ROOT, capture_output=True, check=True).stdout
    with tempfile.TemporaryDirectory(prefix="sim-catalogue-") as tmp:
        tree, out = Path(tmp) / "tree", Path(tmp) / "catalogue.json"
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            # our own repository's history, produced by git archive just above; the "data" filter where available
            tar.extractall(tree, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
        subprocess.run([sys.executable, "-I", "-c", _CHILD, str(tree), str(out)], cwd=tmp, check=True)
        data = out.read_bytes()
    if data != canonical(json.loads(data.decode("utf-8"))):  # the child and canonical() must never drift apart
        raise ValueError("the reconstruction is not in canonical form")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rev", default=DEFAULT_REV, help=f"commit to reconstruct from (default {DEFAULT_REV})")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="where to write (default: the test snapshot)")
    parser.add_argument("--check", action="store_true", help="compare with --output instead of writing it")
    parser.add_argument("--force", action="store_true", help="allow overwriting an existing --output file")
    args = parser.parse_args(argv)
    try:
        data = reconstruct(args.rev)
    except (subprocess.CalledProcessError, OSError, ValueError) as exc:
        print(f"could not reconstruct from {args.rev}: {exc}", file=sys.stderr)
        return 2
    if args.check:
        if not args.output.is_file():
            print(f"{args.output}: missing", file=sys.stderr)
            return 1
        committed = args.output.read_bytes()
        if committed == data:
            print(f"{args.output}: matches the reconstruction from {args.rev} byte for byte "
                  f"(sha256 {hashlib.sha256(data).hexdigest()})")
            return 0
        print(f"{args.output}: DIFFERS FROM the reconstruction from {args.rev}: {describe_difference(committed, data)}")
        return 1
    if args.output.exists() and not args.force:
        print(f"{args.output} exists; refusing to overwrite it (use --check to compare, --force to replace)", file=sys.stderr)
        return 2
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(data)
    print(f"wrote {args.output} from {args.rev}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
