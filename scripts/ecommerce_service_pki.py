"""Key and certificate generation for the Ecommerce Diagnostics Service (Phase 9.3). NOT run by the build or by any test on a real machine.

Generates, into a directory the OPERATOR chooses (never inside the main checkout):
  * a self-signed EC P-256 server certificate and key for 127.0.0.1 (90 days),
  * a self-signed EC P-256 client certificate and key for the API process (90 days),
  * a dedicated Ed25519 key pair for Invocation Authorisations (private key for the API only, public key for the service).
Self-signed leaves are the pinned trust anchors; there is no CA. Private keys are written with owner-only POSIX modes here; on
Windows run ``scripts/windows/Set-EcommerceServiceAcls.ps1`` afterwards (it sets the ACLs this script cannot).
The library functions are used by the tests with throwaway material in temporary directories.
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

LIFETIME_DAYS = 90


def make_self_signed(common_name: str, *, client: bool, days: int = LIFETIME_DAYS, now: datetime | None = None) -> tuple[bytes, bytes]:
    key = ec.generate_private_key(ec.SECP256R1())
    now = now or datetime.now(timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    builder = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
               .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
               .not_valid_after(now + timedelta(days=days))
               .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
               .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH if client else ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
               .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False))
    cert = builder.sign(key, hashes.SHA256())
    return (cert.public_bytes(serialization.Encoding.PEM),
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def make_ia_keypair() -> tuple[bytes, bytes]:
    key = Ed25519PrivateKey.generate()
    return (key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()),
            key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))


def sha256_fingerprint(cert_pem: bytes) -> str:
    return hashlib.sha256(x509.load_pem_x509_certificate(cert_pem).public_bytes(serialization.Encoding.DER)).hexdigest()


def _write_private(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def generate(out_dir: Path) -> dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=False)
    s_cert, s_key = make_self_signed("ecommerce-diagnostics-service", client=False)
    c_cert, c_key = make_self_signed("ecommerce-diagnostics-api-client", client=True)
    ia_priv, ia_pub = make_ia_keypair()
    (out_dir / "service-cert.pem").write_bytes(s_cert)
    _write_private(out_dir / "service-key.pem", s_key)
    (out_dir / "api-client-cert.pem").write_bytes(c_cert)
    _write_private(out_dir / "api-client-key.pem", c_key)
    _write_private(out_dir / "ia-signing-private.pem", ia_priv)
    (out_dir / "ia-verify-public.pem").write_bytes(ia_pub)
    return {"service_cert_sha256": sha256_fingerprint(s_cert), "api_client_cert_sha256": sha256_fingerprint(c_cert)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out-dir", required=True, type=Path, help="a NEW directory outside the main checkout")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    target = args.out_dir.resolve()
    if root == target or root in target.parents:
        raise SystemExit("refusing to write key material inside the main checkout")
    pins = generate(target)
    print("Wrote certificates and keys to", target)
    for name, value in pins.items():
        print(f"{name}={value}")
    print("Next: run scripts/windows/Set-EcommerceServiceAcls.ps1 to restrict who can read the private keys.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
