#!/usr/bin/env bash
set -euo pipefail

VIBESURF_ENDPOINT="${VIBESURF_ENDPOINT:-http://127.0.0.1:9335}"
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

if command -v curl >/dev/null 2>&1; then
  if curl -fsS "$VIBESURF_ENDPOINT/health" >/dev/null 2>&1; then
    echo "ok: vibesurf endpoint reachable -> $VIBESURF_ENDPOINT"
  else
    echo "warn: vibesurf endpoint not reachable -> $VIBESURF_ENDPOINT"
    echo "      only affects reply-dm browser mode."
  fi
else
  echo "warn: curl not found, skip vibesurf endpoint health check"
fi

if python3 - <<'PY'
try:
    import PIL  # noqa: F401
except Exception:
    raise SystemExit(1)
raise SystemExit(0)
PY
then
  echo "ok: Pillow installed (campaign can auto-generate fallback image)"
else
  echo "warn: Pillow not installed (campaign needs pre-existing image path)"
fi

echo "dependency check passed"
