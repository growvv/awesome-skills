#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DEFAULT_ENDPOINT = os.environ.get("VIBESURF_ENDPOINT", "http://127.0.0.1:9335")
DEFAULT_HISTORY = Path("~/.openclaw/xhs_universal_comment_history.json").expanduser()


def die(message: str, code: int = 1) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(code)


def http_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    timeout_seconds: int = 180,
) -> dict[str, Any]:
    body: bytes | None = None
    headers: dict[str, str] = {}
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = urllib.request.Request(url=url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8")
        except Exception:
            err_body = "<unable to read error body>"
        raise RuntimeError(f"HTTP {exc.code} {exc.reason}: {err_body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"URL error: {exc}") from exc

    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"invalid JSON response: {raw[:300]}") from exc
    if isinstance(parsed, dict):
        return parsed
    return {"data": parsed}


class VibeSurfXHSClient:
    def __init__(self, endpoint: str, api_timeout_seconds: int):
        self.endpoint = endpoint.rstrip("/")
        self.api_timeout_seconds = max(5, api_timeout_seconds)

    def health_check(self) -> None:
        url = f"{self.endpoint}/health"
        response = http_json("GET", url, timeout_seconds=20)
        if response.get("status") != "ok":
            raise RuntimeError(f"unexpected health response: {response}")

    def execute_action(
        self,
        action_name: str,
        parameters: dict[str, Any],
        timeout_seconds: int | None = None,
    ) -> dict[str, Any]:
        url = f"{self.endpoint}/api/tool/execute"
        payload = {"action_name": action_name, "parameters": parameters}
        timeout = timeout_seconds if timeout_seconds is not None else self.api_timeout_seconds
        return http_json("POST", url, payload=payload, timeout_seconds=timeout)

    def call_website_api(
        self,
        method: str,
        params: dict[str, Any],
        timeout_seconds: int | None = None,
    ) -> dict[str, Any]:
        return self.execute_action(
            action_name="call_website_api",
            parameters={
                "platform": "xiaohongshu",
                "method": method,
                "params": json.dumps(params, ensure_ascii=False),
            },
            timeout_seconds=timeout_seconds,
        )

    @staticmethod
    def require_success(response: dict[str, Any]) -> None:
        if response.get("success") is True:
            return
        error_msg = response.get("error") or response.get("result", {}).get("error") or "unknown_error"
        raise RuntimeError(f"action failed: {error_msg}")

    @staticmethod
    def _extract_result_file_path(response: dict[str, Any]) -> Path | None:
        result = response.get("result")
        if not isinstance(result, dict):
            return None
        base_dir = result.get("file_system_base_dir")
        extracted_content = result.get("extracted_content", "")
        if not isinstance(base_dir, str) or not isinstance(extracted_content, str):
            return None
        match = re.search(r"\[([^\]]+\.json)\]", extracted_content)
        if not match:
            return None
        json_name = match.group(1)
        candidate = Path(base_dir) / "data" / json_name
        if candidate.exists():
            return candidate
        return None

    def extract_items(self, response: dict[str, Any]) -> list[dict[str, Any]]:
        file_path = self._extract_result_file_path(response)
        if not file_path:
            return []
        try:
            parsed = json.loads(file_path.read_text(encoding="utf-8"))
        except Exception:
            return []
        if isinstance(parsed, list):
            return [x for x in parsed if isinstance(x, dict)]
        if isinstance(parsed, dict):
            return [parsed]
        return []


def as_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def value_contains_keyword(item: dict[str, Any], keyword: str) -> bool:
    if not keyword:
        return True
    fields = [
        as_text(item.get("title")),
        as_text(item.get("desc")),
        as_text(item.get("tag_list")),
        as_text(item.get("nickname")),
        as_text(item.get("note_id")),
    ]
    joined = " ".join(fields).lower()
    return keyword.lower() in joined


def get_search_items(client: VibeSurfXHSClient, keyword: str, page_size: int) -> list[dict[str, Any]]:
    response = client.call_website_api(
        method="search_content_by_keyword",
        params={"keyword": keyword, "page": 1, "page_size": page_size},
    )
    client.require_success(response)
    return client.extract_items(response)


def get_home_items(client: VibeSurfXHSClient) -> list[dict[str, Any]]:
    response = client.call_website_api(method="get_home_recommendations", params={})
    client.require_success(response)
    return client.extract_items(response)


def load_history(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(raw, list):
        return []
    return [x for x in raw if isinstance(x, dict)]


def save_history(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


def print_note(item: dict[str, Any], prefix: str = "") -> None:
    note_id = as_text(item.get("note_id"))
    nickname = as_text(item.get("nickname")) or "<unknown>"
    title = as_text(item.get("title")) or "<untitled>"
    note_url = as_text(item.get("note_url")) or "<none>"
    print(f"{prefix}note_id={note_id}")
    print(f"{prefix}nickname={nickname}")
    print(f"{prefix}title={title}")
    print(f"{prefix}url={note_url}")


def run_comment_user_first(args: argparse.Namespace, client: VibeSurfXHSClient) -> int:
    keyword = args.keyword or args.nickname
    search_items = get_search_items(client, keyword=keyword, page_size=args.page_size)

    matches = [x for x in search_items if as_text(x.get("nickname")) == args.nickname]
    if not matches:
        home_items = get_home_items(client)
        matches = [x for x in home_items if as_text(x.get("nickname")) == args.nickname]

    if not matches:
        matches = [x for x in search_items if args.nickname in as_text(x.get("nickname"))]

    if not matches:
        raise RuntimeError(f"cannot find any post for nickname={args.nickname}")

    target = matches[0]
    note_id = as_text(target.get("note_id"))
    if not note_id:
        raise RuntimeError("target post has empty note_id")

    print("Target post:")
    print_note(target, prefix="  ")
    print(f"  comment={args.comment}")

    if args.dry_run:
        print("Dry run enabled. No comment published.")
        return 0

    response = client.call_website_api(
        method="submit_comment",
        params={"content_id": note_id, "comment_text": args.comment},
    )
    client.require_success(response)
    print("Comment action succeeded.")
    extracted = as_text(response.get("result", {}).get("extracted_content"))
    if extracted:
        print(extracted[:300])
    return 0


def run_browse_comment(args: argparse.Namespace, client: VibeSurfXHSClient) -> int:
    items: list[dict[str, Any]] = []

    if args.source in ("search", "auto") and args.keyword:
        items = get_search_items(client, keyword=args.keyword, page_size=args.page_size)

    if (not items and args.source in ("home", "auto")) or (args.source == "home"):
        items = get_home_items(client)

    if not items:
        raise RuntimeError("no feed/search items found")

    history_path = Path(args.history_file).expanduser()
    history = load_history(history_path)
    seen_note_ids = {as_text(x.get("note_id")) for x in history if as_text(x.get("note_id"))}

    excluded_nicknames = {x.strip() for x in args.exclude_nickname if x.strip()}
    excluded_user_ids = {x.strip() for x in args.exclude_user_id if x.strip()}

    filtered: list[dict[str, Any]] = []
    for item in items:
        note_id = as_text(item.get("note_id"))
        if not note_id:
            continue
        nickname = as_text(item.get("nickname"))
        user_id = as_text(item.get("user_id"))
        if excluded_nicknames and nickname in excluded_nicknames:
            continue
        if excluded_user_ids and user_id in excluded_user_ids:
            continue
        if args.keyword and not value_contains_keyword(item, args.keyword):
            continue
        if not args.allow_repeat and note_id in seen_note_ids:
            continue
        filtered.append(item)

    if not filtered:
        raise RuntimeError("no candidate posts left after filtering")

    max_posts = max(1, args.max_posts)
    max_comments = max(1, args.max_comments)
    browsing = filtered[:max_posts]
    targets = browsing[:max_comments]

    print(f"Browse selected posts: {len(browsing)}")
    for idx, item in enumerate(browsing, start=1):
        print(f"[{idx}]")
        print_note(item, prefix="  ")

    print(f"Will comment on first {len(targets)} posts.")
    print(f"Comment text: {args.comment}")

    if args.dry_run:
        print("Dry run enabled. No comments published.")
        return 0

    success_count = 0
    for item in targets:
        note_id = as_text(item.get("note_id"))
        response = client.call_website_api(
            method="submit_comment",
            params={"content_id": note_id, "comment_text": args.comment},
        )
        try:
            client.require_success(response)
        except Exception as exc:
            print(f"Comment failed note_id={note_id}: {exc}", file=sys.stderr)
            continue
        success_count += 1
        print(f"Commented note_id={note_id}")
        history.append(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "note_id": note_id,
                "nickname": as_text(item.get("nickname")),
                "title": as_text(item.get("title")),
                "comment": args.comment,
            }
        )

    if success_count > 0:
        save_history(history_path, history)
        print(f"History updated: {history_path}")

    if success_count == 0:
        raise RuntimeError("all comment actions failed")

    print(f"Success comments: {success_count}/{len(targets)}")
    return 0


def normalize_images(values: list[str]) -> list[str]:
    results: list[str] = []
    for value in values:
        parts = [x.strip() for x in value.split(",")]
        for path_str in parts:
            if not path_str:
                continue
            path = Path(path_str).expanduser().resolve()
            if not path.exists():
                raise RuntimeError(f"image path does not exist: {path}")
            results.append(str(path))
    return results


def run_post(args: argparse.Namespace, client: VibeSurfXHSClient) -> int:
    should_publish = bool(args.publish)
    if should_publish and args.confirm != "PUBLISH":
        raise RuntimeError("publishing requires --confirm PUBLISH")

    images = normalize_images(args.image)
    dry_run = not should_publish

    task_lines = [
        "你是小红书发布助手，请使用当前已登录会话执行任务。",
        "目标平台: 小红书网页版。",
        f"标题: {args.title}",
        f"正文: {args.body}",
    ]
    if images:
        task_lines.append("需要上传图片文件，并确保图片在编辑器中可见。")
    else:
        task_lines.append("本次为纯文本笔记，不上传图片。")

    if dry_run:
        task_lines.extend(
            [
                "执行流程: 打开发布页，填入标题和正文，若有图片则上传。",
                "停在发布前确认页面，不要点击发布按钮。",
                "返回: 当前页面URL、可发布状态、表单是否已填写完成。",
            ]
        )
    else:
        task_lines.extend(
            [
                "执行流程: 打开发布页，填入标题和正文，若有图片则上传。",
                "最后点击发布按钮，并等待出现发布成功提示。",
                "返回: 发布结果和发布后页面信息。",
            ]
        )

    task = "\n".join(task_lines)
    single_task: dict[str, Any] = {"task": task}
    if images:
        single_task["task_files"] = images

    response = client.execute_action(
        action_name="execute_browser_use_agent",
        parameters={"tasks": [single_task]},
        timeout_seconds=args.timeout,
    )
    client.require_success(response)

    print("Post flow executed successfully.")
    result = response.get("result", {})
    extracted = as_text(result.get("extracted_content"))
    if extracted:
        print(extracted[:1200])
    else:
        print(json.dumps(response, ensure_ascii=False, indent=2)[:1200])
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Universal Xiaohongshu skill wrapper based on VibeSurf tools."
    )
    parser.add_argument(
        "--endpoint",
        default=DEFAULT_ENDPOINT,
        help=f"VibeSurf endpoint (default: {DEFAULT_ENDPOINT})",
    )
    parser.add_argument(
        "--api-timeout",
        type=int,
        default=240,
        help="Timeout seconds for regular VibeSurf API calls (default: 240).",
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_comment = sub.add_parser("comment-user-first", help="Comment target user's first post.")
    p_comment.add_argument("--nickname", default="发哥不发愁")
    p_comment.add_argument("--comment", default="发哥好，路过支持一下！")
    p_comment.add_argument("--keyword", default="")
    p_comment.add_argument("--page-size", type=int, default=20)
    p_comment.add_argument("--dry-run", action="store_true")

    p_browse = sub.add_parser("browse-comment", help="Browse feed/search and comment multiple posts.")
    p_browse.add_argument("--keyword", default="")
    p_browse.add_argument("--comment", default="路过支持一下，感谢分享。")
    p_browse.add_argument("--source", choices=["auto", "home", "search"], default="auto")
    p_browse.add_argument("--page-size", type=int, default=20)
    p_browse.add_argument("--max-posts", type=int, default=10)
    p_browse.add_argument("--max-comments", type=int, default=1)
    p_browse.add_argument("--dry-run", action="store_true")
    p_browse.add_argument("--allow-repeat", action="store_true")
    p_browse.add_argument("--history-file", default=str(DEFAULT_HISTORY))
    p_browse.add_argument("--exclude-nickname", action="append", default=[])
    p_browse.add_argument("--exclude-user-id", action="append", default=[])

    p_post = sub.add_parser("post", help="Draft or publish a Xiaohongshu post via browser-use.")
    p_post.add_argument("--title", required=True)
    p_post.add_argument("--body", required=True)
    p_post.add_argument(
        "--image",
        action="append",
        default=[],
        help="Image file path; can be repeated or comma-separated.",
    )
    p_post.add_argument(
        "--publish",
        action="store_true",
        help="Actually publish. Without this flag, runs in safe draft-only mode.",
    )
    p_post.add_argument(
        "--confirm",
        default="",
        help="Required value 'PUBLISH' when --publish is set.",
    )
    p_post.add_argument(
        "--timeout",
        type=int,
        default=1200,
        help="Timeout seconds for browser-use post flow.",
    )

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    client = VibeSurfXHSClient(endpoint=args.endpoint, api_timeout_seconds=args.api_timeout)
    client.health_check()

    if args.subcommand == "comment-user-first":
        return run_comment_user_first(args, client)
    if args.subcommand == "browse-comment":
        return run_browse_comment(args, client)
    if args.subcommand == "post":
        return run_post(args, client)
    die(f"unknown subcommand: {args.subcommand}")
    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        die(str(exc))
