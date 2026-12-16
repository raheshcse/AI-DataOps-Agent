"""Builds the Ecommerce Diagnostics Service release wheel (Phase 9.3). Pure Python, standard library only; nothing is installed or run.

The wheel contains ONLY the allow-listed modules below (the service, the unchanged guard and Ecommerce MCP server, the config module
and the stdlib-only governance contract files), the data-quality rules file, and nothing else: no main API, no approval store, no
governance ledger, no agent, simulator or dashboard code, no ``.env``. The service package is shipped as the top-level
``ecommerce_service`` (it uses relative imports, so the same source also runs as ``app.ecommerce_service`` in a checkout).

    python scripts/build_ecommerce_service_release.py --out <NEW directory outside the checkout>
    python -I -m ecommerce_service --config <file>       # inside a dedicated environment that has the wheel + requirements installed
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME, VERSION = "ecommerce_service", "0.1.0"
# Every ``app.*`` module of the service's import closure (a test proves this list equals the real closure).
APP_MODULES = (
    "app", "app.assistant_gov", "app.assistant_gov.invocation_auth", "app.assistant_gov.registry", "app.assistant_gov.result_contract",
    "app.config", "app.core", "app.core.logging", "app.db", "app.db.connection", "app.db.readonly_preflight", "app.db.safety",
    "app.diagnostics", "app.diagnostics.data_quality_engine", "app.diagnostics.models", "app.diagnostics.report_io",
    "app.ecommerce", "app.ecommerce.diagnostics", "app.ecommerce.guard", "app.ecommerce.service", "app.ecommerce.target",
    "app.mcp_server", "app.mcp_server.common", "app.mcp_server.ecommerce", "app.mcp_server.ecommerce.schemas", "app.mcp_server.ecommerce.server")
SERVICE_PACKAGE_DIR = "app/ecommerce_service"
DATA_FILES = ("config/data_quality_rules.yaml",)
REQUIRES = ("mcp==2.3.0", "anyio>=4", "pydantic>=2.11", "pydantic-settings>=2.10", "sqlalchemy>=2.0", "pyodbc>=5", "starlette>=0.40", "uvicorn>=0.30",
            "h11>=0.14", "pyyaml>=6", "cryptography>=43", "jsonschema>=4")
FORBIDDEN_NAMES = (".env", "operations.sqlite3", "approvals.sqlite3", "governance_ledger.jsonl", "dev_auth.json")


def _module_file(module: str) -> str:
    path = module.replace(".", "/")
    return path + "/__init__.py" if (ROOT / path / "__init__.py").exists() else path + ".py"


def release_files() -> dict[str, Path]:
    """wheel path -> source file. The complete, explicit content of the release."""
    files: dict[str, Path] = {}
    for module in APP_MODULES:
        rel = _module_file(module)
        files[rel] = ROOT / rel
    for source in sorted((ROOT / SERVICE_PACKAGE_DIR).glob("*.py")):
        files[f"ecommerce_service/{source.name}"] = source
    for rel in DATA_FILES:
        files[rel] = ROOT / rel
    files["config/__init__.py"] = None  # type: ignore[assignment]  # an empty package marker so the rules file installs at site-packages/config/
    for name in files:
        if Path(name).name in FORBIDDEN_NAMES:
            raise SystemExit(f"refusing to ship {name}")
    return files


def _record_hash(data: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def build(out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=False)
    dist = f"{NAME}-{VERSION}"
    wheel = out_dir / f"{dist}-py3-none-any.whl"
    entries: list[tuple[str, bytes]] = []
    for rel, src in sorted(release_files().items()):
        entries.append((rel, b"" if src is None else src.read_bytes()))
    metadata = "\n".join(["Metadata-Version: 2.1", f"Name: {NAME.replace('_', '-')}", f"Version: {VERSION}",
                          "Summary: Ecommerce Diagnostics Service (read-only, closed REST wrapper)", "Requires-Python: >=3.10",
                          *[f"Requires-Dist: {r}" for r in REQUIRES], ""]).encode()
    entries += [(f"{dist}.dist-info/METADATA", metadata),
                (f"{dist}.dist-info/WHEEL", b"Wheel-Version: 1.0\nGenerator: build_ecommerce_service_release\nRoot-Is-Purelib: true\nTag: py3-none-any\n"),
                (f"{dist}.dist-info/top_level.txt", b"app\nconfig\necommerce_service\n")]
    record = "".join(f"{n},{_record_hash(d)},{len(d)}\n" for n, d in entries) + f"{dist}.dist-info/RECORD,,\n"
    entries.append((f"{dist}.dist-info/RECORD", record.encode()))
    with zipfile.ZipFile(wheel, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries:
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))     # fixed timestamps: the wheel is reproducible
            info.external_attr = 0o644 << 16
            z.writestr(info, data)
    (out_dir / "requirements-service.txt").write_text("\n".join(REQUIRES) + "\n", encoding="utf-8")
    (out_dir / "MANIFEST.sha256").write_text("".join(f"{hashlib.sha256(d).hexdigest()}  {n}\n" for n, d in entries), encoding="utf-8")
    return wheel


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, type=Path, help="a NEW directory outside the main checkout")
    out = parser.parse_args().out.resolve()
    if out == ROOT or ROOT in out.parents:
        raise SystemExit("refusing to write the release inside the main checkout")
    print(build(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
