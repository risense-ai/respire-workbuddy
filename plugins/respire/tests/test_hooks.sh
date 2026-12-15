#!/usr/bin/env bash
# Runtime fixture suite; no CLI processes or user-library writes.
set -eu
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ "$#" -ne 0 ]; then
  echo "No live write probes are supported; run without arguments." >&2
  exit 1
fi
PYTHON="${PYTHON:-python3}"
exec "$PYTHON" "$ROOT/tests/test_ci.py"
