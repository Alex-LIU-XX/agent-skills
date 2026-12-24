#!/usr/bin/env python3
"""Feishu -> DSH remote control daemon.

Consumes ``im.message.receive_v1`` with ``lark-cli event consume`` as the bot,
filters messages to the configured owner(s), and pushes plain-text prompts into
the live DSH-TUI session through its inject socket.  ``!``-prefixed messages
are bridge commands (help/status/sessions/use/off).

Security model: p2p messages only, explicit open_id allowlist, messages created
before the bridge started are ignored, and message ids are deduplicated.  The
message content is never executed as a shell command; it is only handed to the
DSH agent, which then runs under the session's own permission preset.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(os.path.dirname(os.path.abspath(__file__))))

from bridge_common import (  # noqa: E402
    BridgeError,
    LarkError,
    acquire_daemon_lock,
    clear_target_state,
    daemon_lock_held,
    home_paths,
    is_remote_running,
    iso_local,
    list_live_sessions,
    load_config,
    lookup_notification_session,
    pid_alive,
    read_json,
    read_target_state,
    remote_daemon_pid,
    save_json_atomic,
    send_text,
    session_titles,
    short_session,
    write_target_state,
)
from inject_prompt import choose_session, inject  # noqa: E402


HELP_TEXT = """🤖 DSH × 飞书 远程桥接

• 直接发普通文本 → 转发给当前 DSH 会话，AI 继续工作
• 回复某条「工作完成」通知 → 自动发给那条通知对应的会话
• 以 / 开头的文本会原样交给 DSH（例如 /plan）
• 以 ! 开头的是桥接命令；要发以 ! 开头的普通文本，用 !! 前缀（会去掉一个 !）

!sessions / !会话   列出在线 DSH 会话
!use <编号|会话ID前缀>   切换目标；!use default 恢复默认
!status / !状态   查看桥接与目标状态
!ping / !在吗   连通性测试
!help / !帮助   本说明
!off / !停止   停止远程桥接（需在终端本地重启）

