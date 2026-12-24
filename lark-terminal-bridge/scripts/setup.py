#!/usr/bin/env python3
"""Install lark-terminal-bridge.

What it does:
  1. detects the current lark-cli identity and the DSH binaries,
  2. writes <bridge-home>/config.json and hooks.json,
  3. inserts a managed Stop-hook group into the DSH profile's cordis.patch.yml.

The Stop hook is mounted in an isolated group with dsh-bash-local so lark-cli
can read/refresh its credentials and this bridge can write logs outside the
workspace sandbox.  Only this bridge's hook command is installed there.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(os.path.dirname(os.path.abspath(__file__))))

from bridge_common import (  # noqa: E402
    DEFAULT_CONFIG,
    BridgeError,
    auth_status,
    default_bridge_home,
    deep_merge,
    expand_path,
    find_binary,
    home_paths,
    is_remote_running,
    list_live_sessions,
    load_config,
    save_json_atomic,
    session_titles,
    short_session,
)

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
NOTIFY_SCRIPT = SCRIPTS_DIR / "lark_notify.py"
REMOTE_SCRIPT = SCRIPTS_DIR / "remote_control.py"

PATCH_START = "# >>> lark-terminal-bridge managed start"
PATCH_END = "# <<< lark-terminal-bridge managed end"
MANAGED_BLOCK_RE = re.compile(
    r"(?ms)^# >>> lark-terminal-bridge managed start.*?^# <<< lark-terminal-bridge managed end\s*\n?"
)


# ---------------------------------------------------------------------------
# Profile patch helpers
# ---------------------------------------------------------------------------


def dsh_home() -> Path:
    value = os.environ.get("DSH_HOME")
    return expand_path(value) if value else Path.home() / ".dsh"


def profile_patch_path(profile: str) -> Path:
    return dsh_home() / "profiles" / profile / "cordis.patch.yml"


def strip_managed_block(text: str) -> str:
    return MANAGED_BLOCK_RE.sub("", text)


def extract_managed_block(text: str) -> str:
    match = MANAGED_BLOCK_RE.search(text)
    return match.group(0).strip() if match else ""


def profile_verification(profile: str, *, expect_id: bool = True) -> Tuple[Optional[bool], str]:
    """Ask dsh to compose the profile; verify our plugin id is present."""
    dsh = shutil.which("dsh")
    if not dsh:
        return None, "未找到 dsh 命令，跳过 profile 校验"
    try:
        completed = subprocess.run(
            [dsh, "--profile", profile, "--dump-config"],
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=90,
            env=os.environ.copy(),
        )
    except subprocess.TimeoutExpired:
        return False, "dsh --dump-config 超时"
    except OSError as error:
        return None, f"无法运行 dsh --dump-config：{error}"
    if completed.returncode != 0:
        return False, (completed.stderr or completed.stdout or "").strip()[-800:]
    if expect_id and "lark-terminal-bridge-hooks" not in completed.stdout:
        return False, "profile 组成结果里没有 lark-terminal-bridge-hooks"
    return True, ""


def build_managed_block(config_path: Path, hooks_path: Path) -> str:
    return "\n".join(
        [
            PATCH_START + " (do not edit inside; regenerate with scripts/setup.py)",
            "# The group isolates only `shell`; hooks therefore run through the",
            "# unconfined bash-local executor. This is intentional: lark-cli needs",
            "# to read/refresh credentials and this bridge writes logs outside the",
            "# workspace sandbox. Only this bridge's hooks.json is configured here.",
            "- insert:",
            "    - id: lark-terminal-bridge-hooks",
            '      name: "@deepseek-ai/cordis-plugin-group"',
            "      group: true",
            "      isolate:",
            "        shell: lark-terminal-bridge",
            "      config:",
            "        - id: lark-terminal-bridge-bash-local",
            '          name: "@deepseek-ai/dsh-bash-local"',
            "        - id: lark-terminal-bridge-stop",
            '          name: "@deepseek-ai/dsh-hooks-claude-code"',
            "          config:",
            f"            configPath: {json.dumps(str(hooks_path), ensure_ascii=False)}",
            "            defaultTimeoutMs: 15000",
            PATCH_END,
        ]
    ) + "\n"


def build_hook_command(config_path: Path, notify_log: Path) -> str:
    python = sys.executable
    return " ".join(
        [
            shlex.quote(python),
            shlex.quote(str(NOTIFY_SCRIPT)),
            "--detach",
            "--config",
            shlex.quote(str(config_path)),
            ">>",
            shlex.quote(str(notify_log)),
            "2>&1",
            "||",
            "true",
        ]
    )


def build_ensure_command(config_path: Path, remote_log: Path) -> str:
    return " ".join(
        [
            shlex.quote(sys.executable),
            shlex.quote(str(REMOTE_SCRIPT)),
            "--ensure-daemon",
            "--config",
            shlex.quote(str(config_path)),
            ">>",
            shlex.quote(str(remote_log)),
            "2>&1",
            "||",
            "true",
        ]
    )


def write_hooks_json(config: Dict[str, Any], config_path: Path) -> Path:
    paths = home_paths(config)
    hooks_path = paths["home"] / "hooks.json"
    timeout_sec = int(config.get("hook", {}).get("timeout_sec") or 10)
    hooks: Dict[str, Any] = {
        "Stop": [
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": build_hook_command(config_path, paths["notify_log"]),
                        "timeout": max(3, timeout_sec),
                    }
                ]
            }
        ]
    }
    if config.get("remote", {}).get("autostart"):
        hooks["SessionStart"] = [
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": build_ensure_command(config_path, paths["remote_log"]),
                        "timeout": 20,
                    }
                ]
            }
        ]
    payload = {"hooks": hooks}
    save_json_atomic(hooks_path, payload, mode=0o600)
    return hooks_path


def install_profile_patch(profile: str, block: str, *, verify: bool = True) -> Tuple[bool, str]:
    patch_path = profile_patch_path(profile)
    if not patch_path.exists():
        existing_profiles = sorted(
            p.name for p in (dsh_home() / "profiles").glob("*/cordis.patch.yml")
        )
        raise BridgeError(
            f"找不到 profile 补丁 {patch_path}"
            + (f"；现有 profile: {', '.join(existing_profiles)}" if existing_profiles else "")
        )
    original_text = patch_path.read_text(encoding="utf-8")
    original_mode = patch_path.stat().st_mode & 0o777
    existing_block = extract_managed_block(original_text)
    if existing_block and existing_block == block.strip():
        return True, "profile 补丁已是最新"
    base = strip_managed_block(original_text).rstrip()
    new_text = (base + "\n\n" if base else "") + block
    if new_text == original_text:
        return True, "profile 补丁已是最新"

    backup = patch_path.with_name(patch_path.name + ".bak-lark-terminal-bridge")
    shutil.copy2(patch_path, backup)
    patch_path.write_text(new_text, encoding="utf-8")
    try:
        os.chmod(patch_path, original_mode)
    except OSError:
        pass

    if verify:
        ok, detail = profile_verification(profile)
        if ok is False:
            # Put the original back; leave the error visible.
            patch_path.write_text(original_text, encoding="utf-8")
            raise BridgeError(f"profile 校验失败，已恢复备份：{detail}")
        if ok is None:
            print(f"  ! {detail}")
        else:
            print(f"  ✓ profile 组成校验通过（{profile}）")
    return True, str(backup)


def remove_profile_patch(profile: str) -> bool:
    patch_path = profile_patch_path(profile)
    if not patch_path.exists():
        raise BridgeError(f"找不到 profile 补丁 {patch_path}")
    text = patch_path.read_text(encoding="utf-8")
    if PATCH_START not in text:
        print("profile 补丁里没有本桥接的托管块。")
        return False
    backup = patch_path.with_name(patch_path.name + ".bak-lark-terminal-bridge")
    shutil.copy2(patch_path, backup)
    mode = patch_path.stat().st_mode & 0o777
    stripped = strip_managed_block(text).rstrip()
    patch_path.write_text((stripped + "\n") if stripped else "", encoding="utf-8")
    try:
        os.chmod(patch_path, mode)
    except OSError:
        pass
    ok, detail = profile_verification(profile, expect_id=False)
    if ok is False:
        patch_path.write_text(text, encoding="utf-8")
        raise BridgeError(f"卸载后 profile 校验失败，已恢复：{detail}")
    print(f"  ✓ 已从 {patch_path} 移除托管块（备份 {backup.name}）")
    return True


# ---------------------------------------------------------------------------
# Auth / config
# ---------------------------------------------------------------------------


def detect_binaries() -> Tuple[str, str, str]:
    lark = find_binary("lark-cli")
    dsh_tui = find_binary("dsh-tui")
    dsh = shutil.which("dsh") or ""
    return lark, dsh_tui, dsh


def probe_auth(lark_bin: str) -> dict:
    probe = deep_merge(DEFAULT_CONFIG, {"paths": {"lark_cli": lark_bin}})
    try:
        return auth_status(probe)
    except BridgeError as error:
        raise BridgeError(
            f"读取 lark-cli 登录状态失败：{error}\n先用 lark-cli auth login 完成登录"
        ) from error


def identity_summary(auth: dict) -> Tuple[str, str, bool, bool]:
    identities = auth.get("identities") if isinstance(auth, dict) else None
    if not isinstance(identities, dict):
        return "", "", False, False
    user = identities.get("user") if isinstance(identities.get("user"), dict) else {}
    bot = identities.get("bot") if isinstance(identities.get("bot"), dict) else {}
    open_id = user.get("openId") if isinstance(user.get("openId"), str) else ""
    name = user.get("userName") if isinstance(user.get("userName"), str) else ""
    user_ok = bool(user.get("available")) and user.get("status") == "ready"
    bot_ok = bool(bot.get("available")) and bot.get("status") == "ready"
    return open_id, name, user_ok, bot_ok


def desired_config(
    args: argparse.Namespace,
    existing: Optional[Dict[str, Any]],
    lark_bin: str,
    dsh_tui_bin: str,
    owner_open_id: str,
    owner_name: str,
) -> Dict[str, Any]:
    if existing and not args.force:
        config = existing
    else:
        config = deep_merge(DEFAULT_CONFIG, {})

    config.setdefault("paths", {})
    config["paths"]["lark_cli"] = lark_bin
    config["paths"]["dsh_tui"] = dsh_tui_bin
    config.setdefault("paths", {})["tui_data_dir"] = (
        config.get("paths", {}).get("tui_data_dir") or "~/.dsh-tui"
    )

    if args.owner:
        config["owner"]["open_id"] = args.owner
        if not config["owner"].get("name"):
            config["owner"]["name"] = ""
    elif not config["owner"].get("open_id"):
        config["owner"]["open_id"] = owner_open_id
    if not config["owner"].get("name") and config["owner"].get("open_id") == owner_open_id:
        config["owner"]["name"] = owner_name

    # Keep the owner and requested controllers allowed, without dropping any
    # previously configured ids.  If the owner changed explicitly, drop the
    # old owner from the allowlist so an old account does not keep control;
    # pass --allow-open-id to retain it.
    allowed: List[str] = []
    for item in config.get("remote", {}).get("allowed_open_ids") or []:
        if isinstance(item, str) and item and item not in allowed:
            allowed.append(item)
    old_owner = ""
    if existing and not args.force:
        old_owner = str((existing.get("owner") or {}).get("open_id") or "")
    if old_owner and old_owner != config["owner"].get("open_id"):
        allowed = [item for item in allowed if item != old_owner]
    for item in [config["owner"].get("open_id"), *args.allow_open_id]:
        if isinstance(item, str) and item and item not in allowed:
            allowed.append(item)
    config.setdefault("remote", {})["allowed_open_ids"] = allowed

    if args.min_seconds is not None:
        config.setdefault("notify", {})["min_seconds"] = max(0, args.min_seconds)
    if args.chat_id is not None:
        config.setdefault("notify", {})["chat_id"] = args.chat_id
    if args.workspace is not None:
        config.setdefault("remote", {})["target_cwd"] = args.workspace
    if args.auto_start_remote is not None:
        config.setdefault("remote", {})["autostart"] = bool(args.auto_start_remote)

    config.setdefault("setup", {})
    config["setup"]["profile"] = args.profile
    config["setup"]["skill_dir"] = str(SKILL_DIR)
    config["setup"]["installed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    config["version"] = 1
    return config


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def install(args: argparse.Namespace) -> int:
    if os.name != "posix":
        raise BridgeError("当前版本的 TUI 注入通道与 hooks 只在 macOS/Linux（POSIX）支持")

    print("== lark-terminal-bridge setup ==")
    lark_bin, dsh_tui_bin, dsh_bin = detect_binaries()
    print(f"  lark-cli : {lark_bin}")
    print(f"  dsh-tui  : {dsh_tui_bin}")
    print(f"  dsh      : {dsh_bin or '未找到（跳过 compose 校验）'}")
    print(f"  python   : {sys.executable}")

    auth = probe_auth(lark_bin)
    owner_open_id, owner_name, user_ok, bot_ok = identity_summary(auth)
    if not user_ok:
        raise BridgeError("lark-cli 用户身份未就绪；先运行 lark-cli auth login")
    if not bot_ok:
        raise BridgeError("lark-cli 机器人身份未就绪；请检查应用凭证与机器人权限")
    owner = args.owner or owner_open_id
    if not owner:
        raise BridgeError("无法从 lark-cli 读取用户 open_id；请用 --owner 指定")
    print(f"  owner    : {owner_name or '?'} ({owner})")
    if owner != owner_open_id:
        print("  ! --owner 与当前 lark-cli 用户不同；请确认机器人可以向该用户发私聊")

    bridge_home = (
        expand_path(args.bridge_home) if args.bridge_home else default_bridge_home()
    )
    config_path = bridge_home / "config.json"
    existing: Optional[Dict[str, Any]] = None
    if config_path.exists():
        if args.force:
            print("  配置已存在，将按 --force 重建")
        else:
            existing = load_config(config_path)
            print("  配置已存在，保留现有设置（--force 可重建）")
    config = desired_config(
        args,
        existing,
        lark_bin,
        dsh_tui_bin,
        owner_open_id,
        owner_name,
    )
    config["_home"] = str(bridge_home.resolve())
    config["_config_path"] = str(config_path.resolve())
    # Do not persist internal keys.
    to_save = {k: v for k, v in config.items() if not k.startswith("_")}
    save_json_atomic(config_path, to_save, mode=0o600)
    print(f"  ✓ 配置 {config_path}")

    # Re-load so helper paths use the real home.
    config = load_config(config_path)
    hooks_path = write_hooks_json(config, config_path)
    print(f"  ✓ hooks {hooks_path}")
    if config.get("remote", {}).get("autostart"):
        print("  ✓ 远程 daemon 会在每次 dsh-tui 启动时自动拉起（SessionStart hook）")

    online_sessions = list_live_sessions(config)
    if online_sessions and not args.skip_profile_patch:
        print(
            f"  ! 发现 {len(online_sessions)} 个在线 DSH 会话；修改 profile 可能触发 live reload，"
            "当前会话可能需要重启。"
        )
    patch_path = profile_patch_path(args.profile)
    if args.skip_profile_patch:
        print(f"  - 跳过 profile 补丁（--skip-profile-patch）；手动把下面的块加入 {patch_path}")
        print(build_managed_block(config_path, hooks_path))
    else:
        block = build_managed_block(config_path, hooks_path)
        ok, detail = install_profile_patch(
            args.profile, block, verify=not args.no_verify
        )
        if ok:
            print(f"  ✓ profile 补丁 {patch_path}")
        else:
            print(f"  ! {detail}")
        if not dsh_bin:
            print("  ! 未找到 dsh 命令，未能做 compose 校验；请确认 profile 补丁已写入")

    print()
    print("完成。下一步：")
    print("  1) 重启 DSH 会话/终端，让 Stop hook 生效。")
    print(
        "  2) 发一条测试通知："
        f"\n     {shlex.quote(sys.executable)} {shlex.quote(str(NOTIFY_SCRIPT))} "
        f"--test --config {shlex.quote(str(config_path))}"
    )
    if config.get("remote", {}).get("autostart"):
        print(
            "  3) 远程控制已设为随 dsh-tui 自启；当前会话可立即："
            f"\n     {shlex.quote(sys.executable)} {shlex.quote(str(REMOTE_SCRIPT))} "
            f"--ensure-daemon --config {shlex.quote(str(config_path))}"
            f"\n     {shlex.quote(sys.executable)} {shlex.quote(str(REMOTE_SCRIPT))} "
            f"--status --config {shlex.quote(str(config_path))}"
        )
    else:
        print(
            "  3) 启动远程控制（飞书私聊机器人发 !ping 或普通任务文本）："
            f"\n     {shlex.quote(sys.executable)} {shlex.quote(str(REMOTE_SCRIPT))} "
            f"--daemon --config {shlex.quote(str(config_path))}"
            f"\n     {shlex.quote(sys.executable)} {shlex.quote(str(REMOTE_SCRIPT))} "
            f"--status --config {shlex.quote(str(config_path))}"
        )
    print("  注意：远程控制只接受私聊白名单用户；目标会话需停在对话页。")
    return 0


def uninstall(args: argparse.Namespace) -> int:
    print("== lark-terminal-bridge uninstall ==")
    removed = remove_profile_patch(args.profile)
    if removed:
        print("完成。配置与日志保留；如需停止远程进程：scripts/remote_control.py --stop")
    return 0


def check_events(config: Dict[str, Any]) -> bool:
    lark = find_binary(str(config.get("paths", {}).get("lark_cli") or "lark-cli"))
    command = [
        lark,
        "event",
        "consume",
        "im.message.receive_v1",
        "--as",
        "bot",
        "--max-events",
        "0",
        "--timeout",
        "2s",
    ]
    try:
        completed = subprocess.run(
            command,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15,
            env=os.environ.copy(),
        )
    except subprocess.TimeoutExpired:
        print("  ! event consume 检查超时")
        return False
    combined = (completed.stderr or "") + (completed.stdout or "")
    ready = "ready event_key=im.message.receive_v1" in combined
    connected = "feishu-websocket: connected" in combined
    if ready and connected:
        print("  ✓ 事件订阅可用（ready + websocket connected）")
        return True
    print("  ! 事件订阅未确认；检查应用后台是否启用 im.message.receive_v1 与机器人权限")
    tail = "\n".join(combined.strip().splitlines()[-4:])
    if tail:
        print("    " + tail.replace("\n", "\n    "))
    return False


def check(args: argparse.Namespace) -> int:
    print("== lark-terminal-bridge check ==")
    bridge_home = (
        expand_path(args.bridge_home) if args.bridge_home else default_bridge_home()
    )
    config_path = bridge_home / "config.json"
    if not config_path.exists():
        print(f"✗ 配置不存在：{config_path}")
        return 1
    config = load_config(config_path)
    print(f"  config : {config_path}")
    owner = config.get("owner") or {}
    print(f"  owner  : {owner.get('name') or '?'} ({owner.get('open_id') or '未设置'})")
    print(
        "  notify : "
        f"{'开' if config.get('notify', {}).get('enabled', True) else '关'} · "
        f"阈值 {config.get('notify', {}).get('min_seconds')}s · "
        f"chat {config.get('notify', {}).get('chat_id') or 'owner 私聊'}"
    )
    autostart = bool(config.get("remote", {}).get("autostart"))
    print(f"  autostart: {'远程 daemon 随 dsh-tui 自启' if autostart else '关闭（需手动 --daemon）'}")
    allowed = config.get("remote", {}).get("allowed_open_ids") or []
    print(f"  remote : {len(allowed)} 个允许用户 · target_cwd={config.get('remote', {}).get('target_cwd') or '自动(最新)'}")

    lark_bin = str(config.get("paths", {}).get("lark_cli") or "lark-cli")
    try:
        auth = probe_auth(lark_bin)
        open_id, name, user_ok, bot_ok = identity_summary(auth)
        print(f"  auth   : user={'ready' if user_ok else 'NOT ready'} · bot={'ready' if bot_ok else 'NOT ready'}")
        if open_id and owner.get("open_id") and open_id != owner.get("open_id"):
            print("  ! 当前 lark-cli 用户与配置里的 owner.open_id 不一致")
    except BridgeError as error:
        print(f"  ! {error}")

    patch_path = profile_patch_path(args.profile)
    try:
        text = patch_path.read_text(encoding="utf-8")
    except OSError:
        print(f"  ✗ 找不到 profile 补丁 {patch_path}")
        text = ""
    installed = PATCH_START in text
    print(f"  hook   : {'已安装' if installed else '未安装'}（{patch_path}）")
    hooks_path = home_paths(config)["home"] / "hooks.json"
    hooks_exists = hooks_path.exists()
    has_session_start = False
    if hooks_exists:
        try:
            hooks_data = json.loads(hooks_path.read_text(encoding="utf-8"))
            hooks_map = hooks_data.get("hooks") if isinstance(hooks_data, dict) else None
            has_session_start = isinstance(hooks_map, dict) and "SessionStart" in hooks_map
        except (OSError, json.JSONDecodeError):
            pass
    print(
        f"  hooks.json: {'✓' if hooks_exists else '✗'} {hooks_path}"
        f" · SessionStart={'✓' if has_session_start else '✗'}"
    )
    if config.get("remote", {}).get("autostart") and not has_session_start:
        print("  ! autostart=true 但 hooks.json 没有 SessionStart；重新运行 setup.py --auto-start-remote")

    sessions = list_live_sessions(config)
    titles = session_titles(config)
    print(f"  TUI    : {len(sessions)} 个在线会话")
    for item in sessions[:8]:
        print(
            f"    - {titles.get(item['sessionId']) or '未命名会话'} "
            f"[{short_session(item['sessionId'])}] @ {item['cwd']}"
        )
    print(f"  remote : {'运行中' if is_remote_running(config) else '未运行'}")

    events_ok = True
    if args.check_events:
        events_ok = check_events(config)
    print()
    if installed and hooks_path.exists() and events_ok:
        print("核心检查通过。")
        return 0
    print("有检查项未通过，见上。")
    return 1


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="安装/检查 lark-terminal-bridge")
    parser.add_argument("--profile", default=os.environ.get("DSH_PROFILE") or "dsh-tui")
    parser.add_argument("--bridge-home", help="桥接数据目录（默认 $LARK_BRIDGE_HOME 或 $DSH_HOME/lark-bridge）")
    parser.add_argument("--owner", help="通知接收人 open_id（默认取当前 lark-cli 用户）")
    parser.add_argument("--chat-id", help="通知发送到群聊/指定 chat（默认发给 owner 私聊）")
    parser.add_argument("--allow-open-id", action="append", default=[], help="额外允许远程控制的 open_id，可重复")
    parser.add_argument("--workspace", help="远程控制的默认会话工作区")
    remote_autostart = parser.add_mutually_exclusive_group()
    remote_autostart.add_argument(
        "--auto-start-remote",
        dest="auto_start_remote",
        action="store_true",
        help="每次 dsh-tui 启动时自动拉起远程守护进程（SessionStart hook）",
    )
    remote_autostart.add_argument(
        "--no-auto-start-remote",
        dest="auto_start_remote",
        action="store_false",
        help="关闭随 dsh-tui 自启（保留手动 --daemon）",
    )
    parser.add_argument("--min-seconds", type=int, help="完成通知的最短回合耗时（默认 0=每个回合都通知；调大可过滤短回合）")
    parser.add_argument("--force", action="store_true", help="重写已有 config.json")
    parser.add_argument("--skip-profile-patch", action="store_true", help="不修改 profile，只生成配置与 hooks.json")
    parser.add_argument("--no-verify", action="store_true", help="不运行 dsh --dump-config 校验")
    parser.add_argument("--check", action="store_true", help="检查当前安装状态")
    parser.add_argument("--check-events", action="store_true", help="附带探测飞书事件订阅（约 2 秒）")
    parser.add_argument("--uninstall", action="store_true", help="从 profile 补丁移除托管块")
    parser.set_defaults(auto_start_remote=None)
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    try:
        if args.uninstall:
            return uninstall(args)
        if args.check:
            return check(args)
        return install(args)
    except BridgeError as error:
        print(f"setup: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
