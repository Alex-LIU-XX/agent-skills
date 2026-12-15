#!/usr/bin/env python3
"""check_docs.py — 校验 docs/ 目录结构、索引可达性、相对链接与 front matter。

用法:
    python3 agent_skills/report-spec/check_docs.py docs

退出码: 0 = 无 error（允许 legacy 警告）；1 = 存在 error。
仅依赖 Python 标准库。
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

ALLOWED_BUCKETS = {
    "onboarding",
    "guides",
    "infra",
    "workflow",
    "perf",
    "data-analysis",
    "reports",
    "survey",
    "projects",
    "local",  # 本地存档（gitignore），允许存在
}
UPSTREAM_ROOT = {
    "faq.md",
    "model_zoo.md",
    "WM4A.md",
    "starVLA_guideline.md",
    "branching_strategy.md",
    "PR_readme.md",
    "CONTRIBUTING.md",
}
# 本地唯一真源（gitignore，不入库），允许位于 docs/ 根级；链接用 storage.md
LOCAL_ROOT_ALLOWED = {"storage.md"}
ALLOWED_MODELS = {"pi05", "qwenpi", "pi06"}
ALLOWED_ENVS = {"knowledge", "simulation", "real-robot"}
DOC_TYPES = {
    "reproduction",
    "testing",
    "optimization",
    "smoke",
    "knowledge",
    "release",
    "incident",
    "guide",
    "index",
    "survey",
}
STATUSES = {"draft", "review", "final", "superseded"}
REQUIRED_FM = ["title", "category", "doc_type", "date", "status", "author"]
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
NEW_NAME_RE = re.compile(r"_(\d{4}-\d{2}-\d{2})(?:-\d{2})?\.md$")
LINK_RE = re.compile(r"!?\[[^\]]*\]\(\s*(<[^>]+>|[^)\s]+)")
SKIP_DIRS = {".git", ".venv", "__pycache__", "node_modules", "starVLA.egg-info", ".pytest_cache"}
TEXT_EXTS = {".md", ".py", ".sh", ".yaml", ".yml", ".json", ".txt", ".cfg", ".toml", ".ini"}


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def err(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


def strip_code(text: str) -> str:
    """去掉围栏代码块与行内代码，避免把示例当真实链接。"""
    out = []
    in_fence = False
    fence_char = ""
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            ch = stripped[:3]
            if not in_fence:
                in_fence = True
                fence_char = ch
            elif ch == fence_char:
                in_fence = False
                fence_char = ""
            out.append("")
            continue
        out.append("" if in_fence else line)
    txt = "\n".join(out)
    txt = re.sub(r"`+[^`\n]*`+", "", txt)
    return txt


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
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", line)
        if m:
            key, val = m.group(1), m.group(2).strip()
            if val.startswith(('"', "'")) and val.endswith(('"', "'")) and len(val) >= 2:
                val = val[1:-1]
            fm[key] = val
    return None  # 没有闭合 ---


def git_ignored(repo_root: Path, path: Path) -> bool:
    try:
        rel = path.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return False
    try:
        r = subprocess.run(
            ["git", "-C", str(repo_root), "check-ignore", "-q", rel],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return r.returncode == 0
    except Exception:
        return False


def md_links(path: Path, text: str):
    """yield (raw_target, resolved_path_or_None, skipped_reason)"""
    clean = strip_code(text)
    for m in LINK_RE.finditer(clean):
        raw = m.group(1)
        if raw.startswith("<") and raw.endswith(">"):
            raw = raw[1:-1]
        if not raw or raw.startswith(("#", "/")) or "://" in raw or raw.startswith("mailto:"):
            continue
        target = raw.split("#", 1)[0]
        if not target:
            continue
        dec = unquote(target)
        yield raw, (path.parent / dec).resolve()


def check_taxonomy(docs: Path, rep: Report) -> None:
    if (docs / "zerith").exists():
        rep.err(f"禁止存在 {docs / 'zerith'}（旧命名空间已取消，迁移对照应放 docs/README.md）")

    for d in sorted(docs.iterdir()):
        if d.is_dir():
            if d.name not in ALLOWED_BUCKETS:
                rep.err(f"未知顶层目录: {d}（合法桶: {sorted(ALLOWED_BUCKETS)}）")
            continue
        if (
            d.suffix == ".md"
            and d.name not in UPSTREAM_ROOT
            and d.name not in LOCAL_ROOT_ALLOWED
            and d.name != "README.md"
        ):
            rep.err(f"docs/ 根级只允许上游文档、storage.md 与 README.md，发现: {d}")

    proj = docs / "projects"
    if not proj.is_dir():
        rep.err("缺少 docs/projects/ 目录")
        return
    if not (proj / "README.md").is_file():
        rep.err("缺少 docs/projects/README.md")
    for model_dir in sorted(p for p in proj.iterdir() if p.is_dir()):
        if model_dir.name not in ALLOWED_MODELS:
            rep.err(f"projects/ 下未知模型目录: {model_dir}（合法模型: {sorted(ALLOWED_MODELS)}）")
            continue
        if not (model_dir / "README.md").is_file():
            rep.err(f"缺少模型索引入口: {model_dir / 'README.md'}")
        for env_dir in sorted(p for p in model_dir.iterdir() if p.is_dir()):
            if env_dir.name not in ALLOWED_ENVS:
                rep.err(f"模型目录下未知环境目录: {env_dir}（合法环境: {sorted(ALLOWED_ENVS)}）")
    for f in proj.iterdir():
        if f.is_file() and f.suffix == ".md" and f.name != "README.md":
            rep.err(f"projects/ 根级只允许 README.md，发现: {f}")


def check_links(docs: Path, repo_root: Path, rep: Report) -> dict[Path, set[Path]]:
    graph: dict[Path, set[Path]] = {}
    for md in sorted(docs.rglob("*.md")):
        if git_ignored(repo_root, md):
            continue  # 本地产物（如 docs/local/...）不入库、不要求索引/报告规范
        graph[md.resolve()] = set()
        if md.name in UPSTREAM_ROOT and md.parent == docs:
            continue  # 上游文档不检查链接（随上游同步）
        text = md.read_text(encoding="utf-8", errors="ignore")
        for raw, resolved in md_links(md, text):
            graph[md.resolve()].add(resolved)
            if resolved.exists():
                continue
            if (
                resolved.suffix != ".md"
                and resolved.is_relative_to(docs.resolve())
                and git_ignored(repo_root, resolved)
            ):
                rep.warn(f"链接指向 gitignore 的本地产物（按约定未入库）: {md} -> {raw}")
                continue
            rep.err(f"断链: {md} -> {raw}")
    return graph


def check_reachability(docs: Path, repo_root: Path, graph: dict[Path, set[Path]], rep: Report) -> None:
    root = (docs / "README.md").resolve()
    if not root.is_file():
        rep.err("缺少 docs/README.md")
        return
    seen = {root}
    stack = [root]
    while stack:
        cur = stack.pop()
        for nxt in graph.get(cur, set()):
            if nxt in graph and nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    for md in sorted(docs.rglob("*.md")):
        if git_ignored(repo_root, md):
            continue  # 本地产物允许不被 docs/README.md 收录
        p = md.resolve()
        if p not in seen:
            rep.err(f"未被索引/导航页收录（从 docs/README.md 不可达）: {md}")


def check_front_matter(docs: Path, repo_root: Path, rep: Report) -> None:
    for md in sorted(docs.rglob("*.md")):
        if git_ignored(repo_root, md):
            continue  # 本地产物不强制报告 front matter 规范
        rel = md.relative_to(docs)
        if rel.as_posix() in UPSTREAM_ROOT or md.name == "README.md":
            continue
        text = md.read_text(encoding="utf-8", errors="ignore")
        fm = parse_front_matter(text)
        is_new_name = bool(NEW_NAME_RE.search(md.name))
        if fm and not (set(fm) & set(REQUIRED_FM)) and set(fm) <= {"name", "description"}:
            # skill 类文档的 name/description front matter，不是报告元信息
            rep.warn(f"非报告 front matter（skill 文档，按 legacy 处理）: {md}")
            continue
        if fm is None:
            if text.startswith("---"):
                rep.err(f"front matter 未闭合: {md}")
            elif is_new_name:
                rep.err(f"新命名文档缺少 front matter: {md}")
            else:
                rep.warn(f"legacy 文档无 front matter（下次实质修改时补齐）: {md}")
            continue

        for key in REQUIRED_FM:
            if not fm.get(key) or fm.get(key) == "null":
                rep.err(f"front matter 缺字段 {key}: {md}")

        category = fm.get("category")
        if category and category != rel.parts[0]:
            rep.err(f"category 与所在桶不一致: {md} (category={category}, bucket={rel.parts[0]})")
        if fm.get("doc_type") and fm["doc_type"] not in DOC_TYPES:
            rep.err(f"非法 doc_type: {md} ({fm['doc_type']})")
        if fm.get("status") and fm["status"] not in STATUSES:
            rep.err(f"非法 status: {md} ({fm['status']})")

        date = fm.get("date")
        if date and not DATE_RE.match(date):
            rep.err(f"date 格式非法: {md} ({date})")
        m = NEW_NAME_RE.search(md.name)
        if date and m and date != m.group(1):
            rep.err(f"文件名日期与 front matter date 不一致: {md} ({m.group(1)} vs {date})")

        if rel.parts[0] == "projects":
            if len(rel.parts) < 4:
                rep.err(f"项目文档路径不合法（应为 projects/<model>/<env>/...）: {md}")
            else:
                model, env = rel.parts[1], rel.parts[2]
                if fm.get("model") != model:
                    rep.err(f"model 与路径不一致: {md} (model={fm.get('model')}, path={model})")
                if fm.get("environment") != env:
                    rep.err(f"environment 与路径不一致: {md} (environment={fm.get('environment')}, path={env})")

        doc_type = fm.get("doc_type", "")
        if doc_type not in {"guide", "index"} and "## 2. 元信息" in text and date:
            if not re.search(rf"^\|\s*日期\s*\|\s*{re.escape(date)}\s*\|", text, re.M):
                rep.err(f"S2 元信息表缺日期行或日期不一致: {md} (date={date})")


def check_stale_zerith(docs: Path, repo_root: Path, rep: Report) -> None:
    excluded_prefixes = (
        "openspec/changes/archive/",
        "agent_skills/",
        "docs/README.md",
        "docs/projects/README.md",
        ".git/",
        ".venv/",
    )
    for root, dirs, files in os.walk(repo_root):
        rel_root = Path(root).relative_to(repo_root)
        rel_root_s = rel_root.as_posix()
        dirs[:] = [
            d
            for d in dirs
            if d not in SKIP_DIRS
            and not (rel_root_s == "." and d in {".git", ".venv", "agent_skills"})
        ]
        for fn in files:
            p = Path(root) / fn
            rel = p.relative_to(repo_root).as_posix()
            if any(rel.startswith(pref) for pref in excluded_prefixes):
                continue
            if p.suffix not in TEXT_EXTS and fn != "README":
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            if "docs/zerith" in text:
                rep.err(f"活跃文件残留 docs/zerith 引用: {rel}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("docs_dir", nargs="?", default="docs")
    ap.add_argument("--verbose", action="store_true", help="列出全部 warning")
    args = ap.parse_args()
    docs = Path(args.docs_dir)
    if not docs.is_dir():
        print(f"✗ docs 目录不存在: {docs}", file=sys.stderr)
        return 1
    repo_root = docs.resolve().parent
    rep = Report()
    check_taxonomy(docs, rep)
    graph = check_links(docs, repo_root, rep)
    check_reachability(docs, repo_root, graph, rep)
    check_front_matter(docs, repo_root, rep)
    check_stale_zerith(docs.resolve(), repo_root, rep)

    if args.verbose:
        for w in rep.warnings:
            print("⚠ " + w)
    else:
        for w in rep.warnings[:5]:
            print("⚠ " + w)
        if len(rep.warnings) > 5:
            print(f"⚠ ... 另有 {len(rep.warnings) - 5} 条 warning（--verbose 查看全部）")
    for e in rep.errors:
        print("✗ " + e)
    if rep.errors:
        print(f"✗ 校验失败：{len(rep.errors)} error，{len(rep.warnings)} warning")
        return 1
    print(f"✓ 校验通过：0 error，{len(rep.warnings)} warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
