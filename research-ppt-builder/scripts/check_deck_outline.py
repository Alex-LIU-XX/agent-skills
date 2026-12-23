#!/usr/bin/env python3
"""Validate a research-ppt-builder storyboard/outline.

The outline is a Markdown file with:
  - `## <section>` headings for the narrative sections
  - `### <slide title>` headings for slides
  - six bullet fields per slide:
    核心结论 / 说明 / 视觉 / 证据 / 状态 / 讲稿
  - the 说明 field must contain at least two indented bullet lines.

Required section order: 背景 -> 动机 -> 创新点 -> 方法 -> 实验设计.

Usage:
  python3 check_deck_outline.py <outline.md>
  python3 check_deck_outline.py <outline.md> --strict
  python3 check_deck_outline.py <outline.md> --json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Tuple

REQUIRED_SECTIONS = ["背景", "动机", "创新点", "方法", "实验设计"]
REQUIRED_FIELDS = ["核心结论", "说明", "视觉", "证据", "状态", "讲稿"]
PLACEHOLDER_RE = re.compile(r"(TODO|TBD|待填|待补|XXX|<[^>\n]*[\u4e00-\u9fff][^>\n]*>|<[^>\n]*placeholder[^>\n]*>)", re.IGNORECASE)
CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _normalize_section(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^[0-9]+[.、:：\s\-]*", "", text)
    return text.strip()


def _canonical_section(section: str) -> str:
    for required in REQUIRED_SECTIONS:
        if required in section:
            return required
    if "封面" in section or "title" in section.lower():
        return "封面"
    if "目录" in section or "agenda" in section.lower():
        return "目录"
    if "风险" in section or "讨论" in section:
        return "风险"
    if "结论" in section or "总结" in section:
        return "结论"
    if "附录" in section or "backup" in section.lower():
        return "附录"
    return section


def parse_outline(text: str) -> Tuple[Dict[str, str], List[Dict[str, object]]]:
    meta: Dict[str, str] = {}
    slides: List[Dict[str, object]] = []
    section = None
    current = None
    last_key = None

    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("# ") and not line.startswith("## "):
            meta["title"] = line[2:].strip()
            last_key = None
            continue
        if line.startswith("## "):
            section = _canonical_section(_normalize_section(line[3:]))
            current = None
            last_key = None
            continue
        if line.startswith("### "):
            title = re.sub(r"^S[0-9]+\s*[·:.\-]?\s*", "", line[4:].strip(), flags=re.IGNORECASE)
            current = {
                "section": section,
                "title": title,
                "fields": {},
                "explain": [],
                "raw": [],
                "has_placeholder": False,
            }
            slides.append(current)
            last_key = None
            continue
        if current is None:
            m = re.match(r"^\s*[-*]\s*([^:：]+)[:：]\s*(.*)$", line)
            if m:
                meta[m.group(1).strip()] = m.group(2).strip()
            continue

        current["raw"].append(line)
        if PLACEHOLDER_RE.search(line):
            current["has_placeholder"] = True

        m = re.match(r"^\s*[-*]\s*([^:：]+)[:：]\s*(.*)$", line)
        if m and line[:1] not in (" ", "\t"):
            key = m.group(1).strip()
            val = m.group(2).strip()
            current["fields"][key] = val
            last_key = key
            if key == "说明" and val:
                current["explain"].append(val)
            continue

        if last_key == "说明":
            b = re.match(r"^\s+[-*]\s+(.+)$", line)
            if b:
                current["explain"].append(b.group(1).strip())
    return meta, slides


def validate(text: str, strict: bool = False) -> Tuple[List[str], List[str], Dict[str, object]]:
    errors: List[str] = []
    warnings: List[str] = []
    meta, slides = parse_outline(text)

    if not meta.get("title"):
        errors.append("缺少顶层标题（# <title>）")
    language = meta.get("语言", "zh-CN")
    if "zh" not in language.lower() and "中" not in language:
        warnings.append(f"语言字段不是中文：{language!r}（默认要求中文）")

    sections_seen = []
    for slide in slides:
        sec = slide["section"]
        if sec and sec not in sections_seen:
            sections_seen.append(sec)
    core_seen = [s for s in sections_seen if s in REQUIRED_SECTIONS]
    missing = [s for s in REQUIRED_SECTIONS if s not in core_seen]
    if missing:
        errors.append(f"缺少必选章节：{', '.join(missing)}")
    else:
        indices = [core_seen.index(s) for s in REQUIRED_SECTIONS]
        if indices != sorted(indices):
            errors.append("五个必选章节顺序必须是：背景 -> 动机 -> 创新点 -> 方法 -> 实验设计")

    by_section: Dict[str, List[Dict[str, object]]] = {}
    for slide in slides:
        by_section.setdefault(str(slide["section"]), []).append(slide)
        title = str(slide["title"])
        fields = slide["fields"]
        for field in REQUIRED_FIELDS:
            if field not in fields:
                errors.append(f"[{title}] 缺少字段：{field}")
        if len(slide["explain"]) < 2:
            errors.append(f"[{title}] 说明少于 2 条；允许解释多一点，但至少要能讲清因果")
        if slide["has_placeholder"]:
            errors.append(f"[{title}] 仍有占位符/TODO；请先填完")
        if not fields.get("状态"):
            errors.append(f"[{title}] 缺少状态标签")
        if title.strip().lower() in {"", "slide", "untitled"}:
            errors.append("存在空标题或占位标题")

    for sec in REQUIRED_SECTIONS:
        count = len(by_section.get(sec, []))
        if count == 0:
            errors.append(f"章节 {sec} 没有内容页")
        elif sec == "方法" and count < 2:
            warnings.append(f"方法章节只有 {count} 页；建议至少 2 页（总览 + 关键模块）")
        elif sec == "实验设计" and count < 1:
            errors.append("实验设计需要至少 1 页")

    # experiment design must contain the basic experimental vocabulary
    exp_text = "\n".join(
        " ".join([str(s.get("title", ""))] + [str(v) for v in s.get("fields", {}).values()] + [str(x) for x in s.get("explain", [])])
        for s in by_section.get("实验设计", [])
    )
    for label, pattern in [
        ("假设", r"假设|H[1-9]|hypothesis"),
        ("基线", r"基线|baseline|对照|control"),
        ("指标", r"指标|metric|成功率|success|CE"),
        ("Go/No-go", r"Go|No-go|止损|kill|放弃|停止"),
    ]:
        if not re.search(pattern, exp_text, re.IGNORECASE):
            warnings.append(f"实验设计章节似乎没有提到{label}")

    # innovation must say what is new, not just reuse a module
    inn_text = "\n".join(
        " ".join([str(s.get("title", ""))] + [str(v) for v in s.get("fields", {}).values()] + [str(x) for x in s.get("explain", [])])
        for s in by_section.get("创新点", [])
    )
    if not re.search(r"差异|不同|delta|最近邻|nearest|贡献", inn_text, re.IGNORECASE):
        warnings.append("创新点章节似乎没有写清与最近邻的差异/贡献")

    # Chinese readability, ignoring code-ish lines in backup
    total = len(re.findall(r"\S", text))
    cjk = len(CJK_RE.findall(text))
    ratio = (cjk / total) if total else 0.0
    if ratio < 0.20:
        warnings.append(f"中文字符比例偏低（{ratio:.2%}）；默认应为中文汇报")

    if len(slides) < 8:
        warnings.append(f"当前只有 {len(slides)} 页；15 分钟科研汇报建议 10–16 页")
    if len(slides) > 25:
        warnings.append(f"当前有 {len(slides)} 页；考虑拆分/把细节移到 backup")

    summary = {
        "title": meta.get("title"),
        "language": language,
        "slides": len(slides),
        "sections": sections_seen,
        "required_sections": {s: len(by_section.get(s, [])) for s in REQUIRED_SECTIONS},
        "chinese_ratio": round(ratio, 4),
        "errors": len(errors),
        "warnings": len(warnings),
    }
    return errors, warnings, summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("outline", nargs="?", help="Path to the research deck outline (.md)")
    parser.add_argument("--strict", action="store_true", help="Treat warnings as failures")
    parser.add_argument("--json", action="store_true", help="Print JSON summary")
    args = parser.parse_args()
    if not args.outline:
        parser.print_help()
        return 2
    path = Path(args.outline)
    if not path.is_file():
        print(f"ERROR: outline not found: {path}", file=sys.stderr)
        return 2
    errors, warnings, summary = validate(path.read_text(encoding="utf-8"), strict=args.strict)
    if args.json:
        print(json.dumps({"summary": summary, "errors": errors, "warnings": warnings}, ensure_ascii=False, indent=2))
    else:
        print(f"outline: {path}")
        print(f"slides: {summary['slides']}  chinese_ratio: {summary['chinese_ratio']:.2%}")
        print("required sections:", ", ".join(f"{k}={v}" for k, v in summary["required_sections"].items()))
        if errors:
            print("\nERRORS:")
            for item in errors:
                print("  -", item)
        if warnings:
            print("\nWARNINGS:")
            for item in warnings:
                print("  -", item)
        if not errors and not warnings:
            print("\nOK: outline passes all checks")
    if errors or (args.strict and warnings):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
