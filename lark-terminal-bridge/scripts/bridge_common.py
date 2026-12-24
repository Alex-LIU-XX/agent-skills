#!/usr/bin/env python3
"""Shared helpers for lark-terminal-bridge.

Only the Python standard library is used.  The module is imported by the
Stop-hook notifier, the DSH inject-socket client, the remote-control daemon and
the setup/doctor script, so it deliberately contains no side effects at import
time.
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional

VERSION = "0.1.0"

try:  # POSIX only; the TUI inject channel is a Unix socket anyway.
    import fcntl
except Exception:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]


class BridgeError(RuntimeError):
    """A user-facing error (missing config, lark-cli failure, ...)."""


class LarkError(BridgeError):
    """lark-cli returned a JSON error envelope."""

    def __init__(self, message: str, payload: Optional[dict] = None):
        super().__init__(message)
        self.payload = payload or {}


DEFAULT_CONFIG: Dict[str, Any] = {
    "version": 1,
    "owner": {"open_id": "", "name": ""},
    "notify": {
        "enabled": True,
        "min_seconds": 0,
        "max_chars": 800,
        "title": "DSH 工作完成",
        "chat_id": "",
    },
    "remote": {
        "allowed_open_ids": [],
        "target_session": "",
        "target_cwd": "",
        "max_text_chars": 4000,
        "autostart": False,
        "reply_to_notification": True,
    },
    "paths": {
        "lark_cli": "lark-cli",
        "dsh_tui": "dsh-tui",
        "tui_data_dir": "~/.dsh-tui",
    },
    "hook": {"timeout_sec": 10},
    "setup": {"profile": "dsh-tui", "skill_dir": "", "installed_at": ""},
}


# ---------------------------------------------------------------------------
# Paths and config
# ---------------------------------------------------------------------------


def default_bridge_home() -> Path:
    env = os.environ.get("LARK_BRIDGE_HOME")
    if env:
        return Path(os.path.expanduser(os.path.expandvars(env)))
    dsh_home = os.environ.get("DSH_HOME")
    base = Path(os.path.expanduser(dsh_home)) if dsh_home else Path.home() / ".dsh"
    return base / "lark-bridge"


def default_config_path() -> Path:
    return default_bridge_home() / "config.json"


def expand_path(value: str | os.PathLike[str]) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(str(value))))


def deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in base.items():
        out[key] = _copy_value(value)
    for key, value in override.items():
        if key in out and isinstance(out[key], dict) and isinstance(value, dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = _copy_value(value)
    return out


def _copy_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _copy_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_copy_value(v) for v in value]
    return value


def ensure_private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def load_config(path: Optional[str | os.PathLike[str]] = None) -> Dict[str, Any]:
    config_path = expand_path(path) if path else default_config_path()
    if not config_path.exists():
        raise BridgeError(
            f"找不到桥接配置 {config_path}；请先运行 scripts/setup.py"
        )
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise BridgeError(f"配置不是合法 JSON：{config_path}: {error}") from error
    if not isinstance(raw, dict):
        raise BridgeError(f"配置顶层必须是对象：{config_path}")
    config = deep_merge(DEFAULT_CONFIG, raw)
    config["_config_path"] = str(config_path.resolve())
    config["_home"] = str(config_path.parent.resolve())
    return config


def save_json_atomic(path: Path, data: Any, mode: int = 0o600) -> None:
    ensure_private_dir(path.parent)
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    tmp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    os.replace(tmp, path)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def home_paths(config: Dict[str, Any]) -> Dict[str, Path]:
    home = Path(config["_home"])
    state = ensure_private_dir(home / "state")
    logs = ensure_private_dir(home / "logs")
    return {
        "home": home,
        "state": state,
        "logs": logs,
        "notify_log": logs / "notify.log",
        "remote_log": logs / "remote.log",
        "remote_err": logs / "remote.err",
        "target_state": state / "target.json",
        "seen_state": state / "seen.json",
        "remote_state": state / "remote.json",
        "remote_lock": state / "remote.lock",
        "notifications": state / "notifications.jsonl",
    }


def tui_data_dir(config: Dict[str, Any]) -> Path:
    env = os.environ.get("DSH_TUI_DATA_DIR")
    raw = env or config.get("paths", {}).get("tui_data_dir") or "~/.dsh-tui"
    return expand_path(raw)


def session_titles(config: Dict[str, Any]) -> Dict[str, str]:
    """Return sessionId -> title from the TUI's session index, best effort."""
    index_path = tui_data_dir(config) / "session-index.json"
    try:
        data = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        return {}
    titles: Dict[str, str] = {}
    for session_id, entry in entries.items():
        if not isinstance(entry, dict):
            continue
        derived = entry.get("derived")
        if isinstance(derived, dict) and isinstance(derived.get("title"), str):
            title = derived["title"].strip()
            if title:
                titles[str(session_id)] = title
    # The TUI index can lag for a brand-new session. Completion notifications
    # write a small title cache; use it as a fallback.
    try:
        lines = (Path(config["_home"]) / "state" / "notifications.jsonl").read_text(
            encoding="utf-8"
        ).splitlines()
    except OSError:
        return titles
    for line in lines:
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(item, dict):
            continue
        sid = item.get("session_id")
        title = item.get("title")
        if isinstance(sid, str) and isinstance(title, str) and title.strip() and sid not in titles:
            titles[sid] = title.strip()
    return titles


