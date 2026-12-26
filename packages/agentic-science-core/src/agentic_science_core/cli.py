"""CLI entrypoint for ``asc-server``."""

from __future__ import annotations

import argparse
import os

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Agentic Science Core API server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--domain", default=None, help="Explicit domain plugin ID (sets ASC_DOMAIN).")
    args = parser.parse_args()

    if args.domain:
        os.environ["ASC_DOMAIN"] = args.domain

    uvicorn.run("agentic_science_core.app:create_app", factory=True, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
