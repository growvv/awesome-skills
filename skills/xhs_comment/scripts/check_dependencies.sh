#!/usr/bin/env bash
set -euo pipefail

ENDPOINT="${VIBESURF_ENDPOINT:-http://127.0.0.1:9335}"
MISSING=0

for bin in python3 curl jq; do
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

if curl -fsS "$ENDPOINT/health" >/dev/null 2>&1; then
  echo "ok: vibesurf endpoint reachable -> $ENDPOINT"
else
  echo "warn: vibesurf endpoint not reachable -> $ENDPOINT"
  echo "      start vibesurf before running xhs_universal.py"
fi

echo "dependency check passed"
