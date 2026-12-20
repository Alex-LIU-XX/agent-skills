#!/usr/bin/env python3
"""Increment guard for openspec-feature-dev.

Inspects one increment's diff (working tree vs a base, or the index with
--staged) and reports rewrite/big-bang signs: deleted files, mostly-rewritten
files, a large diff, and code edits without any test edits.

Findings are warnings by default; pass --strict to fail on them. Planning files
under openspec/ are excluded by default (use --include-planning to count them).
Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import subprocess
import sys
from pathlib import Path

CODE_EXTS = {
    ".py",
    ".pyi",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".mjs",
    ".cjs",
    ".java",
    ".kt",
    ".kts",
    ".go",
    ".rs",
    ".c",
    ".cc",
    ".cpp",
    ".cxx",
    ".h",
    ".hpp",
    ".cs",
    ".rb",
    ".php",
    ".swift",
    ".scala",
    ".sh",
    ".bash",
    ".lua",
    ".m",
    ".mm",
}
TEST_SEGMENTS = {"test", "tests", "__tests__", "spec", "specs"}
BASE_HINT_RE = re.compile(
    r"(?:^|/)(?:base|abstract|core|common|shared|interface|protocol)(?:[._/-]|$)",
    re.IGNORECASE,
)


def run_git(repo_root: Path, *args: str):
    try:
        return subprocess.run(
            ["git", "-C", str(repo_root), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except OSError:
        return None


def find_repo_root(given: str | None) -> Path:
    if given:
        return Path(given).resolve()
    result = run_git(Path.cwd(), "rev-parse", "--show-toplevel")
    if result is not None and result.returncode == 0 and result.stdout.strip():
        return Path(result.stdout.strip()).resolve()
    return Path.cwd().resolve()


def parse_name_status(text: str):
    """Parse `git diff --name-status -z` output."""
    tokens = text.split("\0")
    statuses = {}
    index = 0
    while index < len(tokens):
        status = tokens[index].strip()
        index += 1
        if not status:
            continue
        if status[:1] in ("R", "C"):
            old_path = tokens[index] if index < len(tokens) else ""
            new_path = tokens[index + 1] if index + 1 < len(tokens) else ""
            index += 2
        else:
            new_path = tokens[index] if index < len(tokens) else ""
            old_path = new_path
            index += 1
        if new_path:
            statuses[new_path] = {"status": status, "old_path": old_path}
    return statuses


def parse_numstat(text: str):
    """Parse `git diff --numstat -z` output."""
    tokens = text.split("\0")
    entries = {}
    index = 0
    while index < len(tokens):
        chunk = tokens[index]
        index += 1
        if not chunk.strip():
            continue
        parts = chunk.split("\t")
        if len(parts) < 2:
            continue
        added_raw, deleted_raw = parts[0], parts[1]
        if len(parts) >= 3 and parts[2]:
            new_path = parts[2]
        else:
            # Rename/copy: the path is split into old/new NUL-terminated tokens.
            if index + 1 >= len(tokens):
                continue
            index += 1  # skip old path
            new_path = tokens[index]
            index += 1
        entries[new_path] = {
            "added": 0 if added_raw == "-" else int(added_raw),
            "deleted": 0 if deleted_raw == "-" else int(deleted_raw),
            "binary": added_raw == "-" or deleted_raw == "-",
        }
    return entries


def is_excluded(path: str, patterns) -> bool:
    for pattern in patterns:
        if pattern.endswith("/") and path.startswith(pattern):
            return True
        if fnmatch.fnmatchcase(path, pattern):
            return True
    return False


def old_line_count(repo_root: Path, base: str, path: str):
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_root), "show", f"{base}:{path}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    data = result.stdout
    if b"\x00" in data[:8192]:
        return None
    return len(data.splitlines())


def count_untracked(path: Path):
    try:
        data = path.read_bytes()
    except OSError:
        return 0, True
    if b"\x00" in data[:8192]:
        return 0, True
    return len(data.splitlines()), False


def is_test_path(path: str) -> bool:
    normalized = path.replace("\\", "/").lower()
    if normalized.startswith("openspec/"):
        return False
    parts = normalized.split("/")
    if any(part in TEST_SEGMENTS for part in parts[:-1]):
        return True
    base = parts[-1]
    return (
        base.startswith("test_")
        or "_test." in base
        or ".test." in base
        or ".spec." in base
        or base.endswith("_spec.py")
        or base.endswith("_spec.rb")
    )


def is_code_path(path: str) -> bool:
    return Path(path).suffix.lower() in CODE_EXTS and not is_test_path(path)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Report rewrite/big-bang signs in one increment's diff. "
            "Default compares the working tree (including untracked files) with --base; "
            "findings are warnings until --strict is set."
        )
    )
    parser.add_argument(
        "--base",
        default="HEAD",
        help="base revision to diff against (default: HEAD; use HEAD~1 for the last commit)",
    )
    parser.add_argument(
        "--staged", action="store_true", help="check only the staged index"
    )
    parser.add_argument(
        "--max-lines",
        type=int,
        default=800,
        help="report when additions+deletions exceed this (default: 800)",
    )
    parser.add_argument(
        "--max-files",
        type=int,
        default=20,
        help="report when changed files exceed this (default: 20)",
    )
    parser.add_argument(
        "--max-delete-ratio",
        type=float,
        default=0.70,
        help="report when one modified file deletes this fraction of old lines (default: 0.70)",
    )
    parser.add_argument(
        "--allow-delete",
        action="store_true",
        help="do not report deletion of tracked files in this increment",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="turn warnings into failures",
    )
    parser.add_argument(
        "--include-planning",
        action="store_true",
        help="include openspec/ planning files in file/line counts (excluded by default)",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help="exclude paths matching this glob (repeatable)",
    )
    parser.add_argument("--repo-root", help="repository root (default: git toplevel)")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    args = parser.parse_args()

    repo_root = find_repo_root(args.repo_root)
    errors = []
    warnings = []

    verify = run_git(repo_root, "rev-parse", "--verify", "--quiet", args.base + "^{commit}")
    if verify is None or verify.returncode != 0:
        print(f"error: base revision not found: {args.base}", file=sys.stderr)
        return 1

    diff_args = ["--cached"] if args.staged else []
    diff_args += ["--find-renames", args.base]
    name_status = run_git(repo_root, "diff", *diff_args, "--name-status", "-z")
    numstat = run_git(repo_root, "diff", *diff_args, "--numstat", "-z")
    if name_status is None or numstat is None:
        print("error: git is not available", file=sys.stderr)
        return 1
    if name_status.returncode != 0:
        print(f"error: git diff failed: {name_status.stderr.strip()}", file=sys.stderr)
        return 1

    statuses = parse_name_status(name_status.stdout)
    stats = parse_numstat(numstat.stdout)
    files = {}

    for path, meta in statuses.items():
        stat = stats.get(path, {"added": 0, "deleted": 0, "binary": False})
        files[path] = {
            "path": path,
            "status": meta["status"],
            "old_path": meta["old_path"],
            "added": stat["added"],
            "deleted": stat["deleted"],
            "binary": stat["binary"],
        }

    if not args.staged:
        untracked = run_git(repo_root, "ls-files", "--others", "--exclude-standard")
        if untracked is not None and untracked.returncode == 0:
            for line in untracked.stdout.splitlines():
                if not line.strip():
                    continue
                file_path = repo_root / line
                if not file_path.is_file():
                    continue
                added, binary = count_untracked(file_path)
                files[line] = {
                    "path": line,
                    "status": "??",
                    "old_path": line,
                    "added": added,
                    "deleted": 0,
                    "binary": binary,
                }

    exclude_patterns = list(args.exclude)
    if not args.include_planning:
        exclude_patterns.append("openspec/*")
    if exclude_patterns:
        files = {
            path: item
            for path, item in files.items()
            if not is_excluded(path, exclude_patterns)
        }
        stats = {
            path: item
            for path, item in stats.items()
            if not is_excluded(path, exclude_patterns)
        }

    if not files:
        if args.json:
            print(
                json.dumps(
                    {
                        "ok": True,
                        "base": args.base,
                        "staged": args.staged,
                        "files": [],
                        "total_added": 0,
                        "total_deleted": 0,
                        "total_changed": 0,
                        "warnings": [],
                        "errors": [],
                        "strict": args.strict,
                        "exclude_patterns": exclude_patterns,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            suffix = (
                " after excluding " + ", ".join(exclude_patterns)
                if exclude_patterns
                else ""
            )
            print(f"== no changes against {args.base}{suffix}")
            print("[check] OK (nothing to check)")
        return 0

    deleted_files = []
    renamed_files = []
    total_added = 0
    total_deleted = 0
    binary_files = []
    changed_code = []
    changed_tests = []

    for path in sorted(files):
        item = files[path]
        status = item["status"]
        if status.startswith("D"):
            deleted_files.append(path)
        elif status[:1] in ("R", "C") and item["old_path"] != path:
            renamed_files.append(f"{item['old_path']} -> {path}")
        if item["binary"]:
            binary_files.append(path)
        total_added += item["added"]
        total_deleted += item["deleted"]
        if is_code_path(path):
            changed_code.append(path)
        if is_test_path(path):
            changed_tests.append(path)
        if status.startswith("M") and BASE_HINT_RE.search(path):
            warnings.append(
                f"modified base/shared-looking file: {path} "
                "(confirm this is an extension point, not a behavior change for one caller)"
            )

    total_lines = total_added + total_deleted

    if deleted_files and not args.allow_delete:
        warnings.append(
            "deleted tracked file(s) in an increment: "
            + ", ".join(deleted_files)
            + " -- keep old paths during incremental rollout or pass --allow-delete"
        )

    for path in sorted(stats):
        stat = stats[path]
        item = files.get(path, {})
        status = item.get("status", "")
        if status.startswith(("D", "A")) or status == "??":
            continue
        if stat["binary"]:
            continue
        added, deleted = stat["added"], stat["deleted"]
        if deleted < 30:
            continue
        old_path = item.get("old_path", path)
        old_lines = old_line_count(repo_root, args.base, old_path)
        if old_lines and old_lines > 0:
            ratio = deleted / old_lines
            if ratio >= args.max_delete_ratio:
                warnings.append(
                    f"possible rewrite of {path}: -{deleted} lines of {old_lines} "
                    f"old lines ({ratio:.0%}); extend via inheritance/wrapper "
                    "or split a preparatory refactor"
                )

    if total_lines > args.max_lines:
        warnings.append(
            f"increment too large: {total_lines} changed lines "
            f"(limit {args.max_lines}); split into smaller verifiable increments"
        )
    elif total_lines > max(1, int(args.max_lines * 0.6)):
        warnings.append(
            f"large increment: {total_lines} changed lines "
            f"(limit {args.max_lines}); consider splitting"
        )

    if len(files) > args.max_files:
        warnings.append(
            f"increment touches too many files: {len(files)} (limit {args.max_files})"
        )
    elif len(files) > max(1, int(args.max_files * 0.6)):
        warnings.append(
            f"increment touches {len(files)} files (limit {args.max_files})"
        )

    if renamed_files:
        warnings.append(
            "renamed file(s) in this increment (consider a separate refactor): "
            + ", ".join(sorted(renamed_files))
        )
    if binary_files:
        warnings.append(
            "binary file(s) changed (line count is 0): " + ", ".join(sorted(binary_files))
        )
    if changed_code and not changed_tests:
        warnings.append(
            "code changed but no test file changed; add a test for this increment "
            "or note why not"
        )
    if changed_tests and not changed_code:
        warnings.append("only tests changed; confirm a code change was not forgotten")

    if args.strict:
        errors.extend(warnings)
        warnings = []

    if args.json:
        payload = {
            "ok": not errors,
            "base": args.base,
            "staged": args.staged,
            "files": [files[path] for path in sorted(files)],
            "total_added": total_added,
            "total_deleted": total_deleted,
            "total_changed": total_lines,
            "warnings": warnings,
            "errors": errors,
            "strict": args.strict,
            "exclude_patterns": exclude_patterns,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if errors else 0

    print(
        f"== base: {args.base}"
        + (" (staged only)" if args.staged else "")
        + (" (strict)" if args.strict else "")
    )
    print(
        f"== change: {len(files)} file(s), +{total_added} / -{total_deleted} "
        f"({total_lines} lines)"
    )
    for path in sorted(files):
        item = files[path]
        print(
            f"   {item['status']:<4} +{item['added']:<5} -{item['deleted']:<5} {path}"
        )
    if warnings:
        print("== warnings:")
        for warning in warnings:
            print(f"   ! {warning}")
    if errors:
        print("== errors:")
        for error in errors:
            print(f"   x {error}")
        print("[check] FAILED")
        return 1
    print("[check] OK")


if __name__ == "__main__":
    sys.exit(main())
