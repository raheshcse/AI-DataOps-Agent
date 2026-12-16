"""The database-target settings an MCP server child process must inherit.

The MCP stdio client starts a server child with only a short allow-list of variables (PATH, SYSTEMROOT, TEMP, USERNAME, ...). A database target configured through
the environment therefore never reached the child: it silently fell back to ``DB_SERVER=localhost`` (the DEFAULT instance, which SQL Server Express does not have),
and the Ecommerce guard then reported ``connection_failed`` although the parent process connected to the same database without trouble.

Only the NON-SECRET connection-target settings are forwarded, and only when set. ``DB_USER``, ``DB_PASSWORD``, API keys and every other variable are deliberately not
forwarded (the Ecommerce guard requires Windows integrated authentication, which needs no secret). This module lives outside ``app/agent``, whose modules may not
read the environment.
"""

from __future__ import annotations

import os
from typing import Mapping

FORWARDED_DB_SETTINGS = (
    "DB_SERVER", "DB_NAME", "DB_AUTH_MODE", "DB_DRIVER", "DB_ENCRYPT", "DB_TRUST_SERVER_CERTIFICATE", "DB_LOGIN_TIMEOUT_SECONDS",
)


def child_environment(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The connection-target variables (only those that are set and non-empty) to hand to an MCP server child."""
    source = os.environ if environ is None else environ
    return {name: source[name] for name in FORWARDED_DB_SETTINGS if source.get(name)}
