"""Process-environment isolation for the service. NO blacklist: the environment is REBUILT from a short allow-list.

``python -I`` ignores ``PYTHON*`` variables and the user site, but it does not remove arbitrary variables, and the settings
library would read OPENAI_API_KEY, DB_PASSWORD, DATABASE_URL and the like straight from the environment. So before anything else
loads, every variable that is not on the list below is deleted and ``PATH`` is replaced by a fixed value."""

from __future__ import annotations

import os
from typing import MutableMapping

# Windows system variables a console process and the ODBC driver need. Nothing application-specific, nothing secret.
ALLOWED_ENV = frozenset({"SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERNAME", "USERDOMAIN",
                         "COMPUTERNAME", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "OS", "PROGRAMDATA", "PROGRAMFILES",
                         "PROGRAMFILES(X86)", "PROGRAMW6432", "COMMONPROGRAMFILES", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
                         "LANG", "LC_ALL", "TZ"})                       # the last three only matter off Windows (tests)


def fixed_path(environ: MutableMapping[str, str]) -> str:
    root = environ.get("SYSTEMROOT") or environ.get("WINDIR")
    if root:
        return os.pathsep.join([root + "\\System32", root])
    return os.pathsep.join(["/usr/bin", "/bin"])


def scrub_environment(environ: MutableMapping[str, str] | None = None) -> list[str]:
    """Delete everything not allow-listed (case-insensitively) and set a fixed PATH. Returns the NAMES removed (never values)."""
    env = os.environ if environ is None else environ
    removed = []
    for name in list(env):
        if name.upper() not in ALLOWED_ENV:
            removed.append(name)
            try:
                del env[name]
            except KeyError:
                pass
    env["PATH"] = fixed_path(env)
    return sorted(removed)
