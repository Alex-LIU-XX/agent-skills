#!/usr/bin/env python3
"""批量预演或执行「本地文件 -> 飞书」上传/导入（只依赖 Python 标准库 + lark-cli）。

用法示例：
    python3 upload_local_docs.py plan --mode raw --as user \\
        --folder-token <folder_token> ./reports/a.pdf ./reports/b.pdf

    python3 upload_local_docs.py apply --mode raw --as user \\
        --folder-token <folder_token> ./reports/a.pdf ./reports/b.pdf

    python3 upload_local_docs.py apply --mode import --as user \\
        --folder-token <folder_token> --spreadsheet-as sheet \\
        ./docs/report.docx ./docs/data.xlsx

    python3 upload_local_docs.py apply --mode import --as user --stage \\
        --folder-token <folder_token> ./docs/report.docx

    python3 upload_local_docs.py plan --mode raw --as user --wiki-token <node_token> ./a.pdf

    python3 upload_local_docs.py --help

退出码：0 全部成功；1 参数/预检错误；2 至少一项失败；3 无失败但仍有待异步完成项。
子命令 plan 永不调用写接口；apply 才会真正上传/导入。文件路径在运行时解析，不写死绝对路径。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

EXIT_OK = 0
EXIT_USAGE = 1
EXIT_FAILED = 2
EXIT_PENDING = 3

AMBIGUOUS_EXTS = {".xlsx", ".csv"}
MARKDOWN_EXTS = {".md", ".markdown", ".mark"}

# 扩展名 -> 固定目标类型；歧义扩展名在运行时按 --spreadsheet-as 决定。
IMPORT_FIXED_TYPES = {
    ".doc": "docx",
    ".docx": "docx",
    ".txt": "docx",
    ".md": "docx",
    ".markdown": "docx",
    ".mark": "docx",
    ".html": "docx",
    ".xls": "sheet",
    ".base": "bitable",
    ".pptx": "slides",
}

SUPPORTED_IMPORT_EXTS = sorted(IMPORT_FIXED_TYPES) + sorted(AMBIGUOUS_EXTS)

# 单位：MiB。CLI 也会校验；这里先拦住明显超限的文件，避免批量执行到一半才发现。
SIZE_LIMITS_MIB = {
    ".doc": 600,
    ".docx": 600,
    ".txt": 20,
    ".md": 20,
    ".markdown": 20,
    ".mark": 20,
    ".html": 20,
    ".xlsx": 800,
    ".xls": 20,
    ".base": 20,
    ".pptx": 500,
}

URL_KEYS = ("url", "file_url", "doc_url", "web_url", "share_url", "link")
TOKEN_KEYS_RAW = ("file_token", "token", "obj_token", "document_id", "doc_token", "spreadsheet_token")
TOKEN_KEYS_IMPORT = ("token", "obj_token", "document_id", "doc_token", "spreadsheet_token", "file_token")
TICKET_KEYS = ("ticket", "task_id")
NEXT_COMMAND_KEYS = ("next_command",)
PERMISSION_KEYS = ("permission_grant",)


class PlanError(Exception):
    """单个文件或参数无法进入上传计划。"""


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            if unit == "B":
                return f"{int(value)}B"
            return f"{value:.1f}{unit}"
        value /= 1024
    return f"{size}B"


def positive_token(value: str, label: str) -> str:
    value = (value or "").strip()
    if not value:
        raise PlanError(f"{label} 不能为空；需要默认根目录时请省略该参数")
    return value


def remote_name(value: Optional[str], default: str) -> str:
    if value is None:
        return default
    value = value.strip()
    if not value:
        raise PlanError("--name 不能为空")
    if value in (".", "..") or "/" in value or "\\" in value:
        raise PlanError(f"--name 不是合法文件名：{value!r}")
    if any(ord(ch) < 32 for ch in value):
        raise PlanError("--name 不能包含控制字符")
    return value


def strip_frontmatter_text(text: str) -> str:
    """去掉 Markdown 开头的 YAML frontmatter；不像 frontmatter 就原样返回。"""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return text
    close_index = None
    for index in range(1, min(len(lines), 200)):
        if lines[index].strip() == "---":
            close_index = index
            break
    if close_index is None:
        return text
    block = "".join(lines[1:close_index])
    if not re.search(r"^[A-Za-z0-9_.-]+:\s", block, re.M):
        return text
    return "".join(lines[close_index + 1 :]).lstrip("\r\n")


def path_based_name(source: Path, name_root: Path) -> str:
    """用相对路径生成不会重名的标题；路径分隔符换成 __。"""
    try:
        relative = source.relative_to(name_root)
    except ValueError:
        raise PlanError(f"文件不在 --name-root 下：{source}") from None
    return relative.as_posix().replace("/", "__")


def import_type_for(suffix: str, spreadsheet_as: Optional[str]) -> str:
    if suffix in AMBIGUOUS_EXTS:
        if not spreadsheet_as:
            raise PlanError(
                f"{suffix} 可以导入为 sheet 或 bitable；请明确指定 "
                "--spreadsheet-as sheet 或 --spreadsheet-as bitable"
            )
        return spreadsheet_as
    if suffix not in IMPORT_FIXED_TYPES:
        supported = "、".join(SUPPORTED_IMPORT_EXTS)
        raise PlanError(f"不支持导入的扩展名 {suffix or '(无扩展名)'}；可导入格式：{supported}")
    return IMPORT_FIXED_TYPES[suffix]


def limit_mib_for(suffix: str, doc_type: str) -> Optional[int]:
    if suffix == ".csv":
        return 100 if doc_type == "bitable" else 20
    return SIZE_LIMITS_MIB.get(suffix)


def parse_json_text(text: str) -> Optional[Dict[str, Any]]:
    """解析 lark-cli 的 JSON 信封；允许前后有少量非 JSON 噪声。"""
    if not text:
        return None
    text = text.strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        parsed = json.loads(text[start : end + 1])
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def deep_find(obj: Any, keys: Sequence[str]) -> Any:
    """在嵌套结果里按 key 的优先级找第一个非空值。"""
    if isinstance(obj, dict):
        for key in keys:
            if key in obj and obj[key] not in (None, "", [], {}):
                return obj[key]
        for value in obj.values():
            found = deep_find(value, keys)
            if found not in (None, "", [], {}):
                return found
    elif isinstance(obj, list):
        for value in obj:
            found = deep_find(value, keys)
            if found not in (None, "", [], {}):
                return found
    return None


def looks_pending(payload: Dict[str, Any]) -> bool:
    data = payload.get("data")
    for obj in (payload, data):
        if isinstance(obj, dict):
            if obj.get("ready") is False or obj.get("timed_out") is True:
                return True
    return False


def import_failure_message(payload: Dict[str, Any]) -> Optional[str]:
    """识别 success 信封里的终态失败（而不是待轮询）。"""
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    # 成功的导入结果也会带 job_error_msg="success"；ready=true 时不能当失败。
    if data.get("ready") is True:
        return None
    if data.get("job_error_msg"):
        message = str(data["job_error_msg"]).strip()
        if message and message.lower() not in ("success", "ok"):
            return message
    job_status = data.get("job_status")
    if job_status is not None:
        try:
            if int(job_status) not in (0, 1, 2):
                return f"import failed with job_status={job_status}"
        except (TypeError, ValueError):
            return f"import failed with job_status={job_status!r}"
    return None


def extract_success_fields(payload: Dict[str, Any], action: str = "upload") -> Dict[str, Any]:
    data = payload.get("data")
    result: Dict[str, Any] = {}
    url = deep_find(payload, URL_KEYS)
    token_keys = TOKEN_KEYS_IMPORT if action == "import" else TOKEN_KEYS_RAW
    token = deep_find(payload, token_keys)
    ticket = deep_find(payload, TICKET_KEYS)
    next_command = deep_find(payload, NEXT_COMMAND_KEYS)
    permission_grant = deep_find(payload, PERMISSION_KEYS)
    if url:
        result["url"] = url
    if token:
        result["token"] = token
    if ticket:
        result["ticket"] = ticket
    if next_command:
        result["next_command"] = next_command
    if permission_grant is not None:
        result["permission_grant"] = permission_grant
    if isinstance(data, dict):
        result["data"] = data
    return result


def extract_error(payload: Optional[Dict[str, Any]], fallback: str) -> Dict[str, Any]:
    error: Dict[str, Any] = {}
    if isinstance(payload, dict):
        candidate = payload.get("error")
        if isinstance(candidate, dict):
            for key in ("type", "subtype", "code", "message", "hint", "missing_scopes"):
                if candidate.get(key) not in (None, "", [], {}):
                    error[key] = candidate[key]
    message = error.get("message") or fallback.strip() or "unknown error"
    error["message"] = message
    return error


def is_authorization_error(error: Dict[str, Any]) -> bool:
    return error.get("type") == "authorization" or bool(error.get("missing_scopes"))


def is_path_policy_error(message: str) -> bool:
    return "protected by the built-in denylist" in message or "unsafe file path" in message


def resolve_source(raw: str) -> Path:
    path = Path(raw).expanduser()
    if path.is_symlink():
        raise PlanError(f"拒绝符号链接（{raw}）；请传真实文件路径")
    try:
        resolved = path.resolve(strict=True)
    except FileNotFoundError:
        raise PlanError(f"文件不存在：{raw}") from None
    except OSError as exc:
        raise PlanError(f"无法解析路径 {raw}：{exc}") from None
    if resolved.is_symlink():
        raise PlanError(f"拒绝符号链接（{raw}）；请传真实文件路径")
    if not resolved.is_file():
        raise PlanError(f"不是普通文件：{raw}")
    return resolved


def build_target(args: argparse.Namespace) -> Dict[str, Any]:
    if args.folder_token is not None:
        return {"kind": "folder", "token": positive_token(args.folder_token, "--folder-token")}
    if args.wiki_token is not None:
        return {"kind": "wiki", "token": positive_token(args.wiki_token, "--wiki-token")}
    return {"kind": "root", "token": None}


def build_item(
    raw: str,
    args: argparse.Namespace,
    target: Dict[str, Any],
    single_name: Optional[str],
    name_root: Optional[Path],
) -> Dict[str, Any]:
    source = resolve_source(raw)
    suffix = source.suffix.lower()
    size = source.stat().st_size
    if args.mode == "raw":
        doc_type = None
        default_name = source.name
    else:
        doc_type = import_type_for(suffix, args.spreadsheet_as)
        limit = limit_mib_for(suffix, doc_type)
        if limit is not None and size > limit * 1024 * 1024:
            raise PlanError(
                f"文件 {human_size(size)} 超过 {suffix} 作为 {doc_type} 的上限（约 {limit}MB）"
            )
        default_name = source.stem
    if single_name is not None:
        name = remote_name(single_name, default_name)
    elif args.name_mode == "path":
        assert name_root is not None
        path_title = path_based_name(source, name_root)
        if args.mode == "import":
            suffix_to_strip = source.suffix
            if suffix_to_strip:
                path_title = path_title[: -len(suffix_to_strip)]
        name = remote_name(path_title, default_name)
    else:
        name = remote_name(None, default_name)
    return {
        "source": str(source),
        "file": source.name,
        "parent": str(source.parent),
        "name": name,
        "size": size,
        "size_human": human_size(size),
        "action": "import" if args.mode == "import" else "upload",
        "doc_type": doc_type,
        "status": "planned",
    }


def summarize(report: Dict[str, Any]) -> None:
    items = report["items"]
    summary: Dict[str, int] = {"total": len(items)}
    for status in ("planned", "invalid", "succeeded", "failed", "pending", "skipped"):
        summary[status] = sum(1 for item in items if item.get("status") == status)
    report["summary"] = summary
    report["ok"] = bool(
        not report.get("errors")
        and summary["invalid"] == 0
        and summary["failed"] == 0
        and summary["skipped"] == 0
        and summary["pending"] == 0
    )


def new_report(args: argparse.Namespace, command: str) -> Dict[str, Any]:
    report: Dict[str, Any] = {
        "ok": False,
        "command": command,
        "mode": args.mode,
        "identity": args.identity,
        "target": {"kind": "invalid", "token": None},
        "stage": bool(args.stage),
        "name_mode": args.name_mode,
        "strip_frontmatter": bool(args.strip_frontmatter),
        "spreadsheet_as": args.spreadsheet_as,
        "items": [],
        "errors": [],
        "summary": {},
    }
    try:
        report["target"] = build_target(args)
    except PlanError as exc:
        report["errors"].append(str(exc))
    return report


def build_report(args: argparse.Namespace, command: str) -> Dict[str, Any]:
    report = new_report(args, command)
    if args.mode == "import" and report["target"]["kind"] == "wiki":
        report["errors"].append(
            "import 模式不能直接以 wiki 节点为目标；请先导入 Drive 文件夹，再按 SKILL.md §1.7 迁入知识库"
        )
    if args.name is not None and len(args.files) != 1:
        report["errors"].append("--name 只支持单个文件；批量上传请按文件分别执行")
    if args.name is not None and args.name_mode == "path":
        report["errors"].append("--name 不能与 --name-mode path 同时使用")
    name_root: Optional[Path] = None
    if args.name_mode == "path":
        name_root = Path(args.name_root).expanduser().resolve(strict=False)
        if not name_root.is_dir():
            report["errors"].append(f"--name-root 不是目录：{args.name_root}")
    if args.report:
        report_path = Path(args.report).expanduser()
        report_path_invalid = False
        if report_path.exists() and report_path.is_dir():
            report["errors"].append("--report 不能指向目录")
            report_path_invalid = True
        try:
            resolved_report = report_path.resolve(strict=False)
            for raw in args.files:
                if Path(raw).expanduser().resolve(strict=False) == resolved_report:
                    report["errors"].append("--report 不能覆盖待上传的源文件")
                    report_path_invalid = True
                    break
        except OSError:
            pass
        if report_path_invalid:
            args.report = None
    if report["errors"]:
        summarize(report)
        return report

    seen: Dict[str, str] = {}
    for raw in args.files:
        try:
            item = build_item(raw, args, report["target"], args.name, name_root)
            if item["source"] in seen:
                raise PlanError(f"重复文件：{raw}（与 {seen[item['source']]} 相同）")
            seen[item["source"]] = raw
            report["items"].append(item)
        except PlanError as exc:
            report["items"].append(
                {
                    "source": raw,
                    "status": "invalid",
                    "error": str(exc),
                }
            )
    planned_items = [item for item in report["items"] if item.get("status") == "planned"]
    seen_names = set()
    duplicate_names = set()
    for item in planned_items:
        name = item["name"]
        if name in seen_names:
            duplicate_names.add(name)
        seen_names.add(name)
    for name in sorted(duplicate_names):
        report["errors"].append(
            f"目标标题重名：{name}；请用 --name-mode path 或 --name 单独指定标题"
        )
    summarize(report)
    return report


def revalidate_item(item: Dict[str, Any]) -> None:
    source = Path(item["source"])
    if source.is_symlink():
        raise PlanError("源文件变成了符号链接")
    try:
        info = source.stat()
    except OSError as exc:
        raise PlanError(f"源文件已不可读：{exc}") from None
    if info.st_size != item["size"]:
        raise PlanError(
            f"源文件大小在预演后发生变化（{item['size_human']} -> {human_size(info.st_size)}）；请重新 plan"
        )


def command_for_item(
    lark_bin: str,
    args: argparse.Namespace,
    item: Dict[str, Any],
    file_arg: str,
) -> List[str]:
    verb = "+import" if args.mode == "import" else "+upload"
    cmd = [
        lark_bin,
        "drive",
        verb,
        "--file",
        file_arg,
        "--name",
        item["name"],
        "--as",
        args.identity,
        "--format",
        "json",
    ]
    if args.mode == "import":
        cmd.extend(["--type", item["doc_type"]])
    target = item["_target"]
    if target["kind"] == "folder":
        cmd.extend(["--folder-token", target["token"]])
    elif target["kind"] == "wiki":
        cmd.extend(["--wiki-token", target["token"]])
    return cmd


def run_one(
    lark_bin: str,
    args: argparse.Namespace,
    item: Dict[str, Any],
    staged: Optional[Path],
    stage_dir: Optional[Path],
) -> Tuple[str, Dict[str, Any]]:
    """返回 (status, payload)；status 为 succeeded / failed / pending。"""
    item["_target"] = args.target

    if staged is not None and stage_dir is not None:
        file_arg = f"./{staged.name}"
        cwd = stage_dir
    else:
        source = Path(item["source"])
        file_arg = f"./{source.name}"
        cwd = source.parent

    cmd = command_for_item(lark_bin, args, item, file_arg)
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    stdout_json = parse_json_text(proc.stdout)
    stderr_json = parse_json_text(proc.stderr)
    if proc.returncode != 0:
        error = extract_error(stderr_json or stdout_json, proc.stderr or proc.stdout)
        return "failed", {"error": error, "returncode": proc.returncode}

    if not stdout_json or stdout_json.get("ok") is not True:
        error = extract_error(stdout_json, proc.stderr or proc.stdout)
        error["message"] = "lark-cli 未返回成功信封：" + str(error.get("message", ""))
        return "failed", {"error": error, "returncode": proc.returncode}

    failure_message = import_failure_message(stdout_json)
    if failure_message:
        return "failed", {
            "error": {"type": "import_failed", "message": failure_message},
            "returncode": proc.returncode,
        }

    fields = extract_success_fields(stdout_json, item["action"])
    status = "pending" if looks_pending(stdout_json) else "succeeded"
    return status, fields


def write_report(report: Dict[str, Any], path: Optional[str]) -> None:
    if not path:
        return
    out = Path(path).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def finish(report: Dict[str, Any], args: argparse.Namespace, exit_code: int) -> int:
    report["exit_code"] = exit_code
    try:
        write_report(report, args.report)
    except OSError as exc:
        report.setdefault("errors", []).append(f"写入报告失败：{exc}")
        report["ok"] = False
        if exit_code == EXIT_OK:
            exit_code = EXIT_USAGE
        report["exit_code"] = exit_code
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return exit_code


def run_plan(args: argparse.Namespace) -> int:
    report = build_report(args, "plan")
    return finish(report, args, EXIT_OK if report["ok"] else EXIT_USAGE)


def run_apply(args: argparse.Namespace) -> int:
    report = build_report(args, "apply")
    if not report["ok"]:
        return finish(report, args, EXIT_USAGE)

    lark_bin = shutil.which("lark-cli")
    if not lark_bin:
        report["errors"].append("找不到 lark-cli；请确认已安装并在 PATH 中")
        for item in report["items"]:
            item["status"] = "failed"
            item["error"] = {"message": "lark-cli 不可用"}
        summarize(report)
        return finish(report, args, EXIT_USAGE)

    args.target = report["target"]
    stage_dir: Optional[Path] = None
    try:
        strip_used = bool(args.strip_frontmatter and args.mode == "import")
        if args.stage or strip_used:
            stage_dir = Path(tempfile.mkdtemp(prefix="lark-local-upload-"))
        total = len(report["items"])
        stop_reason: Optional[str] = None
        for index, item in enumerate(report["items"], start=1):
            if stop_reason:
                item["status"] = "skipped"
                item["error"] = {"message": stop_reason}
                continue

            print(f"[{index}/{total}] {item['action']} {item['source']}", file=sys.stderr)
            staged_path: Optional[Path] = None
            try:
                revalidate_item(item)
                suffix = Path(item["source"]).suffix
                needs_stage = stage_dir is not None and (
                    args.stage or (strip_used and suffix.lower() in MARKDOWN_EXTS)
                )
                if needs_stage:
                    staged_path = stage_dir / f"upload-{index:04d}{suffix}"
                    if strip_used and suffix.lower() in MARKDOWN_EXTS:
                        text = Path(item["source"]).read_text(encoding="utf-8")
                        stripped = strip_frontmatter_text(text)
                        if stripped == text:
                            shutil.copy2(item["source"], staged_path)
                        else:
                            staged_path.write_text(stripped, encoding="utf-8")
                    else:
                        shutil.copy2(item["source"], staged_path)
                    revalidate_item(
                        {
                            **item,
                            "source": str(staged_path),
                            "size": staged_path.stat().st_size,
                            "size_human": human_size(staged_path.stat().st_size),
                        }
                    )
                status, fields = run_one(lark_bin, args, item, staged_path, stage_dir)
            except (PlanError, OSError) as exc:
                status, fields = "failed", {"error": {"message": str(exc)}}
            finally:
                if staged_path is not None:
                    try:
                        staged_path.unlink(missing_ok=True)
                    except OSError:
                        pass

            item["status"] = status
            item.update(fields)
            item.pop("_target", None)

            if status == "failed":
                message = str(item.get("error", {}).get("message", ""))
                error_obj = item.get("error", {})
                if is_authorization_error(error_obj):
                    stop_reason = "前一项授权失败，跳过后续文件；完成授权后重新执行"
                    report["errors"].append("授权/权限不足，已停止后续上传：" + message)
                elif is_path_policy_error(message):
                    stop_reason = "前一项触发本地路径保护，跳过后续文件；可加 --stage 后重试"
                    report["errors"].append(
                        "本地路径被保护策略拒绝；把明确指定的文件复制到临时工作目录，"
                        "或用本脚本 --stage 重试：" + message
                    )

        summarize(report)
        failed = any(item["status"] in ("failed", "invalid", "skipped") for item in report["items"])
        pending = any(item["status"] == "pending" for item in report["items"])
        if failed:
            code = EXIT_FAILED
        elif pending:
            code = EXIT_PENDING
        else:
            code = EXIT_OK
        if pending and not failed:
            report["ok"] = False
        return finish(report, args, code)
    finally:
        if stage_dir is not None:
            shutil.rmtree(stage_dir, ignore_errors=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "批量预演/执行本地文件上传到飞书。plan 不写飞书；apply 才真正上传或导入。"
            "同一批同一目标串行执行。"
        )
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in ("plan", "apply"):
        sub = subparsers.add_parser(
            command,
            help="只生成计划（不写飞书）" if command == "plan" else "执行计划（会写飞书）",
            description=(
                "只检查文件类型、大小、目标与标题，不调用写接口。"
                if command == "plan"
                else "逐项串行调用 lark-cli 上传/导入，并输出 JSON 报告。"
            ),
        )
        sub.add_argument("--mode", choices=("raw", "import"), required=True,
                         help="raw=drive +upload 保留原文件；import=drive +import 转在线文档")
        sub.add_argument("--as", dest="identity", choices=("user", "bot"), required=True,
                         help="显式指定身份；建议 user")
        target = sub.add_mutually_exclusive_group()
        target.add_argument("--folder-token", help="目标 Drive 文件夹 token；省略且不传 --wiki-token 时为根目录")
        target.add_argument("--wiki-token", help="目标知识库节点 token；仅 raw 模式可用")
        sub.add_argument("--spreadsheet-as", choices=("sheet", "bitable"),
                         help=".xlsx/.csv 的目标类型；批次遇到这两类文件时必须指定")
        sub.add_argument("--name", help="远程文件名/导入标题；仅支持单个文件")
        sub.add_argument("--name-mode", choices=("default", "path"), default="default",
                         help="批量命名：default=无前缀本地文件名；path=相对 --name-root 的路径（/ 换成 __，import 去掉扩展名；仅重名时用）")
        sub.add_argument("--name-root", default=".", help="--name-mode path 的基准目录（默认当前目录）")
        sub.add_argument("--strip-frontmatter", action="store_true",
                         help="导入 Markdown 前去掉开头的 YAML frontmatter，避免它变成正文标题")
        sub.add_argument("--stage", action="store_true",
                         help="逐个复制到临时目录再上传，避开本地路径保护；不复制目录、不跟随符号链接")
        sub.add_argument("--report", help="把完整 JSON 报告写到该路径")
        sub.add_argument("files", nargs="+", metavar="FILE", help="本地文件路径（可多个）")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            return run_plan(args)
        return run_apply(args)
    except KeyboardInterrupt:
        print("已中断；如已开始上传，请检查飞书里是否留下了部分文件。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
