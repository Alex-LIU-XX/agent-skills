#!/usr/bin/env python3
"""Write a hash-locked approval record after the user explicitly confirms the plan.

This script deliberately does not present the plan for the agent.  The skill
requires the agent to show the full YAML, ask the user, and only then invoke
this command with --user-confirmed.  Submission will refuse to run without a
matching approval record.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
from planlib import (  # noqa: E402
    approval_path,
    atomic_write,
    now_iso,
    sha256_file,
    summarize_plan,
    validate_plan,
    verify_approval,
)
from yaml_subset import YamlSubsetError  # noqa: E402


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="在获得使用者明确确认后，为 DLC 训练计划写入 approval 记录"
    )
    parser.add_argument("plan", help="已展示给使用者确认的 DLC 训练计划 YAML")
    parser.add_argument("--repo", default=None, help="仓库根（默认 git root）")
    parser.add_argument("--approved-by", required=True, help="确认人标识")
    parser.add_argument("--note", default="", help="确认备注（可选）")
    parser.add_argument(
        "--user-confirmed",
        action="store_true",
        help="确认已完成展示并获得使用者明确同意；缺少此参数会拒绝写入",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="已有不同哈希的旧确认记录时，强制写入新确认（必须重新确认过新内容）",
    )
    args = parser.parse_args(argv)

    plan = Path(args.plan).expanduser().resolve()
    if not args.user_confirmed:
        print(
            "ERROR: 未提供 --user-confirmed。必须先向使用者展示完整 YAML 并取得明确确认；"
            "不能由 agent 自行确认。",
            file=sys.stderr,
        )
        return 2
    if not plan.is_file():
        print(f"ERROR: plan 不存在: {plan}", file=sys.stderr)
        return 1
    try:
        result = validate_plan(plan, repo_root=args.repo)
    except YamlSubsetError as exc:
        print(f"ERROR: YAML 解析失败: {exc}", file=sys.stderr)
        return 1
    if not result.ok:
        for item in result.errors:
            print(f"ERROR: {item}", file=sys.stderr)
        return 1

    plan_hash = sha256_file(plan)
    approval_file = approval_path(plan)
    if approval_file.is_file():
        existing, existing_errors = verify_approval(plan)
        if existing and not existing_errors and existing.get("plan_sha256") == plan_hash:
            print(f"计划已经确认过，无需重复写入: {approval_file}")
            print(f"PLAN_SHA256={plan_hash}")
            return 0
        if not args.force:
            print(
                f"ERROR: 已存在旧确认记录但当前 plan 已变化: {approval_file}\n"
                "请重新把当前 YAML 展示给使用者确认，确认无误后加 --force 写入新确认。",
                file=sys.stderr,
            )
            return 1

    approval = {
        "schema_version": 1,
        "status": "approved",
        "plan": str(plan),
        "plan_sha256": plan_hash,
        "approved_at": now_iso(),
        "approved_by": args.approved_by,
        "note": args.note,
        "summary": summarize_plan(result.data),
    }
    atomic_write(approval_file, json.dumps(approval, ensure_ascii=False, indent=2) + "\n")
    print("DLC 训练计划已确认并锁定")
    print(f"  plan       : {plan}")
    print(f"  plan_sha256: {plan_hash}")
    print(f"  approval   : {approval_file}")
    print(f"  approved_by: {args.approved_by}")
    print(
        "下一步：可选 submit_dlc.py --dry-run 看脱敏后的 DLC 请求；"
        "确认要提交时运行 submit_dlc.py --submit。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
