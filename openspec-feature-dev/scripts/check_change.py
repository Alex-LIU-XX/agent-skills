#!/usr/bin/env python3
"""OpenSpec change gate for openspec-feature-dev.

Hard-fails on structural problems (missing goal/artifacts/tasks or unfilled
placeholders). Quality findings (design wording, task verification hints, missing
goal metadata, etc.) are warnings by default; pass --strict to turn warnings into
failures.

When the `openspec` CLI is available it also runs `openspec validate <change>
--strict` (disable with --no-openspec). Use --openspec-root for standalone
OpenSpec stores or non-default locations.

Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

STAGES = ("plan", "apply", "verify", "archive")
TODO_RE = re.compile(r"\b(?:TODO|TBD|FIXME)\b", re.IGNORECASE)
KNOWN_PLACEHOLDER_RE = re.compile(
    r"<(?:change-id|capability-path|existing-capability-path|feature|goal|task|"
    r"entry-point|verify-cmd|base-class|hook-or-registry|baseline-command|"
    r"baseline-cmd|unit-cmd|regression-cmd|target-test|integration-cmd|"
    r"full-or-relevant-regression|docs/usage/migration|subclass/implementation/wrapper|"
    r"entry/config|base/hook/registry/config|base-class-or-interface|old-behavior-1|"
    r"old-behavior-2|path:symbol|flag|base)>"
)
CHANGE_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
GOAL_INLINE_RE = re.compile(
    r"(?im)^\s*(?:\*\*Goal:\*\*|\*\*Goal\*\*\s*:|Goal\s*:)\s*(.+?)\s*$"
)
CHECKBOX_RE = re.compile(r"^\s*[-*]\s+\[([^\]]*)\]\s*(.*?)\s*$")
VERIFY_HINT_RE = re.compile(
    r"`[^`]+`|\b(?:verify|test|tested|pytest|unittest|run|pass|passes|passed|assert)\b|"
    r"验证|测试|运行|通过|断言|复跑|单测",
    re.IGNORECASE,
)
DELTA_HEADER_RE = re.compile(
    r"(?im)^##\s+(ADDED|MODIFIED|REMOVED|RENAMED)\s+Requirements\s*$"
)
REQ_HEADER_RE = re.compile(r"(?im)^###\s+Requirement:\s*(.+?)\s*$")
SCENARIO_HEADER_RE = re.compile(r"(?im)^####\s+Scenario:\s*(.+?)\s*$")


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def strip_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)


def parse_h2(text: str) -> dict:
    sections = {}
    matches = list(re.finditer(r"(?m)^##\s+(.+?)\s*$", text))
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections[match.group(1).strip().lower()] = text[start:end].strip()
    return sections


def parse_meta(path: Path) -> dict:
    """Parse simple top-level YAML scalars used by .openspec.yaml."""
    if not path.is_file():
        return {}
    lines = read_text(path).splitlines()
    meta = {}
    index = 0
    while index < len(lines):
        match = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", lines[index])
        if not match:
            index += 1
            continue
        key, value = match.group(1), match.group(2).strip()
        if value in ("|", ">", "|-", ">-", "|+", ">+"):
            block = []
            index += 1
            while index < len(lines) and (
                lines[index].startswith((" ", "\t")) or not lines[index].strip()
            ):
                block.append(lines[index])
                index += 1
            value = " ".join(item.strip() for item in block if item.strip())
        else:
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            index += 1
        meta[key] = value
    return meta


def is_empty_content(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    if re.fullmatch(r"<[^>]+>", stripped):
        return True
    if re.fullmatch(r"(?i)(todo|tbd|fixme|待定|无)[.!\s]*", stripped):
        return True
    return False


def path_for_output(path: Path, repo_root: Path) -> str:
    try:
        return path.relative_to(repo_root).as_posix()
    except ValueError:
        return str(path)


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


def is_truthy(value) -> bool:
    return str(value).strip().lower() in ("true", "yes", "1", "on")


def resolve_openspec_root(repo_root: Path, given: str | None) -> Path:
    """Resolve an openspec/ root; accepts store roots or a parent containing openspec/."""
    if not given:
        return repo_root / "openspec"
    candidate = Path(given).expanduser().resolve()
    if candidate.name == "openspec" and (
        (candidate / "changes").is_dir() or (candidate / "config.yaml").is_file()
    ):
        return candidate
    if (candidate / "changes").is_dir() or (candidate / "config.yaml").is_file():
        return candidate
    nested = candidate / "openspec"
    if (nested / "changes").is_dir() or (nested / "config.yaml").is_file():
        return nested
    return candidate


def trim_output(text: str, limit: int = 30) -> str:
    lines = text.strip().splitlines()
    if len(lines) <= limit:
        return "\n".join(lines)
    return "\n".join(lines[:limit] + [f"... ({len(lines) - limit} more lines)"])


def run_openspec_validate(repo_root: Path, change: str, openspec_root: Path):
    """Return (status, message) with status in ok/failed/missing/skipped."""
    local_root = (repo_root / "openspec").resolve()
    if openspec_root.resolve() != local_root:
        return (
            "skipped",
            "openspec CLI validation skipped for a custom --openspec-root; "
            "run 'openspec validate <change> --strict' in that root yourself",
        )
    executable = shutil.which("openspec")
    if not executable:
        return (
            "missing",
            "openspec CLI not found; built-in structural checks were used "
            "(run 'openspec validate <change> --strict' when available)",
        )
    env = os.environ.copy()
    env["OPENSPEC_TELEMETRY"] = "0"
    env["NO_COLOR"] = "1"

    def call(extra):
        try:
            return subprocess.run(
                [executable, "validate", change, *extra],
                cwd=str(repo_root),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
        except OSError as exc:
            return exc

    result = call(["--strict"])
    if isinstance(result, OSError):
        return "missing", f"failed to run openspec CLI: {result}"
    output = result.stdout or ""
    if result.returncode != 0 and re.search(
        r"unknown option|unknown argument|unexpected argument", output, re.IGNORECASE
    ):
        result = call([])
        if isinstance(result, OSError):
            return "missing", f"failed to run openspec CLI: {result}"
        output = result.stdout or ""
    if result.returncode == 0:
        return "ok", output.strip()
    return "failed", trim_output(output)


def find_active_changes(changes_dir: Path):
    changes = []
    if not changes_dir.is_dir():
        return changes
    for path in sorted(changes_dir.iterdir()):
        if not path.is_dir() or path.name in ("archive", ".git"):
            continue
        if any(
            (path / name).exists()
            for name in (".openspec.yaml", "proposal.md", "tasks.md")
        ):
            changes.append(path.name)
    return changes


def find_goal(meta: dict, proposal_clean: str):
    goal = (meta.get("goal") or "").strip()
    if goal and not is_empty_content(goal):
        return goal, ".openspec.yaml:goal"
    match = GOAL_INLINE_RE.search(proposal_clean)
    if match:
        candidate = match.group(1).strip().strip("*_ ")
        if candidate and not is_empty_content(candidate):
            return candidate, "proposal.md:Goal"
    sections = parse_h2(proposal_clean)
    candidate = sections.get("goal", "").strip()
    if candidate and not is_empty_content(candidate):
        return candidate, "proposal.md:## Goal"
    return None, None


def scan_placeholders(path: Path, repo_root: Path, errors: list, warnings: list):
    text = read_text(path)
    label = path_for_output(path, repo_root)
    if not text:
        return
    for line_no, line in enumerate(text.splitlines(), start=1):
        if TODO_RE.search(line):
            errors.append(f"{label}:{line_no}: still contains TODO/TBD/FIXME")
        if KNOWN_PLACEHOLDER_RE.search(line):
            errors.append(f"{label}:{line_no}: still contains a template placeholder")
        if "<!--" in line:
            warnings.append(
                f"{label}:{line_no}: contains HTML comment (template guidance?)"
            )


def check_proposal(change_dir: Path, repo_root: Path, meta: dict, errors: list, warnings: list):
    path = change_dir / "proposal.md"
    if not path.is_file():
        errors.append("proposal.md: missing")
        return None
    text = read_text(path)
    if not text.strip():
        errors.append("proposal.md: empty")
        return None
    clean = strip_comments(text)
    sections = parse_h2(clean)
    for required in ("why", "what changes"):
        if required not in sections:
            errors.append(f"proposal.md: missing '## {required.title()}' section")
        elif is_empty_content(sections[required]):
            errors.append(f"proposal.md: '## {required.title()}' is empty")
    if "capabilities" not in sections:
        warnings.append("proposal.md: missing '## Capabilities' section")
    elif is_empty_content(sections["capabilities"]):
        if not is_truthy(meta.get("skip_specs", "")):
            warnings.append("proposal.md: '## Capabilities' is empty")
    if "impact" not in sections:
        warnings.append("proposal.md: missing '## Impact' section")
    return clean


def check_specs(
    change_dir: Path,
    openspec_root: Path,
    repo_root: Path,
    skip_specs: bool,
    errors: list,
    warnings: list,
    required: bool = True,
):
    specs_dir = change_dir / "specs"
    spec_files = sorted(specs_dir.rglob("*.md")) if specs_dir.is_dir() else []
    if skip_specs:
        if spec_files:
            errors.append(
                "skip_specs is true but delta spec files exist under specs/"
            )
        else:
            warnings.append(
                "skip_specs is true: confirm this change has no behavior change"
            )
        return set()
    if not spec_files:
        if required:
            errors.append(
                "specs/: missing delta specs (add specs/<capability>/spec.md, "
                "or set skip_specs: true only for a no-behavior-change change)"
            )
        else:
            warnings.append("specs/: no delta specs (custom schema or non-default layout)")
        return set()

    kinds = set()
    for path in spec_files:
        label = path_for_output(path, repo_root)
        text = strip_comments(read_text(path))
        if not text.strip():
            errors.append(f"{label}: empty")
            continue
        if not DELTA_HEADER_RE.search(text):
            errors.append(
                f"{label}: no delta section "
                "(expected '## ADDED/MODIFIED/REMOVED/RENAMED Requirements')"
            )
            continue

        rel = path.parent.relative_to(specs_dir).as_posix()
        if rel == ".":
            rel = path.stem
        main_spec = openspec_root / "specs" / rel / "spec.md"
        is_new_capability = not main_spec.is_file()

        sections = parse_h2(text)
        if is_new_capability:
            purpose = sections.get("purpose", "").strip()
            if not purpose:
                errors.append(f"{label}: new capability needs a '## Purpose' section")
            elif len(purpose) < 50:
                warnings.append(
                    f"{label}: '## Purpose' is short ({len(purpose)} chars); "
                    "OpenSpec --strict expects 50+"
                )
        elif "purpose" in sections:
            warnings.append(
                f"{label}: '## Purpose' on an existing capability is ignored on archive"
            )

        matches = list(DELTA_HEADER_RE.finditer(text))
        for index, match in enumerate(matches):
            kind = match.group(1).upper()
            kinds.add(kind)
            start = match.end()
            next_delta = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            block = text[start:next_delta]
            # Stop at the next non-delta H2 section if one appears before another delta.
            next_h2 = re.search(r"(?m)^##\s+(?!\s*(?:ADDED|MODIFIED|REMOVED|RENAMED)\s+Requirements)", block)
            if next_h2:
                block = block[: next_h2.start()]

            req_matches = list(REQ_HEADER_RE.finditer(block))
            if not req_matches:
                errors.append(f"{label}: '## {kind} Requirements' has no requirements")
                continue
            for req_index, req_match in enumerate(req_matches):
                req_name = req_match.group(1).strip()
                req_start = req_match.end()
                req_end = (
                    req_matches[req_index + 1].start()
                    if req_index + 1 < len(req_matches)
                    else len(block)
                )
                req_block = block[req_start:req_end]
                if kind in ("ADDED", "MODIFIED"):
                    if not SCENARIO_HEADER_RE.search(req_block):
                        errors.append(
                            f"{label}: requirement '{req_name}' ({kind}) has no scenario"
                        )
                        continue
                    scenario_matches = list(SCENARIO_HEADER_RE.finditer(req_block))
                    for s_index, scenario_match in enumerate(scenario_matches):
                        scenario_name = scenario_match.group(1).strip()
                        s_start = scenario_match.end()
                        s_end = (
                            scenario_matches[s_index + 1].start()
                            if s_index + 1 < len(scenario_matches)
                            else len(req_block)
                        )
                        scenario_body = req_block[s_start:s_end]
                        if not re.search(r"\b(?:WHEN|GIVEN)\b", scenario_body, re.IGNORECASE):
                            errors.append(
                                f"{label}: scenario '{scenario_name}' lacks WHEN/GIVEN"
                            )
                        if not re.search(r"\bTHEN\b", scenario_body, re.IGNORECASE):
                            errors.append(
                                f"{label}: scenario '{scenario_name}' lacks THEN"
                            )
                elif kind == "REMOVED":
                    if not re.search(r"(?i)\bReason\b|原因", req_block):
                        errors.append(
                            f"{label}: REMOVED requirement '{req_name}' lacks Reason"
                        )
                    if not re.search(r"(?i)\bMigration\b|迁移", req_block):
                        errors.append(
                            f"{label}: REMOVED requirement '{req_name}' lacks Migration"
                        )
    return kinds


def check_design(
    change_dir: Path,
    repo_root: Path,
    errors: list,
    warnings: list,
    required: bool = False,
):
    path = change_dir / "design.md"
    if not path.is_file():
        if required:
            errors.append(
                "design.md: missing (required when changing existing behavior, "
                "using skip_specs, or when --require-design is set)"
            )
        else:
            warnings.append(
                "design.md: missing (recommended for new capabilities; "
                "pass --require-design to enforce)"
            )
        return
    text = strip_comments(read_text(path))
    if is_empty_content(text):
        errors.append("design.md: empty")
        return
    checks = [
        (
            r"扩展|继承|复用|子类|extension|inherit|hook|strategy|wrapper|decorator",
            "does not describe inherited/extended abstractions or extension points",
        ),
        (
            r"兼容|向后兼容|回退|compatib|backward|迁移|migration",
            "does not describe compatibility, rollback compatibility, or migration",
        ),
        (
            r"回滚|回退|rollback|revert|关闭.*(?:开关|flag)|feature\s*flag",
            "does not describe rollback",
        ),
        (
            r"风险|risk|trade-?off|权衡|限制|limitation",
            "does not describe risks or trade-offs",
        ),
    ]
    for pattern, message in checks:
        if not re.search(pattern, text, re.IGNORECASE):
            warnings.append(f"design.md: {message}")
    if not re.search(r"non-goal|非目标|范围外|out\s+of\s+scope|不做", text, re.IGNORECASE):
        warnings.append("design.md: no explicit Non-Goals / out-of-scope")


def check_tasks(change_dir: Path, repo_root: Path, errors: list, warnings: list):
    path = change_dir / "tasks.md"
    if not path.is_file():
        errors.append("tasks.md: missing")
        return {"done": 0, "total": 0, "next": []}
    text = read_text(path)
    if not text.strip():
        errors.append("tasks.md: empty")
        return {"done": 0, "total": 0, "next": []}
    done = 0
    total = 0
    next_tasks = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        match = CHECKBOX_RE.match(line)
        if not match:
            continue
        total += 1
        marker = match.group(1).strip()
        description = match.group(2).strip()
        if not description:
            errors.append(f"tasks.md:{line_no}: checkbox has no description")
            continue
        if "<!--" in description:
            errors.append(f"tasks.md:{line_no}: task description is still a template comment")
        if marker.lower() == "x":
            done += 1
        else:
            if len(next_tasks) < 8:
                next_tasks.append(description)
        if not VERIFY_HINT_RE.search(description):
            warnings.append(
                f"tasks.md:{line_no}: task does not state how to verify: {description[:80]}"
            )
    if total == 0:
        errors.append("tasks.md: no '- [ ]' checkbox tasks found")
    elif total == 1:
        warnings.append("tasks.md: only one task; consider splitting into verifiable increments")
    return {"done": done, "total": total, "next": next_tasks}


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Validate an active OpenSpec change for the openspec-feature-dev workflow. "
            "Checks goal, proposal, design, tasks and delta specs."
        )
    )
    parser.add_argument("--change", help="change id (auto-detected if exactly one active change)")
    parser.add_argument(
        "--stage",
        choices=STAGES,
        default="plan",
        help="lifecycle gate to enforce (default: plan)",
    )
    parser.add_argument("--repo-root", help="repository root (default: git toplevel)")
    parser.add_argument(
        "--openspec-root",
        help="path to openspec/ (or a store root); default: <repo>/openspec",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="promote quality warnings (design wording, verification hints, etc.) to failures",
    )
    parser.add_argument(
        "--require-design",
        action="store_true",
        help="always require design.md, even for ADDED-only changes",
    )
    parser.add_argument(
        "--no-openspec",
        action="store_true",
        help="do not call the openspec CLI for validation",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON")
    args = parser.parse_args()

    repo_root = find_repo_root(args.repo_root)
    openspec_root = resolve_openspec_root(repo_root, args.openspec_root)
    changes_dir = openspec_root / "changes"
    errors: list[str] = []
    warnings: list[str] = []

    if not changes_dir.is_dir():
        errors.append(
            f"openspec/changes: not found under {openspec_root}; run 'openspec init' "
            "or pass --openspec-root <path>"
        )
        emit(args, repo_root, None, errors, warnings, {}, {}, None, None, {})
        return 1

    active = find_active_changes(changes_dir)
    change = args.change
    if not change:
        if len(active) == 1:
            change = active[0]
        elif not active:
            errors.append("no active OpenSpec change found; create one with 'openspec new change'")
            emit(args, repo_root, None, errors, warnings, {}, {}, None, None, {})
            return 1
        else:
            errors.append(
                "multiple active changes; pass --change <id>: " + ", ".join(active)
            )
            emit(args, repo_root, None, errors, warnings, {}, {}, None, None, {})
            return 1
    if "/" in change or "\\" in change or change in (".", ".."):
        errors.append(f"invalid change id: {change}")
        emit(args, repo_root, change, errors, warnings, {}, {}, None, None, {})
        return 1
    if not CHANGE_NAME_RE.match(change):
        warnings.append(f"change id is not lowercase kebab-case: {change}")

    change_dir = changes_dir / change
    if not change_dir.is_dir():
        archive_dir = changes_dir / "archive"
        archived = []
        if archive_dir.is_dir():
            archived = [p.name for p in archive_dir.iterdir() if p.name.endswith("-" + change)]
        if archived:
            errors.append(
                f"change '{change}' is archived ({archived[0]}); create a new active change"
            )
        else:
            errors.append(
                f"change '{change}' not found under openspec/changes/"
                + (f"; active: {', '.join(active)}" if active else "")
            )
        emit(args, repo_root, change, errors, warnings, {}, {}, None, None, {})
        return 1

    meta = parse_meta(change_dir / ".openspec.yaml")
    config = parse_meta(openspec_root / "config.yaml")
    skip_specs = is_truthy(meta.get("skip_specs", ""))
    schema_name = str(meta.get("schema") or config.get("schema") or "spec-driven")
    is_default_schema = schema_name == "spec-driven"
    if not (change_dir / ".openspec.yaml").is_file():
        warnings.append(".openspec.yaml: missing (older OpenSpec layout?)")
    if not is_default_schema:
        warnings.append(
            f"custom schema '{schema_name}': artifact checks assume proposal/tasks; "
            "treat 'openspec validate' as authoritative"
        )
    if config.get("store") and args.openspec_root is None:
        warnings.append(
            f"openspec/config.yaml declares store: {config.get('store')}; "
            "pass --openspec-root <store-path> so this script checks the same root"
        )

    proposal_clean = check_proposal(change_dir, repo_root, meta, errors, warnings)
    inline_goal, inline_source = find_goal({}, proposal_clean or "")
    meta_goal = (meta.get("goal") or "").strip()
    if meta_goal and not is_empty_content(meta_goal):
        goal, goal_source = meta_goal, ".openspec.yaml:goal"
    elif inline_goal:
        goal, goal_source = inline_goal, inline_source
        warnings.append(
            "goal: not stored in .openspec.yaml; prefer 'openspec new change --goal' "
            "or add goal: to .openspec.yaml"
        )
    else:
        goal, goal_source = None, None
    if (
        meta_goal
        and inline_goal
        and not is_empty_content(meta_goal)
        and re.sub(r"\s+", " ", meta_goal.strip().lower())
        != re.sub(r"\s+", " ", inline_goal.strip().lower())
    ):
        warnings.append("goal: .openspec.yaml goal and proposal **Goal:** differ")
    if not goal:
        errors.append(
            "goal: missing; pass --goal when creating the change, or add "
            "'**Goal:** ...' under '## Why' in proposal.md, or set goal: in .openspec.yaml"
        )
    elif is_empty_content(goal):
        errors.append("goal: placeholder or empty")
    elif len(re.sub(r"\s", "", goal)) < 6:
        warnings.append(f"goal: very short, check that it is verifiable: {goal!r}")

    delta_kinds = check_specs(
        change_dir,
        openspec_root,
        repo_root,
        skip_specs,
        errors,
        warnings,
        required=is_default_schema,
    )
    design_required = args.require_design or skip_specs or bool(
        delta_kinds & {"MODIFIED", "REMOVED", "RENAMED"}
    )
    check_design(change_dir, repo_root, errors, warnings, required=design_required)
    task_info = check_tasks(change_dir, repo_root, errors, warnings)

    artifacts = {
        "proposal": (change_dir / "proposal.md").is_file(),
        "specs": bool(
            list((change_dir / "specs").rglob("*.md"))
            if (change_dir / "specs").is_dir()
            else []
        ),
        "design": (change_dir / "design.md").is_file(),
        "tasks": (change_dir / "tasks.md").is_file(),
    }
    for name in ("proposal.md", "design.md", "tasks.md"):
        scan_placeholders(change_dir / name, repo_root, errors, warnings)
    specs_dir = change_dir / "specs"
    if specs_dir.is_dir():
        for spec_file in sorted(specs_dir.rglob("*.md")):
            scan_placeholders(spec_file, repo_root, errors, warnings)

    if args.stage in ("verify", "archive"):
        if task_info["total"] == 0:
            errors.append(f"{args.stage}: no tasks to verify")
        elif task_info["done"] < task_info["total"]:
            errors.append(
                f"{args.stage}: {task_info['total'] - task_info['done']} task(s) still unchecked"
            )
    elif args.stage == "apply":
        if task_info["total"] and task_info["done"] == task_info["total"]:
            warnings.append("apply: all tasks are already checked; run --stage verify")

    if not args.no_openspec:
        cli_status, cli_message = run_openspec_validate(repo_root, change, openspec_root)
        if cli_status == "failed":
            errors.append("openspec validate --strict failed:\n" + cli_message)
        elif cli_status in ("missing", "skipped"):
            warnings.append(cli_message)

    if args.strict:
        environment_prefixes = (
            "openspec CLI not found",
            "openspec CLI validation skipped",
        )
        promoted = [w for w in warnings if not w.startswith(environment_prefixes)]
        kept = [w for w in warnings if w.startswith(environment_prefixes)]
        errors.extend(promoted)
        warnings = kept

    emit(args, repo_root, change, errors, warnings, artifacts, task_info, goal, goal_source, meta)
    return 1 if errors else 0


def emit(
    args,
    repo_root: Path,
    change,
    errors: list,
    warnings: list,
    artifacts: dict,
    task_info: dict,
    goal,
    goal_source,
    meta: dict,
) -> None:
    if args.json:
        payload = {
            "ok": not errors,
            "change": change,
            "stage": args.stage,
            "goal": goal,
            "goal_source": goal_source,
            "artifacts": artifacts,
            "progress": {
                "done": task_info.get("done", 0),
                "total": task_info.get("total", 0),
            },
            "next_tasks": task_info.get("next", []),
            "errors": errors,
            "warnings": warnings,
            "meta": meta,
            "repo_root": str(repo_root),
            "strict": bool(args.strict),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    print(f"== change: {change or '-'}")
    print(f"== stage: {args.stage}" + (" (strict)" if args.strict else ""))
    print(f"== goal: {goal or '-'}" + (f"  [{goal_source}]" if goal_source else ""))
    print(
        "== artifacts: "
        + " ".join(f"{name}={'yes' if ok else 'no'}" for name, ok in artifacts.items())
    )
    if task_info:
        print(
            f"== tasks: {task_info.get('done', 0)}/{task_info.get('total', 0)} done"
        )
        next_tasks = task_info.get("next", [])
        if next_tasks:
            print("== next:")
            for task in next_tasks:
                print(f"   - [ ] {task}")
    if warnings:
        print("== warnings:")
        for warning in warnings:
            print(f"   ! {warning}")
    if errors:
        print("== errors:")
        for error in errors:
            print(f"   x {error}")
        print("[check] FAILED")
    else:
        print("[check] OK")


if __name__ == "__main__":
    sys.exit(main())