注意：只接受私聊、且仅限配置里的允许名单。"""


def log(message: str) -> None:
    print(f"[remote {iso_local()}] {message}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------
# Event normalization
# ---------------------------------------------------------------------------


def _to_ms(value: Any) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    if number <= 0:
        return 0
    if number < 100_000_000_000:  # seconds
        number *= 1000
    return int(number)


def _extract_sender_id(raw: dict) -> str:
    value = raw.get("sender_id")
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("open_id", "user_id", "union_id"):
            if isinstance(value.get(key), str):
                return value[key]
    sender = raw.get("sender")
    if not isinstance(sender, dict):
        event = raw.get("event")
        if isinstance(event, dict):
            sender = event.get("sender")
    if isinstance(sender, dict):
        nested = sender.get("sender_id")
        if isinstance(nested, dict):
            for key in ("open_id", "user_id", "union_id"):
                if isinstance(nested.get(key), str):
                    return nested[key]
        if isinstance(nested, str):
            return nested
        if isinstance(sender.get("open_id"), str):
            return sender["open_id"]
    return ""


def _extract_sender_type(raw: dict) -> str:
    value = raw.get("sender_type")
    if isinstance(value, str):
        return value
    sender = raw.get("sender")
    if not isinstance(sender, dict):
        event = raw.get("event")
        if isinstance(event, dict):
            sender = event.get("sender")
    if isinstance(sender, dict) and isinstance(sender.get("sender_type"), str):
        return sender["sender_type"]
    return ""


def _extract_text(raw: dict, message: dict) -> str:
    content = raw.get("content")
    if content is None:
        content = message.get("content")
    if isinstance(content, dict):
        text = content.get("text")
        return text if isinstance(text, str) else ""
    if not isinstance(content, str):
        return ""
    # lark-cli flattens text/post to plain text.  If a raw V2 payload arrives,
    # content is JSON such as {"text":"hello"}; decode that form best-effort.
    if content.startswith("{"):
        try:
            decoded = json.loads(content)
        except json.JSONDecodeError:
            return content
        if isinstance(decoded, dict) and isinstance(decoded.get("text"), str):
            return decoded["text"]
        if isinstance(decoded, dict) and isinstance(decoded.get("content"), list):
            chunks: List[str] = []
            for element in decoded["content"]:
                if isinstance(element, dict):
                    for block in element.get("text", []) if isinstance(element.get("text"), list) else []:
                        if isinstance(block, dict) and isinstance(block.get("text"), str):
                            chunks.append(block["text"])
            if chunks:
                return "".join(chunks)
    return content


def parse_event(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    nested = raw.get("event") if isinstance(raw.get("event"), dict) else {}
    message = raw.get("message")
    if not isinstance(message, dict):
        message = nested.get("message") if isinstance(nested.get("message"), dict) else {}

    event_type = raw.get("type") or nested.get("type")
    if isinstance(event_type, str) and event_type and event_type != "im.message.receive_v1":
        return None

    chat_id = raw.get("chat_id") or message.get("chat_id") or nested.get("chat_id") or ""
    chat_type = raw.get("chat_type") or message.get("chat_type") or nested.get("chat_type") or ""
    message_id = (
        raw.get("message_id")
        or message.get("message_id")
        or nested.get("message_id")
        or raw.get("id")
        or ""
    )
    message_type = raw.get("message_type") or message.get("message_type") or ""
    content = _extract_text(raw, message)
    reply_to = (
        raw.get("reply_to")
        or raw.get("parent_id")
        or message.get("parent_id")
        or nested.get("parent_id")
        or ""
    )
    root_id = raw.get("root_id") or message.get("root_id") or nested.get("root_id") or ""
    create_time = (
        raw.get("create_time")
        or raw.get("timestamp")
        or message.get("create_time")
        or nested.get("create_time")
        or 0
    )
    mentions = raw.get("mentions") or message.get("mentions") or []

    return {
        "event_type": event_type or "im.message.receive_v1",
        "event_id": str(raw.get("event_id") or nested.get("event_id") or ""),
        "message_id": str(message_id),
        "chat_id": str(chat_id),
        "chat_type": str(chat_type),
        "message_type": str(message_type),
        "content": content,
        "sender_id": str(_extract_sender_id(raw)),
        "sender_type": str(_extract_sender_type(raw)),
        "reply_to": str(reply_to),
        "root_id": str(root_id),
        "create_time_ms": _to_ms(create_time),
        "mentions": mentions if isinstance(mentions, list) else [],
    }


# ---------------------------------------------------------------------------
# Daemon
# ---------------------------------------------------------------------------


class RemoteDaemon:
    def __init__(
        self,
        config: Dict[str, Any],
        *,
        dry_run: bool = False,
        replay: bool = False,
        dedupe: bool = True,
    ) -> None:
        self.config = config
        self.dry_run = dry_run
        self.replay = replay
        self.dedupe_enabled = dedupe
        self.paths = home_paths(config)
        self.started_ms = int(time.time() * 1000)
        self.stop_requested = False
        self.proc: Optional[subprocess.Popen] = None
        self._lock = None
        self._state_written = False
        self._seen: List[str] = []
        self.last_event_at = 0
        self.last_action = ""
        self.last_error = ""
        self.last_message_id = ""
        self._load_seen()
        self.allowed = set(
            str(item) for item in (config.get("remote", {}).get("allowed_open_ids") or [])
        )

    # -- state -----------------------------------------------------------

    def _seen_path(self) -> Path:
        return self.paths["seen_state"]

    def _load_seen(self) -> None:
        data = read_json(self._seen_path(), [])
        if isinstance(data, list):
            self._seen = [str(item) for item in data if isinstance(item, str)][-500:]

    def _mark_seen(self, message_id: str) -> bool:
        if not self.dedupe_enabled or not message_id:
            return True
        if message_id in self._seen:
            return False
        self._seen.append(message_id)
        self._seen = self._seen[-500:]
        if not self.replay:
            save_json_atomic(self._seen_path(), self._seen)
        return True

    def _write_state(self) -> None:
        save_json_atomic(
            self.paths["remote_state"],
            {
                "pid": os.getpid(),
                "startedAt": self.started_ms,
                "mode": "replay" if self.replay else "daemon",
                "dryRun": self.dry_run,
                "lastEventAt": self.last_event_at,
                "lastMessageId": self.last_message_id,
                "lastAction": self.last_action,
                "lastError": self.last_error,
            },
        )

    def _update(self, *, action: str = "", error: str = "", message_id: str = "") -> None:
        self.last_event_at = int(time.time() * 1000)
        self.last_action = action
        self.last_error = error
        self.last_message_id = message_id
        if not self.replay:
            try:
                self._write_state()
            except OSError as exc:
                log(f"写状态失败：{exc}")

    # -- external actions -----------------------------------------------

    def reply(self, message_id: str, chat_id: str, text: str) -> bool:
        if self.dry_run:
            log(f"[dry-run] reply {message_id}: {text.splitlines()[0] if text else ''}")
            return True
        try:
            send_text(self.config, text, reply_to=message_id)
            return True
        except (BridgeError, LarkError) as error:
            log(f"回复消息失败，尝试直接发送到会话：{error}")
        if chat_id:
            try:
                send_text(self.config, text, chat_id=chat_id)
                return True
            except (BridgeError, LarkError) as error:
                log(f"直接发送也失败：{error}")
        return False

    def _inject(self, session: dict, text: str) -> None:
        if self.dry_run:
            log(f"[dry-run] inject {short_session(session['sessionId'])}: {text[:120]}")
            return
        inject(session, text, submit=True)

    def _titles(self) -> Dict[str, str]:
        return session_titles(self.config)

    def _title(self, session_id: str) -> str:
        return self._titles().get(session_id) or "未命名会话"

    def _current_target(self, sessions: List[dict]) -> Optional[dict]:
        if not sessions:
            return None
        try:
            return choose_session(self.config, sessions)
        except BridgeError:
            return None

    # -- event handling --------------------------------------------------

    def handle_event(self, raw: Any) -> str:
        event = parse_event(raw)
        if event is None:
            return "ignored_event"

        sender_id = event["sender_id"]
        sender_type = event["sender_type"]
        if sender_type == "bot":
            return "ignored_bot"
        if sender_type and sender_type not in {"user"}:
            return "ignored_sender_type"
        if not sender_id:
            return "ignored_no_sender"
        if sender_id not in self.allowed:
            log(f"拒绝非允许发送者 sender={sender_id} chat={event['chat_id']}")
            return "ignored_sender"
        if event["chat_type"] != "p2p":
            return "ignored_group"
        if event["message_type"] not in {"text", "post"}:
            return "ignored_message_type"

        message_id = event["message_id"]
        if not message_id:
            return "ignored_no_message_id"

        if not self.replay and event["create_time_ms"]:
            if event["create_time_ms"] < self.started_ms - 5000:
                return "ignored_old"
        if not self._mark_seen(message_id):
            return "ignored_duplicate"

        text = event["content"].strip()
        if not text:
            return "ignored_empty"
        literal_bang = text.startswith("!!")
        if literal_bang:
            text = text[1:]

        # Do not log full message text; keep a small preview.
        preview = text.replace("\n", " ⏎ ")[:120]
        log(
            "event "
            f"message={message_id} sender={sender_id} chat={event['chat_id']} "
            f"preview={preview!r}"
        )

        if text.startswith("!") and not literal_bang:
            action = self.handle_command(text, event)
            self._update(action=action, message_id=message_id)
            return action

        max_chars = int(self.config.get("remote", {}).get("max_text_chars") or 4000)
        if len(text) > max_chars:
            self.reply(message_id, event["chat_id"], f"❌ 文本太长（{len(text)} > {max_chars} 字符）。")
            self._update(action="rejected_too_long", message_id=message_id)
            return "rejected_too_long"

        sessions = list_live_sessions(self.config)
        mapped_session_id = ""
        mapping_key = ""
        for candidate in (event["reply_to"], event["root_id"]):
            if candidate:
                mapped_session_id = lookup_notification_session(self.config, candidate)
                if mapped_session_id:
                    mapping_key = candidate
                    break

        target: Optional[dict] = None
        if mapped_session_id:
            try:
                target = choose_session(self.config, sessions, explicit=mapped_session_id)
                if not self.dry_run:
                    write_target_state(self.config, target["sessionId"], by=f"reply:{mapping_key}")
            except BridgeError as error:
                log(f"通知映射的会话不可用：{mapped_session_id}: {error}")
                self.reply(
                    message_id,
                    event["chat_id"],
                    "❌ 这条通知对应的 DSH 会话已结束。\n发送 !sessions 查看在线会话并用 !use 切换目标。",
                )
                self._update(action="mapped_session_dead", message_id=message_id)
                return "mapped_session_dead"
        else:
            try:
                target = choose_session(self.config, sessions)
            except BridgeError as error:
                log(f"没有可用目标：{error}")
                self.reply(
                    message_id,
                    event["chat_id"],
                    "❌ 当前没有可用的在线 DSH 会话。\n请先打开 DSH 终端并进入对话页，然后发送 !sessions 确认。",
                )
                self._update(action="no_target", message_id=message_id)
                return "no_target"

        try:
            self._inject(target, text)
        except BridgeError as error:
            log(f"注入失败：{error}")
            self.reply(
                message_id,
                event["chat_id"],
                f"❌ 发送到 DSH 失败：{error}\n会话可能已退出，或用 !sessions 重新选择。",
            )
            self._update(action="inject_failed", error=str(error), message_id=message_id)
            return "inject_failed"

        title = self._title(target["sessionId"])
        ack = (
            f"📨 已发送到「{title}」\n"
            f"会话 {short_session(target['sessionId'])} · {target['cwd']}\n"
            "完成后会收到通知。"
        )
        self.reply(message_id, event["chat_id"], ack)
        self._update(action="injected", message_id=message_id)
        return "injected"

    def handle_command(self, text: str, event: dict) -> str:
        message_id = event["message_id"]
        chat_id = event["chat_id"]
        parts = text.split()
        command = parts[0].lower()
        rest = text[len(parts[0]):].strip()
        log(f"command {command}")

        if command in {"!help", "!帮助", "!h"}:
            self.reply(message_id, chat_id, HELP_TEXT)
            return "help"

        if command in {"!ping", "!在吗"}:
            sessions = list_live_sessions(self.config)
            target = self._current_target(sessions)
            if target:
                self.reply(
                    message_id,
                    chat_id,
                    f"pong · target 「{self._title(target['sessionId'])}」 "
                    f"({short_session(target['sessionId'])}) · {len(sessions)} 个在线会话",
                )
            else:
                self.reply(message_id, chat_id, f"pong · 当前没有在线会话（{len(sessions)}）")
            return "ping"

        if command in {"!status", "!状态"}:
            self.reply(message_id, chat_id, self._status_text())
            return "status"

        if command in {"!sessions", "!会话"}:
            self.reply(message_id, chat_id, self._sessions_text())
            return "sessions"

        if command in {"!use", "!切换"}:
            self.reply(message_id, chat_id, self._use_text(rest))
            return "use"

        if command in {"!off", "!停止"}:
            self.reply(
                message_id,
                chat_id,
                "👋 远程桥接已停止。\n在终端里重新启动：python3 scripts/remote_control.py --daemon",
            )
            self.stop_requested = True
            return "stop"

        self.reply(
            message_id,
            chat_id,
            "未知桥接命令。发送 !help 查看；要发普通文本请不要以 ! 开头。",
        )
        return "unknown_command"

    # -- command texts ---------------------------------------------------

    def _sessions_text(self) -> str:
        sessions = list_live_sessions(self.config)
        titles = self._titles()
        target = self._current_target(sessions)
        if not sessions:
            return "没有在线 DSH TUI 会话。请先在终端打开 DSH 并进入对话页。"
        lines = [f"🖥️ 在线 DSH 会话（{len(sessions)}）"]
        for index, item in enumerate(sessions, 1):
            marker = "●" if target and target["sessionId"] == item["sessionId"] else "○"
            title = titles.get(item["sessionId"]) or "未命名会话"
            lines.append(
                f"{index}. {marker} {title} [{short_session(item['sessionId'])}]\n"
                f"   {item['cwd']} · {iso_local(item['startedAt'])}"
            )
        lines.append("只有停在对话页的会话能接收远程指令；!use <编号|ID前缀> 切换，!use default 恢复默认。")
        return "\n".join(lines)

    def _status_text(self) -> str:
        sessions = list_live_sessions(self.config)
        target = self._current_target(sessions)
        state = read_target_state(self.config)
        lines = ["🛰️ 远程桥接状态"]
        if good_pid := remote_daemon_pid(self.config):
            running = is_remote_running(self.config)
            lines.append(f"守护进程：{'运行中' if running else '未运行'}（pid {good_pid}）")
        else:
            lines.append("守护进程：未运行")
        lines.append(f"配置：{self.config.get('_config_path', '')}")
        lines.append(f"启动时间：{iso_local(self.started_ms)}")
        if target:
            lines.append(
                f"当前目标：「{self._title(target['sessionId'])}」 "
                f"[{short_session(target['sessionId'])}] @ {target['cwd']}"
            )
        else:
            lines.append("当前目标：无在线会话")
        if isinstance(state, dict) and state.get("sessionId"):
            lines.append(f"会话切换：{short_session(str(state['sessionId']))}（{state.get('setBy', '?')}）")
        lines.append(f"在线会话：{len(sessions)}")
        notify = self.config.get("notify", {})
        lines.append(
            f"完成通知：{'开' if notify.get('enabled', True) else '关'} · 阈值 {notify.get('min_seconds', 0)}s"
        )
        if self.last_event_at:
            lines.append(f"最近事件：{iso_local(self.last_event_at)} · {self.last_action}")
        if self.last_error:
            lines.append(f"最近错误：{self.last_error}")
        return "\n".join(lines)

    def _use_text(self, rest: str) -> str:
        sessions = list_live_sessions(self.config)
        if not sessions:
            return "没有在线 DSH TUI 会话。"
        if not rest:
            return "用法：!use <编号|会话ID前缀|default>\n" + self._sessions_text()
        value = rest.strip()
        if value.lower() in {"default", "auto", "默认"}:
            clear_target_state(self.config)
            target = self._current_target(sessions)
            if target:
                return (
                    f"已恢复默认目标：「{self._title(target['sessionId'])}」 "
                    f"[{short_session(target['sessionId'])}]"
                )
            return "已恢复默认目标，但当前没有在线会话。"
        if value.isdigit():
            index = int(value)
            if index < 1 or index > len(sessions):
                return f"编号 {index} 超出范围（1-{len(sessions)}）。"
            target = sessions[index - 1]
        else:
            try:
                target = choose_session(self.config, sessions, explicit=value)
            except BridgeError as error:
                return f"切换失败：{error}\n用 !sessions 查看编号或会话 ID。"
        write_target_state(self.config, target["sessionId"], by=f"use:{value}")
        return (
            f"✅ 已切换到「{self._title(target['sessionId'])}」 "
            f"[{short_session(target['sessionId'])}] @ {target['cwd']}"
        )

    # -- runtime ---------------------------------------------------------

    def _install_signals(self) -> None:
        def handler(signum, frame):  # noqa: ARG001
            log(f"收到信号 {signum}，停止")
            self.stop_requested = True
            self._terminate_consumer()

        signal.signal(signal.SIGTERM, handler)
        signal.signal(signal.SIGINT, handler)

    def _prepare(self) -> None:
        if not self.allowed:
            raise BridgeError(
                "remote.allowed_open_ids 为空，拒绝启动（请用 setup.py 或手动填写允许的用户 open_id）"
            )
        if not self.replay:
            from bridge_common import find_binary

            find_binary(str(self.config.get("paths", {}).get("lark_cli") or "lark-cli"))
        self._lock = acquire_daemon_lock(self.config)
        self._write_state()
        self._state_written = True
        self._install_signals()

    def _terminate_consumer(self, proc: Optional[subprocess.Popen] = None, grace: float = 4.0) -> None:
        proc = proc or self.proc
        if proc is None:
            return
        if proc.poll() is not None:
            return
        try:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGTERM)
            else:
                proc.terminate()
        except ProcessLookupError:
            return
        except OSError:
            try:
                proc.terminate()
            except OSError:
                return
        try:
            proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            try:
                if os.name == "posix":
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass

    def _open_consumer(self) -> subprocess.Popen:
        binary = str(self.config.get("paths", {}).get("lark_cli") or "lark-cli")
        from bridge_common import find_binary

        binary = find_binary(binary)
        command = [
            binary,
            "event",
            "consume",
            "im.message.receive_v1",
            "--as",
            "bot",
            "--max-events",
            "0",
        ]
        self.paths["remote_err"].parent.mkdir(parents=True, exist_ok=True)
        stderr_handle = open(self.paths["remote_err"], "a", encoding="utf-8")
        try:
            proc = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=stderr_handle,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                start_new_session=True,
            )
        finally:
            stderr_handle.close()
        log(f"event consumer started pid={proc.pid}")
        return proc

    def _consume_forever(self) -> None:
        backoff = 2
        while not self.stop_requested:
            started = time.time()
            try:
                self.proc = self._open_consumer()
            except Exception as error:  # noqa: BLE001
                self.last_error = f"启动 event consume 失败：{error}"
                log(self.last_error)
                self._write_state_safe()
                if self._sleep_until_stop(backoff):
                    break
                backoff = min(30, backoff * 2)
                continue

            proc = self.proc
            assert proc.stdout is not None
            try:
                for line in proc.stdout:
                    if self.stop_requested:
                        break
                    line = line.strip()
                    if not line:
                        continue
                    if not line.startswith("{"):
                        log(f"event stdout 非 JSON：{line[:200]}")
                        continue
                    try:
                        payload = json.loads(line)
                    except json.JSONDecodeError:
                        log(f"event JSON 解析失败：{line[:200]}")
                        continue
                    if isinstance(payload, dict) and payload.get("ok") is False and "message_id" not in payload:
                        self.last_error = f"event consume 错误：{payload.get('error') or payload}"
                        log(self.last_error)
                        self._write_state_safe()
                        continue
                    try:
                        action = self.handle_event(payload)
                        log(f"handled action={action}")
                    except Exception as error:  # noqa: BLE001
                        self.last_error = f"处理事件失败：{error}"
                        log(self.last_error)
                        self._write_state_safe()
                    if self.stop_requested:
                        self._terminate_consumer(proc)
                        break
            finally:
                self._terminate_consumer(proc)
                code = proc.returncode
                self.proc = None
                log(f"event consumer exited code={code}")
                if time.time() - started > 60:
                    backoff = 2
                if self.stop_requested:
                    break
                if self._sleep_until_stop(backoff):
                    break
                backoff = min(30, backoff * 2)

    def _write_state_safe(self) -> None:
        if self.replay:
            return
        try:
            self._write_state()
        except OSError as error:
            log(f"写状态失败：{error}")

    def _sleep_until_stop(self, seconds: float) -> bool:
        deadline = time.time() + seconds
        while time.time() < deadline:
            if self.stop_requested:
                return True
            time.sleep(0.2)
        return self.stop_requested

    def _cleanup(self) -> None:
        self._terminate_consumer()
        if self._state_written:
            try:
                self.paths["remote_state"].unlink()
            except OSError:
                pass
            self._state_written = False
        if self._lock is not None:
            try:
                self._lock.close()
            except OSError:
                pass
            self._lock = None
        log("stopped")

    def run_foreground(self, ready_fd: Optional[int] = None) -> None:
        try:
            self._prepare()
            if ready_fd is not None:
                try:
                    os.write(ready_fd, f"OK {os.getpid()}\n".encode("utf-8"))
                finally:
                    try:
                        os.close(ready_fd)
                    except OSError:
                        pass
                ready_fd = None
            self._consume_forever()
        finally:
            self._cleanup()

    def run_replay(self, source: str) -> int:
        if not self.replay:
            self.replay = True
        if not self.dry_run:
            # Avoid clobbering a live daemon's target/seen state.
            if daemon_lock_held(self.config):
                raise BridgeError("远程桥接守护进程正在运行；请先 --stop，或加 --dry-run")
            self._lock = acquire_daemon_lock(self.config)
        count = 0
        actions: List[str] = []
        handle = None
        try:
            handle = sys.stdin if source == "-" else open(source, "r", encoding="utf-8")
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                try:
                    raw = json.loads(line)
                except json.JSONDecodeError:
                    log(f"跳过非 JSON 行：{line[:160]}")
                    continue
                count += 1
                try:
                    action = self.handle_event(raw)
                except Exception as error:  # noqa: BLE001
                    action = f"error:{error}"
                    log(f"replay 处理失败：{error}")
                actions.append(action)
                print(f"{count}: {action}")
                if self.stop_requested:
                    break
        finally:
            if handle is not None and handle is not sys.stdin:
                handle.close()
            if self._lock is not None:
                try:
                    self._lock.close()
                except OSError:
                    pass
                self._lock = None
        return 0 if actions else 1


# ---------------------------------------------------------------------------
# Lifecycle commands
# ---------------------------------------------------------------------------


def _validate_for_daemon(config: Dict[str, Any]) -> None:
    allowed = config.get("remote", {}).get("allowed_open_ids") or []
    if not allowed:
        raise BridgeError("remote.allowed_open_ids 为空，拒绝启动远程控制")
    from bridge_common import find_binary

    find_binary(str(config.get("paths", {}).get("lark_cli") or "lark-cli"))


def _ensure_daemon(config: Dict[str, Any]) -> int:
    if is_remote_running(config):
        pid = remote_daemon_pid(config)
        print(f"remote_control: 已在运行 pid={pid}")
        return 0
    return _daemonize(config, dry_run=False, dedupe=True)


def _daemonize(config: Dict[str, Any], dry_run: bool, dedupe: bool) -> int:
    _validate_for_daemon(config)
    if os.name != "posix":
        raise BridgeError("--daemon 需要 POSIX（macOS/Linux）；Windows 请前台运行")
    read_fd, write_fd = os.pipe()
    pid = os.fork()
    if pid > 0:
        os.close(write_fd)
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass
        try:
            data = os.read(read_fd, 4096).decode("utf-8", "replace").strip()
        finally:
            os.close(read_fd)
        if data.startswith("OK"):
            print(data)
            return 0
        print(f"remote_control: 启动失败：{data or '子进程未返回状态'}", file=sys.stderr)
        return 1

    # First child: detach and fork the real daemon.
    os.close(read_fd)
    try:
        os.setsid()
    except OSError:
        pass
    if os.fork() > 0:
        os._exit(0)

    # Grandchild: this is the daemon.
    os.umask(0o077)
    log_path = home_paths(config)["remote_log"]
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        os.dup2(log_fd, 1)
        os.dup2(log_fd, 2)
        if log_fd > 2:
            os.close(log_fd)
    except OSError:
        pass
    try:
        daemon = RemoteDaemon(config, dry_run=dry_run, replay=False, dedupe=dedupe)
        daemon.run_foreground(ready_fd=write_fd)
        return 0
    except BaseException as error:  # noqa: BLE001
        try:
            os.write(write_fd, f"ERR {error}\n".encode("utf-8"))
        except OSError:
            pass
        log(f"daemon 启动失败：{error}")
        return 1
    finally:
        try:
            os.close(write_fd)
        except OSError:
            pass


def _status(config: Dict[str, Any]) -> int:
    pid = remote_daemon_pid(config)
    running = bool(pid) and pid_alive(pid) and daemon_lock_held(config)
    state = read_json(home_paths(config)["remote_state"], {})
    if not isinstance(state, dict):
        state = {}
    if running:
        print(f"remote_control: 运行中 pid={pid} 启动于 {iso_local(state.get('startedAt'))}")
        if state.get("lastEventAt"):
            print(f"  最近事件 {iso_local(int(state['lastEventAt']))} · {state.get('lastAction', '')}")
        if state.get("lastError"):
            print(f"  最近错误 {state.get('lastError')}")
    else:
        print("remote_control: 未运行")
        if state.get("lastError"):
            print(f"  最近错误 {state.get('lastError')}")
    print(f"  日志 {home_paths(config)['remote_log']}")
    try:
        sessions = list_live_sessions(config)
        target = choose_session(config, sessions) if sessions else None
    except BridgeError:
        target = None
        sessions = []
    if target:
        titles = session_titles(config)
        print(
            f"  目标 「{titles.get(target['sessionId']) or '未命名会话'}」 "
            f"[{short_session(target['sessionId'])}] @ {target['cwd']}"
        )
    else:
        print("  目标 无（没有在线 DSH 会话）")
    return 0 if running else 1


def _stop(config: Dict[str, Any]) -> int:
    pid = remote_daemon_pid(config)
    if not pid or not pid_alive(pid):
        print("remote_control: 未运行")
        with_path = home_paths(config)["remote_state"]
        try:
            with_path.unlink()
        except OSError:
            pass
        return 0
    if not daemon_lock_held(config):
        print(f"remote_control: pid {pid} 存在但锁未持有，认为已退出")
        try:
            home_paths(config)["remote_state"].unlink()
        except OSError:
            pass
        return 0
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        print("remote_control: 进程已退出")
        return 0
    except OSError as error:
        print(f"remote_control: 发送 SIGTERM 失败：{error}", file=sys.stderr)
        return 1
    deadline = time.time() + 10
    while time.time() < deadline:
        if not pid_alive(pid) or not daemon_lock_held(config):
            print(f"remote_control: 已停止 pid={pid}")
            try:
                home_paths(config)["remote_state"].unlink()
            except OSError:
                pass
            return 0
        time.sleep(0.2)
    print(f"remote_control: 已发送 SIGTERM，但 pid {pid} 仍在运行；请查看日志。", file=sys.stderr)
    return 1


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="飞书消息 -> DSH TUI 远程控制桥接")
    parser.add_argument("--config", help="桥接配置路径")
    parser.add_argument("--daemon", action="store_true", help="后台启动")
    parser.add_argument("--ensure-daemon", action="store_true", help="已在运行则跳过，否则后台启动")
    parser.add_argument("--status", action="store_true", help="查看状态")
    parser.add_argument("--stop", action="store_true", help="停止后台进程")
    parser.add_argument("--replay", metavar="FILE", help="回放 NDJSON 事件（测试用，- 表示 stdin）")
    parser.add_argument("--dry-run", action="store_true", help="只记录，不实际回复/注入")
    parser.add_argument("--no-dedupe", action="store_true", help="禁用 message_id 去重（测试用）")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    selected = sum(
        [
            bool(args.daemon),
            bool(args.ensure_daemon),
            bool(args.status),
            bool(args.stop),
            bool(args.replay),
        ]
    )
    if selected > 1:
        print(
            "remote_control: --daemon/--ensure-daemon/--status/--stop/--replay 只能选一个",
            file=sys.stderr,
        )
        return 2
    try:
        config = load_config(args.config)
        if args.status:
            return _status(config)
        if args.stop:
            return _stop(config)
        if args.replay:
            if args.daemon:
                print("remote_control: --replay 不能与 --daemon 同用", file=sys.stderr)
                return 2
            daemon = RemoteDaemon(
                config, dry_run=args.dry_run, replay=True, dedupe=not args.no_dedupe
            )
            return daemon.run_replay(args.replay)
        if args.ensure_daemon:
            return _ensure_daemon(config)
        if args.daemon:
            if args.dry_run:
                log("后台 dry-run 模式：仍会消费事件，但不回复、不注入")
            return _daemonize(config, dry_run=args.dry_run, dedupe=not args.no_dedupe)
        daemon = RemoteDaemon(
            config, dry_run=args.dry_run, replay=False, dedupe=not args.no_dedupe
        )
        daemon.run_foreground()
        return 0
    except BridgeError as error:
        print(f"remote_control: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