# ---------------------------------------------------------------------------
# Process / lark-cli helpers
# ---------------------------------------------------------------------------


def run_command(
    args: Iterable[str],
    *,
    timeout: float = 30.0,
    input_text: Optional[str] = None,
    cwd: Optional[str] = None,
) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            list(args),
            input=input_text,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            cwd=cwd,
        )
    except FileNotFoundError as error:
        raise BridgeError(f"找不到可执行文件：{args[0] if not isinstance(args, str) else args}") from error
    except subprocess.TimeoutExpired as error:
        raise BridgeError(f"命令超时（{timeout:g}s）：{' '.join(list(args)[:2])}") from error


def find_binary(value: str) -> str:
    if not value:
        raise BridgeError("可执行文件路径为空")
    candidate = expand_path(value)
    if candidate.exists():
        return str(candidate)
    found = shutil.which(str(value))
    if found:
        return found
    raise BridgeError(f"找不到可执行文件 {value}；请检查 PATH 或重新运行 scripts/setup.py")


def _lark_error_message(payload: dict) -> str:
    error = payload.get("error")
    if isinstance(error, dict):
        message = error.get("message") or error.get("subtype") or error.get("type") or "lark-cli 返回错误"
        missing = error.get("missing_scopes")
        if missing:
            message = f"{message} (missing scopes: {', '.join(map(str, missing))})"
        return message
    return str(error or "lark-cli 返回错误，但未提供 error 字段")


def lark_cli(config: Dict[str, Any], args: List[str], *, timeout: float = 30.0) -> dict:
    binary = find_binary(str(config.get("paths", {}).get("lark_cli") or "lark-cli"))
    completed = run_command([binary, *args], timeout=timeout)
    text = (completed.stdout or "").strip()
    if not text:
        stderr = (completed.stderr or "").strip()
        raise BridgeError(
            f"lark-cli 无输出（exit={completed.returncode}）" + (f"：{stderr[:300]}" if stderr else "")
        )
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as error:
        raise BridgeError(
            f"lark-cli 输出不是 JSON（exit={completed.returncode}）：{text[:300]}"
        ) from error
    if not isinstance(payload, dict):
        raise BridgeError("lark-cli 输出顶层不是对象")
    if payload.get("ok") is False:
        raise LarkError(_lark_error_message(payload), payload)
    if completed.returncode != 0:
        raise BridgeError(f"lark-cli 失败（exit={completed.returncode}）：{text[:300]}")
    return payload


def auth_status(config: Dict[str, Any]) -> dict:
    return lark_cli(config, ["auth", "status"], timeout=25.0)


def send_text(
    config: Dict[str, Any],
    text: str,
    *,
    chat_id: Optional[str] = None,
    user_id: Optional[str] = None,
    reply_to: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    timeout: float = 25.0,
) -> dict:
    """Send or reply as the bot and return lark-cli's payload."""
    if not text:
        raise BridgeError("消息内容为空")
    args: List[str] = []
    if reply_to:
        args = ["im", "+messages-reply", "--as", "bot", "--message-id", reply_to, "--text", text]
    else:
        args = ["im", "+messages-send", "--as", "bot", "--text", text]
        if chat_id:
            args += ["--chat-id", chat_id]
        elif user_id:
            args += ["--user-id", user_id]
        else:
            raise BridgeError("发送消息需要 chat_id 或 user_id")
    if idempotency_key:
        args += ["--idempotency-key", idempotency_key]
    return lark_cli(config, args, timeout=timeout)


