#!/usr/bin/env python3
"""Core validation and DLC job-rendering helpers for the DLC training skill."""

from __future__ import annotations

import json
import os
import posixpath
import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

try:
    from .yaml_subset import YamlSubsetError, is_placeholder, load_yaml
except ImportError:  # scripts are also run directly
    from yaml_subset import YamlSubsetError, is_placeholder, load_yaml


SKILL_NAME = "aliyun-dlc-training"
API_VERSION = "dlc-training/v1"
KIND = "DLCTrainingPlan"
PLAN_SCHEMA = 1

_ROLE_VALUES = {"model", "dataset", "code", "output", "assets", "cache", "other"}
_ACCESS_VALUES = {"ro", "rw"}
_SWANLAB_MODES = {"online", "local", "disabled", "offline"}
_SECRET_KEY_RE = re.compile(r"(api[_-]?key|secret|token|password|passwd|credential)", re.I)
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


@dataclass
class ValidationResult:
    plan_path: Path
    data: Dict[str, Any]
    repo_root: Path
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    checks: List[str] = field(default_factory=list)
    plan_sha256: Optional[str] = None
    repo_commit: Optional[str] = None
    repo_dirty: Optional[bool] = None

    @property
    def ok(self) -> bool:
        return not self.errors


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_file(path: str | Path) -> str:
    digest = __import__("hashlib").sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_sha256(value: Any) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-f]{64}", value))


def is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def display_path(path: str | Path, repo: Optional[Path] = None) -> str:
    resolved = Path(path).resolve()
    if repo is not None:
        try:
            return resolved.relative_to(repo.resolve()).as_posix()
        except ValueError:
            pass
    return str(resolved)


def resolve_repo_path(repo: Path, value: str) -> Path:
    candidate = Path(os.path.expanduser(value))
    if not candidate.is_absolute():
        candidate = repo / candidate
    return candidate.resolve()


_ARTIFACT_PREFIXES = ("docs/dlc/",)


def _status_has_code_changes(status: str) -> bool:
    """Return True when git status has changes outside skill evidence artifacts."""
    for line in status.splitlines():
        if not line.strip():
            continue
        path = line[3:].strip() if len(line) > 3 else ""
        if " -> " in path:
            path = path.split(" -> ", 1)[1].strip()
        path = path.strip('"').replace("\\", "/")
        if path == "docs/dlc" or path.startswith(_ARTIFACT_PREFIXES):
            continue
        return True
    return False


def git_info(repo: Path) -> Tuple[Optional[str], Optional[bool], Optional[Path]]:
    try:
        top = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        head = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        return head, _status_has_code_changes(status), Path(top).resolve()
    except Exception:
        return None, None, None


def find_repo_root(start: Optional[str | Path] = None) -> Path:
    here = Path(start or os.getcwd()).resolve()
    _, _, top = git_info(here)
    return top or here


def load_json(path: str | Path) -> Any:
    with open(path, "r", encoding="utf-8") as stream:
        return json.load(stream)


def atomic_write(path: str | Path, text: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp.{os.getpid()}")
    with open(tmp, "w", encoding="utf-8") as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, target)


def load_plan(path: str | Path) -> Dict[str, Any]:
    plan = load_yaml(path)
    if not isinstance(plan, dict):
        raise YamlSubsetError("plan root must be a mapping")
    return plan


def _map(value: Any, label: str, ctx: "Context") -> Dict[str, Any]:
    if not isinstance(value, dict):
        ctx.err(f"{label} 必须是 mapping")
        return {}
    return value


def _list(value: Any, label: str, ctx: "Context") -> List[Any]:
    if not isinstance(value, list):
        ctx.err(f"{label} 必须是 list")
        return []
    return value


def _need_str(
    obj: Mapping[str, Any],
    key: str,
    label: str,
    ctx: "Context",
    allow_empty: bool = False,
) -> str:
    if key not in obj:
        ctx.err(f"缺少 {label}")
        return ""
    value = obj[key]
    if not isinstance(value, str):
        ctx.err(f"{label} 必须是字符串")
        return ""
    if not allow_empty and not value.strip():
        ctx.err(f"{label} 不能为空")
    if is_placeholder(value):
        ctx.err(f"{label} 仍是占位符: {value!r}")
    return value


def _optional_str(
    obj: Mapping[str, Any],
    key: str,
    label: str,
    ctx: "Context",
) -> str:
    if key not in obj or obj[key] is None:
        return ""
    value = obj[key]
    if not isinstance(value, str):
        ctx.err(f"{label} 必须是字符串")
        return ""
    if is_placeholder(value):
        ctx.err(f"{label} 仍是占位符: {value!r}")
    return value


def _need_bool(obj: Mapping[str, Any], key: str, label: str, ctx: "Context") -> bool:
    value = obj.get(key)
    if not isinstance(value, bool):
        ctx.err(f"{label} 必须是 true/false")
        return False
    return value


def _need_int(obj: Mapping[str, Any], key: str, label: str, ctx: "Context") -> int:
    value = obj.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        ctx.err(f"{label} 必须是整数")
        return 0
    return value


class Context:
    def __init__(self) -> None:
        self.errors: List[str] = []
        self.warnings: List[str] = []
        self.checks: List[str] = []

    def err(self, message: str) -> None:
        self.errors.append(message)

    def warn(self, message: str) -> None:
        self.warnings.append(message)

    def check(self, message: str) -> None:
        self.checks.append(message)


def _walk_placeholders(value: Any, path: str = "", skip_keys: Sequence[str] = ()) -> Iterable[Tuple[str, str]]:
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key) in skip_keys:
                continue
            child_path = f"{path}.{key}" if path else str(key)
            yield from _walk_placeholders(child, child_path, skip_keys)
    elif isinstance(value, list):
        for idx, child in enumerate(value):
            yield from _walk_placeholders(child, f"{path}[{idx}]", skip_keys)
    elif isinstance(value, str) and is_placeholder(value):
        yield path, value


def _scan_secret_assignments(value: Any, path: str = "") -> Iterable[Tuple[str, str]]:
    """Find literal secret assignments inside command/description strings."""
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}" if path else str(key)
            yield from _scan_secret_assignments(child, child_path)
    elif isinstance(value, list):
        for idx, child in enumerate(value):
            yield from _scan_secret_assignments(child, f"{path}[{idx}]")
    elif isinstance(value, str):
        for match in re.finditer(r"\b([A-Za-z][A-Za-z0-9_]*)\s*=\s*([^\s\"']+)", value):
            name = match.group(1).upper()
            rhs = match.group(2).strip()
            if not name.endswith(("API_KEY", "SECRET", "TOKEN", "PASSWORD")):
                continue
            if rhs.startswith(("$", "<", "{")):
                continue
            yield path, f"{name}=... 疑似把密钥值写进字符串"


def _scan_secret_keys(value: Any, path: str = "") -> Iterable[Tuple[str, str]]:
    """Find accidental secrets, while allowing *_env / *_envs name fields."""
    if isinstance(value, dict):
        for key, child in value.items():
            key_str = str(key)
            child_path = f"{path}.{key_str}" if path else key_str
            lowered = key_str.lower()
            allowed_name_field = lowered.endswith(("_env", "_envs", "_var", "_vars"))
            if (
                isinstance(child, str)
                and child.strip()
                and _SECRET_KEY_RE.search(key_str)
                and not allowed_name_field
                and not is_placeholder(child)
            ):
                yield child_path, "疑似把密钥写进了 YAML"
            yield from _scan_secret_keys(child, child_path)
    elif isinstance(value, list):
        for idx, child in enumerate(value):
            yield from _scan_secret_keys(child, f"{path}[{idx}]")


