"""CLI entrypoint for sandbox_service."""

from __future__ import annotations

import asyncio
import sys

from sandbox_service.server import run_healthcheck_cli, serve


def main() -> None:
    if "--healthcheck" in sys.argv:
        sys.exit(run_healthcheck_cli())
    asyncio.run(serve())


if __name__ == "__main__":
    main()
