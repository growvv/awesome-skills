#!/usr/bin/env python3
"""OpenClaw XiaoHongShu campaign runner for cron jobs."""

from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


DEFAULT_STATE_PATH = Path("~/.agent-reach/xiaohongshu-mcp/openclaw_campaign_state.json").expanduser()
DEFAULT_IMAGE_PATH = Path("~/.agent-reach/xiaohongshu-mcp/openclaw_skill_celebration.png").expanduser()
DEFAULT_KEYWORDS = ["openclaw", "open claw", "open-claw"]
DEFAULT_SHARP_COMMENTS = [
    "锐评：OpenClaw 这波是把自动化执行链路真打穿了，效率拉满。",
    "锐评：这类流程最怕只会演示，OpenClaw 现在是能稳定跑实战的。",
    "锐评：会写提示词不算本事，能端到端自动跑起来才是生产力。",
    "锐评：OpenClaw 在执行闭环上做得很硬核，值得关注。",
]


def run_cmd(cmd: list[str], timeout_seconds: int = 180) -> str:
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_seconds)
    out = (result.stdout or "").strip()
    if result.returncode != 0:
        err = (result.stderr or "").strip()
        raise RuntimeError(f"command failed ({result.returncode}): {' '.join(cmd)}\n{out}\n{err}")
    return out


def run_mcporter_tool(tool_name: str, args_obj: dict[str, Any] | None = None, timeout_seconds: int = 180) -> str:
    cmd = ["mcporter", "call", "--output", "markdown", f"xiaohongshu.{tool_name}"]
    if args_obj is not None:
        cmd.extend(["--args", json.dumps(args_obj, ensure_ascii=False)])
    return run_cmd(cmd, timeout_seconds=timeout_seconds)


def parse_json_like(text: str) -> dict[str, Any]:
    raw = text.strip()
    if not raw:
        raise ValueError("empty output")
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z0-9_-]*\n", "", raw)
        raw = re.sub(r"\n```$", "", raw)
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"cannot parse JSON object from output:\n{raw}")
    obj = json.loads(raw[start : end + 1])
    if not isinstance(obj, dict):
        raise ValueError("parsed output is not a JSON object")
    return obj


def check_login() -> None:
    out = run_mcporter_tool("check_login_status")
    lower = out.lower()
    if "已登录" in out or "logged" in lower:
        return
    raise RuntimeError(f"xiaohongshu is not logged in:\n{out}")


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return obj if isinstance(obj, dict) else {}


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def get_home_feeds(retries: int) -> list[dict[str, Any]]:
    last_error = None
    for _ in range(max(1, retries)):
        try:
            out = run_mcporter_tool("list_feeds")
            obj = parse_json_like(out)
            feeds = obj.get("feeds")
            if isinstance(feeds, list):
                return [x for x in feeds if isinstance(x, dict)]
            last_error = ValueError("`feeds` missing from list_feeds output")
        except Exception as exc:  # pylint: disable=broad-exception-caught
            last_error = exc
    raise RuntimeError(f"unable to fetch home feeds: {last_error}")


def get_search_feeds(keyword: str) -> list[dict[str, Any]]:
    out = run_mcporter_tool("search_feeds", {"keyword": keyword})
    obj = parse_json_like(out)
    feeds = obj.get("feeds")
    if isinstance(feeds, list):
        return [x for x in feeds if isinstance(x, dict)]
    raise RuntimeError("search_feeds output missing `feeds`")


def normalize_text(raw: str) -> str:
    return raw.strip().lower()


def feed_to_fields(feed: dict[str, Any]) -> tuple[str, str, str, str]:
    feed_id = str(feed.get("id", "")).strip()
    xsec_token = str(feed.get("xsecToken", "")).strip()
    note_card = feed.get("noteCard", {}) if isinstance(feed.get("noteCard"), dict) else {}
    title = str(note_card.get("displayTitle", "")).strip()
    user = note_card.get("user", {}) if isinstance(note_card.get("user"), dict) else {}
    nickname = str(user.get("nickname", "")).strip()
    return feed_id, xsec_token, title, nickname


