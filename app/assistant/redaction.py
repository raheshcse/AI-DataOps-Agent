"""Pattern-based secret redaction for everything the assistant stores, shows or sends to a model (Phase 8 corrections, M4).

Two different things, deliberately kept apart:

* REDACTION replaces a credential-looking value with ``[REDACTED]`` and carries on. It is applied to the user's message before
  routing, to stored conversation text, to model payloads and to evidence digests. The rest of the message is still answered.
* REJECTION refuses a request outright (SQL, commands, code, any ``scheme://`` address). That is ``chat_router``'s job and
  happens before any model call. A pasted connection string is therefore both redacted (so the secret never travels or is
  stored) and, because it contains an address, refused.

LIMITS. This is pattern matching, not secret detection. It misses secrets with no recognisable shape or label (an arbitrary
password sitting in prose, a base64 blob, a token with a custom prefix), and it can redact harmless text that merely looks like a
secret (a long hex id, a sentence such as ``token: usage``). A secret you type is only as safe as its pattern. The warning shown to
the user when something was redacted says so.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

REDACTED = "[REDACTED]"
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# (kind, pattern, replacement). Order matters: structural patterns first, so a URL's credentials go before generic rules see them.
_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), REDACTED),
    # scheme://user:password@host  (postgres, postgresql, mssql, mysql, mongodb(+srv), redis, amqp, ftp, https, ...)
    ("url_credentials", re.compile(r"(?P<scheme>\b[A-Za-z][A-Za-z0-9+.\-]{1,30}://)[^\s/@]*:[^\s/@]*@"), r"\g<scheme>" + REDACTED + "@"),
    # scheme://token@host  (a single userinfo value, e.g. a personal access token)
    ("url_userinfo", re.compile(r"(?P<scheme>\b[A-Za-z][A-Za-z0-9+.\-]{1,30}://)(?!\[REDACTED\]@)[^\s/@:]{8,}@"), r"\g<scheme>" + REDACTED + "@"),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA|ANPA|ANVA|AIPA)[A-Z0-9]{16}\b"), REDACTED),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{20,})\b"), REDACTED),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"), REDACTED),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"), REDACTED),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"), REDACTED),
    ("openai_style_key", re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"), REDACTED),
    ("bearer_token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=\-]{8,}"), "Bearer " + REDACTED),
    # name = value / name: value for common secret names, including connection-string parts (Password=...; Pwd=...; User ID=...)
    ("named_secret", re.compile(
        r"(?i)\b(?P<name>[A-Za-z0-9_.\-]*(?:api[_-]?key|access[_-]?key|secret[_-]?key|client[_-]?secret|private[_-]?key|"
        r"account[_-]?key|shared[_-]?access[_-]?key|secret|token|passwd|password|pwd|authorization|credentials?))"
        r"(?P<sep>\s*[=:]\s*)(?:\"[^\"]*\"|'[^']*'|(?:bearer\s+)?[^\s,;&\"']+)"),
     r"\g<name>\g<sep>" + REDACTED),
    ("user_id_assignment", re.compile(r"(?i)\b(?P<name>user\s*id|uid)(?P<sep>\s*=\s*)[^\s;,]+"), r"\g<name>\g<sep>" + REDACTED),
    # a long hexadecimal run that has both letters and digits looks like a digest or a token, not a word
    # Not when it is part of a prefixed identifier ("op-<hex>", "inc-<hex>"): those are the platform's own ids, not secrets.
    ("hex_token", re.compile(r"(?<![\w\-])(?=[0-9a-fA-F]*[0-9])(?=[0-9a-fA-F]*[a-fA-F])[0-9a-fA-F]{32,}(?![\w\-])"), REDACTED),
)


@dataclass(frozen=True)
class Redaction:
    text: str
    kinds: tuple[str, ...]

    @property
    def changed(self) -> bool:
        return bool(self.kinds)


def redact_secrets(text: str, *, skip: tuple[str, ...] = ()) -> Redaction:
    """Replace credential-looking values. Returns the cleaned text and the kinds of pattern that fired (never the values).
    ``skip`` omits named rules; the only caller that does is backend-data digests, which skip ``hex_token`` because the simulator's
    run ids are bare 32-digit hex."""
    out, kinds = text or "", []
    for kind, pattern, replacement in _RULES:
        if kind in skip:
            continue
        out, count = pattern.subn(replacement, out)
        if count:
            kinds.append(kind)
    return Redaction(out, tuple(kinds))


def sanitise(text: str, limit: int, *, backend_data: bool = False) -> str:
    """Redact FIRST, then strip control characters, collapse whitespace and cap the length (so a cut can never split a secret).
    ``backend_data`` marks text that came from the platform API (not typed by a person): bare hex ids are then left alone."""
    cleaned = redact_secrets(_CONTROL.sub("", text or ""), skip=("hex_token",) if backend_data else ()).text
    cleaned = " ".join(cleaned.split())
    return cleaned if len(cleaned) <= limit else cleaned[: max(0, limit - 1)] + "…"


def redact_text(text: str) -> str:
    """The text with credential-looking values replaced (Phase 10.1 convenience over :func:`redact_secrets`)."""
    return redact_secrets(text).text
