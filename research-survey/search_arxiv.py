#!/usr/bin/env python3
"""search_arxiv.py — 检索 arXiv 候选论文并输出可筛选的元数据表。

只依赖 Python 标准库；不判断“是否有代码”或“是否顶会”，只提取 comment/summary
中的 URL 线索，代码与 venue 必须再由 verify_links.py 和原文/会议页核验。

用法：
  python3 search_arxiv.py "vision-language-action" --since 2025-01-01 --max 30
  python3 search_arxiv.py "robot world model" --days 365 --format tsv
  python3 search_arxiv.py 'all:"dexterous manipulation" AND all:VLA' --raw-query
"""
from __future__ import annotations

import argparse
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, timedelta

ARXIV_API = "https://export.arxiv.org/api/query"
NS = {
    "a": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
}
URL_RE = re.compile(r"https?://[^\s<>\"]+")
CODE_HOST_RE = re.compile(
    r"(?i)(github\.com|gitlab\.com|huggingface\.co|codeberg\.org|bitbucket\.org)"
)
TRAILING_PUNCT = ".,;:!?)]}>'\""


@dataclass
class Paper:
    arxiv_id: str
    title: str
    published: str
    updated: str
    authors: str
    comment: str
    journal_ref: str
    abs_url: str
    pdf_url: str
    code_hints: str
    abstract: str


def clean_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def trim_url(url: str) -> str:
    return url.rstrip(TRAILING_PUNCT)


def find_urls(text: str, code_only: bool = False) -> list[str]:
    urls = []
    for raw in URL_RE.findall(text):
        url = trim_url(raw)
        if code_only and not CODE_HOST_RE.search(url):
            continue
        if url not in urls:
            urls.append(url)
    return urls


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="检索 arXiv 论文并按日期过滤，输出 markdown 或 TSV 候选清单。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "query",
        nargs="+",
        help="检索词（默认包成 all:\"...\"）；加 --raw-query 时直接作为 arXiv 查询式",
    )
    parser.add_argument(
        "--raw-query",
        action="store_true",
        help="把 query 原样传给 arXiv API（支持 AND/OR/字段限定）",
    )
    window = parser.add_mutually_exclusive_group()
    window.add_argument("--since", help="起始日期 YYYY-MM-DD（首次公开日期）")
    window.add_argument(
        "--days", type=int, default=730, help="回溯天数（默认 730，即约 24 个月）"
    )
    parser.add_argument("--until", help="截止日期 YYYY-MM-DD（默认今天）")
    parser.add_argument(
        "--max", type=int, default=40, help="最多返回条数（默认 40，上限 200）"
    )
    parser.add_argument(
        "--sort",
        choices=["relevance", "submittedDate", "lastUpdatedDate"],
        default="relevance",
        help="排序方式（默认 relevance）",
    )
    parser.add_argument(
        "--format", choices=["md", "tsv"], default="md", help="输出格式（默认 md）"
    )
    parser.add_argument("--timeout", type=float, default=45.0, help="HTTP 超时秒数")
    args = parser.parse_args(argv)
    if args.max < 1:
        parser.error("--max 必须 >= 1")
    if args.days < 1:
        parser.error("--days 必须 >= 1")
    if args.max > 200:
        parser.error("--max 上限为 200")
    return args


