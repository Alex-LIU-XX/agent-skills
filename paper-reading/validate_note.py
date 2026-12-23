#!/usr/bin/env python3
"""validate_note.py — 校验 paper-reading 阅读笔记的机械规范。

检查项（只用 Python 标准库，不联网）：
  1. YAML front matter 存在，必填字段齐全，枚举值与日期合法；
  2. 按 reading_depth 要求的章节存在且非空（scan: 1/2/7；understand/reconstruct: 1–9）；
  3. 全文（去掉 HTML 注释后）无未替换占位符 {{...}} / TODO / TBD；
  4. understand/reconstruct 至少有 3 处可回查的原文定位，且第 9 节有出处表；
  5. 本地 Markdown 相对链接（含图片）目标存在，外链必须是 http(s)；
  6. 引用了图但没有任何图片嵌入时给出提醒；图片为空文件、缺 alt、用外链时给出提醒。

只做机械检查，不判断语义质量：证据是否真实、有没有编造、是否通俗准确仍需人工核对。

用法：
  python3 validate_note.py <note.md> [--quiet]

退出码：0 通过；1 有校验错误；2 参数或读取失败。
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
import urllib.parse
from pathlib import Path

REQUIRED_FIELDS = (
    "title",
    "paper_title",
    "paper_type",
    "reading_depth",
    "source",
    "source_language",
    "date",
    "status",
    "tags",
)
PAPER_TYPES = (
    "empirical",
    "theory",
    "method",
    "system",
    "survey",
    "benchmark",
    "position",
    "other",
)
READING_DEPTHS = ("scan", "understand", "reconstruct")
SOURCE_LANGUAGES = ("zh", "en", "other")
STATUSES = ("draft", "review", "final")
SECTION_KEYWORDS = {
    1: re.compile(r"速览"),
    2: re.compile(r"问题"),
    3: re.compile(r"核心|想法|方法"),
    4: re.compile(r"公式|图表"),
    5: re.compile(r"结果|证据"),
    6: re.compile(r"术语"),
    7: re.compile(r"局限|边界"),
    8: re.compile(r"延伸|自测|学习"),
    9: re.compile(r"出处|阅读范围"),
}
REQUIRED_BY_DEPTH = {
    "scan": (1, 2, 7),
    "understand": (1, 2, 3, 4, 5, 6, 7, 8, 9),
    "reconstruct": (1, 2, 3, 4, 5, 6, 7, 8, 9),
}
HEADING_RE = re.compile(r"^##\s*(\d+)\s*[\.、:：]?\s*(.*?)\s*#*\s*$")
H2_RE = re.compile(r"^##(?!#)\s")
PLACEHOLDER_RE = re.compile(r"\{\{[^{}]*\}\}|\{\{|\}\}|\b(?:TODO|TBD)\b")
LOCATOR_RE = re.compile(
    r"§\s*\d+(?:\.\d+)*"
    r"|第\s*\d+(?:\.\d+)*\s*(?:节|章|页|段)"
    r"|\b(?:Section|Sec\.?|Appendix)\s+[A-Z]?\d+(?:\.\d+)*"
    r"|\b(?:Figure|Fig\.?|Table|Tab\.?|Equation|Eq\.?)\s+[A-Z]?\d+(?:\.\d+)*"
    r"|(?:图|表|公式|式)\s*[A-Z]?\d+(?:\.\d+)*"
    r"|\bp\.?\s*\d+\b",
    re.IGNORECASE,
)
LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\n]+)\)")
IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)\n]+)\)")
FIGURE_REF_RE = re.compile(
    r"(?:图|Figure|Fig\.?)\s*[A-Z]?\d+(?:\.\d+)*", re.IGNORECASE
)
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def strip_inline_comment(value: str) -> str:
    quote = ""
    out: list[str] = []
    for idx, char in enumerate(value):
        if quote:
            out.append(char)
            if char == quote:
                quote = ""
        elif char in ("'", '"'):
            quote = char
            out.append(char)
        elif char == "#" and (idx == 0 or value[idx - 1].isspace()):
            break
        else:
            out.append(char)
    return "".join(out).strip()


def unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] in ("'", '"') and value[-1] == value[0]:
        return value[1:-1].strip()
    return value


def mask_comments(text: str) -> str:
    """把 HTML 注释替换成等长空白（保留换行），避免注释里的内容参与检查。"""
    def blank(match: re.Match[str]) -> str:
        return "".join("\n" if ch == "\n" else " " for ch in match.group(0))

    return re.sub(r"<!--.*?-->", blank, text, flags=re.S)


def mask_code(text: str) -> str:
    def blank(match: re.Match[str]) -> str:
        return "".join("\n" if ch == "\n" else " " for ch in match.group(0))

    text = re.sub(r"```.*?```", blank, text, flags=re.S)
    return re.sub(r"`[^`\n]*`", blank, text)


def parse_front_matter(text: str) -> tuple[dict[str, str], str, list[str]]:
    errors: list[str] = []
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text, ["缺少 YAML front matter（文件第一行必须是 ---）"]
    end = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end = idx
            break
    if end is None:
        return {}, text, ["front matter 未闭合（缺少第二个 ---）"]
    meta: dict[str, str] = {}
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#") or line[:1].isspace():
            continue
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*):\s*(.*)$", line)
        if not match:
            errors.append(f"front matter 行无法解析：{line.strip()}")
            continue
        key, value = match.group(1), strip_inline_comment(match.group(2))
        meta[key] = unquote(value)
    body = "\n".join(lines[end + 1 :])
    return meta, body, errors


def parse_tags(raw: str) -> tuple[list[str], str]:
    raw = raw.strip()
    if not (raw.startswith("[") and raw.endswith("]")):
        return [], "tags 必须写成行内列表，如 tags: [paper-reading, VLA]"
    inner = raw[1:-1].strip()
    if not inner:
        return [], "tags 不能为空"
    tags = [unquote(item.strip()) for item in inner.split(",") if item.strip()]
    if not tags:
        return [], "tags 不能为空"
    return tags, ""


def check_front_matter(meta: dict[str, str]) -> tuple[list[str], str]:
    errors: list[str] = []
    missing = [key for key in REQUIRED_FIELDS if not meta.get(key, "").strip()]
    if missing:
        errors.append("front matter 缺少必填字段或值为空：" + ", ".join(missing))
    paper_type = meta.get("paper_type", "").strip()
    if paper_type and paper_type not in PAPER_TYPES:
        errors.append(
            f"paper_type 非法：{paper_type!r}（可选：{', '.join(PAPER_TYPES)}）"
        )
    depth = meta.get("reading_depth", "").strip()
    if depth and depth not in READING_DEPTHS:
        errors.append(
            f"reading_depth 非法：{depth!r}（可选：{', '.join(READING_DEPTHS)}）"
        )
        depth = "understand"
    if not depth:
        depth = "understand"
    lang = meta.get("source_language", "").strip()
    if lang and lang not in SOURCE_LANGUAGES:
        errors.append(
            f"source_language 非法：{lang!r}（可选：{', '.join(SOURCE_LANGUAGES)}）"
        )
    status = meta.get("status", "").strip()
    if status and status not in STATUSES:
        errors.append(f"status 非法：{status!r}（可选：{', '.join(STATUSES)}）")
    date_value = meta.get("date", "").strip()
    if date_value:
        if not DATE_RE.match(date_value):
            errors.append(f"date 不是 YYYY-MM-DD：{date_value!r}")
        else:
            try:
                dt.date.fromisoformat(date_value)
            except ValueError:
                errors.append(f"date 不是合法日期：{date_value!r}")
    raw_tags = meta.get("tags", "")
    if raw_tags.strip():
        _, tag_error = parse_tags(raw_tags)
        if tag_error:
            errors.append(tag_error)
    return errors, depth


def parse_sections(body: str) -> tuple[dict[int, dict[str, object]], list[str]]:
    errors: list[str] = []
    lines = body.splitlines()
    h2_indices = [idx for idx, line in enumerate(lines) if H2_RE.match(line)]
    if not h2_indices:
        return {}, ["正文没有任何二级标题（##）"]
    sections: dict[int, dict[str, object]] = {}
    for start in h2_indices:
        match = HEADING_RE.match(lines[start])
        if not match:
            continue
        num = int(match.group(1))
        title = match.group(2).strip()
        next_positions = [idx for idx in h2_indices if idx > start]
        end = next_positions[0] if next_positions else len(lines)
        section_body = "\n".join(lines[start + 1 : end])
        if num in sections:
            errors.append(f"章节编号重复：## {num}")
            continue
        sections[num] = {
            "title": title,
            "body": section_body,
            "line": start + 1,
        }
    return sections, errors


def check_sections(
    sections: dict[int, dict[str, object]], depth: str
) -> list[str]:
    errors: list[str] = []
    required = REQUIRED_BY_DEPTH[depth]
    for num in required:
        section = sections.get(num)
        if section is None:
            errors.append(f"缺少第 {num} 节（{SECTION_KEYWORDS[num].pattern}）")
            continue
        title = str(section["title"])
        if not SECTION_KEYWORDS[num].search(title):
            errors.append(
                f"第 {num} 节标题「{title}」与模板要求不符（应包含关键词：{SECTION_KEYWORDS[num].pattern}）"
            )
        section_body = str(section["body"])
        body_no_rules = re.sub(r"[-*_]{3,}\s*", "", section_body)
        if len(re.sub(r"\s+", "", body_no_rules)) < 5:
            errors.append(f"第 {num} 节内容为空")
    return errors


def check_placeholders(content: str) -> list[str]:
    errors: list[str] = []
    matches = []
    for match in PLACEHOLDER_RE.finditer(content):
        token = match.group(0)
        if token not in matches:
            matches.append(token)
    if matches:
        errors.append(
            "存在未替换的占位符或 TODO："
            + ", ".join(repr(token) for token in matches[:8])
        )
    return errors


def check_evidence(
    content: str, sections: dict[int, dict[str, object]], depth: str
) -> tuple[list[str], int]:
    errors: list[str] = []
    locators = LOCATOR_RE.findall(content)
    if depth in ("understand", "reconstruct"):
        if len(locators) < 3:
            errors.append(
                f"可回查定位只有 {len(locators)} 处（至少 3 处：§/图/表/公式/节/页/Appendix）"
            )
        section9 = sections.get(9)
        if section9 is not None:
            table_lines = [
                line
                for line in str(section9["body"]).splitlines()
                if line.strip().startswith("|")
            ]
            if len(table_lines) < 3:
                errors.append("第 9 节「出处与阅读范围」缺少出处表（表头 + 分隔 + 至少 1 行）")
    return errors, len(locators)


def check_links(text: str, note_path: Path) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    for match in LINK_RE.finditer(mask_code(text)):
        raw = match.group(1).strip()
        target_match = re.match(r"^(<[^>]+>|\S+)", raw)
        if not target_match:
            continue
        target = target_match.group(1).strip("<>")
        if not target or target.startswith("#"):
            continue
        if "{{" in target or "}}" in target or "<" in target or ">" in target:
            continue
        lower = target.lower()
        if lower.startswith(("http://", "https://", "mailto:", "tel:", "data:")):
            continue
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target) and not lower.startswith(
            ("file://",)
        ):
            warnings.append(f"非 http(s) 链接 scheme：{target}")
            continue
        clean_target = urllib.parse.unquote(
            target.split("#", 1)[0].split("?", 1)[0]
        )
        if not clean_target:
            continue
        if clean_target.startswith(("/", "~")) or re.match(
            r"^[A-Za-z]:[\\/]", clean_target
        ):
            warnings.append(f"绝对路径链接（笔记应可搬迁）：{target}")
            continue
        candidate = note_path.parent / clean_target
        if not candidate.exists():
            errors.append(f"本地链接不存在：{target}（解析为 {candidate}）")
    return errors, warnings


def check_images(text: str, note_path: Path) -> tuple[int, list[str]]:
    """统计 Markdown 图片嵌入，并提醒外链、空文件、缺 alt 的图片。"""
    count = 0
    warnings: list[str] = []
    for match in IMAGE_RE.finditer(mask_code(mask_comments(text))):
        count += 1
        alt = match.group(1).strip()
        raw = match.group(2).strip()
        target_match = re.match(r"^(<[^>]+>|\S+)", raw)
        if not target_match:
            continue
        target = target_match.group(1).strip("<>")
        if not target or "{{" in target or "}}" in target:
            continue
        if not alt:
            warnings.append(f"图片缺 alt 文字/图注：{target}")
        lower = target.lower()
        if lower.startswith(("http://", "https://")):
            warnings.append(f"图片是外链，建议下载到 assets/ 后本地嵌入：{target}")
            continue
        if lower.startswith(("data:", "mailto:", "tel:")):
            continue
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target):
            continue
        clean_target = urllib.parse.unquote(
            target.split("#", 1)[0].split("?", 1)[0]
        )
        if not clean_target or clean_target.startswith(("/", "~")):
            continue
        candidate = note_path.parent / clean_target
        if candidate.exists() and candidate.is_file():
            try:
                if candidate.stat().st_size < 1024:
                    warnings.append(
                        f"图片文件小于 1 KB，可能是空图/占位图：{target}（{candidate}）"
                    )
            except OSError:
                pass
    return count, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="校验 paper-reading 阅读笔记的 front matter、章节、占位符与链接。",
    )
    parser.add_argument("note", help="阅读笔记 Markdown 文件路径")
    parser.add_argument("--quiet", action="store_true", help="只输出错误与最终结果")
    args = parser.parse_args(argv)

    note_path = Path(args.note)
    try:
        raw_text = note_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        print(f"错误：无法读取 {note_path}：{exc}", file=sys.stderr)
        return 2

    meta, body, fm_errors = parse_front_matter(raw_text)
    fm_errors += check_front_matter(meta)[0]
    depth = meta.get("reading_depth", "").strip()
    if depth not in READING_DEPTHS:
        depth = "understand"
    content = mask_comments(raw_text)
    masked_body = mask_comments(body)

    sections, section_parse_errors = parse_sections(masked_body)
    section_errors = section_parse_errors + check_sections(sections, depth)
    placeholder_errors = check_placeholders(content)
    evidence_errors, locator_count = check_evidence(content, sections, depth)
    link_errors, link_warnings = check_links(raw_text, note_path)
    image_count, image_warnings = check_images(raw_text, note_path)
    figure_refs = len(FIGURE_REF_RE.findall(masked_body))

    errors = fm_errors + section_errors + placeholder_errors + evidence_errors + link_errors
    warnings = link_warnings + image_warnings
    if image_count == 0 and figure_refs > 0:
        warnings.append(
            "正文提到了图（共 "
            f"{figure_refs} 处）但没有任何图片嵌入；引用关键图表时请按 skill §3.5 "
            "直接嵌图，不要只写「见图 X」"
        )

    if depth in ("understand", "reconstruct"):
        sec6 = sections.get(6)
        if sec6 is not None:
            table_lines = [
                line
                for line in str(sec6["body"]).splitlines()
                if line.strip().startswith("|")
            ]
            if len(table_lines) < 4:
                warnings.append("第 6 节术语小抄少于 2 个术语，建议补到 3–8 个")
        sec8 = sections.get(8)
        if sec8 is not None:
            questions = re.findall(r"[?？]", str(sec8["body"]))
            if len(questions) < 3:
                warnings.append("第 8 节自测问题少于 3 个（带问号）")
        visible_len = len(re.sub(r"\s+", "", masked_body))
        if visible_len < 500:
            warnings.append(f"正文只有 {visible_len} 个非空白字符，确认是否覆盖问题-方法-证据-边界")
    elif depth == "scan":
        visible_len = len(re.sub(r"\s+", "", masked_body))
        if visible_len < 80:
            warnings.append("速览笔记过短，确认已给出问题/做法/结论/是否值得读")

    if re.search(r"用法：|替换全部|validate_note\.py", raw_text) and "<!--" in raw_text:
        warnings.append("检测到模板说明注释，交付前应删除")

    if not args.quiet:
        print(f"paper-reading note validation: {note_path}")
        print(
            f"reading_depth: {depth} | paper_type: {meta.get('paper_type', '?')} | "
            f"sections: {len(sections)} | images: {image_count}"
        )
        checks = [
            ("front matter 字段与枚举", fm_errors),
            ("必备章节与非空", section_errors),
            ("占位符检查", placeholder_errors),
            ("本地链接检查", link_errors),
            (f"图片嵌入（{image_count} 张）", []),
        ]
        if depth == "scan":
            checks.insert(3, ("可回查定位（速览不强制）", []))
        else:
            checks.insert(3, (f"可回查定位（{locator_count} 处）", evidence_errors))
        for label, check_errors in checks:
            if check_errors:
                print(f"[FAIL] {label}")
            else:
                print(f"[OK]   {label}")
        for warning in warnings:
            print(f"[WARN] {warning}")
    for error in errors:
        print(f"[ERROR] {error}")

    status = "PASS" if not errors else "FAIL"
    print(
        f"RESULT: {status} ({len(errors)} error(s), {len(warnings)} warning(s))"
    )
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