def result_message_id(payload: dict) -> str:
    data = payload.get("data")
    if isinstance(data, dict):
        for key in ("message_id", "id"):
            value = data.get(key)
            if isinstance(value, str) and value:
                return value
    for key in ("message_id", "id"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def result_chat_id(payload: dict) -> str:
    data = payload.get("data")
    if isinstance(data, dict):
        for key in ("chat_id", "open_chat_id"):
            value = data.get(key)
            if isinstance(value, str) and value:
                return value
    return ""


# ---------------------------------------------------------------------------
# DSH TUI discovery
# ---------------------------------------------------------------------------


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def list_live_sessions(config: Dict[str, Any]) -> List[dict]:
    """Live DSH-TUI sessions from ~/.dsh-tui/inject/servers.json."""
    servers_file = tui_data_dir(config) / "inject" / "servers.json"
    try:
        data = json.loads(servers_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    live: List[dict] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        pid = entry.get("pid")
        session_id = entry.get("sessionId")
        cwd = entry.get("cwd")
        socket_path = entry.get("socketPath")
        started_at = entry.get("startedAt")
        if not (
            isinstance(pid, int)
            and isinstance(session_id, str)
            and isinstance(cwd, str)
            and isinstance(socket_path, str)
            and isinstance(started_at, (int, float))
        ):
            continue
        if not pid_alive(pid):
            continue
        if not os.path.exists(socket_path):
            continue
        live.append(
            {
                "pid": pid,
                "sessionId": session_id,
                "cwd": cwd,
                "socketPath": socket_path,
                "startedAt": int(started_at),
            }
        )
    live.sort(key=lambda item: int(item["startedAt"]), reverse=True)
    return live


def normalize_cwd(value: str) -> str:
    try:
        return os.path.realpath(os.path.expanduser(value))
    except OSError:
        return value


def read_target_state(config: Dict[str, Any]) -> dict:
    data = read_json(home_paths(config)["target_state"], {})
    return data if isinstance(data, dict) else {}


def write_target_state(config: Dict[str, Any], session_id: str, *, by: str) -> None:
    save_json_atomic(
        home_paths(config)["target_state"],
        {
            "sessionId": session_id,
            "setBy": by,
            "updatedAt": int(time.time() * 1000),
        },
    )


def clear_target_state(config: Dict[str, Any]) -> None:
    with contextlib.suppress(OSError):
        home_paths(config)["target_state"].unlink()


# ---------------------------------------------------------------------------
# Notification <-> session routing (reply to a completion notice)
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def file_lock(path: Path) -> Iterator[None]:
    ensure_private_dir(path.parent)
    if fcntl is None:
        yield
        return
    handle = open(path, "a+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def record_notification_mapping(
    config: Dict[str, Any], message_id: str, session_id: str, title: str = ""
) -> None:
    if not message_id or not session_id:
        return
    if not config.get("remote", {}).get("reply_to_notification", True):
        return
    path = home_paths(config)["notifications"]
    lock = path.with_suffix(".lock")
    with file_lock(lock):
        lines: List[str] = []
        try:
            lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        except OSError:
            lines = []
        # Keep the map bounded; older notifications fall back to the current target.
        lines = lines[-199:]
        lines.append(
            json.dumps(
                {
                    "message_id": message_id,
                    "session_id": session_id,
                    "title": title,
                    "at": int(time.time() * 1000),
                },
                ensure_ascii=False,
            )
        )
        ensure_private_dir(path.parent)
        tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with contextlib.suppress(OSError):
            os.chmod(tmp, 0o600)
        os.replace(tmp, path)


def lookup_notification_session(config: Dict[str, Any], message_id: str) -> str:
    if not message_id:
        return ""
    path = home_paths(config)["notifications"]
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    for line in reversed(lines[-400:]):
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict) and item.get("message_id") == message_id:
            session_id = item.get("session_id")
            return session_id if isinstance(session_id, str) else ""
    return ""


# ---------------------------------------------------------------------------
# Remote daemon process state
# ---------------------------------------------------------------------------


def acquire_daemon_lock(config: Dict[str, Any]):
    if fcntl is None:
        return None
    path = home_paths(config)["remote_lock"]
    ensure_private_dir(path.parent)
    handle = open(path, "a+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        handle.close()
        raise BridgeError("远程桥接已经在运行（state/remote.lock 被占用）") from error
    return handle


def daemon_lock_held(config: Dict[str, Any]) -> bool:
    if fcntl is None:
        return remote_daemon_pid(config) > 0
    path = home_paths(config)["remote_lock"]
    try:
        handle = open(path, "a+", encoding="utf-8")
    except OSError:
        return False
    try:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        with contextlib.suppress(OSError):
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        return False
    finally:
        handle.close()


def remote_daemon_pid(config: Dict[str, Any]) -> int:
    data = read_json(home_paths(config)["remote_state"], {})
    pid = data.get("pid") if isinstance(data, dict) else None
    return int(pid) if isinstance(pid, int) else 0


def is_remote_running(config: Dict[str, Any]) -> bool:
    pid = remote_daemon_pid(config)
    if not pid or not pid_alive(pid):
        return False
    return daemon_lock_held(config)


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------


def format_duration(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    if total < 60:
        return f"{total} 秒"
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} 分 {secs} 秒" if secs else f"{minutes} 分"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} 小时 {minutes} 分" if minutes else f"{hours} 小时"


def truncate_text(text: str, max_chars: int, *, suffix: str = "\n…（已截断）") -> str:
    text = text.strip()
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    keep = max(1, max_chars - len(suffix))
    return text[:keep].rstrip() + suffix


def collapse_blank_lines(text: str) -> str:
    lines = [line.rstrip() for line in text.strip().splitlines()]
    out: List[str] = []
    blanks = 0
    for line in lines:
        if line:
            blanks = 0
            out.append(line)
        else:
            blanks += 1
            if blanks <= 2:
                out.append("")
    return "\n".join(out).strip()


def iso_local(ms: Optional[int] = None) -> str:
    timestamp = time.time() if ms is None else ms / 1000.0
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")


def short_session(session_id: str) -> str:
    return (session_id or "")[:8]


def print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def eprint(*args: Any) -> None:
    print(*args, file=sys.stderr)
