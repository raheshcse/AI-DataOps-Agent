"""Black-box mutual-TLS probe for the Ecommerce Diagnostics Service (standard library only, read-only).

Why this exists: with TLS 1.3 the CLIENT finishes its handshake BEFORE the server has checked the client certificate. A server that
requires a client certificate therefore still lets ``wrap_socket()`` return normally for a client that sent none, and reports the
refusal as an alert on the first read. A probe that only completes a handshake and then says "handshake succeeded without a client
certificate" is a false alarm. The only question that matters is: **was an HTTP response ever served?** Every unauthenticated check
here sends a real request and passes only when no HTTP byte comes back.

Nothing here writes, connects to SQL Server, or prints key material. A client key is read only when ``--client-key`` is given (run as the
API account); it is loaded into the TLS context and never displayed. Exit code 0 only if every executed check passed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import socket
import ssl
import sys
from dataclasses import dataclass, field

REQUEST = b"GET /healthz HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\nUser-Agent: mtls-probe\r\n\r\n"


@dataclass
class Session:
    """What actually happened on one connection."""
    handshake_completed: bool = False          # client side only; says nothing about the server accepting the client
    tls_version: str | None = None
    served_http: bool = False                  # an HTTP status line came back: the request was accepted by the application
    status: int | None = None
    body: bytes = b""
    error: str | None = None                   # exception class and OpenSSL reason, no secrets
    server_cert_sha256: str | None = None
    notes: list[str] = field(default_factory=list)


def _reason(exc: BaseException) -> str:
    text = str(exc).replace("\n", " ")
    return f"{type(exc).__name__}: {text[:160]}"


def exchange(host: str, port: int, ctx: ssl.SSLContext, *, request: bytes = REQUEST, timeout: float = 5.0) -> Session:
    """Connect, handshake, send one request, read the reply. Never raises: failures are recorded in the Session."""
    s = Session()
    try:
        raw = socket.create_connection((host, port), timeout=timeout)
    except OSError as exc:
        s.error = _reason(exc)
        return s
    try:
        try:
            tls = ctx.wrap_socket(raw, server_hostname=host)
        except (ssl.SSLError, OSError) as exc:
            s.error = _reason(exc)
            raw.close()
            return s
        with tls:
            s.handshake_completed = True
            s.tls_version = tls.version()
            der = tls.getpeercert(binary_form=True)
            s.server_cert_sha256 = hashlib.sha256(der).hexdigest() if der else None
            try:
                tls.sendall(request)
                data = b""
                while len(data) < 1_000_000:
                    chunk = tls.recv(65536)
                    if not chunk:
                        break
                    data += chunk
            except (ssl.SSLError, OSError) as exc:
                s.error = _reason(exc)
                data = b""
            head, _, body = data.partition(b"\r\n\r\n")
            if head.startswith(b"HTTP/"):
                s.served_http = True
                try:
                    s.status = int(head.split(b" ", 2)[1])
                except (IndexError, ValueError):
                    s.status = None
                s.body = body
            if s.handshake_completed and not s.served_http:
                s.notes.append("handshake completed on the client side, then the connection was refused before any HTTP response (TLS 1.3 reports "
                               "a missing or wrong client certificate as an alert on the first read)")
    except OSError as exc:
        s.error = s.error or _reason(exc)
    return s


def _client_ctx(server_pem: bytes | None, *, cert: str | None = None, key: str | None = None, minimum=ssl.TLSVersion.TLSv1_3,
                maximum: ssl.TLSVersion | None = None) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = minimum
    if maximum is not None:
        ctx.maximum_version = maximum
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.check_hostname = True                          # the service certificate carries the IP SAN 127.0.0.1
    if server_pem is not None:
        ctx.load_verify_locations(cadata=server_pem.decode("ascii"))
    if cert and key:
        ctx.load_cert_chain(cert, key)
    return ctx


def _result(name: str, passed: bool, detail: str, **extra) -> dict:
    return {"check": name, "status": "PASS" if passed else "FAIL", "detail": detail, **extra}


def run_checks(host: str, port: int, server_cert_file: str, *, client_cert: str | None = None, client_key: str | None = None,
               timeout: float = 5.0, other_server_pem: bytes | None = None) -> list[dict]:
    """The black-box checks. ``client_cert``/``client_key`` (the API account's) enable the authenticated checks; without them those are NOT RUN."""
    pem = open(server_cert_file, "rb").read()
    results: list[dict] = []

    # 1. a client WITHOUT a certificate must never be served (the handshake alone is not the test)
    s = exchange(host, port, _client_ctx(pem), timeout=timeout)
    results.append(_result("no client certificate is refused", not s.served_http,
                           "no HTTP response was served" if not s.served_http else "SERVED: an HTTP response came back without a client certificate",
                           handshake_completed_client_side=s.handshake_completed, tls_version=s.tls_version, error=s.error, note="; ".join(s.notes)))

    # 2. TLS 1.2 is refused (even with a certificate, when one is available)
    s = exchange(host, port, _client_ctx(pem, cert=client_cert, key=client_key, minimum=ssl.TLSVersion.TLSv1_2, maximum=ssl.TLSVersion.TLSv1_2), timeout=timeout)
    results.append(_result("TLS 1.2 is refused", not s.handshake_completed and not s.served_http,
                           "the handshake failed" if not s.handshake_completed else "TLS 1.2 was ACCEPTED", error=s.error))

    # 3. the client pins the service certificate: a different pinned certificate must fail the handshake
    if other_server_pem is not None:
        s = exchange(host, port, _client_ctx(other_server_pem, cert=client_cert, key=client_key), timeout=timeout)
        results.append(_result("a client pinning a different server certificate rejects this server", not s.handshake_completed and not s.served_http,
                               "the handshake failed" if not s.handshake_completed else "the client ACCEPTED a certificate it had not pinned", error=s.error))

    # 4. the server certificate that is actually presented
    s = exchange(host, port, _client_ctx(pem, cert=client_cert, key=client_key), timeout=timeout)
    if client_cert and client_key:
        expected = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem.decode("ascii"))).hexdigest()
        results.append(_result("the service presents the pinned server certificate", s.server_cert_sha256 == expected,
                               f"presented sha256={s.server_cert_sha256}", expected_sha256=expected, error=s.error))
        results.append(_result("the pinned client certificate is accepted over TLS 1.3 and /healthz answers 200",
                               s.tls_version == "TLSv1.3" and s.served_http and s.status == 200, f"tls={s.tls_version} status={s.status}", error=s.error))
    else:
        for name in ("the service presents the pinned server certificate", "the pinned client certificate is accepted over TLS 1.3 and /healthz answers 200"):
            results.append({"check": name, "status": "NOT RUN", "detail": "needs the API account's client certificate and key (--client-cert/--client-key)"})
    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--server-cert", required=True, help="PEM of the service certificate (public)")
    ap.add_argument("--client-cert", help="PEM of the API client certificate (public)")
    ap.add_argument("--client-key", help="the API account's private key; read as that account only, never printed")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.host != "127.0.0.1":
        print("refused: the service is loopback-only; probing another address is not supported", file=sys.stderr)
        return 2
    other, _ = _throwaway_other_cert()
    results = run_checks(args.host, args.port, args.server_cert, client_cert=args.client_cert, client_key=args.client_key, other_server_pem=other)
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for r in results:
            print(f"[{r['status']}] {r['check']}\n       {r['detail']}")
    return 0 if all(r["status"] in ("PASS", "NOT RUN") for r in results) else 1


def _throwaway_other_cert() -> tuple[bytes | None, None]:
    """A freshly generated, unrelated server certificate (never written to disk) to prove the client rejects a certificate it did not pin."""
    try:
        from datetime import datetime, timedelta, timezone

        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, "unrelated")])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1)).sign(key, hashes.SHA256()))
        return cert.public_bytes(serialization.Encoding.PEM), None
    except ImportError:                                  # the probe stays usable without the cryptography package; that check is then absent
        return None, None


if __name__ == "__main__":
    sys.exit(main())