def parse_date(value: str, name: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{name} 日期格式非法（需要 YYYY-MM-DD）: {value}") from exc


def build_query(args: argparse.Namespace) -> str:
    query = " ".join(args.query).strip()
    if not args.raw_query:
        query = f'all:"{query}"'
    error_msg = "查询式包含未配对的双引号"
    if query.count('"') % 2:
        raise ValueError(error_msg)
    return query


def fetch_feed(query: str, args: argparse.Namespace) -> ET.Element:
    params = urllib.parse.urlencode(
        {
            "search_query": query,
            "start": 0,
            "max_results": args.max,
            "sortBy": args.sort,
            "sortOrder": "descending",
        }
    )
    request = urllib.request.Request(
        f"{ARXIV_API}?{params}",
        headers={"User-Agent": "research-survey-arxiv/1.0 (stdlib)"},
    )
    try:
        with urllib.request.urlopen(request, timeout=args.timeout) as response:
            payload = response.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"arXiv API 返回 HTTP {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"无法访问 arXiv API: {exc.reason}") from exc
    try:
        return ET.fromstring(payload)
    except ET.ParseError as exc:
        raise RuntimeError(f"arXiv API 返回了非法 XML: {exc}") from exc


def parse_entries(root: ET.Element, since: date, until: date) -> list[Paper]:
    papers: list[Paper] = []
    entries = root.findall("a:entry", NS)
    for entry in entries:
        published = clean_text(entry.findtext("a:published", default="", namespaces=NS))
        pub_day = published[:10]
        if not pub_day:
            continue
        try:
            published_date = date.fromisoformat(pub_day)
        except ValueError:
            continue
        if published_date < since or published_date > until:
            continue
        updated = clean_text(entry.findtext("a:updated", default="", namespaces=NS))
        title = clean_text(entry.findtext("a:title", default="", namespaces=NS))
        summary = clean_text(entry.findtext("a:summary", default="", namespaces=NS))
        comment = clean_text(
            entry.findtext("arxiv:comment", default="", namespaces=NS)
        )
        journal_ref = clean_text(
            entry.findtext("arxiv:journal_ref", default="", namespaces=NS)
        )
        abs_url = clean_text(entry.findtext("a:id", default="", namespaces=NS))
        arxiv_id = abs_url.rsplit("/abs/", 1)[-1]
        authors = [
            clean_text(a.findtext("a:name", default="", namespaces=NS))
            for a in entry.findall("a:author", NS)
        ]
        author_text = ", ".join(a[:80] for a in authors[:3])
        if len(authors) > 3:
            author_text += " et al."
        code_hints = find_urls(f"{comment} {journal_ref}", code_only=True)
        code_hints += [u for u in find_urls(summary, code_only=True) if u not in code_hints]
        papers.append(
            Paper(
                arxiv_id=arxiv_id,
                title=title,
                published=pub_day,
                updated=updated[:10],
                authors=author_text,
                comment=comment,
                journal_ref=journal_ref,
                abs_url=abs_url,
                pdf_url=f"https://arxiv.org/pdf/{arxiv_id}",
                code_hints=", ".join(code_hints),
                abstract=summary,
            )
        )
    # 日期降序，便于优先看最新工作；同一天按原始顺序
    papers.sort(key=lambda p: p.published, reverse=True)
    return papers


def md_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ").strip()


def render_markdown(papers: list[Paper], query: str, since: date, until: date) -> str:
    lines = [
        f"<!-- query: {md_cell(query)} | {since}..{until} | {len(papers)} results -->",
        "",
        "| arXiv ID | 首次公开 | 标题 | 作者 | comment / venue 线索 | 代码线索 | 链接 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for p in papers:
        venue = " / ".join(x for x in [p.comment, p.journal_ref] if x)
        lines.append(
            "| {id} | {pub} | {title} | {authors} | {venue} | {code} | [abs]({abs}) [pdf]({pdf}) |".format(
                id=md_cell(p.arxiv_id),
                pub=p.published,
                title=md_cell(p.title),
                authors=md_cell(p.authors),
                venue=md_cell(venue)[:240],
                code=md_cell(p.code_hints) or "—",
                abs=p.abs_url,
                pdf=p.pdf_url,
            )
        )
    return "\n".join(lines)


def render_tsv(papers: list[Paper]) -> str:
    header = [
        "arxiv_id",
        "published",
        "updated",
        "title",
        "authors",
        "comment",
        "journal_ref",
        "code_hints",
        "abs_url",
        "pdf_url",
    ]
    rows = ["\t".join(header)]
    for p in papers:
        values = [
            p.arxiv_id,
            p.published,
            p.updated,
            p.title,
            p.authors,
            p.comment,
            p.journal_ref,
            p.code_hints,
            p.abs_url,
            p.pdf_url,
        ]
        rows.append("\t".join(v.replace("\t", " ").replace("\n", " ") for v in values))
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        until = parse_date(args.until, "--until") if args.until else date.today()
        if args.since:
            since = parse_date(args.since, "--since")
        else:
            since = until - timedelta(days=args.days)
        if since > until:
            raise ValueError(f"--since ({since}) 不能晚于 --until ({until})")
        query = build_query(args)
        root = fetch_feed(query, args)
        papers = parse_entries(root, since, until)
    except (ValueError, RuntimeError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1
    if not papers:
        print(
            f"未在 {since}..{until} 找到匹配论文；可放宽 --since/--days 或换检索式。",
            file=sys.stderr,
        )
        return 0
    if args.format == "tsv":
        print(render_tsv(papers))
    else:
        print(render_markdown(papers, query, since, until))
    return 0


if __name__ == "__main__":
    sys.exit(main())
