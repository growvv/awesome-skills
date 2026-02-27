#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ "${1:-}" == "comment-user-first" || "${1:-}" == "browse-comment" || "${1:-}" == "post" ]]; then
  exec python3 "$SCRIPT_DIR/xhs_universal.py" "$@"
fi

exec python3 "$SCRIPT_DIR/xhs_universal.py" comment-user-first "$@"
