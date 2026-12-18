#!/usr/bin/env python3
"""fetch_arxiv_paper.py — 由 arXiv 链接/编号抓取论文元数据，并可选下载 PDF/HTML。

只依赖 Python 标准库，用于 paper-reading skill 的输入准备：
  - 从 abs/pdf/html 链接、arxiv:xxx 或裸编号解析 arXiv ID；
  - 调 arXiv 官方 API 获取标题、作者、发布日期、摘要、comment/journal_ref 与分类；
  - 可选下载 PDF 与 HTML（HTML 先试 arxiv.org/html，失败再试 ar5iv）；
  - 保存元数据 JSON 并打印摘要信息。

用法：
  python3 fetch_arxiv_paper.py https://arxiv.org/abs/2401.12345 --out ./papers
  python3 fetch_arxiv_paper.py 2401.12345 --meta-only
  python3 fetch_arxiv_paper.py arxiv:2401.12345v2 --out ./papers --format both

退出码：0 成功；1 网络/未找到/下载失败；2 参数或 arXiv ID 非法。
元数据里的 venue（comment/journal_ref）可能只是「submitted to ...」或为空，
需要核实后才能当作已录用信息；摘要不能替代正文阅读。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path

ARXIV_API = "https://export.arxiv.org/api/query"
ABS_URL = "https://arxiv.org/abs/{}"
PDF_URL = "https://arxiv.org/pdf/{}"
HTML_URLS = (
    "https://arxiv.org/html/{}",
    "https://ar5iv.labs.arxiv.org/html/{}",
)
USER_AGENT = "paper-reading-skill/1.0 (stdlib urllib)"
NS = {
    "a": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
}
NEW_ID_RE = re.compile(r"^\d{4}\.\d{4,5}(?:v\d+)?$")
OLD_ID_RE = re.compile(r"^[a-z-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?$")
URL_RE = re.compile(r"https?://[^\s<>\"]+")
TRAILING_PUNCT = ".,;:!?)]}>'\""


@dataclass
class PaperMeta:
    arxiv_id: str
    title: str = ""
    authors: list[str] = field(default_factory=list)
    published: str = ""
    updated: str = ""
    summary: str = ""
    primary_category: str = ""
    categories: list[str] = field(default_factory=list)
    comment: str = ""
    journal_ref: str = ""
    doi: str = ""
    abs_url: str = ""
    pdf_url: str = ""
    urls_in_metadata: list[str] = field(default_factory=list)


def clean_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def parse_arxiv_id(raw: str) -> str:
    """把 arXiv URL / arxiv:xxx / 裸编号归一化为 arXiv ID（保留版本号）。"""
    value = (raw or "").strip()
    if not value:
        raise ValueError("空的 arXiv 链接或编号")
    if value.lower().startswith("arxiv:"):
        value = value.split(":", 1)[1].strip()
    if value.lower().startswith(("http://", "https://")) or "arxiv.org" in value.lower():
        parsed = urllib.parse.urlparse(value)
        host = parsed.netloc.lower()
        if "arxiv.org" not in host:
            raise ValueError(f"不是 arXiv 链接：{raw}")
        path = urllib.parse.unquote(parsed.path).strip("/")
        parts = [p for p in path.split("/") if p]
        if parts and parts[0] in {"abs", "pdf", "html", "ps", "format"}:
            parts = parts[1:]
        ident = "/".join(parts)
        if ident.lower().endswith(".pdf"):
            ident = ident[:-4]
        value = ident
    value = value.split("?", 1)[0].split("#", 1)[0].strip("/")
    if value.lower().endswith(".pdf"):
        value = value[:-4]
    if NEW_ID_RE.match(value) or OLD_ID_RE.match(value):
        return value
    raise ValueError(f"无法解析 arXiv ID：{raw!r}（支持 abs/pdf/html 链接、arxiv:xxx 或裸编号）")


def fetch_url(url: str, timeout: float) -> tuple[int, str, bytes]:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.geturl(), resp.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}：{url}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"网络请求失败：{url}（{exc.reason}）") from exc
    except OSError as exc:
        raise RuntimeError(f"网络请求失败：{url}（{exc}）") from exc


def find_text(parent: ET.Element, path: str) -> str:
    node = parent.find(path, NS)
    if node is None:
        return ""
    return clean_text("".join(node.itertext()))


def extract_urls(*texts: str) -> list[str]:
    found: list[str] = []
    for text in texts:
        for raw in URL_RE.findall(text or ""):
            url = raw.rstrip(TRAILING_PUNCT)
            if url and url not in found:
                found.append(url)
    return found


def fetch_metadata(arxiv_id: str, timeout: float) -> PaperMeta:
    query = urllib.parse.urlencode({"id_list": arxiv_id})
    api_url = f"{ARXIV_API}?{query}"
    _, _, data = fetch_url(api_url, timeout)
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise RuntimeError(f"arXiv API 返回了无法解析的 XML：{exc}") from exc
    entries = root.findall("a:entry", NS)
    if not entries:
        raise RuntimeError(f"arXiv API 未找到论文：{arxiv_id}")
    entry = entries[0]
    title = find_text(entry, "a:title")
    if not title:
        raise RuntimeError(f"arXiv API 未返回标题：{arxiv_id}（可能是 ID 不存在或接口异常）")

    authors: list[str] = []
    for author in entry.findall("a:author", NS):
        name = find_text(author, "a:name")
        if name:
            authors.append(name)

    primary_node = entry.find("arxiv:primary_category", NS)
    primary_category = primary_node.get("term", "") if primary_node is not None else ""
    categories = [
        node.get("term", "")
        for node in entry.findall("a:category", NS)
        if node.get("term")
    ]
    summary = find_text(entry, "a:summary")
    comment = find_text(entry, "arxiv:comment")
    journal_ref = find_text(entry, "arxiv:journal_ref")
    doi = find_text(entry, "arxiv:doi")
    return PaperMeta(
        arxiv_id=arxiv_id,
        title=title,
        authors=authors,
        published=find_text(entry, "a:published"),
        updated=find_text(entry, "a:updated"),
        summary=summary,
        primary_category=primary_category,
        categories=categories,
        comment=comment,
        journal_ref=journal_ref,
        doi=doi,
        abs_url=ABS_URL.format(arxiv_id),
        pdf_url=PDF_URL.format(arxiv_id),
        urls_in_metadata=extract_urls(summary, comment, journal_ref),
    )


def download_to(url: str, dest: Path, timeout: float, kind: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    _, _, data = fetch_url(url, timeout)
    if not data:
        raise RuntimeError(f"下载内容为空：{url}")
    if kind == "pdf" and not data.lstrip().startswith(b"%PDF-"):
        raise RuntimeError(f"返回内容不是 PDF：{url}")
    if kind == "html":
        head = data[:4096].decode("utf-8", "ignore").lower()
        if "<html" not in head and "<!doctype html" not in head:
            raise RuntimeError(f"返回内容不是 HTML：{url}")
        if "no html for" in head or "html is not available" in head:
            raise RuntimeError(f"该论文没有可用 HTML：{url}")
    fd, tmp_name = tempfile.mkstemp(
        prefix=dest.name + ".", suffix=".tmp", dir=str(dest.parent)
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp_name, dest)
    except OSError:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def fetch_html(arxiv_id: str, dest: Path, timeout: float) -> str:
    errors: list[str] = []
    for template in HTML_URLS:
        url = template.format(arxiv_id)
        try:
            download_to(url, dest, timeout, "html")
            return url
        except RuntimeError as exc:
            errors.append(f"{url}: {exc}")
    raise RuntimeError("HTML 下载失败：" + "；".join(errors))


def safe_stem(arxiv_id: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", arxiv_id).strip("_")
    return stem or "paper"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="抓取 arXiv 论文元数据，并可下载 PDF/HTML 供 paper-reading 使用。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python3 fetch_arxiv_paper.py https://arxiv.org/abs/2401.12345 --out ./papers\n"
            "  python3 fetch_arxiv_paper.py 2401.12345 --meta-only\n"
            "  python3 fetch_arxiv_paper.py arxiv:2401.12345v2 --out ./papers --format both"
        ),
    )
    parser.add_argument(
        "arxiv",
        help="arXiv 链接或编号（abs/pdf/html 链接、arxiv:xxx 或裸编号，可带版本号）",
    )
    parser.add_argument("--out", default=".", help="输出目录（默认当前目录）")
    parser.add_argument(
        "--format",
        choices=("pdf", "html", "both"),
        default="pdf",
        help="下载格式：pdf / html / both（默认 pdf；both 时 HTML 失败只告警）",
    )
    parser.add_argument(
        "--meta-only",
        action="store_true",
        help="只抓元数据并保存 JSON，不下载 PDF/HTML",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="单次网络请求超时秒数（默认 30）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.timeout <= 0:
        print("错误：--timeout 必须大于 0", file=sys.stderr)
        return 2
    try:
        arxiv_id = parse_arxiv_id(args.arxiv)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    try:
        meta = fetch_metadata(arxiv_id, args.timeout)
    except RuntimeError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    out_dir = Path(args.out)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"错误：无法创建输出目录 {out_dir}：{exc}", file=sys.stderr)
        return 1

    stem = safe_stem(meta.arxiv_id)
    meta_path = out_dir / f"arxiv_{stem}.json"
    try:
        meta_path.write_text(
            json.dumps(asdict(meta), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        print(f"错误：无法写入元数据 {meta_path}：{exc}", file=sys.stderr)
        return 1

    saved: dict[str, str] = {"metadata": str(meta_path.resolve())}
    warnings: list[str] = []
    if not args.meta_only:
        if args.format in ("pdf", "both"):
            pdf_dest = out_dir / f"{stem}.pdf"
            try:
                download_to(meta.pdf_url, pdf_dest, args.timeout, "pdf")
                saved["pdf"] = str(pdf_dest.resolve())
            except RuntimeError as exc:
                print(f"错误：PDF 下载失败：{exc}", file=sys.stderr)
                return 1
        if args.format in ("html", "both"):
            html_dest = out_dir / f"{stem}.html"
            try:
                html_url = fetch_html(meta.arxiv_id, html_dest, args.timeout)
                saved["html"] = str(html_dest.resolve())
                saved["html_source"] = html_url
            except RuntimeError as exc:
                if args.format == "html":
                    print(f"错误：HTML 下载失败：{exc}", file=sys.stderr)
                    return 1
                warnings.append(f"HTML 未下载：{exc}")

    print(f"arXiv ID : {meta.arxiv_id}")
    print(f"Title    : {meta.title}")
    print(f"Authors  : {', '.join(meta.authors) if meta.authors else '（未提供）'}")
    print(f"Published: {meta.published[:10] if meta.published else '未知'}")
    if meta.updated:
        print(f"Updated  : {meta.updated[:10]}")
    print(f"Primary  : {meta.primary_category or '未知'}")
    if meta.categories:
        print(f"Category : {', '.join(meta.categories)}")
    if meta.comment:
        print(f"Comment  : {meta.comment}")
    if meta.journal_ref:
        print(f"Journal  : {meta.journal_ref}")
    if meta.doi:
        print(f"DOI      : {meta.doi}")
    print(f"Abs URL  : {meta.abs_url}")
    print(f"PDF URL  : {meta.pdf_url}")
    if meta.urls_in_metadata:
        print(f"Meta URL : {', '.join(meta.urls_in_metadata)}")
    print("\nAbstract:")
    print(meta.summary or "（摘要为空）")
    print("\nSaved:")
    for label in ("metadata", "pdf", "html", "html_source"):
        if label in saved:
            print(f"  {label:<11}: {saved[label]}")
    for warning in warnings:
        print(f"WARN: {warning}", file=sys.stderr)
    print(
        "\n提示：venue 需自行核实（comment/journal_ref 可能是「submitted to ...」）；"
        "摘要只用于定位，正文请读下载的 PDF/HTML。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
