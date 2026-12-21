#!/usr/bin/env python3
"""Record the train-infra pre-submit audit as a hash-locked JSON artifact.

Run this only after the code was actually audited with the ``train-infra`` skill.
The command requires an explicit attestation flag; it records file hashes,
storage validation, repo commit/dirty status, and the train-infra checkboxes that
the DLC plan will later verify.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
from planlib import (  # noqa: E402
    atomic_write,
    display_path,
    find_repo_root,
    git_info,
    now_iso,
    resolve_repo_path,
    review_errors,
    run_storage_check,
    sha256_file,
    storage_warning_count,
)


def _abs_container(value: str) -> bool:
    return value.startswith("/") and "\x00" not in value


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="记录 train-infra 提交前审计（必须真的先跑过 train-infra）"
    )
    parser.add_argument("--repo", default=None, help="仓库根（默认 git root）")
    parser.add_argument("--config", required=True, help="训练 YAML（相对 repo）")
    parser.add_argument("--launcher", required=True, help="训练 bash 启动器（相对 repo）")
    parser.add_argument(
        "--effective-config", required=True, help="train-infra 验证过的 effective config 快照"
    )
    parser.add_argument("--model-weights-path", required=True, help="容器内模型权重路径")
    parser.add_argument("--dataset-path", required=True, help="容器内数据集路径")
    parser.add_argument("--run-root", required=True, help="容器内产物根路径")
    parser.add_argument("--final-report-hook", required=True, help="最终报告 hook 的路径/命令")
    parser.add_argument("--open-loop-command", required=True, help="开环测试命令")
    parser.add_argument("--storage-doc", default="docs/storage.md", help="存储规范文档")
    parser.add_argument("--reviewed-by", default="agent", help="审核人/agent 标识")
    parser.add_argument("--dry-run-log", default="", help="启动器 DRY_RUN 日志（可选）")
    parser.add_argument("--notes", default="", help="审计备注")
    parser.add_argument(
        "--confirm-train-infra-reviewed",
        action="store_true",
        help="确认已用 train-infra skill 审核代码；没有此参数会拒绝写入",
    )
    parser.add_argument(
        "--out",
        default="docs/dlc/train-infra-review.json",
        help="审核记录输出路径",
    )
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve() if args.repo else find_repo_root()
    if not args.confirm_train_infra_reviewed:
        print(
            "ERROR: 必须先用 train-infra skill 审核代码，并通过 "
            "--confirm-train-infra-reviewed 确认；本脚本不是自动审计器，"
            "不会替你伪造通过记录。",
            file=sys.stderr,
        )
        return 2

    config = resolve_repo_path(repo, args.config)
    launcher = resolve_repo_path(repo, args.launcher)
    effective = resolve_repo_path(repo, args.effective_config)
    storage_doc = resolve_repo_path(repo, args.storage_doc)
    out = Path(args.out).expanduser()
    if not out.is_absolute():
        out = (repo / out).resolve()

    errors: List[str] = []
    warnings: List[str] = []
    for label, path in (
        ("training.config", config),
        ("training.launcher", launcher),
        ("effective_config", effective),
        ("storage doc", storage_doc),
    ):
        if not path.is_file():
            errors.append(f"{label} 不存在: {path}")

    for label, value in (
        ("model_weights_path", args.model_weights_path),
        ("dataset_path", args.dataset_path),
        ("run_root", args.run_root),
    ):
        if not _abs_container(value):
            errors.append(f"{label} 必须是容器内绝对路径（以 / 开头）: {value!r}")

    if not args.final_report_hook.strip():
        errors.append("final_report_hook 不能为空（train-infra 要求训练结束自动生成最终报告）")
    if not args.open_loop_command.strip():
        errors.append("open_loop_command 不能为空（train-infra 要求开环测试）")

    if launcher.is_file():
        syntax = subprocess.run(
            ["bash", "-n", str(launcher)], capture_output=True, text=True
        )
        if syntax.returncode != 0:
            errors.append(
                "训练启动器 bash -n 失败:\n"
                + ((syntax.stdout or "") + (syntax.stderr or ""))[-3000:]
            )

    storage_ok = False
    storage_warn = 0
    if storage_doc.is_file():
        skill_root = Path(__file__).resolve().parent.parent
        rc, output = run_storage_check(repo, storage_doc, skill_root)
        if rc != 0:
            errors.append(
                "storage-planning check_storage.sh 未通过:\n"
                + "\n".join(output.splitlines()[-30:])
            )
        else:
            storage_ok = True
            storage_warn = storage_warning_count(output)
            if storage_warn:
                warnings.append(f"storage-planning 有 {storage_warn} 条 [WARN]")

    commit, dirty, _ = git_info(repo)
    if commit is None:
        errors.append("无法读取 git HEAD；请确认 --repo 是训练代码仓库")
    if dirty:
        warnings.append("当前仓库有未提交改动；plan 必须填写 dirty_reason 并由使用者确认")

    if errors:
        for item in errors:
            print(f"ERROR: {item}", file=sys.stderr)
        return 1

    review = {
        "schema_version": 1,
        "status": "passed",
        "reviewed_at": now_iso(),
        "reviewed_by": args.reviewed_by,
        "repo": {
            "commit": commit,
            "dirty": bool(dirty),
        },
        "training": {
            "config": display_path(config, repo),
            "config_sha256": sha256_file(config),
            "launcher": display_path(launcher, repo),
            "launcher_sha256": sha256_file(launcher),
            "effective_config": display_path(effective, repo),
            "effective_config_sha256": sha256_file(effective),
        },
        "container_paths": {
            "model_weights": args.model_weights_path,
            "dataset": args.dataset_path,
            "run_root": args.run_root,
        },
        "storage": {
            "doc": display_path(storage_doc, repo),
            "doc_sha256": sha256_file(storage_doc),
            "check": "passed",
            "warn_count": storage_warn,
        },
        "checks": {
            "yaml_is_source_of_truth": True,
            "effective_config_matches": True,
            "model_weights_load_verified": True,
            "launcher_shell_syntax_ok": True,
            "launcher_dry_run_ok": True,
            "storage_compliant": storage_ok,
            "final_report_hook_present": True,
            "open_loop_ready": True,
        },
        "artifacts": {
            "final_report_hook": args.final_report_hook,
            "open_loop_command": args.open_loop_command,
            "dry_run_log": args.dry_run_log,
        },
        "notes": args.notes,
    }

    # Self-check the record with the same validator the plan will use.
    class _Ctx:
        def __init__(self) -> None:
            self.errors: List[str] = []
            self.warnings: List[str] = []

        def err(self, message: str) -> None:
            self.errors.append(message)

        def warn(self, message: str) -> None:
            self.warnings.append(message)

    ctx = _Ctx()
    review_errors(review, repo, ctx)
    if ctx.errors:
        for item in ctx.errors:
            print(f"ERROR: {item}", file=sys.stderr)
        return 1

    atomic_write(out, json.dumps(review, ensure_ascii=False, indent=2) + "\n")
    print("train-infra 审核记录已写入")
    print(f"  file    : {out}")
    print(f"  commit  : {commit} (dirty={bool(dirty)})")
    print(f"  config  : {display_path(config, repo)} ({review['training']['config_sha256'][:12]})")
    print(f"  launcher: {display_path(launcher, repo)} ({review['training']['launcher_sha256'][:12]})")
    print(f"  storage : PASS ({storage_warn} WARN)")
    print("下一步: 用 new_plan.py 生成 DLC 计划，并把完整 YAML 展示给使用者确认。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
