#!/usr/bin/env python3
"""Validate a DLC training plan and all three prerequisite gates."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
from planlib import (  # noqa: E402
    summarize_plan,
    validate_plan,
)
from yaml_subset import YamlSubsetError  # noqa: E402


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="校验 DLC 训练计划（三个门禁、挂载覆盖、哈希与路径归属）"
    )
    parser.add_argument("plan", help="DLC 训练计划 YAML")
    parser.add_argument("--repo", default=None, help="仓库根（默认 git root）")
    parser.add_argument(
        "--no-live-storage",
        action="store_true",
        help="不重新运行 storage-planning 校验（仅调试用；正式确认/提交不要用）",
    )
    parser.add_argument("--json", action="store_true", help="额外输出 JSON（错误/警告/摘要）")
    args = parser.parse_args(argv)

    plan = Path(args.plan).expanduser().resolve()
    if not plan.is_file():
        print(f"ERROR: plan 不存在: {plan}", file=sys.stderr)
        return 1
    try:
        result = validate_plan(
            plan,
            repo_root=args.repo,
            run_live_storage=not args.no_live_storage,
        )
    except YamlSubsetError as exc:
        print(f"ERROR: YAML 解析失败: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"ERROR: 校验异常: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print(f"PLAN: {plan}")
    print(f"SHA256: {result.plan_sha256 or 'unknown'}")
    print("")
    print(summarize_plan(result.data))
    print("")
    for check in result.checks:
        print(f"  ✓ {check}")
    for warning in result.warnings:
        print(f"  WARN: {warning}")
    for error in result.errors:
        print(f"  FAIL: {error}", file=sys.stderr)

    if args.json:
        payload = {
            "ok": result.ok,
            "plan": str(plan),
            "plan_sha256": result.plan_sha256,
            "errors": result.errors,
            "warnings": result.warnings,
            "checks": result.checks,
            "summary": summarize_plan(result.data),
            "repo_commit": result.repo_commit,
            "repo_dirty": result.repo_dirty,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))

    if not result.ok:
        print(f"RESULT: FAIL ({len(result.errors)} errors, {len(result.warnings)} warnings)")
        return 1
    print(f"RESULT: PASS (0 errors, {len(result.warnings)} warnings)")
    print(
        "下一步：把完整 YAML + 上方摘要展示给使用者；只有使用者明确确认后，"
        "才运行 approve_plan.py。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
