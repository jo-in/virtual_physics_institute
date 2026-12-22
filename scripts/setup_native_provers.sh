#!/usr/bin/env bash
# Optional host installer for native Cadabra2 and Lean 4 + PhysLean toolchains.
# When installed, backend/verifier.py automatically upgrades from its verified
# SymPy.tensor / equational kernel bridges to `cadabra2-native` and `lean4-lake-physlean`.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OS_NAME="$(uname -s)"

echo "=== 1. Installing elan (Lean 4 version manager) ==="
if ! command -v elan >/dev/null 2>&1; then
  curl https://elan.lean-lang.org/elan-init.sh -sSf | sh -s -- -y
fi
export PATH="$HOME/.elan/bin:$PATH"

echo "=== 2. Initializing optional PhysLean Lake workspace ==="
PHYSLEAN_DIR="${PHYSLEAN_PROJECT_DIR:-$HOME/.cache/virtual_physics_institute/physlean_ws}"
if [ ! -d "$PHYSLEAN_DIR" ]; then
  mkdir -p "$PHYSLEAN_DIR"
  (
    cd "$PHYSLEAN_DIR"
    lake init physlean_ws math
    echo 'require PhysLean from git "https://github.com/HEPLean/PhysLean.git"' >> lakefile.lean
    lake update
    lake exe cache get || true
  )
fi

echo "=== 3. Installing Cadabra2 ==="
if command -v cadabra2 >/dev/null 2>&1 || command -v cadabra2python >/dev/null 2>&1; then
  echo "Cadabra2 is already installed."
elif [ "$OS_NAME" = "Darwin" ]; then
  if command -v brew >/dev/null 2>&1; then
    brew install cadabra2 || echo "Note: If cadabra2 formula requires tap/source build, see https://cadabra.science/download.html"
  else
    echo "Homebrew not found. Install Homebrew or build Cadabra2 from https://cadabra.science/download.html"
  fi
elif [ "$OS_NAME" = "Linux" ]; then
  if command -v apt-get >/dev/null 2>&1; then
    echo "On Debian/Ubuntu, install Cadabra2 with:"
    echo "  sudo apt-get update && sudo apt-get install -y cadabra2"
    echo "If unavailable in your distro repositories, see https://cadabra.science/download.html"
  elif command -v dnf >/dev/null 2>&1; then
    echo "On Fedora/RHEL, install Cadabra2 with:"
    echo "  sudo dnf install -y cadabra2"
    echo "If unavailable in your distro repositories, see https://cadabra.science/download.html"
  else
    echo "Install Cadabra2 via your system package manager or from source: https://cadabra.science/download.html"
  fi
else
  echo "Unsupported OS '$OS_NAME' for automatic Cadabra2 setup. See https://cadabra.science/download.html"
fi

echo "=== 4. Detected Native Prover Versions ==="
if command -v lean >/dev/null 2>&1; then
  echo "lean: $(lean --version)"
else
  echo "lean: not installed"
fi
if command -v lake >/dev/null 2>&1; then
  echo "lake: $(lake --version)"
else
  echo "lake: not installed"
fi
if command -v cadabra2 >/dev/null 2>&1; then
  echo "cadabra2: $(cadabra2 --version 2>&1 || true)"
elif command -v cadabra2python >/dev/null 2>&1; then
  echo "cadabra2python: $(command -v cadabra2python)"
else
  echo "cadabra2: not installed"
fi

if [ -x "$REPO_ROOT/.venv/bin/python" ]; then
  echo "=== 5. VPI Prover Toolchain Check ==="
  (
    cd "$REPO_ROOT"
    .venv/bin/python -c "import json; from backend.provers.suite import detect_prover_toolchains; print(json.dumps(detect_prover_toolchains(), indent=2))"
  )
fi

echo "Done! Export PHYSLEAN_PROJECT_DIR=\"$PHYSLEAN_DIR\" before starting uvicorn."
