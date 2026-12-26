"""Domain-agnostic evaluation harness CLI (`python -m agentic_science_core.evals`)."""

from __future__ import annotations

import sys


def main() -> None:
    print(
        "Use a domain eval runner (e.g. `python -m vpi_physics.evals` or `python -m backend.evals`) "
        "to execute domain benchmark suites.",
        file=sys.stderr,
    )
    raise SystemExit(2)


if __name__ == "__main__":
    main()
