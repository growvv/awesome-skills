#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"
ENDPOINT="${VIBESURF_ENDPOINT:-http://127.0.0.1:9335}"
DEFAULT_IMAGE="$SCRIPT_DIR/../assets/openclaw_skill_default.png"
IMAGE_PATH="${XHS_IMAGE_PATH:-$DEFAULT_IMAGE}"

TITLE="${XHS_TITLE:-OpenClaw x 小红书自动化技能调通啦}"
BODY="${XHS_BODY:-今天把 OpenClaw 的小红书通用 skill 跑通了，支持三件事：
1. 定向找用户首帖并评论
2. 刷首页推荐并按关键词评论
3. 自动发图文（支持先草稿再发布）

这套流程已经可以做成定时任务，稳定跑日常运营动作。
#OpenClaw #自动化 #AI工作流 #小红书运营}"
POST_TIMEOUT="${XHS_POST_TIMEOUT:-600}"
if [[ ! -x "$(command -v "$PYTHON_BIN")" ]]; then
  echo "ERROR: python not found: $PYTHON_BIN" >&2
  exit 1
fi

if [[ ! -f "$IMAGE_PATH" ]]; then
  echo "ERROR: image not found: $IMAGE_PATH" >&2
  echo "Set XHS_IMAGE_PATH=/abs/path/to/image.png or keep default asset." >&2
  exit 1
fi

echo "[celebrate] publishing xiaohongshu post"
"$PYTHON_BIN" "$SCRIPT_DIR/xhs_universal.py" \
  --endpoint "$ENDPOINT" \
  post \
  --title "$TITLE" \
  --body "$BODY" \
  --image "$IMAGE_PATH" \
  --publish \
  --confirm PUBLISH \
  --timeout "$POST_TIMEOUT"

echo "[celebrate] done. image=$IMAGE_PATH"