def is_openclaw_related(title: str, keywords: list[str]) -> bool:
    text = normalize_text(title)
    return any(k and k in text for k in keywords)


def ensure_celebration_image(path: Path) -> Path:
    if path.exists():
        return path

    try:
        from PIL import Image, ImageDraw
    except Exception as exc:  # pylint: disable=broad-exception-caught
        raise RuntimeError(f"Pillow not available to generate celebration image: {exc}") from exc

    width, height = 1080, 1440
    img = Image.new("RGB", (width, height), color=(20, 31, 56))
    draw = ImageDraw.Draw(img)

    # Background bars.
    draw.rectangle((0, 0, width, 260), fill=(37, 99, 235))
    draw.rectangle((0, 260, width, 520), fill=(17, 24, 39))
    draw.rectangle((0, 520, width, 780), fill=(15, 118, 110))
    draw.rectangle((0, 780, width, 1040), fill=(17, 24, 39))
    draw.rectangle((0, 1040, width, height), fill=(124, 58, 237))

    # Minimal text in ASCII to avoid font dependency issues.
    draw.text((70, 90), "OpenClaw x XiaoHongShu", fill=(255, 255, 255))
    draw.text((70, 350), "Skill: xiaohongshu-ops", fill=(255, 255, 255))
    draw.text((70, 610), "Auto feed + sharp comment + post", fill=(255, 255, 255))
    draw.text((70, 870), "Workflow connected successfully", fill=(255, 255, 255))
    draw.text((70, 1130), "Celebrate and keep shipping", fill=(255, 255, 255))

    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG")
    return path


def parse_iso8601(raw: str) -> datetime | None:
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except Exception:
        return None


