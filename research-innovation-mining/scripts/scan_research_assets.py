#!/usr/bin/env python3
"""Scan one or more repositories for research assets.

This is a *static index*, not a conclusion. It surfaces candidate entrypoints,
model classes, losses/objectives, datasets, metrics, configs, mechanism hints,
and README cues so a human or agent can read the actual code. It never modifies
the scanned repositories.

Examples:
    python3 scan_research_assets.py <repo-a> <repo-b>
    python3 scan_research_assets.py <repo-a> --json --out /tmp/assets.json
    python3 scan_research_assets.py <repo-a> --max-hits 20 --include-vendor

Only Python's standard library is used. Exit code is non-zero on invalid input
or I/O failure.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

SKIP_DIRS = {
    ".git", ".hg", ".svn", ".venv", "venv", "env", "node_modules",
    "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox",
    "dist", "build", "site-packages", ".ipynb_checkpoints", ".idea", ".vscode",
    "wandb", "runs", "outputs", "checkpoints", "ckpt", "logs", "tensorboard",
}
VENDOR_DIRS = {
    "third_party", "third-party", "vendor", "external", "extern", "deps",
    "submodules",
}
TEXT_EXTS = {
    ".py", ".sh", ".bash", ".zsh", ".yaml", ".yml", ".json", ".toml", ".cfg",
    ".ini", ".md", ".txt", ".rst", ".cpp", ".cc", ".cu", ".c", ".h", ".hpp",
    ".java", ".js", ".ts", ".sql", ".xml",
}
SKIP_EXTS = {".jsonl", ".log", ".csv", ".tsv", ".parquet", ".bin", ".pt",
             ".pth", ".ckpt", ".npy", ".npz", ".h5", ".pdf", ".png", ".jpg",
             ".jpeg", ".gif", ".zip", ".tar", ".gz"}
NAMED_TEXT_FILES = {
    "README", "LICENSE", "LICENCE", "COPYING", "NOTICE", "Makefile",
    "Dockerfile", "AUTHORS", "CONTRIBUTORS", "requirements", "setup",
}
MAX_BYTES = 1_500_000
MAX_LINE = 220
SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|secret|token|password|passwd|access[_-]?key|"
    r"private[_-]?key|authorization)\s*[:=]\s*['\"]?[A-Za-z0-9_\-./+]{8,}['\"]?"
)
URL_CRED_RE = re.compile(r"(https?://)[^/\s:@]+(?::[^/\s@]+)?@")

HIT_PATTERNS = [
    ("entrypoint", re.compile(r"^if\s+__name__\s*==\s*['\"]__main__['\"]"), "main guard"),
    ("entrypoint", re.compile(r"^def\s+(?:main|train|evaluate|eval|run|infer|predict|fit)\s*\("), "entry function"),
    ("model", re.compile(r"^class\s+\w*(?:Model|Net|Network|Policy|Encoder|Decoder|Backbone|Transformer|Attention|Module|Head|Actor|Critic)\w*\b"), "model class"),
    ("model", re.compile(r"^class\s+\w+\([^)]*(?:nn\.Module|Module)[^)]*\)"), "torch module class"),
    ("loss", re.compile(r"^class\s+\w*(?:Loss|Criterion)\w*\b"), "loss class"),
    ("loss", re.compile(r"^def\s+\w*(?:loss|criterion)\w*\s*\("), "loss fn"),
    ("loss", re.compile(r"\.(?:cross_entropy|mse_loss|bce_loss|kl_div|contrastive_loss)\s*\("), "loss call"),
    ("data", re.compile(r"^class\s+\w*(?:Dataset|DataLoader|Sampler)\w*\b"), "dataset class"),
    ("metric", re.compile(r"^def\s+\w*(?:accuracy|precision|recall|f1|iou|psnr|ssim|success|metric|evaluate)\w*\s*\("), "metric fn"),
    ("mechanism", re.compile(r"^class\s+\w*(?:Adapter|LoRA|Lora|Prompt|Router|Gate|Diffusion|Distill|EMA|Memory|Bank|Curriculum|Contrastive|Uncertainty|Calibrat|Retrieval)\w*\b"), "mechanism class"),
    ("config", re.compile(r"^\s*(?:model|dataset|data|train|optimizer|lr|batch_size|epochs|loss|backbone|seed|num_workers)\s*[:=]"), "config key"),
    ("config", re.compile(r"add_argument\s*\("), "argparse arg"),
    ("note", re.compile(r"(?i)\b(TODO|FIXME|limitation|known issue|assumption|assume)\b"), "note/assumption"),
]

PATH_HINT_RULES = [
    ("entrypoint", re.compile(r"(^|/)(train|eval|evaluate|infer|inference|run|main|predict)\.(py|sh)$", re.I)),
    ("model", re.compile(r"(^|/)(models?|modules?|networks?|architectures?)/", re.I)),
    ("loss", re.compile(r"(^|/)(losses?|criterions?)(/|\.|_)", re.I)),
    ("data", re.compile(r"(^|/)(data|datasets?|dataloaders?)(/|\.|_)", re.I)),
    ("metric", re.compile(r"(^|/)(metrics?|evaluators?)(/|\.)", re.I)),
    ("config", re.compile(r"(^|/)(configs?|experiments?)/|\.(ya?ml|toml)$", re.I)),
    ("mechanism", re.compile(r"(adapter|lora|prompt|diffusion|distill|curriculum|contrastive|uncertainty|calibrat|retrieval)", re.I)),
]
CATEGORIES = ["entrypoint", "model", "loss", "data", "metric", "mechanism", "config", "note"]
CATEGORY_TITLES = {
    "entrypoint": "Entrypoint candidates",
    "model": "Model / module candidates",
    "loss": "Loss / objective candidates",
    "data": "Data / dataset candidates",
    "metric": "Metric / evaluator candidates",
    "mechanism": "Mechanism hints",
    "config": "Config / hyperparameter candidates",
    "note": "Notes / assumptions / TODOs",
}


def redact(text: str) -> str:
    """Remove obvious secrets and bound line length."""
    text = URL_CRED_RE.sub(r"\1<redacted>@", text)
    text = SECRET_RE.sub(lambda m: f"{m.group(1)}=<redacted>", text)
    if len(text) > MAX_LINE:
        text = text[: MAX_LINE - 3] + "..."
    return text


def read_text(path: Path) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except (OSError, UnicodeError):
        return ""


def is_text_candidate(path: Path) -> bool:
    if path.suffix.lower() in SKIP_EXTS:
        return False
    if path.suffix.lower() in TEXT_EXTS:
        return True
    if path.name in NAMED_TEXT_FILES:
        return True
    return path.name.lower().startswith(("readme", "license", "licence", "copying", "notice"))


def iter_files(root: Path, max_files: int, include_vendor: bool):
    """Yield text-like files in a stable order; return (files, truncated)."""
    files = []
    truncated = False
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in SKIP_DIRS
            and not d.startswith(".")
            and (include_vendor or d.lower() not in VENDOR_DIRS)
        )
        for filename in sorted(filenames):
            path = Path(dirpath) / filename
            if not is_text_candidate(path):
                continue
            try:
                if path.stat().st_size > MAX_BYTES:
                    continue
            except OSError:
                continue
            if len(files) >= max_files:
                truncated = True
                return files, truncated
            files.append(path)
    return files, truncated


def git_info(root: Path):
    """Return a small git snapshot, or None if this is not a git worktree."""
    if not (root / ".git").exists():
        return None
    try:
        def run(args):
            proc = subprocess.run(
                ["git", "-C", str(root), *args],
                capture_output=True, text=True, timeout=15,
            )
            return proc.stdout.strip()

        commit = run(["rev-parse", "--short", "HEAD"])
        date = run(["log", "-1", "--format=%cs"])
        branch = run(["rev-parse", "--abbrev-ref", "HEAD"])
        dirty = bool(run(["status", "--porcelain", "--untracked-files=no"]))
        return {
            "commit": commit or "unknown",
            "date": date or "unknown",
            "branch": branch or "unknown",
            "dirty_tracked": dirty,
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {"error": str(exc)}


def find_license_files(root: Path):
    names = []
    for path in sorted(root.iterdir()):
        if path.is_file() and re.match(r"^(LICEN[CS]E|COPYING|NOTICE)(\..*)?$", path.name, re.I):
            names.append(path.name)
        elif path.is_dir() and path.name.lower() in {"licenses", "licences"}:
            names.append(path.name + "/")
    return names


def find_readme(root: Path):
    candidates = [
        path for path in root.iterdir()
        if path.is_file() and path.name.lower().startswith("readme")
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda p: (p.suffix.lower() != ".md", p.name.lower()))
    path = candidates[0]
    text = read_text(path)
    headings, excerpt = [], []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("![") or line.startswith("[!["):
            continue
        if line.startswith("#"):
            headings.append(redact(line))
        elif len(excerpt) < 18:
            excerpt.append(redact(line))
        if len(headings) >= 12 and len(excerpt) >= 18:
            break
    return {
        "path": path.name,
        "headings": headings[:12],
        "excerpt": excerpt[:18],
    }


def scan_repo(root: Path, max_hits: int, max_files: int, include_vendor: bool):
    files, truncated = iter_files(root, max_files, include_vendor)
    extensions = Counter(path.suffix.lower() or "<no-ext>" for path in files)
    hits = {cat: [] for cat in CATEGORIES}
    path_hits = {cat: [] for cat in CATEGORIES}
    seen_path_hints = set()
    seen_hits = set()

    for path in files:
        rel = path.relative_to(root).as_posix()
        for cat, rx in PATH_HINT_RULES:
            if len(path_hits[cat]) >= max_hits:
                continue
            if rx.search(rel):
                key = (cat, rel)
                if key in seen_path_hints:
                    continue
                seen_path_hints.add(key)
                path_hits[cat].append({"path": rel})

        text = read_text(path)
        for lineno, raw in enumerate(text.splitlines(), 1):
            line = raw.strip()
            if not line:
                continue
            for cat, rx, label in HIT_PATTERNS:
                if len(hits[cat]) >= max_hits:
                    continue
                if not rx.search(line):
                    continue
                key = (cat, rel, lineno)
                if key in seen_hits:
                    continue
                seen_hits.add(key)
                hits[cat].append({
                    "path": rel,
                    "line": lineno,
                    "kind": label,
                    "text": redact(line),
                })

    return {
        "name": root.name,
        "git": git_info(root),
        "license_files": find_license_files(root),
        "readme": find_readme(root),
        "scanned_files": len(files),
        "truncated_files": truncated,
        "extensions": dict(sorted(extensions.items())),
        "hits": hits,
        "path_hints": path_hits,
    }


def unique_names(repos):
    seen = Counter()
    result = []
    for repo in repos:
        seen[repo["name"]] += 1
        suffix = "" if seen[repo["name"]] == 1 else f"-{seen[repo['name']]}"
        result.append({**repo, "name": repo["name"] + suffix})
    return result


def render_markdown(repos, generated_at: str) -> str:
    lines = [
        "# Research asset scan",
        "",
        f"- Generated (UTC): `{generated_at}`",
        "- Scope: static index of candidate research assets. **This is not a conclusion.**",
        "- README claims are self-reported; verify entries in code/config before using.",
        "- The scanner may miss dynamic dispatch, notebooks, non-Python code, and generated files.",
        "",
    ]
    for repo in repos:
        lines += [f"## Repository: `{repo['name']}`", ""]
        git = repo.get("git")
        if git is None:
            lines.append("- Git: no `.git` found")
        elif "error" in git:
            lines.append(f"- Git: error ({redact(git['error'])})")
        else:
            lines.append(
                f"- Git: `{git.get('commit')}` on `{git.get('branch')}` "
                f"({git.get('date')}); tracked dirty: `{git.get('dirty_tracked')}`"
            )
        licenses = ", ".join(f"`{x}`" for x in repo["license_files"]) or "no top-level license file found"
        lines.append(f"- License files: {licenses}")
        lines.append(
            f"- Scanned text files: {repo['scanned_files']}"
            + (" (truncated by --max-files)" if repo["truncated_files"] else "")
        )
        ext = ", ".join(f"{k}={v}" for k, v in repo["extensions"].items())
        lines.append(f"- File types: {ext or 'none'}")

        readme = repo.get("readme")
        if readme:
            lines += ["", f"### README cues (`{readme['path']}`, self-reported)", ""]
            if readme["headings"]:
                lines += ["Headings:"] + [f"- {h}" for h in readme["headings"]] + [""]
            if readme["excerpt"]:
                lines += ["First cues:"] + [f"- {x}" for x in readme["excerpt"]]
        else:
            lines += ["", "### README cues", "", "- No README-like file found."]

        for cat in ["entrypoint", "model", "loss", "data", "metric", "mechanism", "config", "note"]:
            title = CATEGORY_TITLES[cat]
            lines += ["", f"### {title}", ""]
            hints = repo["path_hints"].get(cat, [])
            if hints:
                lines.append("Path hints: " + ", ".join(f"`{h['path']}`" for h in hints))
                lines.append("")
            entries = repo["hits"].get(cat, [])
            if entries:
                for item in entries:
                    lines.append(
                        f"- `{item['path']}:{item['line']}` — {item['kind']} — `{item['text']}`"
                    )
            else:
                lines.append("- None found; verify manually if this category matters.")

        lines += [
            "",
            "### Manual verification checklist",
            "",
            "- [ ] Which entrypoint/config is actually used at train and inference time?",
            "- [ ] Which model class is instantiated, and which modules run in forward?",
            "- [ ] What loss/objective and auxiliary signals are actually optimized?",
            "- [ ] What data/splits/metrics are used; any leakage or tuning on test?",
            "- [ ] What is claimed in README/paper vs implemented/verified in code?",
            "- [ ] License, authorship, and permission for unpublished/internal code?",
            "",
        ]
    return "\n".join(lines).rstrip() + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("repos", nargs="+", help="one or more repository directories")
    parser.add_argument("--json", action="store_true", help="emit JSON instead of Markdown")
    parser.add_argument("--out", metavar="FILE", help="write the report to FILE instead of stdout")
    parser.add_argument("--max-hits", type=int, default=12, help="max hits per category per repo (default: 12)")
    parser.add_argument("--max-files", type=int, default=4000, help="max text files scanned per repo (default: 4000)")
    parser.add_argument("--include-vendor", action="store_true", help="include vendor/third_party directories")
    args = parser.parse_args(argv)

    if args.max_hits < 1:
        parser.error("--max-hits must be >= 1")
    if args.max_files < 1:
        parser.error("--max-files must be >= 1")

    roots = []
    seen_roots = set()
    for raw in args.repos:
        path = Path(raw).expanduser()
        if not path.exists():
            parser.error(f"repository does not exist: {raw}")
        if not path.is_dir():
            parser.error(f"not a directory: {raw}")
        resolved = path.resolve()
        if resolved in seen_roots:
            continue
        seen_roots.add(resolved)
        roots.append(resolved)

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    repos = unique_names([
        scan_repo(root, args.max_hits, args.max_files, args.include_vendor)
        for root in roots
    ])

    if args.json:
        payload = {
            "schema_version": 1,
            "generated_at": generated_at,
            "repos": repos,
        }
        output = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    else:
        output = render_markdown(repos, generated_at)

    if args.out:
        out_path = Path(args.out).expanduser()
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(output, encoding="utf-8")
        except OSError as exc:
            print(f"error: could not write {out_path}: {exc}", file=sys.stderr)
            return 1
        print(f"Wrote {out_path}", file=sys.stderr)
    else:
        sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
