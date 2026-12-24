#!/usr/bin/env python3
"""Send a Feishu message when a DSH turn stops.

Designed to be called from a Claude-Code-style ``Stop`` hook.  The hook payload
is read from stdin.  On POSIX, ``--detach`` double-forks so the hook returns
immediately and the TUI is never held up by lark-cli network latency.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(os.path.dirname(os.path.abspath(__file__))))

from bridge_common import (  # noqa: E402
    BridgeError,
    LarkError,
    collapse_blank_lines,
    format_duration,
    is_remote_running,
    iso_local,
    load_config,
    record_notification_mapping,
    result_message_id,
    run_command,
    send_text,
    short_session,
    truncate_text,
)


def log(message: str) -> None:
    print(f"[notify {iso_local()}] {message}", file=sys.stderr, flush=True)


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="DSH Stop-hook 飞书完成通知（可由 hooks.json 调用）"
    )
    parser.add_argument("--config", help="桥接配置路径（默认 $LARK_BRIDGE_HOME/config.json）")
    parser.add_argument("--session", help="手动指定 DSH 会话 id（不读 stdin）")
    parser.add_argument("--cwd", help="会话工作区，用于 session show 与展示")
    parser.add_argument("--payload", help="直接传入 hook JSON（测试用）")
    parser.add_argument("--test", action="store_true", help="发送一条桥接测试消息")
    parser.add_argument("--dry-run", action="store_true", help="只打印通知内容，不发飞书")
    parser.add_argument("--detach", action="store_true", help="后台化（hook 调用使用）")
    parser.add_argument("--min-seconds", type=int, help="覆盖 config.notify.min_seconds")
    parser.add_argument("--max-chars", type=int, help="覆盖 config.notify.max_chars")
    parser.add_argument("--no-record", action="store_true", help="不记录消息与会话的映射")
    return parser.parse_args(argv)


def maybe_detach() -> None:
    """Double-fork on POSIX so the hook parent can exit immediately."""
    if os.name != "posix":
        return
    try:
        if os.fork() > 0:
            os._exit(0)
        os.setsid()
        if os.fork() > 0:
            os._exit(0)
        # Detach stdin; stdout/stderr are intentionally preserved (the hook
        # command redirects them to the notify log).
        try:
            devnull = os.open(os.devnull, os.O_RDONLY)
            os.dup2(devnull, 0)
            os.close(devnull)
        except OSError:
            pass
    except OSError as error:
        log(f"detach 失败，改为前台执行：{error}")


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    chunks: List[str] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str):
                chunks.append(text)
    return "\n".join(chunks).strip()


def strip_leading_status(text: str) -> str:
    """Drop leading harness status lines (⏵ ...) from a final answer preview."""
    original = text
    lines = text.splitlines()
    while lines and lines[0].lstrip().startswith("⏵"):
        lines.pop(0)
        while lines and not lines[0].strip():
            lines.pop(0)
    cleaned = "\n".join(lines).strip()
    return cleaned or original


def _assistant_text(message: Any) -> str:
    if not isinstance(message, dict):
        return ""
    return _content_text(message.get("content"))


def _session_title(events: List[dict], session_id: str) -> str:
    for event in reversed(events):
        if event.get("type") == "session/title":
            data = event.get("data") or {}
            title = data.get("title")
            if isinstance(title, str) and title.strip():
                return title.strip()
    # Fallback: first human prompt that is not runtime context.
    for event in events:
        if event.get("type") != "user/message":
            continue
        data = event.get("data") or {}
        source = data.get("source") or {}
        kind = source.get("kind") if isinstance(source, dict) else ""
        if kind in {"runtime-context", "command"}:
            continue
        text = _content_text(data.get("content"))
        if text:
            return " ".join(text.split())[:60]
    return session_id[:8] if session_id else "未命名会话"


def summarize_session(
    config: Dict[str, Any],
    session_id: str,
    cwd: Optional[str] = None,
) -> Dict[str, Any]:
    """Read the durable session log through dst and extract a compact summary."""
    dsh_tui = str(config.get("paths", {}).get("dsh_tui") or "dsh-tui")
    command = [dsh_tui, "cli", "session", "show", session_id, "--json"]
    completed = run_command(command, timeout=12.0, cwd=cwd or None)
    text = (completed.stdout or "").strip()
    if not text:
        raise BridgeError(
            f"session show 无输出（exit={completed.returncode}）"
            + ((f": {(completed.stderr or '').strip()[:300]}") if completed.stderr else "")
        )
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as error:
        raise BridgeError(f"session show 输出不是 JSON：{text[:200]}") from error
    if not isinstance(payload, dict):
        raise BridgeError("session show 输出顶层不是对象")
    if payload.get("ok") is False:
        error = payload.get("error") or {}
        raise BridgeError(f"session show 失败：{error.get('message') or error}")
    data = payload.get("data")
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as error:
            raise BridgeError("session show 的 data 不是 JSON") from error
    if not isinstance(data, dict):
        raise BridgeError("session show 缺少 data")
    session = data.get("session") or {}
    events = data.get("events") or []
    if not isinstance(events, list):
        events = []

    title = _session_title(events, session_id)
    actual_cwd = session.get("cwd") or cwd or ""

    last_turn: Optional[int] = None
    last_turn_start_ms: Optional[int] = None
    for event in reversed(events):
        if event.get("type") == "turn/start":
            event_data = event.get("data") or {}
            turn = event_data.get("turn")
            if isinstance(turn, int):
                last_turn = turn
                if isinstance(event.get("time"), (int, float)):
                    last_turn_start_ms = int(event["time"])
            break

    assistant_text = ""
    # Prefer the latest turn, then fall back to the whole session.
    for candidate_turn in (last_turn, None):
        for event in reversed(events):
            if event.get("type") != "assistant/message":
                continue
            event_data = event.get("data") or {}
            if candidate_turn is not None and event_data.get("turn") != candidate_turn:
                continue
            text_value = strip_leading_status(
                collapse_blank_lines(_assistant_text(event_data.get("message")))
            )
            if text_value:
                assistant_text = text_value
                break
        if assistant_text:
            break

    tool_calls = 0
    for event in events:
        if event.get("type") != "tool/call":
            continue
        event_data = event.get("data") or {}
        if last_turn is None or event_data.get("turn") == last_turn:
            tool_calls += 1

    duration: Optional[float] = None
    if last_turn_start_ms is not None:
        duration = max(0.0, (int(time.time() * 1000) - last_turn_start_ms) / 1000.0)

    permission = ""
    for event in reversed(events):
        if event.get("type") == "permission/preset":
            event_data = event.get("data") or {}
            preset = event_data.get("preset")
            if isinstance(preset, str) and preset:
                permission = preset
            break

    return {
        "session_id": session_id,
        "title": title,
        "cwd": actual_cwd,
        "duration": duration,
        "tool_calls": tool_calls,
        "last_assistant_text": assistant_text,
        "turn": last_turn,
        "permission": permission,
    }


def build_message(
    info: Dict[str, Any],
    config: Dict[str, Any],
    *,
    remote_running: bool,
) -> str:
    notify_cfg = config.get("notify") or {}
    max_chars = int(notify_cfg.get("max_chars") or 800)
    header = str(notify_cfg.get("title") or "DSH 工作完成").strip() or "DSH 工作完成"
    title = str(info.get("title") or "未命名会话").strip()
    if len(title) > 80:
        title = title[:79] + "…"
    session_id = str(info.get("session_id") or "")
    cwd = str(info.get("cwd") or "").strip()
    duration = info.get("duration")
    tool_calls = int(info.get("tool_calls") or 0)

    lines: List[str] = [f"✅ {header}", f"会话：{title}"]
    if cwd:
        lines.append(f"工作区：{cwd}")
    meta: List[str] = []
    if isinstance(duration, (int, float)):
        meta.append(f"耗时 {format_duration(float(duration))}")
    if tool_calls:
        meta.append(f"工具调用 {tool_calls} 次")
    permission = str(info.get("permission") or "").strip()
    if permission:
        meta.append(f"权限 {permission}")
    if session_id:
        meta.append(f"会话 {short_session(session_id)}")
    if meta:
        lines.append(" · ".join(meta))

    text = collapse_blank_lines(str(info.get("last_assistant_text") or ""))
    if text:
        lines += ["", "💬 最后回复：", truncate_text(text, max_chars)]
    else:
        lines += ["", "💬 本轮没有文本回复。"]

    if remote_running and config.get("remote", {}).get("reply_to_notification", True):
        lines += ["", "↩️ 直接回复本条消息即可继续这个会话。"]

    return "\n".join(lines)


def test_message(config: Dict[str, Any]) -> str:
    owner = config.get("owner") or {}
    name = str(owner.get("name") or "").strip()
    return (
        "✅ DSH × 飞书桥接测试\n"
        f"发送者：{name or '当前配置的机器人用户'}\n"
        f"时间：{iso_local()}\n"
        "收到这条消息说明机器人发送通道正常；完成通知会包含会话、耗时和最后回复。"
    )


def send_notification(
    config: Dict[str, Any], text: str, idempotency_key: Optional[str] = None
) -> str:
    notify_cfg = config.get("notify") or {}
    owner = config.get("owner") or {}
    chat_id = str(notify_cfg.get("chat_id") or "").strip()
    user_id = str(owner.get("open_id") or "").strip()
    if not chat_id and not user_id:
        raise BridgeError("没有配置通知接收人：请填写 owner.open_id 或 notify.chat_id")
    last_error: Optional[Exception] = None
    for attempt in range(1, 4):
        try:
            payload = send_text(
                config,
                text,
                chat_id=chat_id or None,
                user_id=None if chat_id else user_id,
                idempotency_key=idempotency_key,
            )
            return result_message_id(payload)
        except (BridgeError, LarkError) as error:
            last_error = error
            if attempt < 3:
                log(f"发送失败（第 {attempt} 次），准备重试：{error}")
                time.sleep(attempt)
    raise BridgeError(f"发送通知失败（已重试 3 次）：{last_error}")


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    try:
        config = load_config(args.config)
        notify_cfg = config.get("notify") or {}

        # The hook command always passes the Stop payload on stdin.  For
        # manual --test / --session runs we do not read stdin.
        raw_payload = args.payload
        if raw_payload is None and not args.session and not args.test:
            if not sys.stdin.isatty():
                raw_payload = sys.stdin.read()
            else:
                raw_payload = ""

        hook_event = ""
        stop_hook_active = False
        payload: Dict[str, Any] = {}
        if raw_payload:
            try:
                payload = json.loads(raw_payload)
            except json.JSONDecodeError as error:
                raise BridgeError(f"hook payload 不是合法 JSON：{error}") from error
            if not isinstance(payload, dict):
                raise BridgeError("hook payload 顶层必须是对象")
            hook_event = str(payload.get("hook_event_name") or "")
            stop_hook_active = payload.get("stop_hook_active") is True

        if args.detach:
            maybe_detach()

        log(f"start pid={os.getpid()} event={hook_event or 'manual'} session={args.session or payload.get('session_id') or ''}")

        if args.test:
            text = test_message(config)
            if args.dry_run:
                print(text)
                return 0
            message_id = send_notification(
                config, text, idempotency_key=f"lb-test-{int(time.time())}"
            )
            log(f"test notification sent message_id={message_id}")
            return 0

        if hook_event and hook_event != "Stop":
            log(f"忽略非 Stop 事件：{hook_event}")
            return 0
        if stop_hook_active:
            log("stop_hook_active=true，跳过以免递归")
            return 0
        if not notify_cfg.get("enabled", True):
            log("notify.enabled=false，跳过")
            return 0

        session_id = str(args.session or payload.get("session_id") or "").strip()
        cwd = str(args.cwd or payload.get("cwd") or "").strip()
        if not session_id:
            raise BridgeError("缺少 session_id（请确认 hooks.json 调用自 Stop 事件）")

        info: Dict[str, Any] = {
            "session_id": session_id,
            "title": "",
            "cwd": cwd,
            "duration": None,
            "tool_calls": 0,
            "last_assistant_text": "",
            "turn": None,
        }
        try:
            info = summarize_session(config, session_id, cwd)
        except Exception as error:  # noqa: BLE001 - notification must still go out
            log(f"读取会话摘要失败，将发送最小通知：{error}")

        min_seconds = args.min_seconds if args.min_seconds is not None else int(notify_cfg.get("min_seconds") or 0)
        duration = info.get("duration")
        if isinstance(duration, (int, float)) and min_seconds > 0 and duration < min_seconds:
            log(f"耗时 {duration:.1f}s < 阈值 {min_seconds}s，跳过通知")
            return 0

        remote_running = is_remote_running(config)
        message = build_message(info, config, remote_running=remote_running)
        if args.dry_run:
            print(message)
            return 0

        turn = info.get("turn")
        key = f"lb-{short_session(session_id)}-{turn}" if isinstance(turn, int) else None
        message_id = send_notification(config, message, idempotency_key=key)
        if message_id and not args.no_record:
            record_notification_mapping(config, message_id, session_id, str(info.get("title") or ""))
        log(
            "sent "
            f"message_id={message_id} session={short_session(session_id)} "
            f"duration={duration if duration is not None else 'n/a'} tools={info.get('tool_calls', 0)}"
        )
        return 0
    except Exception as error:  # noqa: BLE001 - never let a hook crash silently
        log(f"失败：{error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
