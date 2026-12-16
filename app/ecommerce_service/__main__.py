"""``python -I -m ecommerce_service --config <file>`` (the release) or ``python -m app.ecommerce_service`` (a checkout, tests only).

The environment is rebuilt BEFORE anything else is imported, so no inherited secret can reach the settings library."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    from .bootstrap import scrub_environment
    scrub_environment()
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2 or args[0] != "--config":
        print("usage: python -I -m ecommerce_service --config <file>", file=sys.stderr)
        return 2
    from datetime import date

    from .config import ConfigError, load_config
    from .runtime import StartupError, bind_exclusive, build_asgi, build_server, build_tls
    try:
        cfg = load_config(args[1])
        ctx = build_tls(cfg, date.today())
        asgi = build_asgi(cfg)
        sock = bind_exclusive(cfg.host, cfg.port)
    except (ConfigError, StartupError) as exc:
        print(f"ecommerce service not started: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - type only
        print(f"ecommerce service not started: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(f"ecommerce service listening on {cfg.host}:{cfg.port} (TLS 1.3, client certificate required)", file=sys.stderr)
    build_server(cfg, asgi, ctx, sock).run(sockets=[sock])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
