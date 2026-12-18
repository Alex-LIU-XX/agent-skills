#!/usr/bin/env python3
"""validate_survey.py — 校验 research-survey 报告的结构与硬门槛。

检查项：
- front matter：category=survey、doc_type=survey、日期与文件名一致；
- 固定 9 节与 §5 的关键小节存在；
- §3.4 领域发展时间脉络（新规范要求）：缺失时给 warning 兼容历史报告；存在时检查至少覆盖 2 个年份节点、有小结与证据链接；
- 论文卡片数量、编号、必备标签齐全；
- 每篇卡片都有 http(s) 的论文链接与代码链接，且两者不同、无重复；
- 新规范还要求「基础模型」「参数量」；缺失时给出 warning，以兼容历史报告；
- 首次公开日期在允许窗口内（默认 24 个月）；
- 全文无 {{...}} / TODO / TBD 等未完成标记。

只依赖 Python 标准库。退出码：0 = 无 error（可有 warning），1 = 有 error。

用法：
  python3 validate_survey.py docs/survey/xxx_2026-12-15.md
  python3 validate_survey.py report.md --min-papers 10 --max-age-years 2
  python3 validate_survey.py report.md --as-of 2026-12-15
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

REQUIRED_FM = ["title", "category", "doc_type", "date", "status", "author"]
VALID_STATUS = {"draft", "review", "final", "superseded"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FILE_DATE_RE = re.compile(r"_(\d{4}-\d{2}-\d{2})(?:-\d{2})?\.md$")
H1_RE = re.compile(r"^#\s+(.+)$", re.M)
SECTION_RE = re.compile(r"^##\s+(\d+)\.\s+(.+)$", re.M)
SUBSECTION_RE = re.compile(r"^###\s+(\d+\.\d+)\s+(.+)$", re.M)
CARD_RE = re.compile(
    r"<!--\s*paper:(P\d+)\s*-->(.*?)<!--\s*/paper\s*-->", re.S
)
CARD_HEADING_RE = re.compile(r"^###\s+(P\d+)\s*\|\s*(.+)$", re.M)
FIELD_RE = re.compile(r"^-\s+\*\*([^*]+)\*\*\s*[：:]\s*(.*)$", re.M)
MD_LINK_RE = re.compile(r"\[[^\]]*\]\(\s*(<[^>]+>|[^)\s]+)")
BARE_URL_RE = re.compile(r"https?://[^\s<>()]+")

REQUIRED_FIELDS = [
    "发表",
    "机构/来源",
    "论文链接",
    "代码链接",
    "代码核验",
    "研究问题",
    "核心方法",
    "数据与评测",
    "关键结果（论文声称）",
    "复现要点",
    "局限/适用边界",
    "调研判断",
]
RECOMMENDED_MODEL_FIELDS = ["基础模型", "参数量"]
REQUIRED_SECTIONS = {
    1: "摘要",
    2: "元信息",
    3: "背景与目标",
    4: "方法与过程",
    5: "结果",
    6: "结论",
    7: "问题、风险与未覆盖项",
    8: "后续工作",
    9: "附录",
}
REQUIRED_SUBSECTIONS = ["5.1", "5.2", "5.3", "5.4", "5.5"]
TIMELINE_SUBSECTION = "3.4"
REQUIRED_SUBSECTION_KEYWORDS = {
    TIMELINE_SUBSECTION: "时间脉络",
    "5.3": "论文卡片",
    "5.4": "横向对比",
}


@dataclass
class Audit:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    papers: list[dict] = field(default_factory=list)

    def err(self, message: str) -> None:
        self.errors.append(message)

    def warn(self, message: str) -> None:
        self.warnings.append(message)


def parse_front_matter(text: str) -> dict[str, str] | None:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    fm: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return fm
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[:1].isspace():
            continue
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", line)
        if match:
            key, value = match.group(1), match.group(2).strip()
            if (
                len(value) >= 2
                and value[0] == value[-1]
                and value[0] in {"'", '"'}
            ):
                value = value[1:-1]
            fm[key] = value
    return None


def extract_urls(value: str) -> list[str]:
    urls: list[str] = []
    for match in MD_LINK_RE.finditer(value):
        url = match.group(1).strip("<>")
        if url.startswith(("http://", "https://")):
            urls.append(url)
    if not urls:
        urls = BARE_URL_RE.findall(value)
    return urls


def parse_year_month(value: str) -> tuple[int, int] | None:
    match = re.search(r"\b(\d{4})[-/.](\d{1,2})\b", value)
    if not match:
        return None
    year, month = int(match.group(1)), int(match.group(2))
    if not 1 <= month <= 12:
        return None
    return year, month


def month_distance(as_of: date, year: int, month: int) -> int:
    return (as_of.year - year) * 12 + (as_of.month - month)


def check_front_matter(path: Path, text: str, fm: dict[str, str] | None, audit: Audit) -> None:
    if fm is None:
        audit.err("缺少或未闭合 YAML front matter")
        return
    for key in REQUIRED_FM:
        if not fm.get(key) or fm.get(key) == "null":
            audit.err(f"front matter 缺字段: {key}")
    if fm.get("category") != "survey":
        audit.err(f"category 必须是 survey，当前为: {fm.get('category')!r}")
    if fm.get("doc_type") != "survey":
        audit.err(f"doc_type 必须是 survey，当前为: {fm.get('doc_type')!r}")
    if fm.get("status") and fm["status"] not in VALID_STATUS:
        audit.err(f"非法 status: {fm['status']}")
    date_value = fm.get("date", "")
    if date_value and not DATE_RE.match(date_value):
        audit.err(f"front matter date 格式非法: {date_value}")
    file_match = FILE_DATE_RE.search(path.name)
    if not file_match:
        audit.err(f"文件名不符合 <slug>_<YYYY-MM-DD>.md: {path.name}")
    elif date_value and file_match.group(1) != date_value:
        audit.err(
            f"文件名日期 {file_match.group(1)} 与 front matter date {date_value} 不一致"
        )
    if date_value and not re.search(
        rf"^\|\s*日期\s*\|\s*{re.escape(date_value)}\s*\|", text, re.M
    ):
        audit.err(f"§2 元信息表缺日期行，或与 date({date_value}) 不一致")
    h1 = H1_RE.search(text)
    if not h1:
        audit.err("缺少一级标题")
    elif fm.get("title") and fm["title"] != h1.group(1).strip():
        audit.warn(
            f"title 与一级标题不一致: {fm['title']!r} vs {h1.group(1).strip()!r}"
        )


def check_sections(text: str, audit: Audit) -> None:
    sections = {
        int(match.group(1)): match.group(2).strip()
        for match in SECTION_RE.finditer(text)
    }
    for number, expected in REQUIRED_SECTIONS.items():
        if number not in sections:
            audit.err(f"缺少章节: ## {number}. {expected}")
    subsections = {
        match.group(1): match.group(2).strip()
        for match in SUBSECTION_RE.finditer(text)
    }
    for number in REQUIRED_SUBSECTIONS:
        if number not in subsections:
            audit.err(f"缺少小节: ### {number} ...")
    if TIMELINE_SUBSECTION not in subsections:
        audit.warn(
            f"缺少小节: ### {TIMELINE_SUBSECTION} 领域发展时间脉络"
            "（新规范要求，历史报告兼容为 warning）"
        )
    for number, keyword in REQUIRED_SUBSECTION_KEYWORDS.items():
        if number not in subsections:
            continue
        heading = subsections[number]
        if keyword in heading:
            continue
        message = f"{number} 小节应包含「{keyword}」，当前: {heading}"
        if number == TIMELINE_SUBSECTION:
            audit.warn(message)
        else:
            audit.err(message)


def check_timeline(text: str, audit: Audit) -> None:
    """检查 §3.4 领域发展时间脉络的基本完备性。"""
    match = re.search(
        r"^###\s+3\.4\s+([^\n]*)\n(.*?)(?=^#{1,3}\s|\Z)",
        text,
        re.M | re.S,
    )
    if not match:
        return
    body = match.group(2)
    years = sorted(set(re.findall(r"\b(20\d{2})\b", body)))
    if len(years) < 2:
        audit.err("§3.4 领域发展时间脉络至少应覆盖 2 个不同年份节点")
    if "小结" not in body:
        audit.warn("§3.4 建议写「时间脉络小结」，说明继承关系、分水岭与未决问题")
    links = BARE_URL_RE.findall(body)
    if len(links) < 2:
        audit.warn("§3.4 时间脉络建议为里程碑提供至少 2 个可核验证据链接")


def check_cards(
    text: str,
    audit: Audit,
    *,
    as_of: date,
    max_age_years: float,
    min_papers: int,
) -> None:
    open_count = len(re.findall(r"<!--\s*paper:P\d+\s*-->", text))
    close_count = len(re.findall(r"<!--\s*/paper\s*-->", text))
    if open_count != close_count:
        audit.err(f"paper 卡片标记不成对: 开始 {open_count} 个，结束 {close_count} 个")
    matches = CARD_RE.findall(text)
    if open_count != len(matches):
        audit.warn("存在未闭合或嵌套的 paper 卡片标记，已按最外层解析")
    if not matches:
        audit.err("未找到 <!-- paper:Pxx --> ... <!-- /paper --> 论文卡片")
        return
    if len(matches) < min_papers:
        audit.err(f"论文数不足: 需要至少 {min_papers} 篇，当前 {len(matches)} 篇")

    seen_ids: set[str] = set()
    seen_paper_urls: set[str] = set()
    seen_code_urls: set[str] = set()
    expected_number = 1

    for card_id, body in matches:
        number = int(card_id[1:])
        if card_id in seen_ids:
            audit.err(f"重复的论文 ID: {card_id}")
        seen_ids.add(card_id)
        if number != expected_number:
            audit.err(f"论文编号不连续/顺序错误: 期望 P{expected_number:02d}，实际 {card_id}")
        expected_number = number + 1

        heading = CARD_HEADING_RE.search(body)
        if not heading:
            audit.err(f"{card_id} 缺少标题行: ### {card_id} | <标题>")
        elif heading.group(1) != card_id:
            audit.err(f"{card_id} 卡片标题的 ID 不一致: {heading.group(1)}")
        elif not heading.group(2).strip():
            audit.err(f"{card_id} 标题为空")

        fields: dict[str, str] = {}
        for field_name, value in FIELD_RE.findall(body):
            field_name = field_name.strip()
            if field_name in fields:
                audit.err(f"{card_id} 字段重复: {field_name}")
            fields[field_name] = value.strip()

        for required in REQUIRED_FIELDS:
            if required not in fields:
                audit.err(f"{card_id} 缺字段: - **{required}**：")
                continue
            if not fields[required]:
                audit.err(f"{card_id} 字段为空: {required}")
            elif fields[required] in {"{{...}}", "TODO", "TBD", "-"}:
                audit.err(f"{card_id} 字段仍是占位符: {required}")

        for model_field in RECOMMENDED_MODEL_FIELDS:
            if model_field not in fields:
                audit.warn(
                    f"{card_id} 缺模型谱系字段: - **{model_field}**（新规范要求，历史报告兼容为 warning）"
                )
            elif not fields[model_field]:
                audit.warn(f"{card_id} 模型谱系字段为空: {model_field}")
            elif fields[model_field] in {"{{...}}", "TODO", "TBD", "-"}:
                audit.warn(f"{card_id} 模型谱系字段仍是占位符: {model_field}")

        pub = fields.get("发表", "")
        ym = parse_year_month(pub)
        if not ym:
            audit.err(f"{card_id} 的「发表」缺 YYYY-MM 日期: {pub!r}")
        else:
            year, month = ym
            age = month_distance(as_of, year, month)
            max_months = int(round(max_age_years * 12))
            if age < -1:
                audit.err(f"{card_id} 发表时间晚于校验日期: {year}-{month:02d}")
            elif age > max_months:
                audit.err(
                    f"{card_id} 超出时间窗口: {year}-{month:02d}，"
                    f"距 {as_of.isoformat()} 已 {age} 个月（上限 {max_months}）"
                )
            elif age > 12:
                audit.warn(
                    f"{card_id} 已发表 {age} 个月，注意优先选择近 12 个月工作: "
                    f"{year}-{month:02d}"
                )

        paper_urls = extract_urls(fields.get("论文链接", ""))
        code_urls = extract_urls(fields.get("代码链接", ""))
        if not paper_urls:
            audit.err(f"{card_id} 的「论文链接」缺可点击 http(s) 链接")
        if not code_urls:
            audit.err(f"{card_id} 的「代码链接」缺可点击 http(s) 链接")
        if paper_urls and code_urls and paper_urls[0] == code_urls[0]:
            audit.err(f"{card_id} 的论文链接与代码链接相同")
        for url in paper_urls:
            if url in seen_paper_urls:
                audit.err(f"{card_id} 论文链接重复: {url}")
            seen_paper_urls.add(url)
        for url in code_urls:
            if url in seen_code_urls:
                audit.err(f"{card_id} 代码链接重复: {url}")
            seen_code_urls.add(url)

        code_check = fields.get("代码核验", "")
        if code_check and not re.search(r"官方|official", code_check, re.I):
            audit.warn(f"{card_id} 「代码核验」建议明确写「官方」或「非官方」")
        if code_check and not re.search(r"20\d{2}-\d{2}-\d{2}", code_check):
            audit.warn(f"{card_id} 「代码核验」建议写核验日期 YYYY-MM-DD")

        audit.papers.append(
            {
                "id": card_id,
                "title": heading.group(2).strip() if heading else "",
                "published": f"{ym[0]}-{ym[1]:02d}" if ym else "",
                "paper_url": paper_urls[0] if paper_urls else "",
                "code_url": code_urls[0] if code_urls else "",
            }
        )

    if len(audit.papers) and audit.papers[0]["id"] != "P01":
        audit.err("论文卡片必须从 P01 开始")


def check_placeholders(text: str, audit: Audit) -> None:
    for marker in ("{{", "TODO", "TBD"):
        if marker in text:
            audit.err(f"报告中仍有未完成标记: {marker!r}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="校验 research-survey 调研报告的结构、卡片与论文/代码双链接。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("report", help="调研报告 Markdown 路径")
    parser.add_argument(
        "--min-papers", type=int, default=8, help="最少论文数（默认 8）"
    )
    parser.add_argument(
        "--max-age-years",
        type=float,
        default=2.0,
        help="允许的最大发表月数（按年，默认 2）",
    )
    parser.add_argument(
        "--as-of",
        default=date.today().isoformat(),
        help="校验基准日期 YYYY-MM-DD（默认今天）",
    )
    args = parser.parse_args(argv)
    if args.min_papers < 1:
        parser.error("--min-papers 必须 >= 1")
    if args.max_age_years <= 0:
        parser.error("--max-age-years 必须 > 0")
    try:
        args.as_of_date = date.fromisoformat(args.as_of)
    except ValueError:
        parser.error("--as-of 需要 YYYY-MM-DD")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    path = Path(args.report)
    if not path.is_file():
        print(f"✗ 报告不存在: {path}", file=sys.stderr)
        return 1
    text = path.read_text(encoding="utf-8", errors="ignore")
    audit = Audit()
    fm = parse_front_matter(text)
    check_front_matter(path, text, fm, audit)
    check_sections(text, audit)
    check_timeline(text, audit)
    check_cards(
        text,
        audit,
        as_of=args.as_of_date,
        max_age_years=args.max_age_years,
        min_papers=args.min_papers,
    )
    check_placeholders(text, audit)

    for warning in audit.warnings:
        print(f"⚠ {warning}")
    for error in audit.errors:
        print(f"✗ {error}")
    print(
        f"论文卡片: {len(audit.papers)} 篇 | 基准日期: {args.as_of_date} | "
        f"{len(audit.errors)} error, {len(audit.warnings)} warning"
    )
    if audit.papers:
        print("纳入论文:")
        for paper in audit.papers:
            print(
                f"  {paper['id']} | {paper['published']} | {paper['title'][:70]} | "
                f"{paper['paper_url']}"
            )
    if audit.errors:
        print("✗ 校验失败", file=sys.stderr)
        return 1
    print("✓ 校验通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