def _is_abs_posix(path: str) -> bool:
    return isinstance(path, str) and path.startswith("/") and "\x00" not in path


def _norm_mount_path(value: str) -> str:
    normalized = posixpath.normpath(value)
    return "/" if normalized == "." else normalized


def _within(child: str, parent: str) -> bool:
    child_n = _norm_mount_path(child)
    parent_n = _norm_mount_path(parent)
    if parent_n == "/":
        return True
    return child_n == parent_n or child_n.startswith(parent_n.rstrip("/") + "/")


def _resolve_container_path(value: str) -> str:
    return _norm_mount_path(value)


def run_storage_check(repo: Path, doc: Path, skill_root: Path) -> Tuple[int, str]:
    script = skill_root.parent / "storage-planning" / "scripts" / "check_storage.sh"
    if not script.is_file():
        return 2, f"找不到 storage-planning 校验脚本: {script}"
    proc = subprocess.run(
        ["bash", str(script), "--doc", str(doc)],
        cwd=str(repo),
        capture_output=True,
        text=True,
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, output


def storage_warning_count(output: str) -> int:
    return sum(1 for line in output.splitlines() if "[WARN]" in line)


def _validate_common_files(
    review: Mapping[str, Any],
    repo: Path,
    ctx: Context,
) -> Dict[str, Path]:
    result: Dict[str, Path] = {}
    training = _map(review.get("training"), "train-infra review.training", ctx)
    for key in ("config", "launcher", "effective_config"):
        raw = _need_str(training, key, f"train-infra review.training.{key}", ctx)
        if not raw:
            continue
        path = resolve_repo_path(repo, raw)
        if not path.is_file():
            ctx.err(f"train-infra review.training.{key} 文件不存在: {path}")
        else:
            result[key] = path
        hash_key = f"{key}_sha256"
        expected = _need_str(training, hash_key, f"train-infra review.training.{hash_key}", ctx)
        if expected and not is_sha256(expected):
            ctx.err(f"train-infra review.training.{hash_key} 不是 sha256")
        if expected and path.is_file() and sha256_file(path) != expected:
            ctx.err(f"train-infra review.training.{key} 与记录的 sha256 不一致")
    return result


def review_errors(
    review: Any,
    repo: Path,
    ctx: Context,
    expected: Optional[Mapping[str, Any]] = None,
    label: str = "train-infra review",
) -> Dict[str, Any]:
    if not isinstance(review, dict):
        ctx.err(f"{label} 不是 JSON object")
        return {}
    if review.get("schema_version") != 1:
        ctx.err(f"{label}.schema_version 必须为 1")
    if review.get("status") != "passed":
        ctx.err(f"{label}.status 必须为 passed")
    _need_str(review, "reviewed_at", f"{label}.reviewed_at", ctx)
    _need_str(review, "reviewed_by", f"{label}.reviewed_by", ctx)

    git_part = _map(review.get("repo"), f"{label}.repo", ctx)
    commit = _need_str(git_part, "commit", f"{label}.repo.commit", ctx)
    if "dirty" not in git_part or not isinstance(git_part.get("dirty"), bool):
        ctx.err(f"{label}.repo.dirty 必须是 true/false")
        dirty = None
    else:
        dirty = git_part["dirty"]

    if git_part.get("commit") and is_placeholder(commit):
        ctx.err(f"{label}.repo.commit 仍是占位符")

    files = _validate_common_files(review, repo, ctx)

    storage = _map(review.get("storage"), f"{label}.storage", ctx)
    storage_doc = _need_str(storage, "doc", f"{label}.storage.doc", ctx)
    if storage_doc:
        doc_path = resolve_repo_path(repo, storage_doc)
        if not doc_path.is_file():
            ctx.err(f"{label}.storage.doc 不存在: {doc_path}")
        doc_hash = _need_str(storage, "doc_sha256", f"{label}.storage.doc_sha256", ctx)
        if doc_hash and doc_path.is_file() and sha256_file(doc_path) != doc_hash:
            ctx.err(f"{label}.storage.doc 与记录的 sha256 不一致")
    if storage.get("check") != "passed":
        ctx.err(f"{label}.storage.check 必须为 passed")

    container_paths = _map(
        review.get("container_paths"), f"{label}.container_paths", ctx
    )
    for key in ("model_weights", "dataset", "run_root"):
        value = _need_str(container_paths, key, f"{label}.container_paths.{key}", ctx)
        if value and not _is_abs_posix(value):
            ctx.err(f"{label}.container_paths.{key} 必须是容器内绝对路径")

    checks = _map(review.get("checks"), f"{label}.checks", ctx)
    required_checks = (
        "yaml_is_source_of_truth",
        "effective_config_matches",
        "model_weights_load_verified",
        "launcher_shell_syntax_ok",
        "launcher_dry_run_ok",
        "storage_compliant",
        "final_report_hook_present",
        "open_loop_ready",
    )
    for key in required_checks:
        if checks.get(key) is not True:
            ctx.err(f"{label}.checks.{key} 必须为 true（先完成 train-infra 审计）")

    artifacts = _map(review.get("artifacts"), f"{label}.artifacts", ctx)
    _need_str(artifacts, "final_report_hook", f"{label}.artifacts.final_report_hook", ctx)
    _need_str(artifacts, "open_loop_command", f"{label}.artifacts.open_loop_command", ctx)
    dry_run_log = _optional_str(
        artifacts, "dry_run_log", f"{label}.artifacts.dry_run_log", ctx
    )
    if dry_run_log:
        dry_path = resolve_repo_path(repo, dry_run_log)
        if not dry_path.is_file():
            ctx.err(f"{label}.artifacts.dry_run_log 不存在: {dry_path}")
    notes = _optional_str(review, "notes", f"{label}.notes", ctx)

    if expected:
        if expected.get("commit") and commit and commit != expected["commit"]:
            ctx.err(
                f"{label}.repo.commit={commit} 与 plan/当前代码 commit={expected['commit']} 不一致"
            )
        if "dirty" in expected and expected["dirty"] is not None and dirty != expected["dirty"]:
            ctx.err(
                f"{label}.repo.dirty={dirty} 与 plan/当前仓库 dirty={expected['dirty']} 不一致"
            )
        for key in ("config", "launcher", "effective_config"):
            exp_path = expected.get(key)
            path = files.get(key)
            if exp_path is not None and path is not None and path.resolve() != Path(exp_path).resolve():
                ctx.err(f"{label}.training.{key} 与 plan 指向不一致")
        for key in ("model_weights", "dataset", "run_root"):
            exp_value = expected.get(key)
            if exp_value and container_paths.get(key) != exp_value:
                ctx.err(
                    f"{label}.container_paths.{key}={container_paths.get(key)!r} "
                    f"与 plan={exp_value!r} 不一致"
                )

    return {
        "commit": commit,
        "dirty": dirty,
        "files": files,
        "container_paths": container_paths,
        "dry_run_log": dry_run_log,
        "notes": notes,
    }


def swanlab_evidence_errors(
    evidence: Any,
    repo: Path,
    ctx: Context,
    expected_logger: Optional[Path] = None,
    expected_commit: Optional[str] = None,
    label: str = "SwanLab API evidence",
) -> Dict[str, Any]:
    if not isinstance(evidence, dict):
        ctx.err(f"{label} 不是 JSON object")
        return {}
    if evidence.get("schema_version") != 1:
        ctx.err(f"{label}.schema_version 必须为 1")
    if evidence.get("status") != "passed":
        ctx.err(f"{label}.status 必须为 passed")
    _need_str(evidence, "checked_at", f"{label}.checked_at", ctx)
    version = _need_str(evidence, "swanlab_version", f"{label}.swanlab_version", ctx)
    if not version:
        ctx.err(f"{label} 缺少已安装 SwanLab 版本")
    python = _need_str(evidence, "python_executable", f"{label}.python_executable", ctx)
    if python and not Path(python).exists():
        ctx.warn(f"{label}.python_executable 在当前提交机上不存在: {python}")

    calls = evidence.get("calls")
    if not isinstance(calls, list) or not calls:
        ctx.err(f"{label}.calls 为空：没有找到 SwanLab API 调用，不能确认 API 正确")
        calls = []
    apis = {call.get("api") for call in calls if isinstance(call, dict)}
    for required in ("swanlab.init", "swanlab.log"):
        if required not in apis:
            ctx.err(f"{label}.calls 缺少 {required}")

    probe = _map(evidence.get("runtime_probe"), f"{label}.runtime_probe", ctx)
    if probe.get("status") != "passed":
        ctx.err(f"{label}.runtime_probe.status 必须为 passed")

    files = evidence.get("files")
    if not isinstance(files, list) or not files:
        ctx.err(f"{label}.files 为空")
        files = []
    resolved_files: List[Path] = []
    for idx, item in enumerate(files):
        item_label = f"{label}.files[{idx}]"
        if not isinstance(item, dict):
            ctx.err(f"{item_label} 必须是 object")
            continue
        raw_path = _need_str(item, "path", f"{item_label}.path", ctx)
        expected_hash = _need_str(item, "sha256", f"{item_label}.sha256", ctx)
        if not raw_path:
            continue
        path = resolve_repo_path(repo, raw_path)
        resolved_files.append(path)
        if not path.is_file():
            ctx.err(f"{item_label}.path 文件不存在: {path}")
            continue
        if expected_hash and not is_sha256(expected_hash):
            ctx.err(f"{item_label}.sha256 不是 sha256")
        elif expected_hash and sha256_file(path) != expected_hash:
            ctx.err(f"{item_label}.sha256 与当前源码不一致：重新运行 check_swanlab_api.py")

    if expected_logger is not None:
        if not any(path.resolve() == expected_logger.resolve() for path in resolved_files):
            ctx.err(
                f"{label}.files 未覆盖 training.tracking.swanlab.logger_file: {expected_logger}"
            )

    evidence_commit = evidence.get("repo_commit")
    if expected_commit and evidence_commit and evidence_commit != expected_commit:
        ctx.err(
            f"{label}.repo_commit={evidence_commit} 与 plan 的 repo_commit={expected_commit} "
            "不一致；重新跑 check_swanlab_api.py"
        )

    warnings = evidence.get("warnings")
    if isinstance(warnings, list):
        for warning in warnings:
            if isinstance(warning, str) and warning.strip():
                ctx.warn(f"SwanLab API: {warning.strip()}")

    return {"version": version, "files": resolved_files, "calls": calls}


def _validate_swanlab_tracking(
    root: Mapping[str, Any],
    ctx: Context,
    repo: Path,
    evidence: Mapping[str, Any],
    evidence_path: Path,
) -> None:
    tracking = _map(root.get("tracking"), "tracking", ctx)
    swanlab = _map(tracking.get("swanlab"), "tracking.swanlab", ctx)
    _need_str(swanlab, "project", "tracking.swanlab.project", ctx)
    _need_str(swanlab, "run_name", "tracking.swanlab.run_name", ctx)
    mode = _need_str(swanlab, "mode", "tracking.swanlab.mode", ctx)
    if mode and mode not in _SWANLAB_MODES:
        ctx.err(f"tracking.swanlab.mode 只能是 {sorted(_SWANLAB_MODES)}，当前: {mode}")
    workspace = _optional_str(swanlab, "workspace", "tracking.swanlab.workspace", ctx)
    api_key_env = _optional_str(
        swanlab, "api_key_env", "tracking.swanlab.api_key_env", ctx
    )
    if mode == "online" and not api_key_env:
        ctx.err("tracking.swanlab.mode=online 时必须指定 tracking.swanlab.api_key_env")
    if api_key_env and not _ENV_NAME_RE.match(api_key_env):
        ctx.err(f"tracking.swanlab.api_key_env 不是合法环境变量名: {api_key_env!r}")
    logger_raw = _need_str(
        swanlab, "logger_file", "tracking.swanlab.logger_file", ctx
    )
    logger = resolve_repo_path(repo, logger_raw) if logger_raw else None
    if logger is not None:
        if not logger.is_file():
            ctx.err(f"tracking.swanlab.logger_file 不存在: {logger}")
        else:
            covered = False
            for item in evidence.get("files", []) or []:
                if not isinstance(item, dict):
                    continue
                raw = item.get("path")
                if isinstance(raw, str) and raw and resolve_repo_path(repo, raw) == logger:
                    covered = True
                    break
            if not covered:
                ctx.err("SwanLab API evidence 未覆盖 tracking.swanlab.logger_file")

    dlc = _map(root.get("dlc"), "dlc", ctx)
    env = dlc.get("env") or {}
    if isinstance(env, dict):
        env_mode = env.get("SWANLAB_MODE")
        if env_mode is not None and str(env_mode).lower() != mode:
            ctx.err("dlc.env.SWANLAB_MODE 与 tracking.swanlab.mode 不一致")
        env_ws = env.get("SWANLAB_WORKSPACE")
        if env_ws is not None and workspace and str(env_ws) != workspace:
            ctx.err("dlc.env.SWANLAB_WORKSPACE 与 tracking.swanlab.workspace 不一致")
    _optional_str(
        swanlab, "evidence", "tracking.swanlab.evidence", ctx
    )
    # The plan's authoritative evidence lives in gates.swanlab_api; keeping a
    # second copy under tracking would drift, so we do not require one.
    _ = evidence_path


def _apply_dirty_checks(
    meta: Mapping[str, Any],
    repo: Path,
    ctx: Context,
    require_current_commit: bool,
) -> Tuple[Optional[str], Optional[bool]]:
    plan_commit = _need_str(meta, "repo_commit", "metadata.repo_commit", ctx)
    plan_dirty = _need_bool(meta, "repo_dirty", "metadata.repo_dirty", ctx)
    if plan_dirty:
        _need_str(meta, "dirty_reason", "metadata.dirty_reason", ctx)
    else:
        _optional_str(meta, "dirty_reason", "metadata.dirty_reason", ctx)

    current_commit, current_dirty, _ = git_info(repo)
    if current_commit is None:
        ctx.warn("当前目录不是 git 仓库：无法核对 repo_commit / repo_dirty")
    else:
        if require_current_commit and plan_commit and plan_commit != current_commit:
            ctx.err(
                f"metadata.repo_commit={plan_commit} 与当前 HEAD={current_commit} 不一致；"
                "请先切换到计划中的 commit，或重新生成/确认 plan"
            )
        if current_dirty is not None and plan_dirty != current_dirty:
            ctx.err(
                f"metadata.repo_dirty={plan_dirty} 与当前仓库状态={current_dirty} 不一致；"
                "plan 已过期，请重新生成并向使用者确认"
            )
        if current_dirty and plan_dirty and not str(meta.get("dirty_reason", "")).strip():
            ctx.err("当前仓库有未提交改动：必须填写 metadata.dirty_reason，并让使用者确认")
    return plan_commit, plan_dirty


def _validate_mounts(
    dlc: Mapping[str, Any],
    ctx: Context,
) -> List[Dict[str, Any]]:
    raw_mounts = dlc.get("mounts")
    if not isinstance(raw_mounts, list) or not raw_mounts:
        ctx.err("dlc.mounts 至少需要一项（模型权重挂载为必需）")
        return []
    mounts: List[Dict[str, Any]] = []
    names = set()
    paths: Dict[str, str] = {}
    for idx, raw in enumerate(raw_mounts):
        label = f"dlc.mounts[{idx}]"
        if not isinstance(raw, dict):
            ctx.err(f"{label} 必须是 mapping")
            continue
        name = _need_str(raw, "name", f"{label}.name", ctx)
        if name and not _SLUG_RE.match(name):
            ctx.err(f"{label}.name 只能是字母/数字/_.-，当前: {name!r}")
        if name in names:
            ctx.err(f"{label}.name 重复: {name!r}")
        names.add(name)
        role = _need_str(raw, "role", f"{label}.role", ctx)
        if role and role not in _ROLE_VALUES:
            ctx.err(f"{label}.role 只能是 {sorted(_ROLE_VALUES)}，当前: {role!r}")
        uri = _need_str(raw, "uri", f"{label}.uri", ctx)
        mount_path = _need_str(raw, "mount_path", f"{label}.mount_path", ctx)
        if mount_path and not _is_abs_posix(mount_path):
            ctx.err(f"{label}.mount_path 必须是容器内绝对路径")
        access = _need_str(raw, "access", f"{label}.access", ctx).lower()
        if access and access not in _ACCESS_VALUES:
            ctx.err(f"{label}.access 只能是 ro/rw，当前: {access!r}")
        options = _optional_str(raw, "options", f"{label}.options", ctx)
        role_arn = _optional_str(raw, "role_arn", f"{label}.role_arn", ctx)
        role_chain = _optional_str(raw, "role_chain", f"{label}.role_chain", ctx)
        enable_cache = raw.get("enable_cache")
        if enable_cache is not None and not isinstance(enable_cache, bool):
            ctx.err(f"{label}.enable_cache 必须是 true/false")
        if mount_path:
            normalized = _norm_mount_path(mount_path)
            if normalized in paths:
                ctx.err(
                    f"{label}.mount_path 与 {paths[normalized]} 重复: {normalized}"
                )
            paths[normalized] = label
        mounts.append(
            {
                "name": name,
                "role": role,
                "uri": uri,
                "mount_path": mount_path,
                "access": access,
                "options": options,
                "role_arn": role_arn,
                "role_chain": role_chain,
                "enable_cache": enable_cache,
            }
        )

    roles = {mount["role"] for mount in mounts}
    if "model" not in roles:
        ctx.err("dlc.mounts 缺少 role=model 的模型权重挂载")
    if not any(mount["role"] == "model" for mount in mounts):
        ctx.err("必须显式挂载模型权重（role: model），不能只依赖镜像内置权重")

    ordered = sorted(mounts, key=lambda item: len(item["mount_path"] or ""))
    for idx, mount in enumerate(ordered):
        for other in ordered[idx + 1 :]:
            if mount["mount_path"] and other["mount_path"] and _within(
                other["mount_path"], mount["mount_path"]
            ):
                if _norm_mount_path(other["mount_path"]) != _norm_mount_path(
                    mount["mount_path"]
                ):
                    ctx.warn(
                        "挂载点存在嵌套，容器内后挂载的顺序可能覆盖前一个: "
                        f"{mount['mount_path']} 与 {other['mount_path']}"
                    )
    return mounts


def _mount_covering(
    mounts: Sequence[Mapping[str, Any]], path: str
) -> Optional[Mapping[str, Any]]:
    candidates = [mount for mount in mounts if _within(path, mount["mount_path"])]
    if not candidates:
        return None
    return max(candidates, key=lambda item: len(_norm_mount_path(item["mount_path"])))


def _validate_paths_against_mounts(
    training: Mapping[str, Any],
    dlc: Mapping[str, Any],
    mounts: Sequence[Mapping[str, Any]],
    ctx: Context,
) -> None:
    model_path = _need_str(training, "model_weights_path", "training.model_weights_path", ctx)
    dataset_path = _need_str(training, "dataset_path", "training.dataset_path", ctx)
    run_root = _need_str(training, "run_root", "training.run_root", ctx)
    code_root = _need_str(training, "container_code_root", "training.container_code_root", ctx)
    container_config = _need_str(
        training, "container_config", "training.container_config", ctx
    )

    for label, value in (
        ("training.model_weights_path", model_path),
        ("training.dataset_path", dataset_path),
        ("training.run_root", run_root),
        ("training.container_code_root", code_root),
        ("training.container_config", container_config),
    ):
        if value and not _is_abs_posix(value):
            ctx.err(f"{label} 必须是容器内绝对路径")

    model_mount = _mount_covering(mounts, model_path) if model_path else None
    if model_path and model_mount is None:
        ctx.err(
            f"模型权重路径 {model_path} 没有被任何 dlc.mounts 覆盖；模型不会被挂载进容器"
        )
    elif model_mount is not None:
        if model_mount["role"] != "model":
            ctx.err(
                f"模型权重路径 {model_path} 落在 role={model_mount['role']} 的挂载里，"
                "应为 role=model"
            )
        if model_mount["access"] != "ro":
            ctx.warn(
                f"模型权重挂载 {model_mount['mount_path']} 是 rw；建议改为 ro，"
                "训练产物写到 role=output 的目录"
            )

    dataset_mount = _mount_covering(mounts, dataset_path) if dataset_path else None
    if dataset_path and dataset_mount is None:
        ctx.err(f"数据集路径 {dataset_path} 没有被任何 dlc.mounts 覆盖")
    elif dataset_mount is not None:
        if dataset_mount["role"] != "dataset":
            ctx.err(
                f"数据集路径 {dataset_path} 落在 role={dataset_mount['role']} 的挂载里，"
                "应为 role=dataset"
            )
        if dataset_mount["access"] != "ro":
            ctx.warn(
                f"数据集挂载 {dataset_mount['mount_path']} 是 rw；建议改为 ro"
            )

    output_mount = _mount_covering(mounts, run_root) if run_root else None
    if run_root and output_mount is None:
        ctx.err(f"产物根 {run_root} 没有被任何 dlc.mounts 覆盖")
    elif output_mount is not None:
        if output_mount["role"] != "output":
            ctx.err(
                f"产物根 {run_root} 落在 role={output_mount['role']} 的挂载里，"
                "应为 role=output"
            )
        if output_mount["access"] != "rw":
            ctx.err(f"产物根 {run_root} 所在挂载必须是 rw")

    delivery = dlc.get("code_delivery")
    if delivery == "mount":
        code_mount = _mount_covering(mounts, code_root) if code_root else None
        if code_root and code_mount is None:
            ctx.err(
                f"dlc.code_delivery=mount 时，训练代码根 {code_root} 必须被 role=code 的挂载覆盖"
            )
        elif code_mount is not None and code_mount["role"] != "code":
            ctx.err(
                f"训练代码根 {code_root} 落在 role={code_mount['role']} 的挂载里，"
                "应为 role=code"
            )
    elif delivery == "image":
        ctx.warn(
            "dlc.code_delivery=image：训练代码被打进镜像；请确认镜像里已有 "
            f"commit={dlc.get('image', '')} 对应的代码，容器启动命令不依赖未同步的宿主目录"
        )
    else:
        ctx.err("dlc.code_delivery 只能是 mount 或 image")

    if container_config:
        config_mount = _mount_covering(mounts, container_config)
        in_image_code = bool(code_root) and _within(container_config, code_root)
        if delivery == "mount" and config_mount is None:
            ctx.err(
                f"容器内训练配置 {container_config} 没有被任何挂载覆盖；"
                "请把 training.config 同步到挂载目录，或把 container_config 放到已挂载的代码目录"
            )
        elif delivery == "image" and config_mount is None and not in_image_code:
            ctx.err(
                "dlc.code_delivery=image 时，training.container_config 要么在镜像的 "
                "training.container_code_root 之下，要么位于另一个挂载目录中"
            )


def _validate_plan_gates(
    root: Mapping[str, Any],
    repo: Path,
    skill_root: Path,
    ctx: Context,
    run_live_storage: bool,
) -> Dict[str, Any]:
    gates = _map(root.get("gates"), "gates", ctx)
    result: Dict[str, Any] = {}

    storage = _map(gates.get("storage_planning"), "gates.storage_planning", ctx)
    if storage.get("status") != "passed":
        ctx.err("gates.storage_planning.status 必须为 passed（先使用 storage-planning）")
    doc_raw = _need_str(
        storage, "doc", "gates.storage_planning.doc", ctx
    )
    doc_path = resolve_repo_path(repo, doc_raw) if doc_raw else None
    doc_hash = _need_str(
        storage, "doc_sha256", "gates.storage_planning.doc_sha256", ctx
    )
    if doc_path is not None:
        if not doc_path.is_file():
            ctx.err(f"gates.storage_planning.doc 文件不存在: {doc_path}")
        elif doc_hash and doc_hash != sha256_file(doc_path):
            ctx.err("gates.storage_planning.doc_sha256 与当前 docs/storage.md 不一致")
    if run_live_storage and doc_path is not None and doc_path.is_file():
        rc, output = run_storage_check(repo, doc_path, skill_root)
        if rc != 0:
            tail = "\n".join(output.splitlines()[-35:])
            ctx.err(
                "storage-planning 校验未通过（先按 storage-planning 处理，"
                f"不得带着存储 FAIL 提交）:\n{tail}"
            )
        warning_count = storage_warning_count(output)
        if warning_count:
            ctx.warn(
                f"storage-planning 有 {warning_count} 条 [WARN]，请确认是否已向使用者说明并接受"
            )
        ctx.check(f"storage-planning: PASS（{warning_count} WARN）")
    result["storage_doc"] = doc_path

    train = _map(gates.get("train_infra"), "gates.train_infra", ctx)
    if train.get("status") != "passed":
        ctx.err("gates.train_infra.status 必须为 passed（先使用 train-infra 审核代码）")
    review_raw = _need_str(train, "review", "gates.train_infra.review", ctx)
    review_path = resolve_repo_path(repo, review_raw) if review_raw else None
    review_hash = _need_str(train, "review_sha256", "gates.train_infra.review_sha256", ctx)
    if review_path is not None:
        if not review_path.is_file():
            ctx.err(f"gates.train_infra.review 文件不存在: {review_path}")
        elif review_hash and review_hash != sha256_file(review_path):
            ctx.err("gates.train_infra.review_sha256 与当前审核记录不一致")
    result["review_path"] = review_path

    swan = _map(gates.get("swanlab_api"), "gates.swanlab_api", ctx)
    if swan.get("status") != "passed":
        ctx.err("gates.swanlab_api.status 必须为 passed（先确认 SwanLab API）")
    evidence_raw = _need_str(swan, "evidence", "gates.swanlab_api.evidence", ctx)
    evidence_path = resolve_repo_path(repo, evidence_raw) if evidence_raw else None
    evidence_hash = _need_str(
        swan, "evidence_sha256", "gates.swanlab_api.evidence_sha256", ctx
    )
    if evidence_path is not None:
        if not evidence_path.is_file():
            ctx.err(f"gates.swanlab_api.evidence 文件不存在: {evidence_path}")
        elif evidence_hash and evidence_hash != sha256_file(evidence_path):
            ctx.err("gates.swanlab_api.evidence_sha256 与当前 API 核对证据不一致")
    result["evidence_path"] = evidence_path
    return result


def validate_plan(
    plan_path: str | Path,
    repo_root: Optional[str | Path] = None,
    skill_root: Optional[str | Path] = None,
    run_live_storage: bool = True,
    require_current_commit: bool = True,
) -> ValidationResult:
    plan_file = Path(plan_path).resolve()
    data = load_plan(plan_file)
    repo = Path(repo_root).resolve() if repo_root else find_repo_root(plan_file.parent)
    skill = Path(skill_root).resolve() if skill_root else Path(__file__).resolve().parent.parent
    ctx = Context()
    result = ValidationResult(
        plan_path=plan_file,
        data=data,
        repo_root=repo,
        plan_sha256=sha256_file(plan_file),
    )

    for path, value in _walk_placeholders(data):
        ctx.err(f"{path} 仍是占位符: {value!r}")
    for path, message in _scan_secret_keys(data):
        ctx.err(f"{path}: {message}；请改用 dlc.secret_envs 引用宿主环境变量")
    for path, message in _scan_secret_assignments(data):
        ctx.err(f"{path}: {message}；请改用 dlc.secret_envs 引用宿主环境变量")

    if data.get("api_version") != API_VERSION:
        ctx.err(f"api_version 必须为 {API_VERSION}")
    if data.get("kind") != KIND:
        ctx.err(f"kind 必须为 {KIND}")

    meta = _map(data.get("metadata"), "metadata", ctx)
    run_id = _need_str(meta, "run_id", "metadata.run_id", ctx)
    if run_id and not _SLUG_RE.match(run_id):
        ctx.err("metadata.run_id 只能包含字母/数字/_.-，且以字母或数字开头")
    job_name = _need_str(meta, "job_name", "metadata.job_name", ctx)
    if job_name and not _SLUG_RE.match(job_name):
        ctx.err("metadata.job_name 只能包含字母/数字/_.-，且以字母或数字开头")
    created = _need_str(meta, "created_at", "metadata.created_at", ctx)
    if created:
        try:
            datetime.fromisoformat(created.replace("Z", "+00:00"))
        except ValueError:
            ctx.err("metadata.created_at 必须是 ISO 8601 时间")
    _optional_str(meta, "description", "metadata.description", ctx)
    plan_commit, plan_dirty = _apply_dirty_checks(
        meta, repo, ctx, require_current_commit
    )
    result.repo_commit = plan_commit
    result.repo_dirty = plan_dirty

    training = _map(data.get("training"), "training", ctx)
    config_raw = _need_str(training, "config", "training.config", ctx)
    launcher_raw = _need_str(training, "launcher", "training.launcher", ctx)
    config_path = resolve_repo_path(repo, config_raw) if config_raw else None
    launcher_path = resolve_repo_path(repo, launcher_raw) if launcher_raw else None
    config_sha = _need_str(training, "config_sha256", "training.config_sha256", ctx)
    launcher_sha = _need_str(training, "launcher_sha256", "training.launcher_sha256", ctx)
    if config_path is not None:
        if not config_path.is_file():
            ctx.err(f"training.config 文件不存在: {config_path}")
        elif config_sha and config_path.is_file() and sha256_file(config_path) != config_sha:
            ctx.err("training.config_sha256 与当前训练 YAML 不一致：配置已被修改，需重新确认计划")
    if launcher_path is not None:
        if not launcher_path.is_file():
            ctx.err(f"training.launcher 文件不存在: {launcher_path}")
        elif launcher_sha and launcher_path.is_file() and sha256_file(launcher_path) != launcher_sha:
            ctx.err("training.launcher_sha256 与当前启动器不一致：启动器已被修改，需重新确认计划")

    command = _need_str(training, "command", "training.command", ctx)
    if command and "\x00" in command:
        ctx.err("training.command 包含 NUL 字符")
    _need_str(training, "container_code_root", "training.container_code_root", ctx)
    _need_str(training, "container_config", "training.container_config", ctx)
    _need_str(training, "model_weights_path", "training.model_weights_path", ctx)
    _need_str(training, "dataset_path", "training.dataset_path", ctx)
    _need_str(training, "run_root", "training.run_root", ctx)

    gate_paths = _validate_plan_gates(
        data, repo, skill, ctx, run_live_storage=run_live_storage
    )

    review: Any = None
    if gate_paths.get("review_path") and gate_paths["review_path"].is_file():
        try:
            review = load_json(gate_paths["review_path"])
        except Exception as exc:
            ctx.err(f"无法读取 train-infra review: {exc}")
        if review is not None:
            review_errors(
                review,
                repo,
                ctx,
                expected={
                    "commit": plan_commit,
                    "dirty": plan_dirty,
                    "config": config_path,
                    "launcher": launcher_path,
                    "effective_config": None,
                    "model_weights": training.get("model_weights_path"),
                    "dataset": training.get("dataset_path"),
                    "run_root": training.get("run_root"),
                },
                label="train-infra review",
            )
            if isinstance(review, dict):
                training_review = review.get("training") or {}
                effective_raw = training_review.get("effective_config")
                if isinstance(effective_raw, str) and effective_raw:
                    effective_path = resolve_repo_path(repo, effective_raw)
                    if effective_path.is_file():
                        expected_hash = training_review.get("effective_config_sha256")
                        if expected_hash and sha256_file(effective_path) != expected_hash:
                            ctx.err("train-infra review 中的 effective_config 哈希不一致")
                    else:
                        ctx.err(f"effective_config 不存在: {effective_path}")
        ctx.check("train-infra: PASS（代码审计证据、训练 YAML/启动器哈希已锁定）")

    swanlab_evidence: Any = None
    if gate_paths.get("evidence_path") and gate_paths["evidence_path"].is_file():
        try:
            swanlab_evidence = load_json(gate_paths["evidence_path"])
        except Exception as exc:
            ctx.err(f"无法读取 SwanLab API evidence: {exc}")
        if swanlab_evidence is not None:
            logger_raw = (
                ((data.get("tracking") or {}).get("swanlab") or {}).get("logger_file")
                if isinstance(data.get("tracking"), dict)
                else None
            )
            logger_path = resolve_repo_path(repo, logger_raw) if isinstance(logger_raw, str) and logger_raw else None
            swanlab_evidence_errors(
                swanlab_evidence,
                repo,
                ctx,
                expected_logger=logger_path,
                expected_commit=plan_commit,
            )
        ctx.check("SwanLab API: PASS（签名核对 + disabled 运行探针）")

    dlc = _map(data.get("dlc"), "dlc", ctx)
    _need_str(dlc, "region", "dlc.region", ctx)
    _need_str(dlc, "endpoint", "dlc.endpoint", ctx)
    _need_str(dlc, "resource_id", "dlc.resource_id", ctx)
    _need_str(dlc, "image", "dlc.image", ctx)
    if dlc.get("job_type") != "PyTorchJob":
        ctx.err("dlc.job_type 目前只支持 PyTorchJob")
    accessibility = _need_str(dlc, "accessibility", "dlc.accessibility", ctx)
    if accessibility and accessibility not in {"PRIVATE", "PUBLIC"}:
        ctx.err("dlc.accessibility 只能是 PRIVATE 或 PUBLIC")
    priority = _need_int(dlc, "priority", "dlc.priority", ctx)
    if priority and not (1 <= priority <= 9):
        ctx.err("dlc.priority 必须在 1–9 之间")
    replicas = _need_int(dlc, "replicas", "dlc.replicas", ctx)
    if replicas and replicas < 1:
        ctx.err("dlc.replicas 必须 >= 1")
    gpus = _need_int(dlc, "gpus", "dlc.gpus", ctx)
    if gpus and gpus < 1:
        ctx.err("dlc.gpus 必须 >= 1")
    _need_str(dlc, "cpu", "dlc.cpu", ctx)
    _need_str(dlc, "memory", "dlc.memory", ctx)
    _need_str(dlc, "shared_memory", "dlc.shared_memory", ctx)
    _need_bool(dlc, "enable_rdma", "dlc.enable_rdma", ctx)
    _need_bool(
        dlc,
        "enable_error_monitoring",
        "dlc.enable_error_monitoring",
        ctx,
    )
    _optional_str(dlc, "workspace_id", "dlc.workspace_id", ctx)
    max_minutes = dlc.get("job_max_running_time_minutes", 0)
    if isinstance(max_minutes, bool) or not isinstance(max_minutes, int) or max_minutes < 0:
        ctx.err("dlc.job_max_running_time_minutes 必须是非负整数")
    _optional_str(dlc, "options", "dlc.options", ctx)
    delivery = _need_str(dlc, "code_delivery", "dlc.code_delivery", ctx)

    settings = dlc.get("settings")
    if settings is not None and not isinstance(settings, dict):
        ctx.err("dlc.settings 必须是 mapping（可选）")

    env = dlc.get("env")
    if env is None:
        env = {}
    elif not isinstance(env, dict):
        ctx.err("dlc.env 必须是 mapping（可选）")
        env = {}
    for key, value in env.items():
        if not isinstance(key, str) or not _ENV_NAME_RE.match(key):
            ctx.err(f"dlc.env 的变量名不合法: {key!r}")
        if isinstance(key, str) and _SECRET_KEY_RE.search(key):
            ctx.err(
                f"dlc.env.{key} 看起来是密钥；请把变量名放到 dlc.secret_envs，"
                "提交时从宿主环境注入，不要把值写进 YAML"
            )
        if not isinstance(value, (str, int, float, bool)):
            ctx.err(f"dlc.env.{key} 只能是标量")

    secret_envs = dlc.get("secret_envs")
    if secret_envs is None:
        secret_envs = []
    elif not isinstance(secret_envs, list):
        ctx.err("dlc.secret_envs 必须是 list（可选）")
        secret_envs = []
    seen_secret_envs = set()
    for name in secret_envs:
        if not isinstance(name, str) or not _ENV_NAME_RE.match(name):
            ctx.err(f"dlc.secret_envs 含非法变量名: {name!r}")
            continue
        if name in seen_secret_envs:
            ctx.err(f"dlc.secret_envs 重复: {name}")
        seen_secret_envs.add(name)
        if name in env:
            ctx.err(f"{name} 同时出现在 dlc.env 与 dlc.secret_envs，选一个")

    mounts = _validate_mounts(dlc, ctx)
    _validate_paths_against_mounts(training, dlc, mounts, ctx)

    vpc_id = _optional_str(dlc, "vpc_id", "dlc.vpc_id", ctx)
    switch_id = _optional_str(dlc, "switch_id", "dlc.switch_id", ctx)
    sg_id = _optional_str(dlc, "security_group_id", "dlc.security_group_id", ctx)
    if any((vpc_id, switch_id, sg_id)) and not all((vpc_id, switch_id, sg_id)):
        ctx.err("dlc.vpc_id / switch_id / security_group_id 必须同时填写或同时留空")
    if any(
        str(mount.get("uri", "")).startswith(("bmcpfs://", "cpfs://", "nas://"))
        for mount in mounts
    ) and not all((vpc_id, switch_id, sg_id)):
        ctx.err("挂载 CPFS/NAS 时必须填写 dlc.vpc_id / switch_id / security_group_id")
    default_route = _optional_str(dlc, "default_route", "dlc.default_route", ctx)
    if default_route and default_route not in {"eth0", "eth1"}:
        ctx.err("dlc.default_route 只能是 eth0 或 eth1")
    extended = dlc.get("extended_cidrs")
    if extended is not None:
        if not isinstance(extended, list) or not all(isinstance(item, str) for item in extended):
            ctx.err("dlc.extended_cidrs 必须是字符串列表（可选）")

    # tracking validation needs the loaded evidence
    if swanlab_evidence is not None:
        _validate_swanlab_tracking(
            data,
            ctx,
            repo,
            swanlab_evidence,
            gate_paths.get("evidence_path") or Path("."),
        )
        _validate_swanlab_call_consistency(data, swanlab_evidence, ctx)

    # Onine mode should carry the API key as a secret env reference.
    tracking = data.get("tracking") if isinstance(data.get("tracking"), dict) else {}
    swanlab = tracking.get("swanlab") if isinstance(tracking.get("swanlab"), dict) else {}
    if swanlab.get("mode") == "online":
        api_key_env = swanlab.get("api_key_env") or ""
        if api_key_env and api_key_env not in seen_secret_envs:
            ctx.err(
                f"tracking.swanlab.api_key_env={api_key_env} 必须出现在 dlc.secret_envs 中，"
                "由提交机注入，禁止写入 YAML"
            )

    if isinstance(review, dict) and isinstance(swanlab_evidence, dict):
        ctx.check("plan: 结构、挂载覆盖、路径归属与三个门禁均通过")

    result.errors = ctx.errors
    result.warnings = ctx.warnings
    result.checks = ctx.checks
    return result


def validate_review_only(
    review_path: str | Path,
    repo: Path,
    expected: Optional[Mapping[str, Any]] = None,
) -> Tuple[Optional[Dict[str, Any]], List[str], List[str]]:
    ctx = Context()
    path = Path(review_path).resolve()
    try:
        review = load_json(path)
    except Exception as exc:
        return None, [f"无法读取 train-infra review: {exc}"], []
    review_errors(review, repo, ctx, expected=expected)
    return review, ctx.errors, ctx.warnings


def validate_swanlab_evidence_only(
    evidence_path: str | Path,
    repo: Path,
    expected_logger: Optional[Path] = None,
) -> Tuple[Optional[Dict[str, Any]], List[str], List[str]]:
    ctx = Context()
    path = Path(evidence_path).resolve()
    try:
        evidence = load_json(path)
    except Exception as exc:
        return None, [f"无法读取 SwanLab API evidence: {exc}"], []
    swanlab_evidence_errors(evidence, repo, ctx, expected_logger=expected_logger)
    return evidence, ctx.errors, ctx.warnings


def build_job_request(
    data: Mapping[str, Any],
    secret_values: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Render a PAI-DLC CreateJob request body from a validated plan.

    When ``secret_values`` is None, secret environment values are replaced by a
    visible ``<redacted:NAME>`` marker; this makes dry-run output safe to paste.
    """
    metadata = data["metadata"]
    training = data["training"]
    dlc = data["dlc"]
    swanlab = ((data.get("tracking") or {}).get("swanlab") or {})
    mode = swanlab.get("mode", "online")
    workspace = swanlab.get("workspace") or ""

    primary_env: Dict[str, str] = {}
    for key, value in (dlc.get("env") or {}).items():
        primary_env[str(key)] = (
            str(value).lower() if isinstance(value, bool) else str(value)
        )
    if workspace:
        primary_env.setdefault("SWANLAB_WORKSPACE", workspace)

    custom_envs: List[Dict[str, Any]] = []
    for name in dlc.get("secret_envs") or []:
        if secret_values is None:
            value = f"<redacted:{name}>"
        else:
            value = secret_values.get(name, "")
        custom_envs.append({"Key": name, "Value": value, "Visible": "private"})

    data_sources: List[Dict[str, Any]] = []
    for mount in dlc.get("mounts") or []:
        item: Dict[str, Any] = {
            "Uri": mount["uri"],
            "MountPath": mount["mount_path"],
            "MountAccess": mount["access"].upper(),
        }
        if mount.get("options"):
            item["Options"] = mount["options"]
        if mount.get("role_arn"):
            item["RoleArn"] = mount["role_arn"]
        if mount.get("role_chain"):
            item["RoleChain"] = mount["role_chain"]
        if mount.get("enable_cache") is not None:
            item["EnableCache"] = bool(mount["enable_cache"])
        data_sources.append(item)

    settings: Dict[str, Any] = {
        "EnableRDMA": bool(dlc.get("enable_rdma")),
    }
    if dlc.get("enable_error_monitoring"):
        settings["EnableErrorMonitoringInAIMaster"] = True
        settings["ErrorMonitoringArgs"] = "enable_error_monitoring_in_ai_master=true"
    extra_settings = dlc.get("settings") or {}
    if isinstance(extra_settings, dict):
        settings.update(extra_settings)

    body: Dict[str, Any] = {
        "JobType": dlc["job_type"],
        "DisplayName": metadata["job_name"],
        "ResourceId": dlc["resource_id"],
        "Priority": dlc["priority"],
        "Accessibility": dlc["accessibility"],
        "UserCommand": training["command"],
        "JobSpecs": [
            {
                "Type": "Worker",
                "PodCount": dlc["replicas"],
                "Image": dlc["image"],
                "ResourceConfig": {
                    "CPU": str(dlc["cpu"]),
                    "GPU": str(dlc["gpus"]),
                    "Memory": dlc["memory"],
                    "SharedMemory": dlc["shared_memory"],
                },
            }
        ],
        "DataSources": data_sources,
        "Envs": primary_env,
        "CustomEnvs": custom_envs,
        "Settings": settings,
    }
    if metadata.get("description"):
        body["Description"] = metadata["description"]
    if dlc.get("workspace_id"):
        body["WorkspaceId"] = dlc["workspace_id"]
    if dlc.get("job_max_running_time_minutes"):
        body["JobMaxRunningTimeMinutes"] = dlc["job_max_running_time_minutes"]
    if dlc.get("options"):
        body["Options"] = dlc["options"]

    vpc = {
        "VpcId": dlc.get("vpc_id") or "",
        "SwitchId": dlc.get("switch_id") or "",
        "SecurityGroupId": dlc.get("security_group_id") or "",
    }
    if all(vpc.values()):
        user_vpc = dict(vpc)
        if dlc.get("default_route"):
            user_vpc["DefaultRoute"] = dlc["default_route"]
        if dlc.get("extended_cidrs"):
            user_vpc["ExtendedCIDRs"] = list(dlc["extended_cidrs"])
        body["UserVpc"] = user_vpc

    return body


def render_job_json(
    data: Mapping[str, Any], secret_values: Optional[Mapping[str, str]] = None
) -> str:
    return json.dumps(
        build_job_request(data, secret_values), ensure_ascii=False, indent=2, sort_keys=False
    ) + "\n"


def approval_path(plan_path: str | Path) -> Path:
    path = Path(plan_path)
    return path.with_name(path.name + ".approval.json")


def verify_approval(plan_path: str | Path) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    path = Path(plan_path).resolve()
    approval_file = approval_path(path)
    errors: List[str] = []
    if not approval_file.is_file():
        return None, [
            f"缺少确认记录 {approval_file.name}：必须先展示 plan 全文并获得使用者明确确认，"
            "再运行 approve_plan.py"
        ]
    try:
        approval = load_json(approval_file)
    except Exception as exc:
        return None, [f"无法读取确认记录: {exc}"]
    if not isinstance(approval, dict):
        return None, ["确认记录必须是 JSON object"]
    if approval.get("schema_version") != 1:
        errors.append("确认记录 schema_version 必须为 1")
    if approval.get("status") != "approved":
        errors.append("确认记录 status 必须为 approved")
    if not approval.get("approved_by"):
        errors.append("确认记录缺少 approved_by")
    if not approval.get("approved_at"):
        errors.append("确认记录缺少 approved_at")
    expected_hash = approval.get("plan_sha256")
    actual_hash = sha256_file(path)
    if expected_hash != actual_hash:
        errors.append(
            "确认记录与当前 plan 文件哈希不一致：plan 在确认后被修改，必须重新展示、重新确认"
        )
    if approval.get("plan") and Path(str(approval["plan"])).resolve() != path:
        errors.append("确认记录指向的 plan 路径与当前文件不一致")
    return approval, errors


def summarize_plan(data: Mapping[str, Any]) -> str:
    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    training = data.get("training") if isinstance(data.get("training"), dict) else {}
    dlc = data.get("dlc") if isinstance(data.get("dlc"), dict) else {}
    gates = data.get("gates") if isinstance(data.get("gates"), dict) else {}
    tracking = data.get("tracking") if isinstance(data.get("tracking"), dict) else {}
    swan = tracking.get("swanlab") if isinstance(tracking.get("swanlab"), dict) else {}
    lines = [
        f"RUN_ID       : {metadata.get('run_id', '')}",
        f"JOB_NAME     : {metadata.get('job_name', '')}",
        f"COMMIT       : {metadata.get('repo_commit', '')}"
        f" (dirty={metadata.get('repo_dirty', '')})",
        f"TRAIN CONFIG : {training.get('config', '')}",
        f"LAUNCHER     : {training.get('launcher', '')}",
        f"IMAGE        : {dlc.get('image', '')}",
        f"DLC RESOURCE : {dlc.get('resource_id', '')}  region={dlc.get('region', '')}",
        f"DLC SCALE    : replicas={dlc.get('replicas', '')} gpus/node={dlc.get('gpus', '')} "
        f"cpu={dlc.get('cpu', '')} mem={dlc.get('memory', '')} shm={dlc.get('shared_memory', '')}",
        f"CONTAINER    : {training.get('container_code_root', '')}",
        f"MODEL        : {training.get('model_weights_path', '')}",
        f"DATASET      : {training.get('dataset_path', '')}",
        f"RUN ROOT     : {training.get('run_root', '')}",
        f"SWANLAB      : project={swan.get('project', '')} mode={swan.get('mode', '')} "
        f"workspace={swan.get('workspace', '') or 'personal'}",
        "GATES        : "
        + ", ".join(
            f"{key}={(gates.get(key) or {}).get('status', 'missing')}"
            for key in ("storage_planning", "train_infra", "swanlab_api")
        ),
        "MOUNTS       :",
    ]
    mounts = dlc.get("mounts") if isinstance(dlc.get("mounts"), list) else []
    for mount in mounts:
        if not isinstance(mount, dict):
            continue
        lines.append(
            f"  - {str(mount.get('role', '')):8s} {mount.get('mount_path', '')} "
            f"<- {mount.get('uri', '')} ({mount.get('access', '')})"
        )
    return "\n".join(lines)


def _validate_swanlab_call_consistency(
    root: Mapping[str, Any],
    evidence: Mapping[str, Any],
    ctx: Context,
) -> None:
    tracking = root.get("tracking")
    swan = (
        tracking.get("swanlab")
        if isinstance(tracking, dict) and isinstance(tracking.get("swanlab"), dict)
        else {}
    )
    plan_mode = swan.get("mode")
    plan_project = swan.get("project")
    plan_workspace = swan.get("workspace") or ""
    for call in evidence.get("calls") or []:
        if not isinstance(call, dict) or call.get("api") != "swanlab.init":
            continue
        literals = call.get("literal_keywords") or {}
        if not isinstance(literals, dict):
            continue
        where = f"{call.get('file', '?')}:{call.get('line', '?')}"
        mode = literals.get("mode")
        if isinstance(mode, str) and plan_mode and mode != plan_mode:
            ctx.err(
                f"{where} swanlab.init(mode={mode!r}) 与 tracking.swanlab.mode={plan_mode!r} "
                "不一致；plan 的环境变量覆盖不了代码里的字面值"
            )
        project = literals.get("project")
        if isinstance(project, str) and plan_project and project != plan_project:
            ctx.err(
                f"{where} swanlab.init(project={project!r}) 与 tracking.swanlab.project="
                f"{plan_project!r} 不一致"
            )
        workspace = literals.get("workspace")
        if isinstance(workspace, str) and workspace != plan_workspace:
            ctx.err(
                f"{where} swanlab.init(workspace={workspace!r}) 与 tracking.swanlab.workspace="
                f"{plan_workspace!r} 不一致"
            )
