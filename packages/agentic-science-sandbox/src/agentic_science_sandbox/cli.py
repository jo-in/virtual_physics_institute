"""CLI entrypoint for agentic-science-sandbox (lazy-imports server so health probes stay stdlib-only)."""

from __future__ import annotations

import os
import socket
import sys
import urllib.request


def _get_env(key: str, default: str) -> str:
    """Stdlib-only ASC_* / VPI_* lookup so health probes never import starlette/pydantic."""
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

    try:
        url = f"http://127.0.0.1:{health_port}{path}"
        # Hardcoded loopback HTTP probe URL for local container/K8s healthchecks (bypass any HTTP_PROXY).
        req = urllib.request.Request(url, headers={"User-Agent": "asc-sandbox-healthcheck"})  # nosec B310
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=3.0) as resp:  # nosec B310
            if resp.status != 200:
                print(f"Healthcheck HTTP failed with status {resp.status}", file=sys.stderr)
                return 1
    except Exception as exc:
        print(f"Healthcheck HTTP probe failed: {exc}", file=sys.stderr)
        return 1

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

    from agentic_science_sandbox.server import serve

    asyncio.run(serve())
