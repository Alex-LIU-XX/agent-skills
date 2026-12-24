#!/usr/bin/env python3
"""Inject a prompt into a running DSH TUI session.

DSH-TUI exposes one Unix socket per live session under
``~/.dsh-tui/inject/<sessionId>.sock``.  The wire protocol is newline-delimited
JSON:

    {"type":"prompt.append","text":"..."}
    {"type":"command.execute","command":"prompt.submit"}

This script selects a live session (newest by default, or a specific one) and
writes those two messages.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(os.path.dirname(os.path.abspath(__file__))))

from bridge_common import (  # noqa: E402
    BridgeError,
    iso_local,
    list_live_sessions,
    load_config,
    normalize_cwd,
    read_target_state,
    session_titles,
    short_session,
)


def choose_session(
    config: Dict[str, Any],
    sessions: List[dict],
    *,
    explicit: Optional[str] = None,
    target_cwd: Optional[str] = None,
    use_state: bool = True,
) -> dict:
    if not sessions:
        raise BridgeError("没有在线 DSH TUI 会话（~/.dsh-tui/inject/servers.json 为空）")
    sessions = sorted(sessions, key=lambda item: int(item.get("startedAt") or 0), reverse=True)

    def match(reference: str) -> dict:
        reference = reference.strip()
        if not reference:
            raise BridgeError("会话引用为空")
        exact = [item for item in sessions if item["sessionId"] == reference]
        if len(exact) == 1:
            return exact[0]
        prefixed = [item for item in sessions if item["sessionId"].startswith(reference)]
        if len(prefixed) == 1:
            return prefixed[0]
        if len(prefixed) > 1:
            raise BridgeError(f"会话前缀 {reference!r} 匹配到多个在线会话，请写更长一些")
        raise BridgeError(f"找不到在线会话 {reference!r}")

    if explicit:
        return match(explicit)

    if use_state:
        state = read_target_state(config)
        state_id = str(state.get("sessionId") or "") if isinstance(state, dict) else ""
        if state_id:
            try:
                return match(state_id)
            except BridgeError:
                pass

    configured = str(config.get("remote", {}).get("target_session") or "").strip()
    if configured:
        try:
            return match(configured)
        except BridgeError:
            pass

    wanted_cwd = target_cwd or str(config.get("remote", {}).get("target_cwd") or "").strip()
    if wanted_cwd:
        wanted = normalize_cwd(wanted_cwd)
        matches = [item for item in sessions if normalize_cwd(item["cwd"]) == wanted]
        if not matches:
            raise BridgeError(
                f"没有 cwd 为 {wanted_cwd} 的在线会话；用 --list 查看，或让远端发送 !sessions"
            )
        return max(matches, key=lambda item: int(item["startedAt"]))

    return sessions[0]


def inject(session: dict, text: str, *, submit: bool = True, timeout: float = 2.0) -> None:
    if not text:
        raise BridgeError("提示词为空")
    socket_path = str(session["socketPath"])
    payload = json.dumps({"type": "prompt.append", "text": text}, ensure_ascii=False) + "\n"
    if submit:
        payload += json.dumps({"type": "command.execute", "command": "prompt.submit"}) + "\n"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(socket_path)
        sock.sendall(payload.encode("utf-8"))
        try:
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass
    except FileNotFoundError as error:
        raise BridgeError(f"注入 socket 不存在：{socket_path}") from error
    except ConnectionRefusedError as error:
        raise BridgeError(f"注入 socket 拒绝连接（会话可能已退出）：{socket_path}") from error
    except socket.timeout as error:
        raise BridgeError(f"连接注入 socket 超时：{socket_path}") from error
    except OSError as error:
        raise BridgeError(f"写入注入 socket 失败：{socket_path}: {error}") from error
    finally:
        sock.close()


def session_label(session: dict, titles: Dict[str, str]) -> str:
    title = titles.get(session["sessionId"]) or "未命名会话"
    return f"{title} [{short_session(session['sessionId'])}] @ {session['cwd']}"


def print_sessions(
    config: Dict[str, Any],
    sessions: List[dict],
    *,
    chosen: Optional[dict] = None,
) -> None:
    titles = session_titles(config)
    if not sessions:
        print("没有在线 DSH TUI 会话。")
        return
    for index, item in enumerate(sessions, 1):
        marker = "●" if chosen and chosen["sessionId"] == item["sessionId"] else "○"
        title = titles.get(item["sessionId"]) or "未命名会话"
        print(
            f"{index}. {marker} {title} [{short_session(item['sessionId'])}]\n"
            f"   cwd: {item['cwd']}\n"
            f"   pid: {item['pid']} · started: {iso_local(item['startedAt'])}"
        )
    print("提示：只有停在对话页的会话才会接收注入；先把终端切到该会话。")


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="向 DSH TUI 注入一条提示词")
    parser.add_argument("--config", help="桥接配置路径")
    parser.add_argument("--session", help="指定会话 id 或唯一前缀（默认自动选最新）")
    parser.add_argument("--cwd", help="按工作区选择会话（也可用于覆盖 config.remote.target_cwd）")
    parser.add_argument("--text", dest="text_opt", help="要注入的文本；省略时用位置参数，- 表示读 stdin")
    parser.add_argument("--append-only", action="store_true", help="只追加到输入框，不提交回车")
    parser.add_argument("--list", action="store_true", help="列出在线会话并退出")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("text", nargs="*", help="要注入的文本")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    try:
        config = load_config(args.config)
        sessions = list_live_sessions(config)

        if args.list:
            chosen = None
            if sessions:
                try:
                    chosen = choose_session(
                        config,
                        sessions,
                        explicit=args.session,
                        target_cwd=args.cwd,
                    )
                except BridgeError:
                    chosen = None
            if args.json:
                print(
                    json.dumps(
                        {
                            "sessions": sessions,
                            "chosen": chosen,
                            "titles": session_titles(config),
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            else:
                print_sessions(config, sessions, chosen=chosen)
            return 0

        text = args.text_opt if args.text_opt is not None else " ".join(args.text or [])
        if text == "-":
            text = sys.stdin.read()
        text = text.strip()
        if not text:
            raise BridgeError("没有要注入的文本；用 --text 或位置参数传入")

        session = choose_session(
            config,
            sessions,
            explicit=args.session,
            target_cwd=args.cwd,
        )
        inject(session, text, submit=not args.append_only)
        result = {
            "ok": True,
            "sessionId": session["sessionId"],
            "cwd": session["cwd"],
            "socketPath": session["socketPath"],
            "submitted": not args.append_only,
        }
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            titles = session_titles(config)
            print(
                f"已{'追加' if args.append_only else '发送'}到 {session_label(session, titles)}"
            )
        return 0
    except BridgeError as error:
        print(f"inject_prompt: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
