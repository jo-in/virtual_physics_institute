"""Compatibility CLI entrypoint for sandbox_service (keeps health probes stdlib-only)."""

from __future__ import annotations

from agentic_science_sandbox.cli import _get_env, _run_probe, main  # noqa: F401

if __name__ == "__main__":
    main()
