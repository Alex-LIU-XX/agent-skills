#!/usr/bin/env python3
"""Offline self-test for lark-terminal-bridge.

Run:  python3 scripts/selftest.py
No network, no lark-cli calls, no live DSH sessions are touched.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bootstrap  # noqa: E402
import bridge_common as common  # noqa: E402
import inject_prompt  # noqa: E402
import lark_notify  # noqa: E402
import remote_control  # noqa: E402
import setup  # noqa: E402


class FakeCompleted:
    def __init__(self, stdout: str):
        self.stdout = stdout
        self.stderr = ""
        self.returncode = 0


def make_env(root: Path) -> Any:
    home = root / "bridge"
    home.mkdir(parents=True)
    tui = root / "tui"
    (tui / "inject").mkdir(parents=True)
    raw = {
        "version": 1,
        "owner": {"open_id": "ou_owner", "name": "Owner"},
        "notify": {
            "enabled": True,
            "min_seconds": 0,
            "max_chars": 200,
            "title": "DSH 工作完成",
            "chat_id": "",
        },
        "remote": {
            "allowed_open_ids": ["ou_owner"],
            "target_session": "",
            "target_cwd": "",
            "max_text_chars": 4000,
            "reply_to_notification": True,
        },
        "paths": {
            "lark_cli": "/bin/true",
            "dsh_tui": "/bin/true",
            "tui_data_dir": str(tui),
        },
        "hook": {"timeout_sec": 10},
        "setup": {"profile": "dsh-tui", "skill_dir": "", "installed_at": ""},
    }
    (home / "config.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return common.load_config(home / "config.json")


def test_format_duration() -> None:
    assert common.format_duration(0) == "0 秒"
    assert common.format_duration(59) == "59 秒"
    assert common.format_duration(60) == "1 分"
    assert common.format_duration(75) == "1 分 15 秒"
    assert common.format_duration(3600) == "1 小时"
    assert common.format_duration(3661) == "1 小时 1 分"


def test_strip_status() -> None:
    assert lark_notify.strip_leading_status("⏵ 状态\n\n最终回答") == "最终回答"
    assert lark_notify.strip_leading_status("⏵ 只有状态") == "⏵ 只有状态"
    assert lark_notify.strip_leading_status("普通回答") == "普通回答"
    assert (
        lark_notify.strip_leading_status("⏵ 一\n⏵ 二\n\n结果")
        == "结果"
    )


def test_summarize_session() -> None:
    payload = {
        "schemaVersion": 1,
        "type": "result",
        "ok": True,
        "data": {
            "session": {"id": "sid-1", "cwd": "/tmp/project"},
            "events": [
                {
                    "type": "permission/preset",
                    "time": 1_699_999_999_000,
                    "data": {"preset": "workspace-write"},
                },
                {
                    "type": "user/message",
                    "time": 1_700_000_000_000,
                    "data": {
                        "source": {"kind": "user"},
                        "content": [{"type": "text", "text": "帮我修个 bug"}],
                    },
                },
                {
                    "type": "session/title",
                    "time": 1_700_000_000_100,
                    "data": {"title": "修复 bug"},
                },
                {"type": "turn/start", "time": 1_700_000_000_000, "data": {"turn": 1}},
                {
                    "type": "assistant/message",
                    "time": 1_700_000_001_000,
                    "data": {
                        "turn": 1,
                        "step": 1,
                        "message": {
                            "role": "assistant",
                            "content": [
                                {"type": "reasoning", "text": "思考"},
                                {"type": "text", "text": "⏵ 正在修\n\n已经修复并验证。"},
                            ],
                        },
                    },
                },
                {
                    "type": "tool/call",
                    "time": 1_700_000_002_000,
                    "data": {"turn": 1, "name": "bash"},
                },
                {
                    "type": "tool/call",
                    "time": 1_700_000_003_000,
                    "data": {"turn": 1, "name": "read"},
                },
            ],
        },
    }
    with mock.patch.object(
        lark_notify, "run_command", return_value=FakeCompleted(json.dumps(payload))
    ), mock.patch.object(lark_notify.time, "time", return_value=1_700_000_010_000 / 1000):
        info = lark_notify.summarize_session(
            _placeholder_config(), "sid-1", "/tmp/project"
        )
    assert info["title"] == "修复 bug", info
    assert info["cwd"] == "/tmp/project"
    assert info["tool_calls"] == 2
    assert info["last_assistant_text"] == "已经修复并验证。", info["last_assistant_text"]
    assert abs(info["duration"] - 10.0) < 0.01
    assert info["permission"] == "workspace-write"


def _placeholder_config() -> Dict[str, Any]:
    return {
        "_home": "/tmp",
        "_config_path": "/tmp/config.json",
        "paths": {"dsh_tui": "/bin/true"},
    }


def test_build_message() -> None:
    config = {
        "_home": "/tmp",
        "notify": {"max_chars": 20, "title": "DSH 工作完成"},
        "remote": {"reply_to_notification": True},
    }
    info = {
        "session_id": "abcdefgh-1234",
        "title": "一个测试会话",
        "cwd": "/tmp/project",
        "duration": 75,
        "tool_calls": 3,
        "last_assistant_text": "这是一段很长很长的最终回答，需要被截断，还要再长一些才够。",
        "permission": "danger-full-access",
    }
    text = lark_notify.build_message(info, config, remote_running=True)
    assert "✅ DSH 工作完成" in text
    assert "一个测试会话" in text
    assert "耗时 1 分 15 秒" in text
    assert "工具调用 3 次" in text
    assert "权限 danger-full-access" in text
    assert "已截断" in text
    assert "直接回复本条消息" in text
    no_hint = lark_notify.build_message(info, config, remote_running=False)
    assert "直接回复本条消息" not in no_hint


def test_parse_event() -> None:
    flat = {
        "type": "im.message.receive_v1",
        "message_id": "om_1",
        "chat_id": "oc_1",
        "chat_type": "p2p",
        "sender_id": "ou_1",
        "sender_type": "user",
        "message_type": "text",
        "content": "hello",
        "create_time": "1700000000000",
        "reply_to": "om_parent",
    }
    ev = remote_control.parse_event(flat)
    assert ev and ev["sender_id"] == "ou_1" and ev["content"] == "hello"
    assert ev["create_time_ms"] == 1_700_000_000_000
    assert ev["reply_to"] == "om_parent"

    nested = {
        "type": "im.message.receive_v1",
        "event": {
            "sender": {"sender_id": {"open_id": "ou_2"}, "sender_type": "user"},
            "message": {
                "message_id": "om_2",
                "chat_id": "oc_2",
                "chat_type": "p2p",
                "message_type": "text",
                "content": json.dumps({"text": "你好"}),
                "create_time": "1700000000000",
            },
        },
    }
    ev2 = remote_control.parse_event(nested)
    assert ev2 and ev2["sender_id"] == "ou_2" and ev2["content"] == "你好"
    assert remote_control.parse_event({"type": "other.event"}) is None


def test_inject_socket() -> None:
    if not hasattr(socket, "AF_UNIX"):
        return
    root = Path(tempfile.mkdtemp(prefix="lb-sock-", dir="/tmp"))
    path = root / "t.sock"
    received: List[bytes] = []
    ready = threading.Event()

    def server() -> None:
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(path))
        srv.listen(2)
        ready.set()
        for _ in range(2):
            conn, _addr = srv.accept()
            chunks: List[bytes] = []
            try:
                while True:
                    data = conn.recv(4096)
                    if not data:
                        break
                    chunks.append(data)
            finally:
                conn.close()
            received.append(b"".join(chunks))
        srv.close()

    thread = threading.Thread(target=server, daemon=True)
    thread.start()
    assert ready.wait(2), "socket server did not start"
    try:
        inject_prompt.inject({"socketPath": str(path)}, "hello")
        inject_prompt.inject({"socketPath": str(path)}, "append only", submit=False)
        thread.join(timeout=3)
        assert len(received) == 2
        lines_first = [json.loads(line) for line in received[0].decode().splitlines()]
        assert lines_first[0]["type"] == "prompt.append"
        assert lines_first[0]["text"] == "hello"
        assert lines_first[1] == {"type": "command.execute", "command": "prompt.submit"}
        lines_second = [json.loads(line) for line in received[1].decode().splitlines()]
        assert len(lines_second) == 1 and lines_second[0]["type"] == "prompt.append"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_choose_session() -> None:
    root = Path(tempfile.mkdtemp(prefix="lb-choose-", dir="/tmp"))
    try:
        config = make_env(root)
        sessions = [
            {
                "sessionId": "aaaa1111-0000",
                "cwd": "/tmp/projA",
                "startedAt": 100,
                "pid": 1,
                "socketPath": "/tmp/a.sock",
            },
            {
                "sessionId": "bbbb2222-0000",
                "cwd": "/tmp/projB",
                "startedAt": 200,
                "pid": 2,
                "socketPath": "/tmp/b.sock",
            },
        ]
        assert inject_prompt.choose_session(config, sessions)["sessionId"].startswith("bbbb")
        config["remote"]["target_cwd"] = "/tmp/projA"
        assert inject_prompt.choose_session(config, sessions)["sessionId"].startswith("aaaa")
        config["remote"]["target_cwd"] = ""
        assert (
            inject_prompt.choose_session(config, sessions, explicit="bbbb")["sessionId"].startswith(
                "bbbb"
            )
        )
        common.write_target_state(config, "aaaa1111-0000", by="test")
        assert inject_prompt.choose_session(config, sessions)["sessionId"].startswith("aaaa")
        common.clear_target_state(config)
        config["remote"]["target_cwd"] = "/tmp/does-not-exist"
        try:
            inject_prompt.choose_session(config, sessions)
        except common.BridgeError:
            pass
        else:
            raise AssertionError("missing cwd should raise")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_mapping_and_titles() -> None:
    root = Path(tempfile.mkdtemp(prefix="lb-map-", dir="/tmp"))
    try:
        config = make_env(root)
        tui = Path(config["paths"]["tui_data_dir"])
        index = {
            "version": 4,
            "entries": {
                "sidB": {"derived": {"title": "索引里的标题"}},
            },
        }
        (tui / "session-index.json").write_text(json.dumps(index), encoding="utf-8")
        common.record_notification_mapping(config, "om_1", "sidA", "标题 A")
        assert common.lookup_notification_session(config, "om_1") == "sidA"
        assert common.lookup_notification_session(config, "om_missing") == ""
        titles = common.session_titles(config)
        assert titles["sidA"] == "标题 A"
        assert titles["sidB"] == "索引里的标题"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _event(
    *,
    message_id: str = "om_test",
    content: str = "hello",
    sender: str = "ou_owner",
    sender_type: str = "user",
    chat_type: str = "p2p",
    create_time: int | None = None,
    **extra: Any,
) -> dict:
    return {
        "type": "im.message.receive_v1",
        "message_id": message_id,
        "chat_id": "oc_test",
        "chat_type": chat_type,
        "sender_id": sender,
        "sender_type": sender_type,
        "message_type": "text",
        "content": content,
        "create_time": str(create_time or int(time.time() * 1000)),
        "mentions": [],
        **extra,
    }


def test_daemon_filters() -> None:
    root = Path(tempfile.mkdtemp(prefix="lb-filter-", dir="/tmp"))
    try:
        config = make_env(root)
        daemon = remote_control.RemoteDaemon(config, dry_run=True)
        assert daemon.handle_event(_event(sender="ou_other")) == "ignored_sender"
        assert daemon.handle_event(_event(message_id="om_g", chat_type="group")) == "ignored_group"
        assert daemon.handle_event(_event(message_id="om_b", sender_type="bot")) == "ignored_bot"
        old = int(time.time() * 1000) - 600_000
        assert daemon.handle_event(_event(message_id="om_old", create_time=old)) == "ignored_old"
        first = daemon.handle_event(_event(message_id="om_dup", content="!help"))
        assert first == "help", first
        assert daemon.handle_event(_event(message_id="om_dup", content="!help")) == "ignored_duplicate"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_daemon_mapping_route() -> None:
    root = Path(tempfile.mkdtemp(prefix="lb-route-", dir="/tmp"))
    try:
        config = make_env(root)
        tui = Path(config["paths"]["tui_data_dir"])
        inject_dir = tui / "inject"
        inject_dir.mkdir(parents=True, exist_ok=True)
        sockets = [inject_dir / "a.sock", inject_dir / "b.sock"]
        for item in sockets:
            item.write_text("", encoding="utf-8")
        pid = os.getpid()
        servers = [
            {
                "pid": pid,
                "sessionId": "sidA",
                "cwd": "/tmp/a",
                "socketPath": str(sockets[0]),
                "startedAt": 100,
            },
            {
                "pid": pid,
                "sessionId": "sidB",
                "cwd": "/tmp/b",
                "socketPath": str(sockets[1]),
                "startedAt": 200,
            },
        ]
        (inject_dir / "servers.json").write_text(json.dumps(servers), encoding="utf-8")
        daemon = remote_control.RemoteDaemon(config, dry_run=True)
        captured: List[tuple] = []
        daemon._inject = lambda session, text: captured.append((session["sessionId"], text))  # type: ignore[method-assign]
        assert daemon.handle_event(_event(message_id="om_default")) == "injected"
        assert captured[-1] == ("sidB", "hello")
        assert daemon.handle_event(_event(message_id="om_bang", content="!!not-a-command")) == "injected"
        assert captured[-1][1] == "!not-a-command"
        common.record_notification_mapping(config, "om_notify", "sidA", "A")
        assert (
            daemon.handle_event(
                _event(message_id="om_reply", content="继续", reply_to="om_notify")
            )
            == "injected"
        )
        assert captured[-1][0] == "sidA"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_send_retry() -> None:
    root = Path(tempfile.mkdtemp(prefix="lb-retry-", dir="/tmp"))
    try:
        config = make_env(root)
        calls: List[str] = []

        def fake_send_text(*args: Any, **kwargs: Any) -> dict:
            calls.append(str(kwargs.get("idempotency_key")))
            if len(calls) < 2:
                raise common.LarkError("temporary")
            return {"ok": True, "data": {"message_id": "om_retry"}}

        with mock.patch.object(lark_notify, "send_text", side_effect=fake_send_text), mock.patch.object(
            lark_notify.time, "sleep", return_value=None
        ):
            message_id = lark_notify.send_notification(config, "hello", "key-1")
        assert message_id == "om_retry"
        assert calls == ["key-1", "key-1"]
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_hooks_autostart() -> None:
    root = Path(tempfile.mkdtemp(prefix="lb-hooks-", dir="/tmp"))
    try:
        config = make_env(root)
        config_path = Path(config["_config_path"])
        config["remote"]["autostart"] = False
        hooks_path = setup.write_hooks_json(config, config_path)
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
        assert "Stop" in data["hooks"] and "SessionStart" not in data["hooks"]
        config["remote"]["autostart"] = True
        hooks_path = setup.write_hooks_json(config, config_path)
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
        assert "SessionStart" in data["hooks"]
        session = data["hooks"]["SessionStart"][0]["hooks"][0]
        assert "--ensure-daemon" in session["command"]
        assert "|| true" in session["command"]
        assert "Stop" in data["hooks"]
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cleanup_does_not_clobber() -> None:
    root = Path(tempfile.mkdtemp(prefix="lb-clean-", dir="/tmp"))
    try:
        config = make_env(root)
        state = common.home_paths(config)["remote_state"]
        state.write_text('{"pid": 12345}', encoding="utf-8")
        daemon = remote_control.RemoteDaemon(config, dry_run=True)
        daemon._cleanup()
        assert state.exists(), "an unprepared daemon must not delete remote.json"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_bootstrap_helpers() -> None:
    root = Path(tempfile.mkdtemp(prefix="lb-boot-", dir="/tmp"))
    try:
        hooks = root / "hooks.json"
        hooks.write_text(json.dumps({"hooks": {"Stop": []}}), encoding="utf-8")
        assert bootstrap.hooks_status(hooks) == (True, True, False)
        hooks.write_text(json.dumps({"hooks": {"Stop": [], "SessionStart": []}}), encoding="utf-8")
        assert bootstrap.hooks_status(hooks) == (True, True, True)
        args = bootstrap.parse_args(["--workspace", "/tmp/project"])
        command = bootstrap.build_setup_command(args, "dsh-tui", auto_start=True)
        assert "--workspace" in command and "--auto-start-remote" in command
        args2 = bootstrap.parse_args(["--no-auto-start-remote"])
        command2 = bootstrap.build_setup_command(args2, "dsh-tui", auto_start=False)
        assert "--no-auto-start-remote" in command2
        assert common.DEFAULT_CONFIG["notify"]["min_seconds"] == 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_setup_block() -> None:
    block = setup.build_managed_block(Path("/tmp/a b/config.json"), Path("/tmp/a b/hooks.json"))
    assert "lark-terminal-bridge-hooks" in block
    assert "@deepseek-ai/dsh-hooks-claude-code" in block
    assert "@deepseek-ai/dsh-bash-local" in block
    assert "configPath:" in block
    existing = "head: []\n" + block + "tail: []\n"
    stripped = setup.strip_managed_block(existing)
    assert "lark-terminal-bridge" not in stripped
    assert "head: []" in stripped and "tail: []" in stripped
    assert setup.extract_managed_block(existing) == block.strip()
    command = setup.build_hook_command(Path("/tmp/a b/config.json"), Path("/tmp/a b/notify.log"))
    assert "--detach" in command and "--config" in command and "|| true" in command


TESTS = [
    test_format_duration,
    test_strip_status,
    test_summarize_session,
    test_build_message,
    test_parse_event,
    test_inject_socket,
    test_choose_session,
    test_mapping_and_titles,
    test_daemon_filters,
    test_daemon_mapping_route,
    test_send_retry,
    test_hooks_autostart,
    test_bootstrap_helpers,
    test_cleanup_does_not_clobber,
    test_setup_block,
]


def main() -> int:
    failures = 0
    for test in TESTS:
        try:
            test()
        except Exception as error:  # noqa: BLE001
            failures += 1
            print(f"FAIL {test.__name__}: {error}")
        else:
            print(f"ok   {test.__name__}")
    print(f"\n{len(TESTS) - failures}/{len(TESTS)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
