#!/usr/bin/env python3
"""Generate a DLC training-plan YAML from the three verified gate artifacts.

The generated file is a *draft*: DLC resource/image/mount/command fields are
intentionally placeholders that the agent fills from project facts.  The three
gates, host paths, file hashes and reviewed container paths are filled from the
evidence files, so the draft cannot silently drop those prerequisites.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
from planlib import (  # noqa: E402
    Context,
    atomic_write,
    display_path,
    find_repo_root,
    git_info,
    load_json,
    now_iso,
    resolve_repo_path,
    review_errors,
    run_storage_check,
    sha256_file,
    storage_warning_count,
    swanlab_evidence_errors,
)

_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_TEMPLATE = Path(__file__).resolve().parent.parent / "templates" / "dlc-training-plan.yaml"


def _dq(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)[1:-1]


def _fill(template: str, values: Dict[str, str]) -> str:
    text = template
    for key, value in values.items():
        text = text.replace("@@{}@@".format(key), value)
    leftovers = sorted(set(re.findall(r"@@[A-Z0-9_]+@@", text)))
    if leftovers:
        raise RuntimeError(f"template tokens left unfilled: {leftovers}")
    return text


def _review_path(review: Dict[str, Any], key: str, repo: Path) -> Optional[Path]:
    raw = ((review.get("training") or {}).get(key))
    if not isinstance(raw, str) or not raw:
        return None
    return resolve_repo_path(repo, raw)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="生成 DLC 训练计划 YAML（需要先完成 storage-planning/train-infra/SwanLab API 三个门禁）"
    )
    parser.add_argument("--repo", default=None, help="仓库根（默认 git root）")
    parser.add_argument("--run-id", required=True, help="RUN_ID")
    parser.add_argument("--job-name", default=None, help="DLC DisplayName（默认同 run-id）")
    parser.add_argument("--training-config", required=True, help="训练 YAML（相对 repo）")
    parser.add_argument("--launcher", required=True, help="训练 bash 启动器（相对 repo）")
    parser.add_argument("--logger-file", default=None, help="SwanLab logger 源码（相对 repo）")
    parser.add_argument("--storage-doc", default="docs/storage.md", help="存储规范文档")
    parser.add_argument(
        "--review",
        default="docs/dlc/train-infra-review.json",
        help="train-infra 审核记录",
    )
    parser.add_argument(
        "--swanlab-evidence",
        default="docs/dlc/swanlab-api-check.json",
        help="SwanLab API 证据 JSON",
    )
    parser.add_argument("--swanlab-project", default="", help="SwanLab project；不填则保留占位符")
    parser.add_argument(
        "--swanlab-mode",
        default="online",
        choices=("online", "local", "disabled", "offline"),
        help="SwanLab mode",
    )
    parser.add_argument("--swanlab-workspace", default="", help="SwanLab 组织 username（可空）")
    parser.add_argument("--api-key-env", default="SWANLAB_API_KEY", help="SwanLab API key 环境变量名")
    parser.add_argument("--description", default="", help="DLC 任务描述")
    parser.add_argument(
        "--out",
        default=None,
        help="输出 YAML；默认 docs/dlc/plans/<run-id>_<UTC timestamp>.yaml",
    )
    parser.add_argument("--force", action="store_true", help="覆盖已存在的输出文件")
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve() if args.repo else find_repo_root()
    if not _RUN_ID_RE.match(args.run_id):
        print("ERROR: --run-id 只能包含字母/数字/_.-，且以字母或数字开头", file=sys.stderr)
        return 2
    job_name = args.job_name or args.run_id
    if not _RUN_ID_RE.match(job_name):
        print("ERROR: --job-name 只能包含字母/数字/_.-，且以字母或数字开头", file=sys.stderr)
        return 2
    if not _ENV_RE.match(args.api_key_env):
        print(f"ERROR: --api-key-env 不是合法环境变量名: {args.api_key_env!r}", file=sys.stderr)
        return 2
    if args.swanlab_workspace and not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$", args.swanlab_workspace):
        print("ERROR: --swanlab-workspace 只能填组织 username（字母/数字/_.-）", file=sys.stderr)
        return 2

    config = resolve_repo_path(repo, args.training_config)
    launcher = resolve_repo_path(repo, args.launcher)
    storage_doc = resolve_repo_path(repo, args.storage_doc)
    review_path = resolve_repo_path(repo, args.review)
    evidence_path = resolve_repo_path(repo, args.swanlab_evidence)
    template_path = _TEMPLATE

    errors: List[str] = []
    warnings: List[str] = []
    for label, path in (
        ("training.config", config),
        ("training.launcher", launcher),
        ("storage doc", storage_doc),
        ("train-infra review", review_path),
        ("SwanLab API evidence", evidence_path),
        ("template", template_path),
    ):
        if not path.is_file():
            errors.append(f"{label} 不存在: {path}")
    if errors:
        for item in errors:
            print(f"ERROR: {item}", file=sys.stderr)
        return 1

    commit, dirty, _ = git_info(repo)
    if commit is None:
        print("ERROR: 无法读取 git HEAD；不能在无法锁定代码版本时生成 DLC 计划", file=sys.stderr)
        return 1

    skill_root = Path(__file__).resolve().parent.parent
    rc, storage_output = run_storage_check(repo, storage_doc, skill_root)
    if rc != 0:
        print("ERROR: storage-planning check_storage.sh 未通过:", file=sys.stderr)
        print("\n".join(storage_output.splitlines()[-30:]), file=sys.stderr)
        return 1
    storage_warn = storage_warning_count(storage_output)
    if storage_warn:
        warnings.append(f"storage-planning 有 {storage_warn} 条 [WARN]")

    try:
        review = load_json(review_path)
    except Exception as exc:
        print(f"ERROR: 无法读取 train-infra review: {exc}", file=sys.stderr)
        return 1
    if not isinstance(review, dict):
        print("ERROR: train-infra review 必须是 JSON object", file=sys.stderr)
        return 1
    ctx = Context()
    review_errors(review, repo, ctx)
    if ctx.errors:
        for item in ctx.errors:
            print(f"ERROR: train-infra review: {item}", file=sys.stderr)
        return 1
    review_commit = ((review.get("repo") or {}).get("commit"))
    review_dirty = ((review.get("repo") or {}).get("dirty"))
    if review_commit != commit:
        print(
            f"ERROR: train-infra review 的 commit={review_commit} 与当前 HEAD={commit} 不一致；"
            "重新审计/记录后再生成计划",
            file=sys.stderr,
        )
        return 1
    if review_dirty != bool(dirty):
        print(
            f"ERROR: train-infra review 的 dirty={review_dirty} 与当前仓库 dirty={bool(dirty)} "
            "不一致；plan 必须基于同一代码状态",
            file=sys.stderr,
        )
        return 1
    reviewed_config = _review_path(review, "config", repo)
    reviewed_launcher = _review_path(review, "launcher", repo)
    if reviewed_config != config:
        print(
            f"ERROR: train-infra review 指向 config={reviewed_config}，与 --training-config 不一致",
            file=sys.stderr,
        )
        return 1
    if reviewed_launcher != launcher:
        print(
            f"ERROR: train-infra review 指向 launcher={reviewed_launcher}，与 --launcher 不一致",
            file=sys.stderr,
        )
        return 1

    try:
        evidence = load_json(evidence_path)
    except Exception as exc:
        print(f"ERROR: 无法读取 SwanLab API evidence: {exc}", file=sys.stderr)
        return 1
    if not isinstance(evidence, dict):
        print("ERROR: SwanLab API evidence 必须是 JSON object", file=sys.stderr)
        return 1

    logger: Optional[Path] = None
    if args.logger_file:
        logger = resolve_repo_path(repo, args.logger_file)
    else:
        candidate_files = [
            item.get("path")
            for item in (evidence.get("files") or [])
            if isinstance(item, dict) and item.get("path")
        ]
        if len(candidate_files) == 1:
            logger = resolve_repo_path(repo, candidate_files[0])
        else:
            print(
                "ERROR: 无法自动确定 logger_file（证据里有 "
                f"{len(candidate_files)} 个文件）；请显式传 --logger-file",
                file=sys.stderr,
            )
            return 1
    if logger is None or not logger.is_file():
        print(f"ERROR: logger file 不存在: {logger}", file=sys.stderr)
        return 1

    ctx = Context()
    swanlab_evidence_errors(
        evidence,
        repo,
        ctx,
        expected_logger=logger,
        expected_commit=commit,
    )
    if ctx.errors:
        for item in ctx.errors:
            print(f"ERROR: SwanLab API evidence: {item}", file=sys.stderr)
        return 1
    warnings.extend(ctx.warnings)

    container_paths = review.get("container_paths") or {}
    if not isinstance(container_paths, dict):
        print("ERROR: train-infra review 缺少 container_paths", file=sys.stderr)
        return 1
    for key in ("model_weights", "dataset", "run_root"):
        if not isinstance(container_paths.get(key), str) or not container_paths[key]:
            print(f"ERROR: train-infra review 缺少 container_paths.{key}", file=sys.stderr)
            return 1

    dirty_reason = "<why-uncommitted-work-is-safe-to-submit>" if dirty else ""
    if dirty:
        warnings.append("仓库有未提交改动：计划里 dirty_reason 仍是占位符，必须填写后再确认")

    secret_block = (
        f"  secret_envs:\n    - {args.api_key_env}\n"
        if args.swanlab_mode == "online"
        else "  secret_envs: []\n"
    )
    workspace_line = (
        f"    SWANLAB_WORKSPACE: \"{_dq(args.swanlab_workspace)}\"\n"
        if args.swanlab_workspace
        else ""
    )
    api_key_env = args.api_key_env if args.swanlab_mode == "online" else ""
    project = args.swanlab_project or "<swanlab-project>"

    values = {
        "RUN_ID": _dq(args.run_id),
        "JOB_NAME": _dq(job_name),
        "CREATED_AT": now_iso(),
        "REPO_COMMIT": _dq(commit),
        "REPO_DIRTY": "true" if dirty else "false",
        "DIRTY_REASON": _dq(dirty_reason),
        "DESCRIPTION": _dq(args.description),
        "TRAINING_CONFIG": _dq(display_path(config, repo)),
        "CONFIG_SHA": sha256_file(config),
        "LAUNCHER": _dq(display_path(launcher, repo)),
        "LAUNCHER_SHA": sha256_file(launcher),
        "MODEL_WEIGHTS_PATH": _dq(container_paths["model_weights"]),
        "DATASET_PATH": _dq(container_paths["dataset"]),
        "RUN_ROOT": _dq(container_paths["run_root"]),
        "STORAGE_DOC": _dq(display_path(storage_doc, repo)),
        "STORAGE_DOC_SHA": sha256_file(storage_doc),
        "REVIEW": _dq(display_path(review_path, repo)),
        "REVIEW_SHA": sha256_file(review_path),
        "SWANLAB_EVIDENCE": _dq(display_path(evidence_path, repo)),
        "SWANLAB_EVIDENCE_SHA": sha256_file(evidence_path),
        "LOGGER_FILE": _dq(display_path(logger, repo)),
        "SWANLAB_PROJECT": _dq(project),
        "SWANLAB_MODE": args.swanlab_mode,
        "SWANLAB_WORKSPACE": _dq(args.swanlab_workspace),
        "SWANLAB_WORKSPACE_ENV_LINE": workspace_line,
        "SWANLAB_API_KEY_ENV": _dq(api_key_env),
        "SECRET_ENVS_BLOCK": secret_block,
    }

    try:
        rendered = _fill(template_path.read_text(encoding="utf-8"), values)
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.out:
        out = Path(args.out).expanduser()
        if not out.is_absolute():
            out = (repo / out).resolve()
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        out = (repo / "docs" / "dlc" / "plans" / f"{args.run_id}_{stamp}.yaml").resolve()
    if out.exists() and not args.force:
        print(f"ERROR: 输出文件已存在: {out}（确需覆盖加 --force）", file=sys.stderr)
        return 1

    atomic_write(out, rendered)
    print("DLC 训练计划草稿已生成")
    print(f"  plan        : {out}")
    print(f"  run_id      : {args.run_id}")
    print(f"  commit      : {commit} (dirty={bool(dirty)})")
    print(f"  training    : {display_path(config, repo)}")
    print(f"  launcher    : {display_path(launcher, repo)}")
    print(f"  logger      : {display_path(logger, repo)}")
    print(f"  swanlab     : {evidence.get('swanlab_version')} mode={args.swanlab_mode}")
    print(f"  storage     : PASS ({storage_warn} WARN)")
    print(f"  train-infra : PASS")
    print(f"  swanlab API : PASS")
    for warning in warnings:
        print(f"  WARN: {warning}")
    print(
        "下一步：编辑草稿中的 <...> 占位符（DLC 镜像/资源/挂载/容器路径/启动命令/"
        "SwanLab project 等），然后运行 validate_plan.py。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
