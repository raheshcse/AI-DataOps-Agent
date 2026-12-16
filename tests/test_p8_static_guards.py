"""Phase 8 corrections (M3): the static guards actually catch what they claim to, and cover the assistant package."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_p7_8_frontend import (ALLOWED_CALLS, ASSISTANT_EXTRA_FORBIDDEN_IMPORTS, ASSISTANT_MODULES, DASHBOARD, GUARDED_MODULES,
                                      PLATFORM_MODULES, banned_calls, banned_imports)

BACKEND = ("app.persistence", "app.governance", "app.recovery", "app.services", "app.gateway", "app.db", "app.api", "sqlite3",
           "sqlalchemy", "pyodbc", "vsl_core")


def tree(src: str) -> ast.AST:
    return ast.parse(src)


def test_every_assistant_module_is_guarded_and_none_is_missed():
    on_disk = {f"assistant/{p.name}" for p in (DASHBOARD / "assistant").glob("*.py")}
    assert on_disk == set(ASSISTANT_MODULES) and len(on_disk) >= 11
    assert set(GUARDED_MODULES) == set(PLATFORM_MODULES) | on_disk


@pytest.mark.parametrize("snippet", ["open('x', 'w')", "Path('x').write_text('y')", "Path('x').write_bytes(b'y')", "p.unlink()",
                                     "os.system('x')", "subprocess.Popen(['x'])", "subprocess.run(['x'])",
                                     "subprocess.check_output(['x'])", "eval('1')", "exec('1')", "asyncio.run(x)"])
def test_risky_calls_are_detected(snippet):
    assert banned_calls(tree(snippet), "assistant/store.py"), snippet


def test_only_the_provider_may_use_asyncio_run():
    assert not banned_calls(tree("asyncio.run(x)"), "assistant/provider.py")
    assert banned_calls(tree("asyncio.run(x)"), "assistant/service.py")
    assert banned_calls(tree("loop.run(x)"), "assistant/provider.py")          # only the exact asyncio.run is allowed
    assert ALLOWED_CALLS == {("assistant/provider.py", "asyncio.run")}


@pytest.mark.parametrize("snippet", ["import sqlite3", "from app.persistence import x", "from app.gateway.gateway import G",
                                     "import vsl_core", "from app.api.v1 import app", "from app.db import session"])
def test_backend_imports_are_detected(snippet):
    assert banned_imports(tree(snippet), BACKEND), snippet


@pytest.mark.parametrize("snippet", ["import openai", "import httpx", "import requests", "import subprocess", "import socket",
                                     "from urllib.request import urlopen", "import pickle", "from pathlib import Path",
                                     "import shutil", "import tempfile"])
def test_direct_network_process_and_file_imports_are_detected_in_the_assistant(snippet):
    assert banned_imports(tree(snippet), ASSISTANT_EXTRA_FORBIDDEN_IMPORTS), snippet


@pytest.mark.parametrize("snippet", ["import re", "import json", "import threading", "import asyncio", "from app.agent.llm import ChatModel",
                                     "from datetime import datetime", "import secrets"])
def test_safe_imports_are_not_banned(snippet):
    assert not banned_imports(tree(snippet), BACKEND + ASSISTANT_EXTRA_FORBIDDEN_IMPORTS), snippet


def test_the_guard_does_not_depend_on_the_working_directory(tmp_path):
    """Run the guard's own path logic from an unrelated directory: it must still find every assistant module."""
    code = ("import sys; sys.path.insert(0, %r); import tests.test_p7_8_frontend as t; "
            "print(len(t.ASSISTANT_MODULES), t.DASHBOARD.is_absolute())") % str(Path(__file__).resolve().parents[1])
    out = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": ""})
    assert out.returncode == 0, out.stderr[-400:]
    count, absolute = out.stdout.split()
    assert int(count) >= 11 and absolute == "True"


def test_the_real_assistant_sources_pass_every_guard():
    for name in ASSISTANT_MODULES:
        t = ast.parse((DASHBOARD / name).read_text(encoding="utf-8"))
        assert not banned_calls(t, name) and not banned_imports(t, BACKEND) and not banned_imports(t, ASSISTANT_EXTRA_FORBIDDEN_IMPORTS), name
