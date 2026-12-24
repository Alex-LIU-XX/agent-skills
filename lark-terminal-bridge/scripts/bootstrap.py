#!/usr/bin/env python3
"""First-use automatic installer / ensurer for lark-terminal-bridge.

The skill calls this on first use instead of asking the user to run setup by
hand.  It is idempotent:

  * missing config/profile block/hooks/Stop/SessionStart -> run setup.py
  * fresh install defaults to Stop hook + SessionStart remote autostart
  * if remote.autostart is enabled, ensure the daemon is running
  * installed bridge -> only check + ensure; never overwrite the user's config

Only lark-cli auth/permissions are prerequisites: the setup step fails with a
clear message when the user or bot identity is not ready.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import setup as setup_mod  # noqa: E402
from bridge_common import (  # noqa: E402
    BridgeError,
    default_bridge_home,
    expand_path,
    is_remote_running,
    load_config,
    remote_daemon_pid,
)

SETUP_SCRIPT = HERE / "setup.py"
REMOTE_SCRIPT = HERE / "remote_control.py"


def hooks_status(path: Path) -> Tuple[bool, bool, bool]:
    """Return (exists, has Stop, has SessionStart)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, False, False
    hooks = data.get("hooks") if isinstance(data, dict) else None
    if not isinstance(hooks, dict):
        return True, False, False
    return True, "Stop" in hooks, "SessionStart" in hooks


def patch_matches(config_path: Path, hooks_path: Path, profile: str) -> bool:
    patch_path = setup_mod.profile_patch_path(profile)
    try:
        text = patch_path.read_text(encoding="utf-8")
    except OSError:
        return False
    existing = setup_mod.extract_managed_block(text)
    if not existing:
        return False
    expected = setup_mod.build_managed_block(config_path, hooks_path)
    return existing == expected.strip()


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="首次使用自动安装 lark-terminal-bridge（可重复执行，已装则只检查/ensure）"
    )
    parser.add_argument("--profile", default=os.environ.get("DSH_PROFILE") or "dsh-tui")
    parser.add_argument("--bridge-home", help="桥接数据目录（默认 $LARK_BRIDGE_HOME 或 $DSH_HOME/lark-bridge）")
    parser.add_argument("--workspace", help="远程控制的默认目标工作区")
    parser.add_argument("--min-seconds", type=int, help="完成通知最短回合耗时（新配置默认 0=每回合通知）")
    parser.add_argument("--owner", help="通知接收人 open_id（默认当前 lark-cli 用户）")
    parser.add_argument("--chat-id", help="完成通知发送到的 chat")
    parser.add_argument("--allow-open-id", action="append", default=[], help="额外允许远程控制的 open_id，可重复")
    parser.add_argument("--force", action="store_true", help="重写已有 config.json")
    auto = parser.add_mutually_exclusive_group()
    auto.add_argument(
        "--auto-start-remote",
        dest="auto_start_remote",
        action="store_true",
        help="随 dsh-tui 自动拉起远程守护进程（首次安装默认开启）",
    )
    auto.add_argument(
        "--no-auto-start-remote",
        dest="auto_start_remote",
        action="store_false",
        help="不随 dsh-tui 自启远程守护进程",
    )
    parser.set_defaults(auto_start_remote=None)
    return parser.parse_args(argv)


def build_setup_command(
    args: argparse.Namespace,
    profile: str,
    *,
    auto_start: bool,
) -> list[str]:
    command = [sys.executable, str(SETUP_SCRIPT), "--profile", profile]
    if args.bridge_home:
        command += ["--bridge-home", args.bridge_home]
    if args.workspace:
        command += ["--workspace", args.workspace]
    if args.min_seconds is not None:
        command += ["--min-seconds", str(args.min_seconds)]
    if args.owner:
        command += ["--owner", args.owner]
    if args.chat_id is not None:
        command += ["--chat-id", args.chat_id]
    for item in args.allow_open_id:
        command += ["--allow-open-id", item]
    if args.force:
        command.append("--force")
    command.append("--auto-start-remote" if auto_start else "--no-auto-start-remote")
    return command


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    profile = args.profile
    home = expand_path(args.bridge_home) if args.bridge_home else default_bridge_home()
    config_path = home / "config.json"
    hooks_path = home / "hooks.json"

    config_exists = config_path.exists()
    config = None
    if config_exists:
        try:
            config = load_config(config_path)
        except BridgeError as error:
            print(f"bootstrap: 现有配置无法读取：{error}", file=sys.stderr)
            return 1

    hooks_exists, has_stop, has_session = hooks_status(hooks_path)
    block_ok = patch_matches(config_path, hooks_path, profile)
    autostart = bool(config.get("remote", {}).get("autostart")) if config else False

    needs_setup = (
        not config_exists
        or not block_ok
        or not hooks_exists
        or not has_stop
        or (autostart and not has_session)
    )

    setup_ran = False
    if needs_setup:
        print("== 首次使用：自动安装 lark-terminal-bridge ==", flush=True)
        auto = args.auto_start_remote
        if auto is None:
            auto = True
        command = build_setup_command(args, profile, auto_start=bool(auto))
        completed = subprocess.run(command)
        if completed.returncode != 0:
            print(
                "bootstrap: 自动安装失败；先检查上面的错误（通常是 lark-cli 登录/机器人权限）。",
                file=sys.stderr,
            )
            return completed.returncode
        setup_ran = True
        config = load_config(config_path)
        autostart = bool(config.get("remote", {}).get("autostart"))
        hooks_exists, has_stop, has_session = hooks_status(hooks_path)
        block_ok = patch_matches(config_path, hooks_path, profile)
    else:
        print("== lark-terminal-bridge 已安装，无需重复安装 ==", flush=True)

    ensure_rc = 0
    if autostart:
        ensure = subprocess.run(
            [
                sys.executable,
                str(REMOTE_SCRIPT),
                "--ensure-daemon",
                "--config",
                str(config_path),
            ],
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        output = (ensure.stdout or "") + (ensure.stderr or "")
        if output.strip():
            print(output.strip())
        ensure_rc = ensure.returncode

    running = bool(autostart) and is_remote_running(config)
    pid = remote_daemon_pid(config) if autostart else 0

    print()
    print("✅ lark-terminal-bridge 已就绪")
    print(f"  配置: {config_path}")
    print(f"  Stop hook: {'已安装' if (block_ok and has_stop) else '未确认'}")
    print(
        "  远程自启: "
        + ("开（SessionStart）" if (autostart and has_session) else ("关" if not autostart else "异常"))
    )
    print(
        "  远程 daemon: "
        + (f"运行中 pid={pid}" if running else ("未运行" if autostart else "未启用"))
    )
    if setup_ran:
        print("  首次安装/补齐了 profile 或 hooks：请重启 dsh-tui 让新 hook 生效。")
    if ensure_rc != 0:
        print("  ! 远程 daemon 启动失败，见 logs/remote.log", file=sys.stderr)
        return ensure_rc
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
