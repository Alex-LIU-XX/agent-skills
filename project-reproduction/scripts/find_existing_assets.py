#!/usr/bin/env python3
"""find_existing_assets.py — 下载前扫描存储规范中已有的数据集 / 模型权重。

用法:
    python3 <skills>/project-reproduction/scripts/find_existing_assets.py --kind dataset --query <keyword>
    python3 <skills>/project-reproduction/scripts/find_existing_assets.py --kind weights --query <keyword>
    python3 <skills>/project-reproduction/scripts/find_existing_assets.py --kind all
    python3 <skills>/project-reproduction/scripts/find_existing_assets.py --json --kind all

行为:
    - 读取 <repo>/docs/storage.md 中 ```storage-config 代码块的
      root / tiers / weights_tiers / datasets_tiers；
    - dataset 只扫描 datasets_tiers；weights 只扫描 weights_tiers；all 两者都扫；
    - 无 --query 时列各分类目录的顶层条目；有 --query 时可重复，匹配相对路径
      包含任一关键词（忽略大小写）的条目，扫描深度由 --max-depth 控制；
      命中目录后不再展开其子项，避免同一资产被重复列出；
    - 只读，不下载、不修改文件；
    - 目录默认不统计递归大小（大目录很慢），加 --sizes 才统计；文件总是显示大小。

退出码:
    0 = 找到至少一个候选；1 = 没有匹配；2 = 参数 / 配置 / 路径错误。
仅依赖 Python 标准库。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, NoReturn


def die(msg: str) -> NoReturn:
    print(f"[FAIL] {msg}", file=sys.stderr)
    raise SystemExit(2)


def git_toplevel(start: Path) -> Path | None:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(start),
            capture_output=True,
            text=True,
            check=False,
        )
    except (OSError, ValueError):
        return None
    if proc.returncode == 0 and proc.stdout.strip():
        return Path(proc.stdout.strip()).resolve()
    return None


def resolve_repo(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    root = git_toplevel(Path.cwd())
    return root if root else Path.cwd().resolve()


def split_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def parse_storage_config(doc_path: Path) -> dict[str, str]:
    if not doc_path.is_file():
        die(
            f"未找到存储规范文档：{doc_path}。"
            "首次复现请先按 storage-planning 流程询问使用者并生成 docs/storage.md。"
        )
    text = doc_path.read_text(encoding="utf-8-sig")
    match = re.search(r"```storage-config\s*\n(.*?)\n```", text, re.DOTALL)
    if not match:
        die(f"{doc_path} 中没有找到 ```storage-config 代码块")
    config: dict[str, str] = {}
    for line in match.group(1).splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        config[key.strip()] = value.strip()
    return config


def validate_config(config: dict[str, str], doc_path: Path) -> tuple[Path, list[str], dict[str, list[str]]]:
    root_raw = config.get("root", "").strip()
    tiers = split_csv(config.get("tiers", ""))
    if not root_raw or not tiers:
        die(
            f"{doc_path} 的 storage-config 缺少 root 或 tiers；"
            "请先完成存储规范首次配置（不要猜路径）。"
        )
    if "<" in root_raw or ">" in root_raw or any("<" in t or ">" in t for t in tiers):
        die(f"{doc_path} 的 storage-config 仍有未替换的占位符")
    root = Path(root_raw).expanduser()
    if not root.is_absolute():
        die(f"storage-config.root 必须是绝对路径，当前为：{root_raw}")
    if not root.is_dir():
        die(f"存储根目录不存在：{root}（挂载未就绪，或 storage.md 与本机不匹配）")
    tier_map = {
        "weights": split_csv(config.get("weights_tiers", "")),
        "datasets": split_csv(config.get("datasets_tiers", "")),
    }
    return root, tiers, tier_map


def dir_size(path: Path) -> int:
    total = 0
    for dirpath, _dirnames, filenames in os.walk(path, followlinks=False):
        for name in filenames:
            try:
                total += os.lstat(os.path.join(dirpath, name)).st_size
            except OSError:
                continue
    return total


def entry_mtime(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")
    except OSError:
        return ""


def collect_tier_entries(
    tier_root: Path,
    *,
    queries: list[str],
    max_depth: int,
    with_sizes: bool,
    kind: str,
) -> list[dict[str, Any]]:
    if not tier_root.is_dir():
        die(f"存储分类目录不存在：{tier_root}（请先按 docs/storage.md 确认/创建）")

    lowered = [q.lower() for q in queries]
    results: list[dict[str, Any]] = []

    def add_entry(path: Path, display_path: Path) -> None:
        try:
            is_dir = path.is_dir()
        except OSError:
            is_dir = False
        size = None
        try:
            if is_dir:
                size = dir_size(path) if with_sizes else None
            else:
                size = path.stat().st_size
        except OSError:
            size = None
        results.append(
            {
                "kind": kind,
                "path": str(path),
                "relative": str(display_path),
                "type": "dir" if is_dir else "file",
                "size_bytes": size,
                "mtime": entry_mtime(path),
            }
        )

    if not lowered:
        try:
            entries = sorted(os.scandir(tier_root), key=lambda e: e.name.lower())
        except OSError as exc:
            die(f"无法读取分类目录 {tier_root}: {exc}")
        for entry in entries:
            add_entry(Path(entry.path), Path(entry.name))
        return results

    try:
        top_entries = sorted(os.scandir(tier_root), key=lambda e: e.name.lower())
    except OSError as exc:
        die(f"无法读取分类目录 {tier_root}: {exc}")

    stack: list[tuple[Path, Path, int]] = []
    for entry in reversed(top_entries):
        stack.append((Path(entry.path), Path(entry.name), 1))

    while stack:
        path, rel, depth = stack.pop()
        if any(q in rel.as_posix().lower() for q in lowered):
            add_entry(path, rel)
            # 命中的目录作为一个候选返回即可，不再展开子项，避免同一资产被重复列出。
            continue
        try:
            is_dir = path.is_dir() and not path.is_symlink()
        except OSError:
            is_dir = False
        if not is_dir or depth >= max_depth:
            continue
        try:
            children = sorted(os.scandir(path), key=lambda e: e.name.lower())
        except OSError:
            continue
        for child in reversed(children):
            stack.append((Path(child.path), rel / child.name, depth + 1))
    return results


def human_size(size: int | None) -> str:
    if size is None:
        return "-"
    value = float(size)
    units = ["B", "KB", "MB", "GB", "TB"]
    index = 0
    while value >= 1024 and index < len(units) - 1:
        value /= 1024
        index += 1
    return f"{value:.1f}{units[index]}" if index else f"{int(value)}B"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="扫描 docs/storage.md 指定的存储目录，查找已有数据集 / 模型权重（只读）。",
        epilog="下载前先跑本脚本；找到同名候选仍需核对版本、大小与完整性，不确定时询问使用者。",
    )
    parser.add_argument("--repo", help="宿主仓库根目录；默认从当前目录用 git 推导")
    parser.add_argument("--doc", help="存储规范文档；默认 <repo>/docs/storage.md")
    parser.add_argument(
        "--kind",
        choices=("dataset", "weights", "all"),
        default="all",
        help="dataset 查数据集目录、weights 查权重目录、all 两者都查（默认）",
    )
    parser.add_argument(
        "--query",
        action="append",
        default=[],
        help="要匹配的关键词（可重复；匹配相对路径，忽略大小写）",
    )
    parser.add_argument(
        "--max-depth",
        type=int,
        default=3,
        help="带 --query 时的扫描深度，1=仅顶层（默认 3）",
    )
    parser.add_argument("--sizes", action="store_true", help="对匹配到的目录递归统计大小（可能较慢）")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args(argv)

    if args.max_depth < 1:
        die("--max-depth 必须 >= 1")
    queries = [q.strip() for q in args.query if q.strip()]
    if args.query and not queries:
        die("--query 不能为空")

    repo = resolve_repo(args.repo)
    doc_path = Path(args.doc).expanduser().resolve() if args.doc else repo / "docs/storage.md"
    config = parse_storage_config(doc_path)
    root, _tiers, tier_map = validate_config(config, doc_path)

    requested: list[tuple[str, str]] = []
    if args.kind in ("dataset", "all"):
        requested.append(("datasets", "dataset"))
    if args.kind in ("weights", "all"):
        requested.append(("weights", "weights"))

    searched: list[dict[str, str]] = []
    results: list[dict[str, Any]] = []
    for group, _label in requested:
        tiers = tier_map[group]
        if not tiers:
            die(f"storage-config 未配置 {group}_tiers（--kind {args.kind} 需要它）")
        for tier in tiers:
            tier_root = root / tier
            searched.append({"group": group, "tier": tier, "path": str(tier_root)})
            results.extend(
                collect_tier_entries(
                    tier_root,
                    queries=queries,
                    max_depth=args.max_depth,
                    with_sizes=args.sizes,
                    kind=group,
                )
            )

    results.sort(key=lambda item: (item["kind"], item["path"].lower()))
    if args.json:
        payload = {
            "repo": str(repo),
            "storage_doc": str(doc_path),
            "root": str(root),
            "searched": searched,
            "queries": queries,
            "kind": args.kind,
            "count": len(results),
            "results": results,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"存储规范: {doc_path}")
        print(f"存储根: {root}")
        for item in searched:
            print(f"搜索 {item['group']}: {item['path']}")
        mode = f"关键词={queries}" if queries else "列出顶层条目"
        print(f"模式: {mode}（max_depth={args.max_depth}, sizes={args.sizes}）")
        if not results:
            print("未找到匹配的已有资产。")
        else:
            print(f"找到 {len(results)} 个候选：")
            for item in results:
                print(
                    f"  [{item['kind']}] {item['type']:<4} {item['path']}  "
                    f"size={human_size(item['size_bytes'])}  mtime={item['mtime']}"
                )
            print("注意：候选只代表路径匹配；下载/复用前请核对版本、大小与完整性。")

    return 0 if results else 1


if __name__ == "__main__":
    sys.exit(main())
