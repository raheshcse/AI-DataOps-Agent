"""Mutual TLS for the service and its client: TLS 1.3 only, pinned peers, no fallback.

The pinned certificate IS the trust anchor: the trust store holds exactly the pinned certificate(s) and nothing else, so a peer
whose certificate is not one of them fails the handshake itself. The configured fingerprints are checked against the files at
start-up, so a pin and a trust store cannot disagree. Certificates are self-signed leaves for 127.0.0.1 (no CA, nothing to
revoke; rotation replaces the leaf, with at most a 14-day overlap)."""

from __future__ import annotations

import hashlib
import ssl
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization

MAX_CERT_LIFETIME_DAYS = 90
ROTATE_BEFORE_DAYS = 30


class TlsError(Exception):
    """Fixed reason only."""


def fingerprint_of_pem(pem: bytes) -> str:
    cert = x509.load_pem_x509_certificate(pem)
    return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


def inspect_certificate(pem: bytes, *, now: datetime | None = None) -> dict:
    """Validity facts for operators and start-up checks: ``expired``, ``days_left``, ``rotate_now`` and ``lifetime_ok``."""
    cert = x509.load_pem_x509_certificate(pem)
    now = now or datetime.now(timezone.utc)
    start, end = cert.not_valid_before_utc, cert.not_valid_after_utc
    left = (end - now).total_seconds() / 86400
    return {"expired": now > end or now < start, "days_left": round(left, 2), "rotate_now": left <= ROTATE_BEFORE_DAYS,
            "lifetime_ok": (end - start) <= timedelta(days=MAX_CERT_LIFETIME_DAYS, minutes=5)}


def _read(path: str) -> bytes:
    try:
        return Path(path).read_bytes()
    except OSError:
        raise TlsError("certificate_unreadable") from None


def verify_pin(path: str, expected_hex: str) -> bytes:
    pem = _read(path)
    try:
        actual = fingerprint_of_pem(pem)
    except ValueError:
        raise TlsError("certificate_invalid") from None
    if actual != expected_hex:
        raise TlsError("certificate_pin_mismatch")
    return pem


def server_context(cert_file: str, key_file: str, pinned_client_pems: list[bytes]) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.verify_mode = ssl.CERT_REQUIRED                    # a client certificate is mandatory for every connection, /healthz included
    ctx.load_cert_chain(cert_file, key_file)
    ctx.load_verify_locations(cadata="".join(p.decode("ascii") for p in pinned_client_pems))
    return ctx


def client_context(pinned_server_pem: bytes, client_cert_file: str, client_key_file: str) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.check_hostname = True                              # the certificate carries the IP SAN 127.0.0.1
    ctx.load_verify_locations(cadata=pinned_server_pem.decode("ascii"))
    ctx.load_cert_chain(client_cert_file, client_key_file)
    return ctx
