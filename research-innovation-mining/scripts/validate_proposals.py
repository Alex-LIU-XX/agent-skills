#!/usr/bin/env python3
"""Validate a research-innovation-mining proposal report.

Checks required top-level sections, idea cards, required fields per card,
stitch-risk score fields, placeholders, and external links. Structural errors
return a non-zero exit code. Warnings do not fail unless --strict is used.

Usage:
    python3 validate_proposals.py <report.md>
    python3 validate_proposals.py <report.md> --strict --min-ideas 3
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REQUIRED_SECTIONS = [
    ("0", "结论速览"),
    ("1", "资产盘点"),
    ("2", "候选创新点"),
    ("3", "新颖性与裁缝审计总表"),
    ("4", "推荐路线"),
    ("5", "参考文献与检索日志"),
    ("6", "限制、合规与未决问题"),
]
REQUIRED_IDEA_FIELDS = [
    "一句话主张",
    "研究问题",
    "核心想法",
    "为什么不是拼盘",
    "新颖性审计",
    "审稿人反方",
    "最小可行实验",
    "可行性与风险",
    "论文包装",
    "裁缝痕迹评分",
    "决策",
]
REQUIRED_SCORE_DIMENSIONS = [
    "问题重合度",
    "机制重合度",
    "组合可预测性",
    "贡献依赖度",
    "消融隔离难度",
]
IDEA_HEADING_RE = re.compile(r"(?m)^###\s+方案\s*(\d+)\s*[：:]\s*(.+?)\s*$")
PLACEHOLDER_RE = re.compile(r"\{\{[^{}]+\}\}|\bTODO\b|\bTBD\b")
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)


def strip_comments(text: str) -> str:
    return COMMENT_RE.sub("", text)


def split_ideas(text: str):
    matches = list(IDEA_HEADING_RE.finditer(text))
    ideas = []
    for i, match in enumerate(matches):
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        # Stop at the next level-2 section, if any, before the next idea.
        section = re.search(r"(?m)^##\s+", text[start:end])
        if section:
            end = start + section.start()
        ideas.append({
            "number": match.group(1),
            "title": match.group(2).strip(),
            "body": text[start:end],
        })
    return ideas


def has_heading(body: str, label: str) -> bool:
    pattern = rf"(?m)^####\s*(?:\d+\.\s*)?{re.escape(label)}\b"
    return re.search(pattern, body) is not None


def score_from(body: str):
    match = re.search(
        r"总分\s*[:：]\s*\*{0,2}\s*([0-5](?:\.\d+)?)\s*\*{0,2}\s*/\s*5",
        body,
    )
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def validate(text: str, min_ideas: int):
    errors = []
    warnings = []
    clean = strip_comments(text)

    for number, label in REQUIRED_SECTIONS:
        pattern = rf"(?m)^##\s+{re.escape(number)}\.?\s*{re.escape(label)}"
        if not re.search(pattern, clean):
            errors.append(f"missing section: ## {number}. {label}")

    ideas = split_ideas(clean)
    if len(ideas) < min_ideas:
        errors.append(f"found {len(ideas)} idea card(s); need at least {min_ideas}")
    if not ideas:
        errors.append("no idea card headings found (expected: ### 方案 1：<title>)")

    for idea in ideas:
        prefix = f"方案 {idea['number']}"
        if not idea["title"] or idea["title"].startswith("{{"):
            errors.append(f"{prefix}: empty or placeholder title")
        for field in REQUIRED_IDEA_FIELDS:
            if not has_heading(idea["body"], field):
                errors.append(f"{prefix}: missing field heading '#### {field}'")

        score = score_from(idea["body"])
        if score is None:
            errors.append(f"{prefix}: missing '总分：X / 5' in 裁缝痕迹评分")
        else:
            if score < 0 or score > 5:
                errors.append(f"{prefix}: score {score} outside 0-5")
            if score > 2:
                warnings.append(
                    f"{prefix}: 裁缝痕迹评分 {score:g}/5 > 2; reframe or downgrade per rubric"
                )

        for dim in REQUIRED_SCORE_DIMENSIONS:
            if dim not in idea["body"]:
                errors.append(f"{prefix}: missing score dimension '{dim}'")

    placeholders = sorted(set(PLACEHOLDER_RE.findall(clean)))
    if placeholders:
        msg = "unfilled placeholder(s): " + ", ".join(placeholders[:8])
        if len(placeholders) > 8:
            msg += f" ... (+{len(placeholders) - 8} more)"
        warnings.append(msg)

    links = re.findall(r"https?://[^\s)>\]]+", clean)
    if len(links) < 2:
        warnings.append(
            f"only {len(links)} external link(s); novelty audit may be unverified"
        )

    probability_re = (
        r"(?:录用概率|接受概率|acceptance probability)[^.\n]{0,24}?\d{1,3}\s*%"
        r"|\d{1,3}\s*%[^.\n]{0,24}?(?:录用概率|接受概率|acceptance probability)"
    )
    if re.search(probability_re, clean, re.I):
        warnings.append("avoid numeric acceptance probabilities; use risk bands/confidence")

    return errors, warnings, ideas


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("report", help="proposal Markdown file")
    parser.add_argument("--min-ideas", type=int, default=3, help="minimum idea cards (default: 3)")
    parser.add_argument("--strict", action="store_true", help="treat warnings as errors")
    args = parser.parse_args(argv)

    path = Path(args.report).expanduser()
    if not path.exists():
        print(f"error: report does not exist: {path}", file=sys.stderr)
        return 1
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"error: could not read {path}: {exc}", file=sys.stderr)
        return 1

    errors, warnings, ideas = validate(text, args.min_ideas)
    for item in errors:
        print(f"ERROR: {item}")
    for item in warnings:
        print(f"WARNING: {item}")

    if errors:
        print(f"FAIL: {len(errors)} error(s), {len(warnings)} warning(s), {len(ideas)} idea(s)")
        return 1
    if args.strict and warnings:
        print(f"FAIL (strict): {len(warnings)} warning(s), {len(ideas)} idea(s)")
        return 1
    print(f"OK: {len(ideas)} idea(s), {len(errors)} error(s), {len(warnings)} warning(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
