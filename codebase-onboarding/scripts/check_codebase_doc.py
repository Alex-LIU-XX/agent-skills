#!/usr/bin/env python3
"""check_codebase_doc.py — 校验人类阅读版代码库导览文档。

用法:
    python3 <skills>/codebase-onboarding/scripts/check_codebase_doc.py docs/codebase-overview.md
    python3 <skills>/codebase-onboarding/scripts/check_codebase_doc.py --repo-root <repo> docs/codebase-overview.md
    python3 <skills>/codebase-onboarding/scripts/check_codebase_doc.py docs/project-a.md docs/project-b.md

检查项:
    - 文档位于 <repo>/docs/ 下；
    - 12 个固定二级标题按顺序出现，且每节有实际内容（允许写“不适用：原因”）；
    - 元信息表含必需字段，日期与文档状态格式合法；
    - 无残留 {{...}} 占位符、HTML 模板注释或独立 TODO/TBD/FIXME 占位行；
    - 文档内相对 Markdown 链接（含图片）目标存在。

退出码:
    0 = 所有文档通过（可有警告）；1 = 至少一份文档存在错误。
仅依赖 Python 标准库；只读检查，不修改文件。
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

REQUIRED_SECTIONS = [
    "1. 先读这里",
    "2. 这个项目是什么",
    "3. 五分钟跑起来",
    "4. 仓库里有什么",
    "5. 它是怎么工作的",
    "6. 几个必须懂的概念",
    "7. 跟着一条数据走一遍",
    "8. 配置、依赖与边界",
    "9. 想改东西时看哪里",
    "10. 推荐阅读路线",
    "11. 已知问题与待验证事项",
    "12. 证据与更新记录",
]

TEMPLATE_HINT = "templates/codebase-overview.md"
REQUIRED_META = ["项目", "代码版本", "覆盖范围", "读者", "最近核对", "文档状态"]
ALLOWED_STATUS = {"draft", "complete"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
PLACEHOLDER_RE = re.compile(r"\{\{|\}\}")
TODO_LINE_RE = re.compile(r"(?i)^\s*(?:[-*]\s*)?(?:TODO|TBD|FIXME)\s*(?:[:：].*)?$")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
H2_RE = re.compile(r"^##(?!#)\s+(.+?)\s*$")
SUBHEADING_RE = re.compile(r"^\s*#{3,6}\s+")
RULE_RE = re.compile(r"^\s*[-*_]{3,}\s*$")
LINK_RE = re.compile(r"!?\[[^\]]*\]\(\s*(<[^>]+>|[^)\s]+)")
SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def err(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


def strip_comments(text: str) -> str:
    """删除 HTML 注释，但保留其间的换行，避免后续错误行号漂移。"""
    return COMMENT_RE.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def strip_fenced_code(text: str) -> str:
    """把围栏代码块内容替换为空行，保留行号。"""
    out: list[str] = []
    fence = ""
    for line in text.splitlines():
        m = FENCE_RE.match(line)
        if m:
            marker = m.group(1)
            if not fence:
                fence = marker
            elif marker[0] == fence[0] and len(marker) >= len(fence):
                fence = ""
            out.append("")
            continue
        out.append("" if fence else line)
    return "\n".join(out)


def strip_inline_code(line: str) -> str:
    return re.sub(r"`+[^`\n]*`+", "", line)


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


def resolve_repo_root(doc_path: Path, given: str | None) -> Path:
    if given:
        return Path(given).expanduser().resolve()
    start = doc_path.parent if doc_path.parent.exists() else Path.cwd()
    root = git_toplevel(start) or git_toplevel(Path.cwd())
    return root if root else Path.cwd().resolve()


def parse_meta(meta_zone: str) -> dict[str, str]:
    meta: dict[str, str] = {}
    for line in meta_zone.splitlines():
        stripped = line.strip()
        if not (stripped.startswith("|") and stripped.endswith("|")):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if len(cells) < 2:
            continue
        key = cells[0].strip("*_ ").strip()
        value = " | ".join(cells[1:]).strip()
        if not key or not value or set(value) <= set("-: "):
            continue
        meta[key] = value
    return meta


def parse_h2(text_without_code: str) -> list[tuple[int, str]]:
    """返回 (行号, 标题) 列表；行号从 1 开始。"""
    found: list[tuple[int, str]] = []
    for lineno, line in enumerate(text_without_code.splitlines(), 1):
        m = H2_RE.match(line)
        if m:
            found.append((lineno, m.group(1).strip().rstrip("#").strip()))
    return found


def check_sections(
    raw_without_comments: str,
    without_code: str,
    report: Report,
) -> None:
    found = parse_h2(without_code)
    if not found:
        report.err(f"未找到任何二级标题；请从 {TEMPLATE_HINT} 开始填写")
        return

    first_seen: dict[str, tuple[int, int]] = {}
    for order, (lineno, title) in enumerate(found):
        if title in first_seen:
            report.err(f"第 {lineno} 行：二级标题重复：## {title}")
        else:
            first_seen[title] = (order, lineno)
        if title not in REQUIRED_SECTIONS:
            report.warn(f"第 {lineno} 行：出现模板之外的二级标题：## {title}")

    for title in REQUIRED_SECTIONS:
        if title not in first_seen:
            report.err(f"缺少固定二级标题：## {title}")

    present_orders = [
        first_seen[title][0] for title in REQUIRED_SECTIONS if title in first_seen
    ]
    if present_orders != sorted(present_orders):
        report.err(
            f"固定二级标题顺序不符合模板；请按编号 1–{len(REQUIRED_SECTIONS)} 排列"
        )

    lines = raw_without_comments.splitlines()
    heading_lines = [lineno for lineno, _ in found] + [len(lines) + 1]
    for order, (lineno, title) in enumerate(found):
        if title not in REQUIRED_SECTIONS or first_seen.get(title, (-1, -1))[0] != order:
            continue
        next_heading = heading_lines[order + 1] if order + 1 < len(heading_lines) else len(lines) + 1
        body_lines = lines[lineno: next_heading - 1]
        content_lines = [
            ln
            for ln in body_lines
            if not SUBHEADING_RE.match(ln) and not RULE_RE.match(ln)
        ]
        if not "\n".join(content_lines).strip():
            report.err(f"第 {lineno} 行：章节内容为空：## {title}（不适用请写「不适用：原因」）")


def check_meta(raw_without_comments: str, report: Report) -> None:
    first_h2 = next(
        (i for i, line in enumerate(raw_without_comments.splitlines(), 1) if H2_RE.match(line)),
        len(raw_without_comments.splitlines()) + 1,
    )
    meta_zone = "\n".join(raw_without_comments.splitlines()[: first_h2 - 1])
    meta = parse_meta(meta_zone)

    for key in REQUIRED_META:
        if key not in meta:
            report.err(f"元信息表缺少字段：{key}")
            continue
        value = meta[key].strip().strip("`").strip()
        if not value:
            report.err(f"元信息字段为空：{key}")

    date_value = meta.get("最近核对", "").strip().strip("`").strip()
    if date_value and not DATE_RE.match(date_value):
        report.err(f"元信息「最近核对」应为 YYYY-MM-DD，实际为：{date_value}")

    status = meta.get("文档状态", "").strip().strip("`").strip().lower()
    if status and status not in ALLOWED_STATUS:
        report.err(
            "元信息「文档状态」只能是 draft 或 complete，"
            f"实际为：{meta.get('文档状态', '')}"
        )


def check_placeholders(raw: str, without_code: str, report: Report) -> None:
    if "<!--" in raw:
        report.err("存在未清理的 HTML 注释（模板说明需在成稿前删除）")
    if PLACEHOLDER_RE.search(raw):
        report.err("存在未替换的 {{...}} 占位符")
    for lineno, line in enumerate(without_code.splitlines(), 1):
        if TODO_LINE_RE.match(line):
            report.err(f"第 {lineno} 行：存在 TODO/TBD/FIXME 占位行，请改写成具体风险或未知项")


def check_links(
    doc_path: Path,
    without_code: str,
    report: Report,
) -> None:
    for lineno, line in enumerate(without_code.splitlines(), 1):
        if not line.strip():
            continue
        plain = strip_inline_code(line)
        for match in LINK_RE.finditer(plain):
            target = match.group(1).strip()
            if target.startswith("<") and target.endswith(">"):
                target = target[1:-1].strip()
            if not target or target.startswith("#") or target.startswith("//"):
                continue
            if SCHEME_RE.match(target) or target.startswith("/"):
                continue
            path_part = target.split("#", 1)[0].split("?", 1)[0]
            if not path_part:
                continue
            decoded = unquote(path_part)
            candidate = (doc_path.parent / decoded).resolve()
            if not candidate.exists():
                report.err(f"第 {lineno} 行：相对链接目标不存在：{target}")


def run_checks(doc_path: Path, repo_root: Path) -> Report:
    report = Report()

    if not repo_root.is_dir():
        report.err(f"仓库根目录不存在：{repo_root}")
        return report

    try:
        rel = doc_path.relative_to(repo_root)
    except ValueError:
        rel = None
    if rel is None or not rel.parts or rel.parts[0] != "docs":
        report.err(f"文档必须位于 <repo>/docs/ 下；当前路径：{doc_path}")

    if not doc_path.exists():
        report.err(f"文档不存在：{doc_path}")
        return report
    if not doc_path.is_file():
        report.err(f"文档不是文件：{doc_path}")
        return report

    try:
        raw = doc_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        report.err(f"无法读取文档：{exc}")
        return report

    raw_without_comments = strip_comments(raw)
    without_code = strip_fenced_code(raw_without_comments)

    check_meta(raw_without_comments, report)
    check_sections(raw_without_comments, without_code, report)
    check_placeholders(raw, without_code, report)
    check_links(doc_path, without_code, report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="校验 docs/ 下的人类阅读版代码库导览文档。",
        epilog="该脚本只校验机械项；事实准确性、证据质量和讲解可读性仍需人工复核。",
    )
    parser.add_argument(
        "docs",
        nargs="+",
        metavar="DOC",
        help="一个或多个待校验的 Markdown 文件，需位于 <repo>/docs/ 下",
    )
    parser.add_argument(
        "--repo-root",
        help="仓库根目录；默认从文档位置用 git 推导，失败则使用当前目录",
    )
    args = parser.parse_args(argv)

    total_errors = 0
    total_warnings = 0
    failed = False

    for raw_doc in args.docs:
        doc_path = Path(raw_doc).expanduser().resolve()
        repo_root = resolve_repo_root(doc_path, args.repo_root)
        report = run_checks(doc_path, repo_root)
        total_errors += len(report.errors)
        total_warnings += len(report.warnings)

        print(f"文档: {doc_path}")
        print(f"仓库根: {repo_root}")
        for msg in report.errors:
            print(f"ERROR: {msg}")
        for msg in report.warnings:
            print(f"WARN: {msg}")
        if report.errors:
            failed = True
            print(f"FAILED: {len(report.errors)} 个错误，{len(report.warnings)} 个警告")

    if failed:
        print(
            f"FAILED: {len(args.docs)} 份文档检查未通过，"
            f"共 {total_errors} 个错误，{total_warnings} 个警告"
        )
        return 1
    print(
        f"OK: {len(args.docs)} 份文档检查通过（共 {total_warnings} 个警告；"
        "内容事实仍需人工复核）"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
