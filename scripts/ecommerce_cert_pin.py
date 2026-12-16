"""Print the pin of a PUBLIC certificate, with the project's own algorithm (read-only; never opens a private key).

The pin is the SHA-256 of the certificate's DER encoding, lower-case hex (the same function the PKI generator and the service use). Put the
api-client-cert.pem pin in the service config as ``client_cert_pin``. Usage: python scripts/ecommerce_cert_pin.py <cert.pem> [<cert.pem> ...]"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ecommerce_service_pki import sha256_fingerprint  # noqa: E402


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__.splitlines()[0], file=sys.stderr)
        return 2
    for name in argv:
        data = Path(name).read_bytes()
        if b"PRIVATE KEY" in data:
            print(f"refusing {Path(name).name}: it contains private key material", file=sys.stderr)
            return 3
        print(f"{Path(name).name}  {sha256_fingerprint(data)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