def should_comment_by_interval(last_comment_at: str | None, min_minutes: int) -> bool:
    if min_minutes <= 0 or not last_comment_at:
        return True
    ts = parse_iso8601(last_comment_at)
    if not ts:
        return True
    return datetime.now(timezone.utc) - ts >= timedelta(minutes=min_minutes)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run OpenClaw XiaoHongShu campaign: browse home feed, sharp-comment OpenClaw posts, and publish celebration post."
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview actions only.")
    parser.add_argument("--state-file", default=str(DEFAULT_STATE_PATH), help=f"State file path (default: {DEFAULT_STATE_PATH})")
    parser.add_argument("--image-path", default=str(DEFAULT_IMAGE_PATH), help=f"Celebration image path (default: {DEFAULT_IMAGE_PATH})")
    parser.add_argument("--keyword", action="append", default=[], help="OpenClaw-related keyword (repeatable).")
    parser.add_argument("--exclude-nickname", action="append", default=[], help="Nickname to skip when commenting.")
    parser.add_argument("--min-comment-interval-minutes", type=int, default=60, help="Min interval between campaign comments.")
    parser.add_argument("--skip-celebration", action="store_true", help="Do not publish celebration post.")
    parser.add_argument("--force-celebration", action="store_true", help="Publish celebration even if already posted before.")
    parser.add_argument("--feed-retries", type=int, default=2, help="Retries for list_feeds.")
    parser.add_argument(
        "--search-fallback-keyword",
        default="openclaw",
        help="Fallback search keyword if home feed capture fails (default: openclaw). Use empty string to disable.",
    )
    args = parser.parse_args()

    state_path = Path(args.state_file).expanduser()
    state = load_state(state_path)
    commented_ids = set(state.get("commented_feed_ids", [])) if isinstance(state.get("commented_feed_ids"), list) else set()
    last_comment_at = state.get("last_comment_at") if isinstance(state.get("last_comment_at"), str) else None
    celebration_posted_at = (
        state.get("celebration_posted_at") if isinstance(state.get("celebration_posted_at"), str) else None
    )

    keywords = [normalize_text(x) for x in (args.keyword or []) if x and x.strip()]
    if not keywords:
        keywords = list(DEFAULT_KEYWORDS)
    excluded_nicknames = {x.strip() for x in args.exclude_nickname if x and x.strip()}

    check_login()
    feed_source = "home"
    feed_error = None
    try:
        feeds = get_home_feeds(args.feed_retries)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        feed_error = str(exc)
        if args.search_fallback_keyword:
            feeds = get_search_feeds(args.search_fallback_keyword)
            feed_source = f"search:{args.search_fallback_keyword}"
        else:
            feeds = []

    candidate: tuple[str, str, str, str] | None = None
    for feed in feeds:
        feed_id, xsec_token, title, nickname = feed_to_fields(feed)
        if not feed_id or not xsec_token:
            continue
        if nickname and nickname in excluded_nicknames:
            continue
        if feed_id in commented_ids:
            continue
        if is_openclaw_related(title, keywords):
            candidate = (feed_id, xsec_token, title, nickname)
            break

    summary: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "keywords": keywords,
        "feed_source": feed_source,
        "comment": {"attempted": False, "posted": False},
        "celebration": {"attempted": False, "posted": False},
    }
    if feed_error:
        summary["feed_error"] = feed_error

    # 1) Sharp comment on OpenClaw-related home feed post.
    can_comment = should_comment_by_interval(last_comment_at, args.min_comment_interval_minutes)
    if candidate and can_comment:
        feed_id, xsec_token, title, nickname = candidate
        comment_text = random.choice(DEFAULT_SHARP_COMMENTS)
        summary["comment"]["attempted"] = True
        summary["comment"].update(
            {
                "feed_id": feed_id,
                "nickname": nickname,
                "title": title,
                "text": comment_text,
            }
        )
        if args.dry_run:
            summary["comment"]["result"] = "dry-run"
        else:
            out = run_mcporter_tool(
                "post_comment_to_feed",
                {"feed_id": feed_id, "xsec_token": xsec_token, "content": comment_text},
                timeout_seconds=240,
            )
            summary["comment"]["posted"] = True
            summary["comment"]["result"] = out
            commented_ids.add(feed_id)
            state["commented_feed_ids"] = sorted(commented_ids)
            state["last_comment_at"] = datetime.now(timezone.utc).isoformat()
    elif candidate and not can_comment:
        summary["comment"]["skipped"] = f"interval<{args.min_comment_interval_minutes}m"
    else:
        summary["comment"]["skipped"] = "no_openclaw_related_home_feed_found"

    # 2) Publish one celebration post introducing this skill.
    need_celebration = not args.skip_celebration and (args.force_celebration or not celebration_posted_at)
    if need_celebration:
        summary["celebration"]["attempted"] = True
        title = "OpenClaw 自动发小红书流程打通啦"
        content = (
            "今天把 xiaohongshu-ops skill 跑通了：\n"
            "1. 自动刷首页推荐\n"
            "2. 识别 OpenClaw 相关内容并锐评\n"
            "3. 自动发布图文\n\n"
            "现在挂在 OpenClaw cron 里，流程稳定闭环。"
        )
        image_path = ensure_celebration_image(Path(args.image_path).expanduser())
        payload = {
            "title": title,
            "content": content,
            "images": [str(image_path)],
            "tags": ["OpenClaw", "自动化", "小红书"],
        }
        summary["celebration"]["payload"] = payload
        if args.dry_run:
            summary["celebration"]["result"] = "dry-run"
        else:
            out = run_mcporter_tool("publish_content", payload, timeout_seconds=420)
            summary["celebration"]["posted"] = True
            summary["celebration"]["result"] = out
            state["celebration_posted_at"] = datetime.now(timezone.utc).isoformat()
    elif args.skip_celebration:
        summary["celebration"]["skipped"] = "skip-celebration"
    else:
        summary["celebration"]["skipped"] = "already-posted"

    state["last_run_at"] = datetime.now(timezone.utc).isoformat()
    save_state(state_path, state)
    summary["state_file"] = str(state_path)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # pylint: disable=broad-exception-caught
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
