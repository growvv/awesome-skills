#!/usr/bin/env python3
"""General XiaoHongShu operations via mcporter + xiaohongshu-mcp."""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable


DEFAULT_COMMENTS = [
    "谢谢分享，内容很实用。",
    "这条很有启发，收藏了。",
    "讲得很清楚，受益了。",
    "干货很足，感谢输出。",
    "观点不错，支持一下。",
]

DEFAULT_DM_REPLIES = [
    "你好，收到啦，我稍后认真看下再回复你。",
    "收到私信，感谢关注，我们继续交流。",
    "谢谢你来信，我这边已看到，会尽快回复。",
    "你好呀，已收到你的消息。",
]

DEFAULT_HISTORY = Path("~/.agent-reach/xiaohongshu-mcp/xhs_ops_history.json").expanduser()
DEFAULT_VIBESURF_ENDPOINT = os.environ.get("VIBESURF_ENDPOINT", "http://127.0.0.1:9335")

DM_MCP_SEND_TOOL_CANDIDATES = [
    "send_private_message",
    "reply_private_message",
    "send_dm",
    "reply_dm",
    "send_message",
]


@dataclass
class FeedItem:
    feed_id: str
    xsec_token: str
    title: str
    user_id: str
    nickname: str


@dataclass
class ReplyTarget:
    comment_id: str
    user_id: str
    nickname: str
    content: str
    create_time: int
    depth: int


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
    req = urllib.request.Request(url=url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8")
        except Exception:  # pylint: disable=broad-exception-caught
            err_body = "<unable to read error body>"
        raise RuntimeError(f"HTTP {exc.code} {exc.reason}: {err_body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"URL error: {exc}") from exc

    if not raw.strip():
        return {}
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"invalid JSON response: {raw[:300]}") from exc
    if isinstance(obj, dict):
        return obj
    return {"data": obj}


def run_vibesurf_action(
    endpoint: str,
    action_name: str,
    parameters: dict[str, Any],
    timeout_seconds: int = 180,
) -> dict[str, Any]:
    base = endpoint.rstrip("/")
    return http_json(
        method="POST",
        url=f"{base}/api/tool/execute",
        payload={"action_name": action_name, "parameters": parameters},
        timeout_seconds=timeout_seconds,
    )


def check_vibesurf_health(endpoint: str) -> None:
    base = endpoint.rstrip("/")
    out = http_json("GET", f"{base}/health", timeout_seconds=20)
    if out.get("status") != "ok":
        raise RuntimeError(f"unexpected VibeSurf health response: {out}")


def list_mcporter_tool_names(server_name: str = "xiaohongshu") -> list[str]:
    out = run_cmd(["mcporter", "list", server_name, "--all-parameters"], timeout_seconds=120)
    names = re.findall(r"function\s+([a-zA-Z0-9_]+)\s*\(", out)
    return sorted(set(names))


def pick_first_tool(available_tools: set[str], candidates: list[str]) -> str | None:
    for name in candidates:
        if name in available_tools:
            return name
    return None


def resolve_mcp_dm_send_tool(explicit_tool: str | None) -> str:
    tool_names = list_mcporter_tool_names("xiaohongshu")
    tool_set = set(tool_names)

    if explicit_tool:
        if explicit_tool in tool_set:
            return explicit_tool
        raise RuntimeError(
            f"requested --mcp-send-tool={explicit_tool} is unavailable. "
            f"available tools: {', '.join(tool_names)}"
        )

    selected = pick_first_tool(tool_set, DM_MCP_SEND_TOOL_CANDIDATES)
    if selected:
        return selected
    raise RuntimeError(
        "current xiaohongshu-mcp has no DM send tool. "
        "Please use --mode browser or install an MCP backend that exposes DM methods."
    )


def build_dm_browser_task(
    reply_text: str,
    max_replies: int,
    only_unread: bool,
    target_nickname: str | None,
    target_match_contains: bool,
) -> str:
    unread_rule = "优先处理未读私信" if only_unread else "优先处理最新私信"
    target_rule = "按会话顺序处理符合规则的私信。"
    if target_nickname:
        if target_match_contains:
            target_rule = f"只处理昵称包含“{target_nickname}”的会话，其它会话全部跳过。"
        else:
            target_rule = f"只处理昵称精确等于“{target_nickname}”的会话，其它会话全部跳过。"
    return "\n".join(
        [
            "你是小红书私信助手，请使用当前已登录网页会话完成任务。",
            "目标：进入小红书私信页，逐个处理会话并发送回复。",
            f"限制：最多回复 {max_replies} 个会话。",
            f"规则：{unread_rule}，跳过广告/营销/明显机器人消息。",
            f"目标筛选：{target_rule}",
            f"统一回复文案：{reply_text}",
            "执行要求：",
            "1) 打开小红书私信（消息）页面。",
            "2) 从上到下选择符合规则的会话。",
            "3) 每个会话只发送一次回复，发送后返回会话列表。",
            "4) 完成后输出：已回复数量、对方昵称列表、是否存在失败会话。",
            "5) 不要发布帖子，不要点赞，不要评论。",
            "6) 若 3 分钟内未找到符合目标筛选的会话，立即停止并输出 not_found，不要继续无限查找。",
        ]
    )


def parse_vibesurf_result_text(response: dict[str, Any]) -> str:
    result = response.get("result")
    if isinstance(result, dict):
        value = result.get("extracted_content")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return json.dumps(response, ensure_ascii=False, indent=2)


def parse_json_like(text: str) -> dict[str, Any]:
    raw = text.strip()
    if not raw:
        raise ValueError("empty response")

    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z0-9_-]*\n", "", raw)
        raw = re.sub(r"\n```$", "", raw)

    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"cannot find JSON object in output:\n{raw}")
    parsed = json.loads(raw[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("parsed payload is not a JSON object")
    return parsed


def check_login() -> None:
    out = run_mcporter_tool("check_login_status")
    lower = out.lower()
    if "已登录" in out or "logged" in lower:
        return
    raise RuntimeError(f"xiaohongshu is not logged in:\n{out}")


def extract_feed_items(payload: dict[str, Any]) -> list[FeedItem]:
    feeds = payload.get("feeds")
    if not isinstance(feeds, list):
        raise ValueError(f"`feeds` missing in payload keys: {sorted(payload.keys())}")

    items: list[FeedItem] = []
    for feed in feeds:
        if not isinstance(feed, dict) or feed.get("modelType") != "note":
            continue
        feed_id = str(feed.get("id", "")).strip()
        xsec_token = str(feed.get("xsecToken", "")).strip()
        note_card = feed.get("noteCard", {}) if isinstance(feed.get("noteCard"), dict) else {}
        user = note_card.get("user", {}) if isinstance(note_card.get("user"), dict) else {}
        if not feed_id or not xsec_token:
            continue
        items.append(
            FeedItem(
                feed_id=feed_id,
                xsec_token=xsec_token,
                title=str(note_card.get("displayTitle", "")).strip(),
                user_id=str(user.get("userId", "")).strip(),
                nickname=str(user.get("nickname", "")).strip(),
            )
        )
    return items


def load_home_or_fallback(fallback_keyword: str | None = None) -> list[FeedItem]:
    home_out = run_mcporter_tool("list_feeds")
    try:
        payload = parse_json_like(home_out)
        items = extract_feed_items(payload)
        if items:
            return items
    except Exception:
        pass

    if not fallback_keyword:
        raise RuntimeError(
            "list_feeds returned no usable items. Provide --fallback-search-keyword to continue.\n"
            f"raw output:\n{home_out}"
        )

    search_out = run_mcporter_tool("search_feeds", {"keyword": fallback_keyword})
    payload = parse_json_like(search_out)
    items = extract_feed_items(payload)
    if not items:
        raise RuntimeError(f"fallback search returned no items.\nraw output:\n{search_out}")
    return items


def search_items(keyword: str) -> list[FeedItem]:
    out = run_mcporter_tool("search_feeds", {"keyword": keyword})
    payload = parse_json_like(out)
    return extract_feed_items(payload)


def first_text(data: dict[str, Any], keys: list[str]) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str):
            s = value.strip()
            if s:
                return s
    return ""


def parse_int(value: Any) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        v = value.strip()
        if v.isdigit():
            return int(v)
    return 0


def extract_reply_targets_from_rows(rows: list[dict[str, Any]], depth: int = 0) -> list[ReplyTarget]:
    targets: list[ReplyTarget] = []
    for row in rows:
        comment_id = first_text(row, ["id", "commentId", "comment_id"])
        content = first_text(row, ["content", "text", "comment"])
        create_time = parse_int(row.get("createTime") or row.get("time"))
        user_info = row.get("userInfo", {}) if isinstance(row.get("userInfo"), dict) else {}
        user_id = first_text(user_info, ["userId", "user_id", "id"])
        nickname = first_text(user_info, ["nickname", "nickName", "name"])

        if comment_id:
            targets.append(
                ReplyTarget(
                    comment_id=comment_id,
                    user_id=user_id,
                    nickname=nickname,
                    content=content,
                    create_time=create_time,
                    depth=depth,
                )
            )

        sub_rows: list[dict[str, Any]] = []
        for key in ("subComments", "sub_comments", "replies", "children"):
            candidate = row.get(key)
            if isinstance(candidate, list):
                sub_rows = [x for x in candidate if isinstance(x, dict)]
                break
        if sub_rows:
            targets.extend(extract_reply_targets_from_rows(sub_rows, depth=depth + 1))
    return targets


def load_reply_targets(
    feed_id: str,
    xsec_token: str,
    load_all_comments: bool,
    limit: int,
    click_more_replies: bool,
    include_subcomments: bool,
) -> list[ReplyTarget]:
    payload = {
        "feed_id": feed_id,
        "xsec_token": xsec_token,
        "load_all_comments": load_all_comments,
        "limit": limit,
        "click_more_replies": click_more_replies,
    }
    out = run_mcporter_tool("get_feed_detail", payload, timeout_seconds=240)
    obj = parse_json_like(out)
    data = obj.get("data", {}) if isinstance(obj.get("data"), dict) else {}
    comments = data.get("comments", {}) if isinstance(data.get("comments"), dict) else {}
    rows = comments.get("list")
    if not isinstance(rows, list):
        return []
    targets = extract_reply_targets_from_rows([x for x in rows if isinstance(x, dict)], depth=0)
    if include_subcomments:
        return targets
    return [x for x in targets if x.depth == 0]


def reply_comment(
    feed_id: str,
    xsec_token: str,
    target: ReplyTarget,
    reply_text: str,
) -> str:
    # Try strict payload first, then gracefully degrade optional fields.
    attempts: list[dict[str, Any]] = []
    if target.comment_id and target.user_id:
        attempts.append(
            {
                "feed_id": feed_id,
                "xsec_token": xsec_token,
                "content": reply_text,
                "comment_id": target.comment_id,
                "user_id": target.user_id,
            }
        )
    if target.comment_id:
        attempts.append(
            {
                "feed_id": feed_id,
                "xsec_token": xsec_token,
                "content": reply_text,
                "comment_id": target.comment_id,
            }
        )
    attempts.append({"feed_id": feed_id, "xsec_token": xsec_token, "content": reply_text})

    last_error: Exception | None = None
    for payload in attempts:
        try:
            return run_mcporter_tool("reply_comment_in_feed", payload, timeout_seconds=240)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            last_error = exc
    raise RuntimeError(f"reply failed for comment_id={target.comment_id}: {last_error}")


def read_comment_candidates(
    comment: str | None,
    comment_file: str | None,
    defaults: list[str] | None = None,
) -> list[str]:
    if comment:
        c = comment.strip()
        if c:
            return [c]
        raise ValueError("--comment is empty")

    if comment_file:
        p = Path(comment_file).expanduser()
        if not p.exists():
            raise FileNotFoundError(f"comment file not found: {p}")
        lines = [line.strip() for line in p.read_text(encoding="utf-8").splitlines()]
        values = [line for line in lines if line and not line.startswith("#")]
        if values:
            return values
        raise ValueError(f"no valid comment lines in: {p}")

    return list(defaults if defaults is not None else DEFAULT_COMMENTS)


def load_history(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    return [x for x in obj if isinstance(x, dict)] if isinstance(obj, list) else []


def save_history(path: Path, entries: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_iso8601(raw: str) -> datetime | None:
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except Exception:
        return None


def enforce_min_interval(entries: Iterable[dict[str, Any]], minutes: int) -> None:
    if minutes <= 0:
        return
    latest: datetime | None = None
    for row in entries:
        ts_raw = row.get("timestamp")
        if not isinstance(ts_raw, str):
            continue
        ts = parse_iso8601(ts_raw)
        if not ts:
            continue
        if latest is None or ts > latest:
            latest = ts
    if latest is None:
        return
    diff = datetime.now(timezone.utc) - latest
    if diff < timedelta(minutes=minutes):
        remain = timedelta(minutes=minutes) - diff
        mins = int(remain.total_seconds() // 60) + 1
        raise RuntimeError(f"min interval not reached. Wait about {mins} minute(s).")


def enforce_min_interval_by_actions(
    entries: Iterable[dict[str, Any]],
    minutes: int,
    actions: set[str],
) -> None:
    if minutes <= 0:
        return
    latest: datetime | None = None
    for row in entries:
        action = row.get("action")
        if not isinstance(action, str) or action not in actions:
            continue
        ts_raw = row.get("timestamp")
        if not isinstance(ts_raw, str):
            continue
        ts = parse_iso8601(ts_raw)
        if not ts:
            continue
        if latest is None or ts > latest:
            latest = ts
    if latest is None:
        return
    diff = datetime.now(timezone.utc) - latest
    if diff < timedelta(minutes=minutes):
        remain = timedelta(minutes=minutes) - diff
        mins = int(remain.total_seconds() // 60) + 1
        raise RuntimeError(f"min interval for {sorted(actions)} not reached. Wait about {mins} minute(s).")


def filter_items(
    items: list[FeedItem],
    excluded_user_ids: set[str],
    excluded_nicknames: set[str],
    commented_ids: set[str],
    allow_repeat_feed: bool,
) -> list[FeedItem]:
    out: list[FeedItem] = []
    for item in items:
        if item.user_id and item.user_id in excluded_user_ids:
            continue
        if item.nickname and item.nickname in excluded_nicknames:
            continue
        if not allow_repeat_feed and item.feed_id in commented_ids:
            continue
        out.append(item)
    return out


def print_items(items: list[FeedItem], limit: int) -> None:
    n = min(limit, len(items))
    print(f"count={len(items)} showing={n}")
    for idx, item in enumerate(items[:n], start=1):
        title = item.title or "<untitled>"
        print(f"{idx}. id={item.feed_id} nickname={item.nickname or '<unknown>'} title={title}")


def cmd_status(_: argparse.Namespace) -> int:
    out = run_mcporter_tool("check_login_status")
    print(out)
    return 0


def cmd_feed(args: argparse.Namespace) -> int:
    check_login()
    items = load_home_or_fallback(args.fallback_search_keyword)
    print_items(items, args.count)
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    check_login()
    items = search_items(args.keyword)
    print_items(items, args.count)
    return 0


def cmd_comment_feed(args: argparse.Namespace) -> int:
    check_login()
    payload = {
        "feed_id": args.feed_id,
        "xsec_token": args.xsec_token,
        "content": args.comment.strip(),
    }
    if not payload["content"]:
        raise ValueError("--comment is empty")
    if args.dry_run:
        print("Dry run payload:")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    out = run_mcporter_tool("post_comment_to_feed", payload, timeout_seconds=240)
    print(out)
    return 0


def cmd_comment_random(args: argparse.Namespace) -> int:
    if args.seed is not None:
        random.seed(args.seed)

    check_login()
    history_path = Path(args.history_file).expanduser()
    history = load_history(history_path)
    enforce_min_interval(history, args.min_interval_minutes)
    commented_ids = {
        str(x.get("feed_id", "")).strip()
        for x in history
        if x.get("action") == "comment" and isinstance(x.get("feed_id"), str)
    }

    source_items = load_home_or_fallback(args.fallback_search_keyword)
    excluded_user_ids = {x.strip() for x in args.exclude_user_id if x and x.strip()}
    excluded_nicknames = {x.strip() for x in args.exclude_nickname if x and x.strip()}
    candidates = filter_items(
        items=source_items,
        excluded_user_ids=excluded_user_ids,
        excluded_nicknames=excluded_nicknames,
        commented_ids=commented_ids,
        allow_repeat_feed=args.allow_repeat_feed,
    )
    if not candidates:
        raise RuntimeError("no candidate feeds left after filtering")

    comments = read_comment_candidates(args.comment, args.comment_file)
    k = max(1, args.max_comments)
    k = min(k, len(candidates))
    selected = random.sample(candidates, k=k)

    print(f"selected_feeds={k}")
    for i, item in enumerate(selected, start=1):
        chosen_comment = random.choice(comments)
        print(
            f"{i}. id={item.feed_id} nickname={item.nickname or '<unknown>'} "
            f"title={item.title or '<untitled>'}"
        )
        print(f"   comment={chosen_comment}")

        if args.dry_run:
            continue

        payload = {"feed_id": item.feed_id, "xsec_token": item.xsec_token, "content": chosen_comment}
        out = run_mcporter_tool("post_comment_to_feed", payload, timeout_seconds=240)
        print(f"   result={out}")

        history.append(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "action": "comment",
                "feed_id": item.feed_id,
                "user_id": item.user_id,
                "nickname": item.nickname,
                "title": item.title,
                "comment": chosen_comment,
            }
        )

        if args.delay_seconds > 0 and i < k:
            time.sleep(args.delay_seconds)

    if args.dry_run:
        print("Dry run only. No comments posted.")
        return 0

    save_history(history_path, history)
    print(f"history_updated={history_path}")
    return 0


def cmd_reply_comments(args: argparse.Namespace) -> int:
    if args.seed is not None:
        random.seed(args.seed)

    check_login()
    history_path = Path(args.history_file).expanduser()
    history = load_history(history_path)
    enforce_min_interval_by_actions(history, args.min_interval_minutes, {"reply_comment"})

    replied_comment_ids = {
        str(x.get("target_comment_id", "")).strip()
        for x in history
        if x.get("action") == "reply_comment" and isinstance(x.get("target_comment_id"), str)
    }
    excluded_user_ids = {x.strip() for x in args.exclude_user_id if x and x.strip()}
    excluded_nicknames = {x.strip() for x in args.exclude_nickname if x and x.strip()}
    candidates = read_comment_candidates(args.reply, args.reply_file)

    targets = load_reply_targets(
        feed_id=args.feed_id,
        xsec_token=args.xsec_token,
        load_all_comments=not args.no_load_all_comments,
        limit=args.limit,
        click_more_replies=args.click_more_replies,
        include_subcomments=args.include_subcomments,
    )
    if not targets:
        raise RuntimeError("no comment targets found in this feed")

    # Prefer latest comments first.
    targets = sorted(targets, key=lambda x: x.create_time, reverse=True)
    filtered: list[ReplyTarget] = []
    for target in targets:
        if not args.allow_repeat_comment and target.comment_id in replied_comment_ids:
            continue
        if target.user_id and target.user_id in excluded_user_ids:
            continue
        if target.nickname and target.nickname in excluded_nicknames:
            continue
        filtered.append(target)
    if not filtered:
        raise RuntimeError("no targets left after reply filters")

    n = max(1, args.max_replies)
    n = min(n, len(filtered))
    picked = filtered[:n]
    print(f"selected_comments={n}")

    for i, target in enumerate(picked, start=1):
        reply_text = random.choice(candidates)
        print(
            f"{i}. comment_id={target.comment_id} nickname={target.nickname or '<unknown>'} "
            f"depth={target.depth} content={target.content or '<empty>'}"
        )
        print(f"   reply={reply_text}")

        if args.dry_run:
            continue

        out = reply_comment(args.feed_id, args.xsec_token, target, reply_text)
        print(f"   result={out}")
        history.append(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "action": "reply_comment",
                "feed_id": args.feed_id,
                "target_comment_id": target.comment_id,
                "target_user_id": target.user_id,
                "target_nickname": target.nickname,
                "target_content": target.content,
                "reply": reply_text,
                "result": out,
            }
        )

        if args.delay_seconds > 0 and i < n:
            time.sleep(args.delay_seconds)

    if args.dry_run:
        print("Dry run only. No replies posted.")
        return 0

    save_history(history_path, history)
    print(f"history_updated={history_path}")
    return 0


def cmd_reply_dm(args: argparse.Namespace) -> int:
    if args.seed is not None:
        random.seed(args.seed)

    history_path = Path(args.history_file).expanduser()
    history = load_history(history_path)
    enforce_min_interval_by_actions(history, args.min_interval_minutes, {"reply_dm"})
    candidates = read_comment_candidates(args.reply, args.reply_file, defaults=DEFAULT_DM_REPLIES)
    reply_text = random.choice(candidates)

    mode = args.mode
    if mode == "auto":
        mode = "mcp" if args.conversation_id else "browser"

    print(f"mode={mode}")
    print(f"reply={reply_text}")
    print(f"max_replies={max(1, args.max_replies)}")
    if args.target_nickname:
        print(
            "target_nickname="
            f"{args.target_nickname} "
            f"(contains={bool(args.target_match_contains)})"
        )

    if mode == "mcp":
        send_tool = resolve_mcp_dm_send_tool(args.mcp_send_tool)
        if not args.conversation_id:
            raise ValueError("--conversation-id is required in mcp mode")
        check_login()
        payload = {
            args.conversation_id_key: args.conversation_id,
            args.message_key: reply_text,
        }
        print(f"send_tool={send_tool}")
        if args.dry_run:
            print("Dry run payload:")
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0

        out = run_mcporter_tool(send_tool, payload, timeout_seconds=args.timeout_seconds)
        print(out)
        history.append(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "action": "reply_dm",
                "backend": "mcp",
                "send_tool": send_tool,
                "conversation_id": args.conversation_id,
                "reply": reply_text,
                "result": out,
            }
        )
        save_history(history_path, history)
        print(f"history_updated={history_path}")
        return 0

    if mode != "browser":
        raise ValueError(f"unsupported mode: {mode}")

    task = build_dm_browser_task(
        reply_text=reply_text,
        max_replies=max(1, args.max_replies),
        only_unread=not args.include_read,
        target_nickname=args.target_nickname.strip() if args.target_nickname else None,
        target_match_contains=bool(args.target_match_contains),
    )
    print(f"vibesurf_endpoint={args.vibesurf_endpoint}")
    if args.dry_run:
        print("Dry run task:")
        print(task)
        return 0

    check_vibesurf_health(args.vibesurf_endpoint)
    out = run_vibesurf_action(
        endpoint=args.vibesurf_endpoint,
        action_name="execute_browser_use_agent",
        parameters={"tasks": [{"task": task}]},
        timeout_seconds=args.timeout_seconds,
    )
    if out.get("success") is not True:
        raise RuntimeError(f"vibesurf action failed: {json.dumps(out, ensure_ascii=False)}")

    result_text = parse_vibesurf_result_text(out)
    print(result_text[:2000])
    history.append(
        {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": "reply_dm",
            "backend": "browser",
            "max_replies": max(1, args.max_replies),
            "include_read": bool(args.include_read),
            "target_nickname": args.target_nickname.strip() if args.target_nickname else "",
            "target_match_contains": bool(args.target_match_contains),
            "reply": reply_text,
            "result_excerpt": result_text[:500],
        }
    )
    save_history(history_path, history)
    print(f"history_updated={history_path}")
    return 0


def cmd_publish_image(args: argparse.Namespace) -> int:
    check_login()
    payload: dict[str, Any] = {
        "title": args.title,
        "content": args.content,
        "images": args.image,
    }
    if args.tag:
        payload["tags"] = args.tag
    if args.schedule_at:
        payload["schedule_at"] = args.schedule_at

    if args.dry_run:
        print("Dry run payload:")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    out = run_mcporter_tool("publish_content", payload, timeout_seconds=420)
    print(out)

    history_path = Path(args.history_file).expanduser()
    history = load_history(history_path)
    history.append(
        {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": "publish_image",
            "title": args.title,
            "content": args.content,
            "images": args.image,
            "tags": args.tag or [],
            "schedule_at": args.schedule_at or "",
            "result": out,
        }
    )
    save_history(history_path, history)
    print(f"history_updated={history_path}")
    return 0


def cmd_publish_video(args: argparse.Namespace) -> int:
    check_login()
    payload: dict[str, Any] = {
        "title": args.title,
        "content": args.content,
        "video": args.video,
    }
    if args.tag:
        payload["tags"] = args.tag
    if args.schedule_at:
        payload["schedule_at"] = args.schedule_at

    if args.dry_run:
        print("Dry run payload:")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    out = run_mcporter_tool("publish_with_video", payload, timeout_seconds=600)
    print(out)

    history_path = Path(args.history_file).expanduser()
    history = load_history(history_path)
    history.append(
        {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": "publish_video",
            "title": args.title,
            "content": args.content,
            "video": args.video,
            "tags": args.tag or [],
            "schedule_at": args.schedule_at or "",
            "result": out,
        }
    )
    save_history(history_path, history)
    print(f"history_updated={history_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="General XiaoHongShu operation tool (feed/comment/reply/dm/publish)."
    )
    p.add_argument(
        "--history-file",
        default=str(DEFAULT_HISTORY),
        help=f"History JSON path (default: {DEFAULT_HISTORY})",
    )
    sub = p.add_subparsers(dest="command", required=True)

    ps = sub.add_parser("status", help="Check login status.")
    ps.set_defaults(func=cmd_status)

    pf = sub.add_parser("feed", help="List home recommendation feeds.")
    pf.add_argument("--count", type=int, default=10, help="How many feeds to print.")
    pf.add_argument("--fallback-search-keyword", default=None, help="Fallback keyword if list_feeds fails.")
    pf.set_defaults(func=cmd_feed)

    psearch = sub.add_parser("search", help="Search feeds by keyword.")
    psearch.add_argument("keyword", help="Search keyword.")
    psearch.add_argument("--count", type=int, default=10, help="How many feeds to print.")
    psearch.set_defaults(func=cmd_search)

    pcf = sub.add_parser("comment-feed", help="Comment on a specific feed.")
    pcf.add_argument("--feed-id", required=True, help="Target feed_id.")
    pcf.add_argument("--xsec-token", required=True, help="Target xsec_token.")
    pcf.add_argument("--comment", required=True, help="Comment text.")
    pcf.add_argument("--dry-run", action="store_true", help="Print payload only.")
    pcf.set_defaults(func=cmd_comment_feed)

    pcr = sub.add_parser("comment-random", help="Browse feeds and comment randomly.")
    pcr.add_argument("--comment", help="Single fixed comment text.")
    pcr.add_argument("--comment-file", help="Comment candidates file, one line each.")
    pcr.add_argument("--max-comments", type=int, default=1, help="How many comments to post in one run.")
    pcr.add_argument("--delay-seconds", type=int, default=3, help="Delay between comments.")
    pcr.add_argument("--seed", type=int, default=None, help="Random seed.")
    pcr.add_argument("--exclude-user-id", action="append", default=[], help="User ID to skip.")
    pcr.add_argument("--exclude-nickname", action="append", default=[], help="Nickname to skip.")
    pcr.add_argument("--allow-repeat-feed", action="store_true", help="Allow commenting feed IDs in history.")
    pcr.add_argument("--min-interval-minutes", type=int, default=30, help="Min interval since latest history record.")
    pcr.add_argument("--fallback-search-keyword", default=None, help="Fallback keyword if list_feeds fails.")
    pcr.add_argument("--dry-run", action="store_true", help="Select only, do not post.")
    pcr.set_defaults(func=cmd_comment_random)

    prc = sub.add_parser("reply-comments", help="Auto reply to comments in a specific feed.")
    prc.add_argument("--feed-id", required=True, help="Target feed_id.")
    prc.add_argument("--xsec-token", required=True, help="Target xsec_token.")
    prc.add_argument("--reply", help="Single fixed reply text.")
    prc.add_argument("--reply-file", help="Reply candidates file, one line each.")
    prc.add_argument("--max-replies", type=int, default=1, help="How many replies to post in one run.")
    prc.add_argument("--delay-seconds", type=int, default=2, help="Delay between replies.")
    prc.add_argument("--seed", type=int, default=None, help="Random seed.")
    prc.add_argument("--exclude-user-id", action="append", default=[], help="User ID to skip.")
    prc.add_argument("--exclude-nickname", action="append", default=[], help="Nickname to skip.")
    prc.add_argument("--allow-repeat-comment", action="store_true", help="Allow replying to comment IDs in history.")
    prc.add_argument("--min-interval-minutes", type=int, default=10, help="Min interval since last reply action.")
    prc.add_argument("--include-subcomments", action="store_true", help="Include sub-comments as targets.")
    prc.add_argument(
        "--no-load-all-comments",
        action="store_true",
        help="Disable load_all_comments in get_feed_detail (faster but may miss comments).",
    )
    prc.add_argument("--limit", type=int, default=20, help="Comment fetch limit for get_feed_detail.")
    prc.add_argument("--click-more-replies", action="store_true", help="Expand secondary replies when loading comments.")
    prc.add_argument("--dry-run", action="store_true", help="Select only, do not post.")
    prc.set_defaults(func=cmd_reply_comments)

    pdm = sub.add_parser("reply-dm", help="Auto reply XiaoHongShu private messages.")
    pdm.add_argument("--reply", help="Single fixed reply text.")
    pdm.add_argument("--reply-file", help="Reply candidates file, one line each.")
    pdm.add_argument("--max-replies", type=int, default=1, help="How many conversations to reply in one run.")
    pdm.add_argument("--target-nickname", default="", help="Only reply this nickname in browser mode.")
    pdm.add_argument(
        "--target-match-contains",
        action="store_true",
        help="Use contains match for --target-nickname (default exact match).",
    )
    pdm.add_argument("--seed", type=int, default=None, help="Random seed.")
    pdm.add_argument(
        "--mode",
        choices=["auto", "browser", "mcp"],
        default="auto",
        help="Backend mode. auto uses mcp when --conversation-id is provided, otherwise browser.",
    )
    pdm.add_argument(
        "--conversation-id",
        default="",
        help="DM conversation/thread identifier for mcp mode.",
    )
    pdm.add_argument(
        "--mcp-send-tool",
        default="",
        help="Explicit MCP DM send tool name. If omitted, auto-detect from known candidates.",
    )
    pdm.add_argument(
        "--conversation-id-key",
        default="conversation_id",
        help="Payload key name for conversation id in mcp mode.",
    )
    pdm.add_argument(
        "--message-key",
        default="content",
        help="Payload key name for message text in mcp mode.",
    )
    pdm.add_argument(
        "--vibesurf-endpoint",
        default=DEFAULT_VIBESURF_ENDPOINT,
        help=f"VibeSurf endpoint for browser mode (default: {DEFAULT_VIBESURF_ENDPOINT}).",
    )
    pdm.add_argument("--include-read", action="store_true", help="Also reply read conversations in browser mode.")
    pdm.add_argument("--min-interval-minutes", type=int, default=10, help="Min interval since last DM reply action.")
    pdm.add_argument("--timeout-seconds", type=int, default=900, help="Backend timeout seconds.")
    pdm.add_argument("--dry-run", action="store_true", help="Preview only, do not send.")
    pdm.set_defaults(func=cmd_reply_dm)

    ppi = sub.add_parser("publish-image", help="Publish an image note.")
    ppi.add_argument("--title", required=True, help="Note title.")
    ppi.add_argument("--content", required=True, help="Note content text.")
    ppi.add_argument("--image", required=True, nargs="+", help="Image path(s) or URL(s).")
    ppi.add_argument("--tag", action="append", default=[], help="Tag, repeatable.")
    ppi.add_argument("--schedule-at", default=None, help="ISO8601 schedule time.")
    ppi.add_argument("--dry-run", action="store_true", help="Print payload only.")
    ppi.set_defaults(func=cmd_publish_image)

    ppv = sub.add_parser("publish-video", help="Publish a video note.")
    ppv.add_argument("--title", required=True, help="Note title.")
    ppv.add_argument("--content", required=True, help="Note content text.")
    ppv.add_argument("--video", required=True, help="Local video absolute path.")
    ppv.add_argument("--tag", action="append", default=[], help="Tag, repeatable.")
    ppv.add_argument("--schedule-at", default=None, help="ISO8601 schedule time.")
    ppv.add_argument("--dry-run", action="store_true", help="Print payload only.")
    ppv.set_defaults(func=cmd_publish_video)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # pylint: disable=broad-exception-caught
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
