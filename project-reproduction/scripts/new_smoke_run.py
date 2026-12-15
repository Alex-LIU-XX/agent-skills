#!/usr/bin/env python3
"""new_smoke_run.py — 为一次复现创建 smoke 运行目录与运行记录。

用法:
    python3 <skills>/project-reproduction/scripts/new_smoke_run.py
    python3 <skills>/project-reproduction/scripts/new_smoke_run.py --stage smoke --label first-pass
    python3 <skills>/project-reproduction/scripts/new_smoke_run.py --dry-run

行为:
    - 读取 <repo>/docs/storage.md 的 storage-config（root / tiers / weights_tiers / datasets_tiers）；
    - smoke 目录固定取 <root>/smoke（要求 tiers 中有 smoke 且磁盘目录已存在）；
    - 在 smoke 根下创建直接子目录：
        <project>__<stage>__<YYYYMMDD-HHMMSS>[-<label>]/
      内含 logs/ configs/ checkpoints/ eval/ outputs/ tmp/ 与 repro-run.md；
    - 不创建不存在的存储根或 smoke 顶层目录；只创建本次 run 目录及其子目录；
    - 只替换模板中的已知元信息占位符，其余字段由使用者/agent 后续填写。

退出码:
    0 = 创建成功或 --dry-run 预览成功；2 = 参数 / 配置 / 文件错误。
仅依赖 Python 标准库。
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import NoReturn

SUBDIRS = ("logs", "configs", "checkpoints", "eval", "outputs", "tmp")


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


def validate_config(config: dict[str, str], doc_path: Path) -> tuple[Path, list[str]]:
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
    return root, tiers


def sanitize(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[^\w.-]+", "-", value.strip(), flags=re.UNICODE).strip(".-")
    return cleaned or fallback


def human_size(size: int) -> str:
    value = float(size)
    units = ["B", "KB", "MB", "GB", "TB"]
    index = 0
    while value >= 1024 and index < len(units) - 1:
        value /= 1024
        index += 1
    return f"{value:.1f}{units[index]}" if index else f"{int(value)}B"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="在存储规范的 smoke 目录下创建一次复现的隔离运行目录（默认只创建 run 子目录）。",
        epilog="若存储根或 smoke 顶层目录尚未存在，脚本会停下；请先按 docs/storage.md 确认/创建。",
    )
    parser.add_argument("--repo", help="宿主仓库根目录；默认从当前目录用 git 推导")
    parser.add_argument("--doc", help="存储规范文档；默认 <repo>/docs/storage.md")
    parser.add_argument("--project", help="项目名（默认取仓库目录名；会被清洗为安全文件名）")
    parser.add_argument(
        "--stage",
        default="repro",
        help="阶段标签，如 env / smoke / open-loop / closed-loop / repro（默认 repro）",
    )
    parser.add_argument("--label", default="", help="可选附加标签，如 first-pass")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划路径，不创建")
    args = parser.parse_args(argv)

    repo = resolve_repo(args.repo)
    doc_path = Path(args.doc).expanduser().resolve() if args.doc else repo / "docs/storage.md"
    config = parse_storage_config(doc_path)
    root, tiers = validate_config(config, doc_path)
    root = root.resolve()

    if "smoke" not in tiers:
        die(
            "storage-config 的 tiers 中没有 smoke；"
            "请与使用者确认冒烟目录并把 smoke 加入 docs/storage.md 的 tiers，"
            "本 skill 的复现产物固定落到 <root>/smoke/。"
        )
    smoke_dir = root / "smoke"

    try:
        smoke_dir.relative_to(root)
    except ValueError:
        die(f"smoke 目录必须在存储根内：{smoke_dir}（root={root}）")
    if not smoke_dir.is_dir():
        die(f"smoke 目录不存在：{smoke_dir}；请先确认存储规范并创建该目录，脚本不会擅自创建")

    project = sanitize(args.project or repo.name, "project")
    stage = sanitize(args.stage, "repro")
    label = sanitize(args.label, "") if args.label else ""
    now = datetime.now()
    timestamp = now.strftime("%Y%m%d-%H%M%S")
    base_name = f"{project}__{stage}__{timestamp}"
    if label:
        base_name = f"{base_name}__{label}"

    run_dir = smoke_dir / base_name
    suffix = 1
    while run_dir.exists():
        suffix += 1
        run_dir = smoke_dir / f"{base_name}-{suffix}"

    template_path = Path(__file__).resolve().parent.parent / "templates" / "repro-run.md"
    if not template_path.is_file():
        die(f"运行记录模板不存在：{template_path}")

    if args.dry_run:
        print("[DRY-RUN] 将创建以下 smoke 运行目录（未写入磁盘）：")
        print(f"  {run_dir}")
        for subdir in SUBDIRS:
            print(f"    {subdir}/")
        print(f"    repro-run.md")
        return 0

    try:
        run_dir.mkdir(parents=False, exist_ok=False)
        for subdir in SUBDIRS:
            (run_dir / subdir).mkdir()
    except OSError as exc:
        die(f"创建运行目录失败：{exc}")

    template = template_path.read_text(encoding="utf-8")
    replacements = {
        "{{PROJECT}}": project,
        "{{STAGE}}": stage,
        "{{RUN_ID}}": run_dir.name,
        "{{RUN_DIR}}": str(run_dir),
        "{{DATE}}": now.strftime("%Y-%m-%d %H:%M:%S"),
    }
    for token, value in replacements.items():
        template = template.replace(token, value)
    try:
        (run_dir / "repro-run.md").write_text(template, encoding="utf-8")
    except OSError as exc:
        die(f"写入运行记录失败：{exc}")

    free = shutil.disk_usage(smoke_dir).free
    print(f"存储规范: {doc_path}")
    print(f"存储根: {root}")
    print(f"smoke 根: {smoke_dir}")
    print(f"已创建运行目录: {run_dir}")
    print(f"运行记录: {run_dir / 'repro-run.md'}")
    print(f"磁盘可用空间: {human_size(free)}")
    print("提示：后续所有复现产物默认写入此目录；原始数据集/权重放存储规范对应分类目录。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
