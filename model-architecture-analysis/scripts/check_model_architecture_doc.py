#!/usr/bin/env python3
"""Validate a model-architecture analysis document.

Usage:
    python3 check_model_architecture_doc.py <arch-doc> [<arch-doc> ...]
    python3 check_model_architecture_doc.py --repo-root <repo> <arch-doc>

Checks:
  - document lives under <repo>/docs/
  - filename contains the generation date (YYYY-MM-DD)
  - the 12 fixed H2 sections exist in order and are non-empty
  - metadata fields are present and date/status are well formed
  - no leftover template comments, placeholders, or TODO/TBD/FIXME lines
  - relative Markdown links resolve
  - at least 3 source/config references are present (inline code with a file path)

Only the Python standard library is used. Read-only.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

REQUIRED_SECTIONS = [
    "1. 30 秒概览",
    "2. 模型定位与边界",
    "3. 入口与配置：模型如何被创建",
    "4. 组件地图与职责",
    "5. 张量与数据契约",
    "6. 训练前向路径",
    "7. 推理与解码路径",
    "8. 关键机制与实现细节",
    "9. 输入输出与后处理",
    "10. 性能、显存与并行",
    "11. 已知风险与未验证",
    "12. 证据与阅读路线",
]
REQUIRED_META = ["项目", "代码版本", "分析范围", "读者", "最近核对", "文档状态"]
ALLOWED_STATUS = {"draft", "complete"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DATE_IN_NAME_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
PLACEHOLDER_RE = re.compile(r"\{\{|\}\}")
TODO_LINE_RE = re.compile(r"(?i)^\s*(?:[-*]\s*)?(?:TODO|TBD|FIXME)\s*(?:[:：].*)?$")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
H2_RE = re.compile(r"^##(?!#)\s+(.+?)\s*$")
SUBHEADING_RE = re.compile(r"^\s*#{3,6}\s+")
RULE_RE = re.compile(r"^\s*[-*_]{3,}\s*$")
LINK_RE = re.compile(r"!?\[[^\]]*\]\(\s*(<[^>]+>|[^)\s]+)")
SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
FILE_REF_RE = re.compile(
    r"(?<![\w/.-])(?:[\w./-]+/)?[\w.-]+\.(?:py|pyi|md|ya?ml|json|toml|cfg|ini|"
    r"c|cc|cpp|h|hpp|cu|cuh|rs|go|java|js|ts)(?::\d+)?"
)


class Report:
    def __init__(self) -> None:
        self.errors: List[str] = []
        self.warnings: List[str] = []

    def err(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


def strip_comments(text: str) -> str:
    return COMMENT_RE.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def strip_fenced_code(text: str) -> str:
    out: List[str] = []
    fence = ""
    for line in text.splitlines():
        match = FENCE_RE.match(line)
        if match:
            marker = match.group(1)
            if not fence:
                fence = marker
            elif marker[0] == fence[0] and len(marker) >= len(fence):
                fence = ""
            out.append("")
            continue
        out.append("" if fence else line)
    return "\n".join(out)


def git_toplevel(start: Path) -> Optional[Path]:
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


def resolve_repo_root(doc_path: Path, given: Optional[str]) -> Path:
    if given:
        return Path(given).expanduser().resolve()
    start = doc_path.parent if doc_path.parent.exists() else Path.cwd()
    root = git_toplevel(start) or git_toplevel(Path.cwd())
    return root if root else Path.cwd().resolve()


def parse_meta(meta_zone: str) -> dict:
    meta = {}
    for line in meta_zone.splitlines():
        stripped = line.strip()
        if not (stripped.startswith("|") and stripped.endswith("|")):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if len(cells) < 2:
            continue
        key = cells[0].strip("*_ ").strip()
        value = " | ".join(cells[1:]).strip()
        if key and value and not set(value) <= set("-: "):
            meta[key] = value
    return meta


def parse_h2(text_without_code: str) -> List[tuple]:
    found = []
    for lineno, line in enumerate(text_without_code.splitlines(), 1):
        match = H2_RE.match(line)
        if match:
            found.append((lineno, match.group(1).strip().rstrip("#").strip()))
    return found


def check_sections(raw_without_comments: str, without_code: str, report: Report) -> None:
    found = parse_h2(without_code)
    if not found:
        report.err("未找到任何二级标题；请从模板复制后填写")
        return

    first_seen = {}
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
        report.err("固定二级标题顺序不符合模板；请按编号 1–12 排列")

    lines = raw_without_comments.splitlines()
    heading_lines = [lineno for lineno, _ in found] + [len(lines) + 1]
    for order, (lineno, title) in enumerate(found):
        if title not in REQUIRED_SECTIONS or first_seen.get(title, (-1, -1))[0] != order:
            continue
        next_heading = heading_lines[order + 1] if order + 1 < len(heading_lines) else len(lines) + 1
        body_lines = lines[lineno: next_heading - 1]
        content_lines = [
            ln for ln in body_lines if not SUBHEADING_RE.match(ln) and not RULE_RE.match(ln)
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
        elif not meta[key].strip().strip("`").strip():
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


def check_links(doc_path: Path, without_code: str, report: Report) -> None:
    for lineno, line in enumerate(without_code.splitlines(), 1):
        if not line.strip():
            continue
        plain = re.sub(r"`+[^`\n]*`+", "", line)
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
            candidate = (doc_path.parent / path_part).resolve()
            if not candidate.exists():
                report.err(f"第 {lineno} 行：相对链接目标不存在：{target}")


def check_evidence(without_code: str, report: Report) -> None:
    refs = set()
    for match in INLINE_CODE_RE.finditer(without_code):
        span = match.group(1).strip()
        if FILE_REF_RE.search(span):
            refs.add(span)
    if len(refs) < 3:
        report.err(
            "源码/配置引用不足 3 个；请在关键结论处使用内联代码写 "
            "`path/to/file:line` 或 `path/to/config`，并在 §12 列出关键文件"
        )


def check_forward_wording(without_code: str, report: Report) -> None:
    for title in ("6. 训练前向路径", "7. 推理与解码路径"):
        match = re.search(
            rf"^##\s+{re.escape(title)}\s*$([\s\S]*?)(?=^##\s|\Z)",
            without_code,
            re.MULTILINE,
        )
        if not match:
            continue
        body = match.group(1)
        if not any(marker in body for marker in ("→", "->", "=>")):
            report.warn(
                f"「{title}」中未看到箭头式数据流；若正文用编号步骤写清了调用顺序可忽略"
            )


def run_checks(doc_path: Path, repo_root: Path) -> Report:
    report = Report()
    if not doc_path.is_file():
        report.err("文件不存在")
        return report
    try:
        doc_path.resolve().relative_to((repo_root / "docs").resolve())
    except ValueError:
        report.err("文档应位于 <repo>/docs/ 下")
    if not DATE_IN_NAME_RE.search(doc_path.stem):
        report.err(
            "文件名应包含生成日期 YYYY-MM-DD（如 model-architecture-2026-12-20.md）"
        )
    raw = doc_path.read_text(encoding="utf-8")
    raw_without_comments = strip_comments(raw)
    without_code = strip_fenced_code(raw_without_comments)
    check_meta(raw_without_comments, report)
    check_sections(raw_without_comments, without_code, report)
    check_placeholders(raw, without_code, report)
    check_links(doc_path, without_code, report)
    check_evidence(without_code, report)
    check_forward_wording(without_code, report)
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("docs", nargs="+", help="Model-architecture Markdown documents")
    parser.add_argument("--repo-root", default=None, help="Repository root (default: git toplevel)")
    args = parser.parse_args(argv)

    rc = 0
    for raw_path in args.docs:
        doc_path = Path(raw_path).expanduser().resolve()
        repo_root = resolve_repo_root(doc_path, args.repo_root)
        report = run_checks(doc_path, repo_root)
        print(f"文档: {doc_path}")
        print(f"仓库根: {repo_root}")
        for warning in report.warnings:
            print(f"WARN: {warning}")
        for error in report.errors:
            print(f"ERROR: {error}", file=sys.stderr)
        if report.errors:
            print(f"FAIL: 1 份文档检查失败（{len(report.errors)} 个错误）", file=sys.stderr)
            rc = 1
        else:
            print(f"OK: 1 份文档检查通过（{len(report.warnings)} 个警告）")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
