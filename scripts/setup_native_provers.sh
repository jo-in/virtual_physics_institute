#!/usr/bin/env bash
# Optional host installer for native Cadabra2 and Lean 4 + PhysLean toolchains.
# When installed, backend/verifier.py automatically upgrades from its verified
# SymPy.tensor / equational kernel bridges to `cadabra2-native` and `lean4-lake-physlean`.

set -euo pipefail

echo "=== 1. Installing elan (Lean 4 version manager) ==="
if ! command -v elan >/dev/null 2>&1; then
  curl https://elan.lean-lang.org/elan-init.sh -sSf | sh -s -- -y
fi
export PATH="$HOME/.elan/bin:$PATH"

echo "=== 2. Initializing optional PhysLean Lake workspace ==="
PHYSLEAN_DIR="${PHYSLEAN_PROJECT_DIR:-$HOME/.cache/virtual_physics_institute/physlean_ws}"
if [ ! -d "$PHYSLEAN_DIR" ]; then
  mkdir -p "$PHYSLEAN_DIR"
  cd "$PHYSLEAN_DIR"
  lake init physlean_ws math
  echo 'require PhysLean from git "https://github.com/HEPLean/PhysLean.git"' >> lakefile.lean
  lake update
  lake exe cache get || true
fi

echo "=== 3. Installing Cadabra2 (macOS Homebrew) ==="
if command -v brew >/dev/null 2>&1 && ! command -v cadabra2 >/dev/null 2>&1; then
  brew install cadabra2 || echo "Note: If cadabra2 formula requires tap/source build, see https://cadabra.science/download.html"
fi

echo "Done! Export PHYSLEAN_PROJECT_DIR=\"$PHYSLEAN_DIR\" before starting uvicorn."
