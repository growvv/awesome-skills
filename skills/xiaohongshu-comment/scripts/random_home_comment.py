#!/usr/bin/env python3
"""Pick one random XiaoHongShu home feed post and publish one comment."""

from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable


DEFAULT_COMMENTS = [
    "Thanks for sharing this insight.",
    "Helpful post, appreciate the breakdown.",
    "This perspective is practical and clear.",
    "Solid notes, learned something useful here.",
    "Good summary, thanks for posting.",
]

DEFAULT_HISTORY = Path("~/.agent-reach/xiaohongshu-mcp/comment_history.json").expanduser()


@dataclass
class FeedItem:
    feed_id: str
    xsec_token: str
    title: str
    user_id: str
    nickname: str


def run_mcporter(expression: str, timeout_seconds: int = 180) -> str:
    cmd = ["mcporter", "call", "--output", "markdown", expression]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_seconds)
    output = (result.stdout or "").strip()
    if result.returncode != 0:
        stderr = (result.stderr or "").strip()
        raise RuntimeError(
            f"mcporter failed ({result.returncode}) for `{expression}`\n"
            f"stdout:\n{output}\n\nstderr:\n{stderr}"
        )
    return output


def parse_json_like(text: str) -> dict[str, Any]:
    raw = text.strip()
    if not raw:
        raise ValueError("empty response")

    # Some tools print fenced code blocks; remove them if present.
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z0-9_-]*\n", "", raw)
        raw = re.sub(r"\n```$", "", raw)

    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
        raise ValueError("parsed JSON is not an object")
    except json.JSONDecodeError:
        pass

    # Fallback: extract first top-level JSON object from text.
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"cannot find JSON object in response:\n{raw}")
    snippet = raw[start : end + 1]
    parsed = json.loads(snippet)
    if not isinstance(parsed, dict):
        raise ValueError("parsed JSON snippet is not an object")
    return parsed


def check_logged_in() -> None:
    output = run_mcporter("xiaohongshu.check_login_status()")
    lowered = output.lower()
    if "已登录" in output or "logged" in lowered:
        return
    raise RuntimeError(
        "xiaohongshu is not logged in.\n"
        "Run login first, then retry.\n"
        f"check_login_status output:\n{output}"
    )


def extract_feed_items(payload: dict[str, Any]) -> list[FeedItem]:
    feeds = payload.get("feeds")
    if not isinstance(feeds, list):
        raise ValueError(f"`feeds` missing or invalid in payload keys: {sorted(payload.keys())}")

    items: list[FeedItem] = []
    for feed in feeds:
        if not isinstance(feed, dict):
            continue
        if feed.get("modelType") != "note":
            continue
        feed_id = str(feed.get("id", "")).strip()
        xsec_token = str(feed.get("xsecToken", "")).strip()
        note_card = feed.get("noteCard", {}) if isinstance(feed.get("noteCard"), dict) else {}
        user = note_card.get("user", {}) if isinstance(note_card.get("user"), dict) else {}
        title = str(note_card.get("displayTitle", "")).strip()
        user_id = str(user.get("userId", "")).strip()
        nickname = str(user.get("nickname", "")).strip()
        if not feed_id or not xsec_token:
            continue
        items.append(
            FeedItem(
                feed_id=feed_id,
                xsec_token=xsec_token,
                title=title,
                user_id=user_id,
                nickname=nickname,
            )
        )
    return items


def load_home_feed(fallback_search_keyword: str | None) -> list[FeedItem]:
    home_output = run_mcporter("xiaohongshu.list_feeds()")
    try:
        payload = parse_json_like(home_output)
        items = extract_feed_items(payload)
        if items:
            return items
    except Exception:
        pass

    if not fallback_search_keyword:
        raise RuntimeError(
            "list_feeds() did not return usable feed items.\n"
            "Retry later, run xiaohongshu-mcp in non-headless mode, or provide --fallback-search-keyword.\n"
            f"list_feeds output:\n{home_output}"
        )

    search_expr = f'xiaohongshu.search_feeds(keyword: "{escape_arg(fallback_search_keyword)}")'
    search_output = run_mcporter(search_expr)
    payload = parse_json_like(search_output)
    items = extract_feed_items(payload)
    if not items:
        raise RuntimeError(
            "search_feeds fallback returned no usable items.\n"
            f"search_feeds output:\n{search_output}"
        )
    return items


def read_comment_candidates(comment: str | None, comment_file: str | None) -> list[str]:
    if comment:
        cleaned = comment.strip()
        if cleaned:
            return [cleaned]
        raise ValueError("--comment is empty")

    if comment_file:
        path = Path(comment_file).expanduser()
        if not path.exists():
            raise FileNotFoundError(f"comment file not found: {path}")
        lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
        candidates = [line for line in lines if line and not line.startswith("#")]
        if candidates:
            return candidates
        raise ValueError(f"no valid comment lines found in: {path}")

    return list(DEFAULT_COMMENTS)


