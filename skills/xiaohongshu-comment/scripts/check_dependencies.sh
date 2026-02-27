#!/usr/bin/env bash
set -euo pipefail

MISSING=0
for bin in python3 mcporter; do
  if ! command -v "$bin" >/dev/null 2>&1; then
    echo "missing: $bin"
    MISSING=1
  else
    echo "ok: $bin -> $(command -v "$bin")"
  fi
done

if [[ "$MISSING" -ne 0 ]]; then
  echo "dependency check failed"
  exit 2
fi

echo "dependency check passed"
