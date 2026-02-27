#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"
ENDPOINT="${VIBESURF_ENDPOINT:-http://127.0.0.1:9335}"

KEYWORD="${XHS_KEYWORD:-openclaw}"
MAX_POSTS="${XHS_MAX_POSTS:-30}"
MAX_COMMENTS="${XHS_MAX_COMMENTS:-1}"
API_TIMEOUT="${XHS_API_TIMEOUT:-45}"
DRY_RUN="${XHS_DRY_RUN:-false}"

COMMENTS=(
  "这条有观点但还不够硬核，建议补上 OpenClaw 的实测链路和失败复盘。"
  "热度有了，证据还不够，OpenClaw 相关内容最好给出真实配置与日志截图。"
  "观点不错但偏宣传，建议加上 OpenClaw 在真实业务里的时间成本和收益数据。"
  "这个结论还可以更扎实，建议补 OpenClaw 多轮任务的稳定性对比。"
  "内容方向对了，建议把 OpenClaw 的可复现步骤写全，不然大家难以落地。"
)

for b in curl jq "$PYTHON_BIN"; do
  if ! command -v "$b" >/dev/null 2>&1; then
    echo "ERROR: missing required binary: $b" >&2
    exit 2
  fi
done

pick_comment() {
  local n="${#COMMENTS[@]}"
  if [[ "$n" -le 0 ]]; then
    echo "路过支持，建议补充 OpenClaw 实测细节。"
    return 0
  fi
  local idx=$((RANDOM % n))
  echo "${COMMENTS[$idx]}"
}

SELECTED_COMMENT="$(pick_comment)"
echo "[xhs_openclaw_cron] keyword=$KEYWORD max_posts=$MAX_POSTS max_comments=$MAX_COMMENTS dry_run=$DRY_RUN"
echo "[xhs_openclaw_cron] selected_comment=$SELECTED_COMMENT"

CMD=(
  "$PYTHON_BIN" "$SCRIPT_DIR/xhs_universal.py"
  --endpoint "$ENDPOINT"
  --api-timeout "$API_TIMEOUT"
  browse-comment
  --source home
  --keyword "$KEYWORD"
  --comment "$SELECTED_COMMENT"
  --max-posts "$MAX_POSTS"
  --max-comments "$MAX_COMMENTS"
)

if [[ "$DRY_RUN" == "true" ]]; then
  CMD+=(--dry-run)
fi

set +e
OUTPUT="$("${CMD[@]}" 2>&1)"
STATUS=$?
set -e
echo "$OUTPUT"

if [[ "$STATUS" -eq 0 ]]; then
  exit 0
fi

if grep -qiE "no candidate posts left after filtering|no feed/search items found|cannot find any post" <<<"$OUTPUT"; then
  echo "[xhs_openclaw_cron] no matched post this round, skip."
  exit 0
fi

if [[ "$DRY_RUN" != "true" ]] && grep -qiE "timed out|timeout" <<<"$OUTPUT"; then
  echo "[xhs_openclaw_cron] website-api timeout detected, fallback to browser-use."
  TASK_TEXT="在当前已登录的小红书网页版执行以下任务：
1) 打开首页推荐流并浏览，最多查看 ${MAX_POSTS} 条内容；
2) 找到第一条标题/正文/标签里明确提到 '${KEYWORD}' 的帖子；
3) 如果找到，发布一条评论：${SELECTED_COMMENT}
4) 如果未找到，不要评论，返回“本轮无匹配帖子”。
只执行一次，最后返回中文执行结果摘要。"
  FALLBACK_PAYLOAD="$(jq -n --arg t "$TASK_TEXT" '{action_name:"execute_browser_use_agent",parameters:{tasks:[{task:$t}]}}')"
  FALLBACK_RESP="$(curl --max-time 240 -sS -X POST "$ENDPOINT/api/tool/execute" -H 'Content-Type: application/json' -d "$FALLBACK_PAYLOAD" || true)"
  echo "$FALLBACK_RESP"
  FALLBACK_OK="$(jq -r '.success // false' <<<"$FALLBACK_RESP" 2>/dev/null || echo "false")"
  if [[ "$FALLBACK_OK" == "true" ]]; then
    echo "[xhs_openclaw_cron] fallback browser-use succeeded."
    exit 0
  fi
  echo "[xhs_openclaw_cron] fallback browser-use failed."
fi

exit "$STATUS"
