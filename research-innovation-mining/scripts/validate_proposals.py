#!/usr/bin/env python3
"""Validate a research-innovation-mining proposal report.

Checks required top-level sections (including the autonomous survey brief),
idea cards, required fields per card (including a Gx gap reference), stitch-risk
score fields, 10-point reviewer scores (weights, evidence level, stage caps),
placeholders, and external links. Structural errors return a non-zero exit
code. Warnings do not fail unless --strict is used.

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
    ("2", "自主调研"),
    ("3", "候选创新点"),
    ("4", "新颖性与裁缝审计总表"),
    ("5", "推荐路线"),
    ("6", "参考文献与检索日志"),
    ("7", "限制、合规与未决问题"),
]
REQUIRED_IDEA_FIELDS = [
    "一句话主张",
    "研究问题",
    "调研缺口",
    "核心想法",
    "为什么不是拼盘",
    "新颖性审计",
    "审稿人反方",
    "最小可行实验",
    "可行性与风险",
    "论文包装",
    "裁缝痕迹评分",
    "顶会审稿评分",
    "决策",
]
REQUIRED_SCORE_DIMENSIONS = [
    "问题重合度",
    "机制重合度",
    "组合可预测性",
    "贡献依赖度",
    "消融隔离难度",
]
REVIEW_TOTAL_RE = re.compile(
    r"审稿总分\*{0,2}\s*[:：]\s*\*{0,2}\s*(\d+(?:\.\d+)?)\s*\*{0,2}\s*/\s*10"
)
REVIEW_WEIGHTED_RE = re.compile(
    r"分项加权\*{0,2}\s*[:：]\s*\*{0,2}\s*(\d+(?:\.\d+)?)\s*\*{0,2}\s*/\s*10"
)
EVIDENCE_LEVEL_RE = re.compile(r"证据等级\s*[:：]?\s*E([0-3])")
STAGE_CAPS = {0: 7.5, 1: 8.5, 2: 9.2, 3: 9.7}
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


def field_body(body: str, label: str) -> str:
    """Return the text between a field heading and the next field heading."""
    match = re.search(
        rf"(?m)^####\s*(?:\d+\.\s*)?{re.escape(label)}\b.*$", body
    )
    if not match:
        return ""
    rest = body[match.end():]
    next_field = re.search(r"(?m)^####\s+", rest)
    return rest[: next_field.start()] if next_field else rest


def section_body(text: str, number: str, label: str) -> str:
    match = re.search(
        rf"(?ms)^##\s+{re.escape(number)}\.?\s*{re.escape(label)}.*?(?=^##\s+|\Z)",
        text,
    )
    return match.group(0) if match else ""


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


def review_total_from(body: str):
    match = REVIEW_TOTAL_RE.search(body)
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def review_weighted_from(body: str):
    match = REVIEW_WEIGHTED_RE.search(body)
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def evidence_level_from(body: str):
    match = EVIDENCE_LEVEL_RE.search(body)
    if not match:
        return None
    return int(match.group(1))


def review_dimensions_from(body: str):
    rows = {}
    for line in body.splitlines():
        match = re.match(
            r"^\|\s*D([1-6])\b[^|]*\|\s*\*{0,2}\s*(\d+(?:\.\d+)?)\s*%\s*\*{0,2}"
            r"\s*\|\s*\*{0,2}\s*(\d+(?:\.\d+)?)\s*\*{0,2}\s*\|",
            line,
        )
        if match:
            rows[int(match.group(1))] = (float(match.group(2)), float(match.group(3)))
    return rows


def validate(text: str, min_ideas: int):
    errors = []
    warnings = []
    clean = strip_comments(text)

    positions = {}
    for number, label in REQUIRED_SECTIONS:
        pattern = rf"(?m)^##\s+{re.escape(number)}\.?\s*{re.escape(label)}"
        match = re.search(pattern, clean)
        if not match:
            errors.append(f"missing section: ## {number}. {label}")
        else:
            positions[number] = match.start()

    if "2" in positions and "3" in positions and positions["2"] > positions["3"]:
        errors.append("§2 自主调研 must appear before §3 候选创新点")

    survey = section_body(clean, "2", "自主调研")
    table_gaps = {
        int(m.group(1))
        for line in survey.splitlines()
        if (m := re.match(r"\|\s*G(\d+)\s*\|", line))
    }
    survey_gaps = table_gaps or {int(x) for x in re.findall(r"\bG(\d+)\b", survey)}
    if not survey_gaps:
        errors.append("section 2: no gap IDs found (expected G1, G2, ...)")
    elif len(survey_gaps) < 3:
        warnings.append(
            f"section 2: only {len(survey_gaps)} gap ID(s); rubric recommends G1-G5"
        )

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

        review_total = review_total_from(idea["body"])
        if review_total is None:
            errors.append(f"{prefix}: missing '审稿总分：X.X / 10' in 顶会审稿评分")
        else:
            if review_total < 0 or review_total > 10:
                errors.append(f"{prefix}: reviewer score {review_total:g} outside 0-10")
            dims = review_dimensions_from(idea["body"])
            missing_dims = [f"D{i}" for i in range(1, 7) if i not in dims]
            if missing_dims:
                errors.append(
                    f"{prefix}: reviewer score missing dimension(s): "
                    + ", ".join(missing_dims)
                )
            else:
                weight_sum = sum(weight for weight, _ in dims.values())
                if abs(weight_sum - 100.0) > 0.01:
                    errors.append(
                        f"{prefix}: reviewer score weights sum to {weight_sum:g}%, expected 100%"
                    )
                for i, (_, val) in sorted(dims.items()):
                    if val < 0 or val > 10:
                        errors.append(
                            f"{prefix}: reviewer dimension D{i} score {val:g} outside 0-10"
                        )
                weighted = sum(w * v for w, v in dims.values()) / 100.0
                shown_weighted = review_weighted_from(idea["body"])
                if shown_weighted is None:
                    errors.append(f"{prefix}: missing '分项加权：X.X / 10'")
                elif abs(shown_weighted - weighted) > 0.15:
                    errors.append(
                        f"{prefix}: 分项加权 {shown_weighted:g} does not match "
                        f"weighted dimensions ({weighted:.2f})"
                    )
                if review_total > weighted + 0.11:
                    errors.append(
                        f"{prefix}: 审稿总分 {review_total:g} exceeds "
                        f"weighted score {weighted:.2f}"
                    )
                if review_total < weighted - 0.11:
                    review_text = field_body(idea["body"], "顶会审稿评分")
                    cap_match = re.search(r"硬性封顶\*{0,2}\s*[:：]([^\n]+)", review_text)
                    if not cap_match or "未触发" in cap_match.group(1):
                        errors.append(
                            f"{prefix}: 审稿总分 {review_total:g} is below weighted "
                            f"{weighted:.2f} without a triggered cap explanation"
                        )
            evidence = evidence_level_from(idea["body"])
            if evidence is None:
                errors.append(f"{prefix}: missing 证据等级 E0-E3 in 顶会审稿评分")
            else:
                stage_cap = STAGE_CAPS[evidence]
                if review_total > stage_cap + 1e-6:
                    errors.append(
                        f"{prefix}: reviewer score {review_total:g} exceeds "
                        f"E{evidence} stage cap {stage_cap:g}"
                    )
            for required_text in ("硬性封顶", "最敏感假设", "审稿结论"):
                if required_text not in idea["body"]:
                    errors.append(
                        f"{prefix}: 顶会审稿评分 missing '{required_text}'"
                    )
            decision_text = field_body(idea["body"], "决策")
            suggestion = next(
                (line for line in decision_text.splitlines() if "建议" in line), ""
            )
            if review_total < 7.0 and re.search(
                r"建议\*{0,2}\s*[:：]\s*\*{0,2}\s*主会", suggestion
            ):
                warnings.append(
                    f"{prefix}: reviewer score {review_total:g}/10 < 7.0 but "
                    "建议 says 主会; align decision with score band"
                )

        gap_text = field_body(idea["body"], "调研缺口")
        idea_gaps = {int(x) for x in re.findall(r"\bG(\d+)\b", gap_text)}
        if not idea_gaps:
            errors.append(f"{prefix}: 调研缺口 must reference a gap ID such as G1")
        elif survey_gaps:
            unknown = sorted(idea_gaps - survey_gaps)
            if unknown:
                errors.append(
                    f"{prefix}: references gap(s) not in §2: "
                    + ", ".join(f"G{x}" for x in unknown)
                )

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
