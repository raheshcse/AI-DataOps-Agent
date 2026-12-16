"""The service's own strict configuration. No environment variables, no ``.env``, no shared settings object.

The file is plain ``key=value`` lines. Unknown keys are refused (``extra="forbid"``), so a SQL password, an OpenAI key or any API
secret cannot be supplied by accident: there is no field to put it in. The database login is the Windows account the process
runs as (integrated authentication); there is no SQL authentication path.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
MAX_PIN_OVERLAP_DAYS = 14
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class ConfigError(Exception):
    """A configuration problem. The message never contains a value."""


class ServiceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    host: Literal["127.0.0.1"] = HOST
    port: int = Field(default=DEFAULT_PORT, ge=1024, le=65535)
    workers: Literal[1] = 1
    tls_cert_file: str = Field(min_length=1, max_length=300)
    tls_key_file: str = Field(min_length=1, max_length=300)
    # Pinned client certificates. The primary pin is required; the secondary only exists during a controlled rotation overlap.
    client_cert_file: str = Field(min_length=1, max_length=300)
    client_cert_pin: str
    client_cert_file_next: str | None = Field(default=None, max_length=300)
    client_cert_pin_next: str | None = None
    pin_overlap_starts: date | None = None
    pin_overlap_expires: date | None = None
    # Public verification key(s) for Invocation Authorisations (two only while a key rotates).
    ia_public_key_files: tuple[str, ...] = Field(min_length=1, max_length=2)
    registry_digest_pin: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    # The only database settings: where SQL Server is. The login is the process's Windows identity.
    db_server: str = Field(pattern=r"^[^;{}=\s]{1,128}$")
    db_driver: str = Field(default="ODBC Driver 18 for SQL Server", pattern=r"^[A-Za-z0-9 ._()\-]{1,80}$")
    db_encrypt: bool = True
    db_trust_server_certificate: bool = False
    db_login_timeout_seconds: int = Field(default=5, ge=1, le=60)
    result_limit_bytes: int = Field(default=65536, ge=1024, le=65536)
    ia_lifetime_seconds: int = Field(default=30, ge=1, le=60)

    @field_validator("client_cert_pin", "client_cert_pin_next", mode="before")
    @classmethod
    def _pin(cls, v):
        if v is None:
            return v
        v = str(v).strip().lower().replace(":", "")
        if not _HEX64.match(v):
            raise ValueError("pin")
        return v

    @model_validator(mode="after")
    def _overlap(self):
        nxt = (self.client_cert_file_next, self.client_cert_pin_next)
        if any(nxt) and not all(nxt):
            raise ValueError("overlap")
        if all(nxt):
            if not (self.pin_overlap_starts and self.pin_overlap_expires):
                raise ValueError("overlap")
            if not self.pin_overlap_starts < self.pin_overlap_expires <= self.pin_overlap_starts + timedelta(days=MAX_PIN_OVERLAP_DAYS):
                raise ValueError("overlap")
            if self.client_cert_pin_next == self.client_cert_pin:
                raise ValueError("overlap")
        elif self.pin_overlap_starts or self.pin_overlap_expires:
            raise ValueError("overlap")
        return self


def parse_config_text(text: str) -> ServiceConfig:
    values: dict[str, object] = {}
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key = key.strip().lower()
        if not sep or not re.fullmatch(r"[a-z0-9_]{1,40}", key) or key in values:
            raise ConfigError(f"configuration line {number} is not a unique key=value line")
        value = value.strip()
        if key == "ia_public_key_files":
            values[key] = tuple(p.strip() for p in value.split(",") if p.strip())
        elif key in ("port", "workers", "db_login_timeout_seconds", "result_limit_bytes", "ia_lifetime_seconds"):
            if not re.fullmatch(r"[0-9]{1,6}", value):
                raise ConfigError(f"{key} must be a whole number")
            values[key] = int(value)
        elif key in ("db_encrypt", "db_trust_server_certificate"):
            if value.lower() not in ("true", "false"):
                raise ConfigError(f"{key} must be true or false")
            values[key] = value.lower() == "true"
        else:
            values[key] = value
    try:
        return ServiceConfig(**values)
    except ValidationError as exc:                      # field names only: never the values
        bad = sorted({str(e["loc"][0]) if e["loc"] else "config" for e in exc.errors()})
        raise ConfigError("invalid configuration: " + ", ".join(bad)) from None


def load_config(path: str | Path) -> ServiceConfig:
    p = Path(path)
    if not p.is_file() or p.stat().st_size > 16_384:
        raise ConfigError("configuration file missing or too large")
    return parse_config_text(p.read_text(encoding="utf-8"))


def guard_settings(cfg: ServiceConfig):
    """The ONLY way the service builds database settings: explicit values, ``_env_file=None``, and every secret-bearing field forced
    empty. ``get_settings()`` is never called, and the main ``.env`` is never read."""
    from app.config import Settings

    return Settings(_env_file=None, openai_api_key=None, db_user=None, db_password=None, db_auth_mode="windows",
                    db_server=cfg.db_server, db_driver=cfg.db_driver, db_encrypt=cfg.db_encrypt,
                    db_trust_server_certificate=cfg.db_trust_server_certificate, db_login_timeout_seconds=cfg.db_login_timeout_seconds)
