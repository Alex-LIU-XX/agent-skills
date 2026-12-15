#!/usr/bin/env python3
"""verify_links.py — 核验调研报告中的外链与 GitHub 代码仓库。

功能：
- 直接传 URL，或从 Markdown 报告自动抽取 `[label](https://...)` 外链；
- 对每个 URL 发 GET（跟随重定向）检查可达性；404/410 记为 error；
- `--github` 额外查 GitHub API，输出许可、最近 push、是否归档、星标；
- 报告中的链接被重定向到新地址时给出 warning，提醒更新最终链接。

只依赖 Python 标准库。退出码：0 = 无 error（可有 warning），1 = 有 error。

用法：
  python3 verify_links.py https://arxiv.org/abs/2504.16054 \
      https://github.com/Physical-Intelligence/openpi --github
  python3 verify_links.py --report docs/survey/xxx.md --github
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

USER_AGENT = "research-survey-link-check/1.0 (stdlib; contact: local-agent)"
MARKDOWN_LINK_RE = re.compile(r"(!?)\[([^\]]*)\]\(\s*(<[^>]+>|[^)\s]+)")
RESERVED_OWNERS = {
    "about",
    "contact",
    "enterprise",
    "explore",
    "features",
    "issues",
    "login",
    "marketplace",
    "orgs",
    "pricing",
    "search",
    "security",
    "settings",
    "sponsors",
    "topics",
    "trending",
}


@dataclass
class CheckResult:
    kind: str
    url: str
    state: str
    detail: str
    final_url: str = ""


class Report:
    def __init__(self) -> None:
        self.results: list[CheckResult] = []
        self.errors = 0
        self.warnings = 0

    def add(self, result: CheckResult) -> None:
        self.results.append(result)
        if result.state == "FAIL":
            self.errors += 1
        elif result.state == "WARN":
            self.warnings += 1


def extract_links(markdown: str) -> list[tuple[str, str]]:
    """返回 [(url, label)]，跳过图片与相对链接，按 URL 去重。"""
    links: list[tuple[str, str]] = []
    seen: set[str] = set()
    for match in MARKDOWN_LINK_RE.finditer(markdown):
        if match.group(1) == "!":
            continue
        raw = match.group(3)
        if raw.startswith("<") and raw.endswith(">"):
            raw = raw[1:-1]
        raw = raw.strip()
        if not raw.startswith(("http://", "https://")):
            continue
        if raw in seen:
            continue
        seen.add(raw)
        links.append((raw, match.group(2).strip()))
    return links


def normalize_github(url: str) -> tuple[str, str] | None:
    parsed = urllib.parse.urlsplit(url)
    host = parsed.netloc.lower()
    if host not in {"github.com", "www.github.com"}:
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 2 or parts[0].lower() in RESERVED_OWNERS:
        return None
    owner, repo = parts[0], parts[1].removesuffix(".git")
    if not owner or not repo:
        return None
    return owner, repo


def is_code_label(label: str) -> bool:
    low = label.lower()
    return any(key in low for key in ("代码", "code", "repo", "github", "实现"))


def http_check(url: str, timeout: float, retries: int = 2) -> tuple[str, str, str]:
    """返回 (state, detail, final_url)。state ∈ OK/WARN/FAIL。

    对超时/网络错误/5xx 做有限重试；404/410/401/403/429 不重试。
    """
    last_state, last_detail, last_url = "FAIL", "未发起请求", url
    attempts = max(0, retries) + 1
    for attempt in range(attempts):
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "*/*",
            },
            method="GET",
        )
        retryable = False
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status = response.status
                final_url = response.geturl()
                response.read(256)
            if 200 <= status < 400:
                detail = f"HTTP {status}"
                if final_url != url:
                    detail += f"（重定向到 {final_url}）"
                return "OK", detail, final_url
            last_state, last_detail, last_url = "WARN", f"HTTP {status}", final_url
            retryable = status >= 500
        except urllib.error.HTTPError as exc:
            code = exc.code
            final_url = exc.geturl() or url
            if code in {404, 410}:
                return "FAIL", f"HTTP {code}（链接不存在）", final_url
            if code in {401, 403, 429}:
                return "WARN", f"HTTP {code}（拒绝访问/限流，需人工复核）", final_url
            last_state, last_detail, last_url = "FAIL", f"HTTP {code}", final_url
            retryable = code >= 500
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            last_state, last_detail, last_url = "FAIL", f"网络错误：{reason}", url
            retryable = True
        except TimeoutError:
            last_state, last_detail, last_url = "FAIL", "请求超时", url
            retryable = True
        except Exception as exc:  # noqa: BLE001 - 链接核验需把异常转成可读结果
            last_state, last_detail, last_url = (
                "FAIL",
                f"{type(exc).__name__}: {exc}",
                url,
            )
            retryable = True
        if not retryable or attempt == attempts - 1:
            break
        time.sleep(min(2.0 * (attempt + 1), 4.0))
    return last_state, last_detail, last_url


def github_meta(owner: str, repo: str, timeout: float) -> tuple[str, dict | None]:
    """查询 GitHub API；返回 (state, meta)。不把限流当断链。"""
    api_url = f"https://api.github.com/repos/{owner}/{repo}"
    request = urllib.request.Request(
        api_url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8", errors="replace"))
        return "OK", data
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return "FAIL", None
        if exc.code in {401, 403, 429}:
            return "WARN", None
        return "WARN", None
    except Exception:  # noqa: BLE001
        return "WARN", None


def describe_meta(meta: dict) -> str:
    license_info = meta.get("license") or {}
    license_name = license_info.get("spdx_id") or "无 SPDX 许可"
    pushed = (meta.get("pushed_at") or "")[:10] or "未知"
    archived = "已归档" if meta.get("archived") else "活跃"
    stars = meta.get("stargazers_count")
    return (
        f"Github: {meta.get('full_name', '?')} | {license_name} | "
        f"pushed {pushed} | {archived} | {stars} stars"
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="核验外链可达性与 GitHub 仓库元数据。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("urls", nargs="*", help="要核验的 URL")
    parser.add_argument(
        "--report",
        help="从 Markdown 报告抽取所有外部链接（http/https）并核验",
    )
    parser.add_argument(
        "--github",
        action="store_true",
        help="额外调用 GitHub API 检查许可、最近 push、归档状态（未认证 API 有频率限制）",
    )
    parser.add_argument("--timeout", type=float, default=20.0, help="单次请求超时秒数")
    parser.add_argument(
        "--retries",
        type=int,
        default=2,
        help="超时/网络错误/5xx 的重试次数（默认 2；404/403/429 不重试）",
    )
    parser.add_argument("--json", action="store_true", help="输出 JSON（便于二次处理）")
    args = parser.parse_args(argv)
    if not args.urls and not args.report:
        parser.error("至少提供 URL 或 --report <markdown>")
    if args.timeout <= 0:
        parser.error("--timeout 必须 > 0")
    if args.retries < 0:
        parser.error("--retries 必须 >= 0")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    targets: list[tuple[str, str]] = [(u, "URL") for u in args.urls]
    if args.report:
        path = Path(args.report)
        if not path.is_file():
            print(f"✗ 报告不存在: {path}", file=sys.stderr)
            return 1
        text = path.read_text(encoding="utf-8", errors="ignore")
        targets.extend(extract_links(text))
        if not targets:
            print(f"✗ 未在 {path} 中找到 http(s) 外链", file=sys.stderr)
            return 1

    # 去重且保序
    deduped: list[tuple[str, str]] = []
    seen: set[str] = set()
    for url, label in targets:
        if url in seen:
            continue
        seen.add(url)
        deduped.append((url, label))

    report = Report()
    repo_cache: dict[str, tuple[str, dict | None]] = {}
    for url, label in deduped:
        kind = (
            "code"
            if is_code_label(label) or normalize_github(url) is not None
            else "link"
        )
        state, detail, final_url = http_check(url, args.timeout, args.retries)
        if final_url and final_url != url and state == "OK":
            detail += "；建议更新最终地址"
            report.add(CheckResult(kind, url, "WARN", detail, final_url))
        else:
            report.add(CheckResult(kind, url, state, detail, final_url))

        if args.github:
            repo = normalize_github(url)
            if repo:
                key = f"{repo[0]}/{repo[1]}".lower()
                if key not in repo_cache:
                    repo_cache[key] = github_meta(repo[0], repo[1], args.timeout)
                meta_state, meta = repo_cache[key]
                if meta_state == "FAIL":
                    report.add(
                        CheckResult(
                            "github",
                            url,
                            "FAIL",
                            f"GitHub API 404: {repo[0]}/{repo[1]} 不存在或已迁移",
                        )
                    )
                elif meta is None:
                    report.add(
                        CheckResult(
                            "github",
                            url,
                            "WARN",
                            f"GitHub API 未返回元数据: {repo[0]}/{repo[1]}（可能限流）",
                        )
                    )
                else:
                    repo_state = "WARN" if meta.get("archived") else "OK"
                    report.add(
                        CheckResult("github", url, repo_state, describe_meta(meta))
                    )

    if args.json:
        print(
            json.dumps(
                [
                    {
                        "kind": r.kind,
                        "url": r.url,
                        "state": r.state,
                        "detail": r.detail,
                        "final_url": r.final_url,
                    }
                    for r in report.results
                ],
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"{'状态':<4} {'类型':<7} 链接 / 说明")
        print("-" * 100)
        for r in report.results:
            print(f"{r.state:<4} {r.kind:<7} {r.url}")
            print(f"     {'':<7} {r.detail}")
        print("-" * 100)
        print(
            f"合计 {len(report.results)} 项："
            f"{report.errors} error，{report.warnings} warning"
        )
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(main())