def escape_arg(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def load_history(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    return []


def save_history(path: Path, history: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_iso8601(raw: str) -> datetime | None:
    try:
        # Support saved timestamps ending in "Z".
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except Exception:
        return None


def enforce_min_interval(history: Iterable[dict[str, Any]], minutes: int) -> None:
    if minutes <= 0:
        return
    now = datetime.now(timezone.utc)
    latest: datetime | None = None
    for entry in history:
        ts_raw = entry.get("timestamp")
        if not isinstance(ts_raw, str):
            continue
        ts = parse_iso8601(ts_raw)
        if not ts:
            continue
        if latest is None or ts > latest:
            latest = ts
    if latest and now - latest < timedelta(minutes=minutes):
        remain = timedelta(minutes=minutes) - (now - latest)
        mins = int(remain.total_seconds() // 60) + 1
        raise RuntimeError(
            f"min interval not reached yet. Wait about {mins} more minute(s), "
            f"or lower --min-interval-minutes."
        )


def filter_items(
    items: list[FeedItem],
    excluded_user_ids: set[str],
    excluded_nicknames: set[str],
    already_commented_ids: set[str],
    allow_repeat_feed: bool,
) -> list[FeedItem]:
    filtered = []
    for item in items:
        if item.user_id and item.user_id in excluded_user_ids:
            continue
        if item.nickname and item.nickname in excluded_nicknames:
            continue
        if not allow_repeat_feed and item.feed_id in already_commented_ids:
            continue
        filtered.append(item)
    return filtered


def post_comment(item: FeedItem, comment: str) -> str:
    expr = (
        f'xiaohongshu.post_comment_to_feed(feed_id: "{escape_arg(item.feed_id)}", '
        f'xsec_token: "{escape_arg(item.xsec_token)}", '
        f'content: "{escape_arg(comment)}")'
    )
    return run_mcporter(expr, timeout_seconds=240)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Comment on one random XiaoHongShu home feed post via mcporter."
    )
    parser.add_argument("--comment", help="Use one fixed comment text.")
    parser.add_argument(
        "--comment-file",
        help="Path to comment candidates; one line per comment, '#' line ignored.",
    )
    parser.add_argument(
        "--exclude-user-id",
        action="append",
        default=[],
        help="User ID to skip. Repeat for multiple values.",
    )
    parser.add_argument(
        "--exclude-nickname",
        action="append",
        default=[],
        help="Nickname to skip. Repeat for multiple values.",
    )
    parser.add_argument(
        "--allow-repeat-feed",
        action="store_true",
        help="Allow commenting a feed that exists in local history.",
    )
    parser.add_argument(
        "--min-interval-minutes",
        type=int,
        default=30,
        help="Minimum minutes between two comments in local history (default: 30).",
    )
    parser.add_argument(
        "--history-file",
        default=str(DEFAULT_HISTORY),
        help=f"Local history JSON path (default: {DEFAULT_HISTORY}).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="Optional random seed for reproducible selection.",
    )
    parser.add_argument(
        "--fallback-search-keyword",
        default=None,
        help="Optional keyword fallback when home feed capture fails.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Select but do not post.")
    args = parser.parse_args()

    if args.seed is not None:
        random.seed(args.seed)

    history_path = Path(args.history_file).expanduser()
    history = load_history(history_path)
    already_ids = {str(entry.get("feed_id", "")).strip() for entry in history if entry.get("feed_id")}
    enforce_min_interval(history, args.min_interval_minutes)

    check_logged_in()
    items = load_home_feed(args.fallback_search_keyword)

    excluded_user_ids = {x.strip() for x in args.exclude_user_id if x and x.strip()}
    excluded_nicknames = {x.strip() for x in args.exclude_nickname if x and x.strip()}
    candidates = filter_items(
        items=items,
        excluded_user_ids=excluded_user_ids,
        excluded_nicknames=excluded_nicknames,
        already_commented_ids=already_ids,
        allow_repeat_feed=args.allow_repeat_feed,
    )
    if not candidates:
        raise RuntimeError(
            "no candidate feed remains after filters. "
            "Adjust exclusions or use --allow-repeat-feed."
        )

    comments = read_comment_candidates(args.comment, args.comment_file)
    chosen_item = random.choice(candidates)
    chosen_comment = random.choice(comments)

    print("Selected feed:")
    print(f"  id: {chosen_item.feed_id}")
    print(f"  user_id: {chosen_item.user_id or '<unknown>'}")
    print(f"  nickname: {chosen_item.nickname or '<unknown>'}")
    print(f"  title: {chosen_item.title or '<untitled>'}")
    print(f"Comment:\n  {chosen_comment}")

    if args.dry_run:
        print("\nDry run only. No comment posted.")
        return 0

    post_output = post_comment(chosen_item, chosen_comment)
    print("\nPost response:")
    print(post_output)

    history.append(
        {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "feed_id": chosen_item.feed_id,
            "user_id": chosen_item.user_id,
            "nickname": chosen_item.nickname,
            "title": chosen_item.title,
            "comment": chosen_comment,
        }
    )
    save_history(history_path, history)
    print(f"\nHistory updated: {history_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # pylint: disable=broad-exception-caught
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
