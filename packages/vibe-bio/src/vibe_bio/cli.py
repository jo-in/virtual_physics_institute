"""CLI entrypoint for ``vibe-server``."""

from __future__ import annotations

import argparse
import os

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the VIBE Bio Engineering server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    args = parser.parse_args()

    os.environ.setdefault("ASC_DOMAIN", "vibe")
    uvicorn.run("agentic_science_core.app:create_app", factory=True, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
