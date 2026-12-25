"""CLI entrypoint for sandbox_service (lazy-imports server so health probes stay stdlib-only)."""

from __future__ import annotations

import os
import socket
import sys
import urllib.request


def _get_env(key: str, default: str) -> str:
    """Stdlib-only ASC_* / VPI_* lookup (never imports backend to keep health probes lightweight)."""
    for prefix in ("ASC_", "VPI_"):
        val = os.environ.get(f"{prefix}{key}")
        if val is not None and val != "":
            return val
    return default


def _run_probe(path: str, *, check_main_port: bool = True) -> int:
    """Probe the loopback health endpoint (and optionally main TCP port) using stdlib only."""
    try:
        health_port = int(_get_env("SANDBOX_HEALTH_PORT", "8092"))
        main_port = int(_get_env("SANDBOX_PORT", "8091"))
    except ValueError as exc:
        print(f"Healthcheck invalid port configuration: {exc}", file=sys.stderr)
        return 1

    # 1. Probe loopback health HTTP endpoint
    try:
        url = f"http://127.0.0.1:{health_port}{path}"
        # Hardcoded loopback HTTP probe URL for local container/K8s healthchecks.
        req = urllib.request.Request(url, headers={"User-Agent": "vpi-sandbox-healthcheck"})  # nosec B310
        # Hardcoded loopback HTTP probe URL for local container/K8s healthchecks.
        with urllib.request.urlopen(req, timeout=3.0) as resp:  # nosec B310
            if resp.status != 200:
                print(f"Healthcheck HTTP failed with status {resp.status}", file=sys.stderr)
                return 1
    except Exception as exc:
        print(f"Healthcheck HTTP probe failed: {exc}", file=sys.stderr)
        return 1

    # 2. Check main listener accepts TCP connections (skipped for /livez so draining pods stay alive)
    if check_main_port:
        try:
            with socket.create_connection(("127.0.0.1", main_port), timeout=3.0):
                pass
        except Exception as exc:
            print(f"Healthcheck TCP probe to main port {main_port} failed: {exc}", file=sys.stderr)
            return 1

    return 0


def main() -> None:
    if "--liveness" in sys.argv:
        raise SystemExit(_run_probe("/livez", check_main_port=False))
    if "--readiness" in sys.argv or "--healthcheck" in sys.argv:
        raise SystemExit(_run_probe("/readyz", check_main_port=True))

    import asyncio

    from sandbox_service.server import serve

    asyncio.run(serve())


if __name__ == "__main__":
    main()
