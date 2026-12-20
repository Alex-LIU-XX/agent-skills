#!/usr/bin/env python3
"""Self-tests for check_change.py and check_increment.py.

Runs entirely in temporary directories with the Python standard library + git.
Usage: python3 scripts/selftest.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
CHECK_CHANGE = SCRIPT_DIR / "check_change.py"
CHECK_INCREMENT = SCRIPT_DIR / "check_increment.py"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def run_script(script: Path, args, cwd: Path):
    return subprocess.run(
        [sys.executable, str(script), *args],
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def load_json(proc) -> dict:
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(
            f"expected JSON, rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
        ) from exc


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def write_change(
    openspec_root: Path,
    change_id: str = "add-demo",
    kind: str = "ADDED",
    design: bool = True,
    goal_metadata: bool = True,
    tasks_done: bool = False,
    skip_specs: bool = False,
    schema: str = "spec-driven",
    main_spec: bool = False,
    todo: bool = False,
) -> Path:
    change_dir = openspec_root / "changes" / change_id
    meta_lines = [f"schema: {schema}", "created: 2026-01-01"]
    if goal_metadata:
        meta_lines.append("goal: Add a demo capability without changing defaults")
    if skip_specs:
        meta_lines.append("skip_specs: true")
    write(change_dir / ".openspec.yaml", "\n".join(meta_lines) + "\n")

    write(
        change_dir / "proposal.md",
        """# Proposal

## Why

Users need a demo capability that is opt-in.

## What Changes

- Add an opt-in demo capability; default behavior stays unchanged.

## Capabilities

### New Capabilities

- `demo`: opt-in demo capability.

## Impact

- New module only.
""",
    )

    if not skip_specs:
        if main_spec:
            write(
                openspec_root / "specs" / "demo" / "spec.md",
                """# Demo Specification

## Purpose

Existing demo behavior that this change modifies.

## Requirements

### Requirement: Demo behavior

The system MUST keep the default path working.
""",
            )
        purpose = "" if main_spec else "## Purpose\n\nAllow users to opt into demo behavior without changing defaults.\n\n"
        body = (
            """## MODIFIED Requirements

### Requirement: Demo behavior

The system MUST add the new behavior while keeping the old default.

#### Scenario: Default run

- WHEN the flag is absent
- THEN the old behavior is kept
"""
            if kind == "MODIFIED"
            else """## ADDED Requirements

### Requirement: Demo flag is opt-in

The system MUST keep the default behavior unchanged unless enabled.

#### Scenario: Default run

- WHEN the flag is absent
- THEN the existing behavior is preserved

#### Scenario: Demo run

- WHEN the flag is enabled
- THEN the demo behavior is active
"""
        )
        write(change_dir / "specs" / "demo" / "spec.md", "# Spec Delta\n\n" + purpose + body)

    marker = "x" if tasks_done else " "
    task_text = f"""# Tasks

## 1. Demo

- [{marker}] 1.1 Add contract test for the default path and run `pytest -q`
- [{marker}] 1.2 Add the opt-in demo module and run `pytest -q`
"""
    if todo:
        task_text += "\n- [ ] 1.2 TODO finish this task\n"
    write(change_dir / "tasks.md", task_text)

    if design:
        write(
            change_dir / "design.md",
            """# Design

## Extension Map

Extend the existing service via an optional hook; default stays off.

## Compatibility & Migration

Existing behavior is preserved; no migration is needed.

## Rollback

Disable the feature flag to roll back.

## Risks / Trade-offs

Low risk; the new path adds a small amount of configuration.
Non-goals: no behavior change on the default path.
""",
        )
    return change_dir


def change_args(change_id: str, stage: str = "plan"):
    return ["--change", change_id, "--stage", stage, "--json", "--no-openspec"]


def test_empty_repo():
    with tempfile.TemporaryDirectory() as tmp:
        proc = run_script(
            CHECK_CHANGE,
            ["--repo-root", tmp, "--stage", "plan", "--json", "--no-openspec"],
            Path(tmp),
        )
        expect(proc.returncode == 1, "empty repo should fail")
        payload = load_json(proc)
        expect(not payload["ok"], "empty repo should have ok=false")


def test_lite_added_change():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_change(root / "openspec", design=False)
        proc = run_script(CHECK_CHANGE, ["--repo-root", tmp, *change_args("add-demo")], root)
        expect(proc.returncode == 0, f"ADDED-only without design should pass: {proc.stdout}")
        payload = load_json(proc)
        expect(any("design.md: missing" in item for item in payload["warnings"]), "missing design should warn")

        proc = run_script(
            CHECK_CHANGE,
            ["--repo-root", tmp, *change_args("add-demo"), "--require-design"],
            root,
        )
        expect(proc.returncode == 1, "--require-design should fail when design is missing")

        write(
            root / "openspec" / "changes" / "add-demo" / "design.md",
            """# Design

Extension: reuse the existing service through an optional hook.
Compatibility: default behavior is unchanged.
Rollback: disable the feature flag.
Risks: low. Non-goals: no default behavior change.
""",
        )
        proc = run_script(
            CHECK_CHANGE,
            ["--repo-root", tmp, *change_args("add-demo"), "--strict"],
            root,
        )
        expect(proc.returncode == 0, f"valid strict change should pass: {proc.stdout}")


def test_goal_fallback():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        change_dir = write_change(root / "openspec", goal_metadata=False)
        proposal = change_dir / "proposal.md"
        proposal.write_text(
            proposal.read_text(encoding="utf-8").replace(
                "## Why\n", "## Why\n\n**Goal:** Add an opt-in demo capability safely.\n"
            ),
            encoding="utf-8",
        )
        proc = run_script(CHECK_CHANGE, ["--repo-root", tmp, *change_args("add-demo")], root)
        expect(proc.returncode == 0, f"goal fallback should pass: {proc.stdout}")
        payload = load_json(proc)
        expect(payload["goal_source"] == "proposal.md:Goal", "goal should come from proposal fallback")
        expect(
            any(".openspec.yaml" in item for item in payload["warnings"]),
            "goal fallback warning expected",
        )


def test_missing_goal():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_change(root / "openspec", goal_metadata=False)
        proc = run_script(CHECK_CHANGE, ["--repo-root", tmp, *change_args("add-demo")], root)
        expect(proc.returncode == 1, "missing goal should fail")
        expect("goal" in load_json(proc)["errors"][0], "goal error expected")


def test_modified_requires_design():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_change(root / "openspec", kind="MODIFIED", main_spec=True, design=False)
        proc = run_script(CHECK_CHANGE, ["--repo-root", tmp, *change_args("add-demo")], root)
        expect(proc.returncode == 1, "MODIFIED change without design should fail")
        expect(
            any("design.md: missing" in item for item in load_json(proc)["errors"]),
            "MODIFIED design error expected",
        )


def test_verify_requires_done_tasks():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_change(root / "openspec", tasks_done=False)
        proc = run_script(CHECK_CHANGE, ["--repo-root", tmp, *change_args("add-demo", "verify")], root)
        expect(proc.returncode == 1, "verify should fail with unchecked tasks")

        write_change(root / "openspec", tasks_done=True)
        proc = run_script(CHECK_CHANGE, ["--repo-root", tmp, *change_args("add-demo", "verify")], root)
        expect(proc.returncode == 0, f"verify should pass with checked tasks: {proc.stdout}")


def test_skip_specs_and_custom_schema():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_change(root / "openspec", skip_specs=True)
        proc = run_script(CHECK_CHANGE, ["--repo-root", tmp, *change_args("add-demo")], root)
        expect(proc.returncode == 0, f"skip_specs change should pass: {proc.stdout}")
        expect(
            any("skip_specs is true" in item for item in load_json(proc)["warnings"]),
            "skip_specs warning expected",
        )

        write_change(root / "openspec", change_id="custom", schema="team-schema", skip_specs=True)
        proc = run_script(CHECK_CHANGE, ["--repo-root", tmp, *change_args("custom")], root)
        expect(proc.returncode == 0, f"custom schema should pass with warnings: {proc.stdout}")
        expect(
            any("custom schema" in item for item in load_json(proc)["warnings"]),
            "custom schema warning expected",
        )

        custom_dir = write_change(root / "openspec", change_id="custom2", schema="team-schema")
        shutil.rmtree(custom_dir / "specs")
        proc = run_script(CHECK_CHANGE, ["--repo-root", tmp, *change_args("custom2")], root)
        expect(proc.returncode == 0, f"custom schema without specs should pass: {proc.stdout}")
        expect(
            any("no delta specs" in item for item in load_json(proc)["warnings"]),
            "custom schema no-specs warning expected",
        )


def test_external_openspec_root():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        repo = root / "repo"
        repo.mkdir()
        store = root / "store"
        write_change(store / "openspec")
        for root_arg in (store / "openspec", store):
            proc = run_script(
                CHECK_CHANGE,
                [
                    "--repo-root",
                    str(repo),
                    "--openspec-root",
                    str(root_arg),
                    *change_args("add-demo"),
                ],
                repo,
            )
            expect(
                proc.returncode == 0,
                f"external root {root_arg} should pass: {proc.stdout}{proc.stderr}",
            )


def test_placeholder_detection():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_change(root / "openspec", todo=True)
        proc = run_script(CHECK_CHANGE, ["--repo-root", tmp, *change_args("add-demo")], root)
        expect(proc.returncode == 1, "TODO should fail the gate")


def git(repo: Path, *args: str):
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def make_git_repo(base: Path) -> Path:
    repo = base / "repo"
    repo.mkdir()
    expect(git(repo, "init", "-q").returncode == 0, "git init failed")
    expect(git(repo, "config", "user.email", "selftest@example.com").returncode == 0, "git config failed")
    expect(git(repo, "config", "user.name", "Selftest").returncode == 0, "git config failed")
    write(
        repo / "src" / "service.py",
        "".join(f"def base{i}():\n    return {i}\n" for i in range(60)),
    )
    write(
        repo / "tests" / "test_service.py",
        "from src.service import base0\n\ndef test_base():\n    assert base0() == 0\n",
    )
    write(repo / "notes.txt", "hello\n")
    expect(git(repo, "add", ".").returncode == 0, "git add failed")
    expect(git(repo, "commit", "-qm", "baseline").returncode == 0, "git commit failed")
    return repo


def increment_args(*extra: str):
    return ["--base", "HEAD", "--json", *extra]


def test_increment_small_and_planning_exclusion():
    with tempfile.TemporaryDirectory() as tmp:
        repo = make_git_repo(Path(tmp))
        with (repo / "src" / "service.py").open("a", encoding="utf-8") as handle:
            handle.write("\ndef extra():\n    return 2\n")
        with (repo / "tests" / "test_service.py").open("a", encoding="utf-8") as handle:
            handle.write("\ndef test_extra():\n    assert True\n")

        proc = run_script(CHECK_INCREMENT, increment_args(), repo)
        expect(proc.returncode == 0, f"small change should pass: {proc.stdout}")
        payload = load_json(proc)
        expect(payload["total_changed"] < 100, "planning files must be excluded by default")

        write(
            repo / "openspec" / "changes" / "add-demo" / "design.md",
            "# Design\n" + ("- detail\n" * 900),
        )
        proc = run_script(CHECK_INCREMENT, increment_args(), repo)
        expect(proc.returncode == 0, "planning files should not be counted by default")
        payload = load_json(proc)
        expect(payload["total_changed"] < 100, "untracked planning file should be excluded")

        proc = run_script(CHECK_INCREMENT, increment_args("--include-planning", "--strict"), repo)
        expect(proc.returncode == 1, "--include-planning --strict should fail on a huge planning file")
        expect(any("too large" in item for item in load_json(proc)["errors"]), "large increment error expected")


def test_increment_rewrite_and_delete():
    with tempfile.TemporaryDirectory() as tmp:
        repo = make_git_repo(Path(tmp))
        write(
            repo / "src" / "service.py",
            "".join(f"def serve{i}(x):\n    return x * {i}\n" for i in range(60)),
        )
        proc = run_script(CHECK_INCREMENT, increment_args(), repo)
        expect(proc.returncode == 0, "default mode is advisory")
        payload = load_json(proc)
        expect(any("possible rewrite" in item for item in payload["warnings"]), "rewrite warning expected")
        proc = run_script(CHECK_INCREMENT, increment_args("--strict"), repo)
        expect(proc.returncode == 1, "--strict should fail on a rewrite")

        expect(git(repo, "checkout", "-q", "--", "src/service.py").returncode == 0, "checkout failed")
        (repo / "notes.txt").unlink()
        proc = run_script(CHECK_INCREMENT, increment_args(), repo)
        expect(proc.returncode == 0, "delete is a warning by default")
        expect(any("deleted tracked file" in item for item in load_json(proc)["warnings"]), "delete warning expected")
        proc = run_script(CHECK_INCREMENT, increment_args("--strict"), repo)
        expect(proc.returncode == 1, "--strict should fail on deletion")
        proc = run_script(CHECK_INCREMENT, increment_args("--strict", "--allow-delete"), repo)
        expect(proc.returncode == 0, "--allow-delete should suppress the deletion failure")


def test_increment_rename_and_no_changes():
    with tempfile.TemporaryDirectory() as tmp:
        repo = make_git_repo(Path(tmp))
        expect(git(repo, "mv", "notes.txt", "notes2.txt").returncode == 0, "git mv failed")
        proc = run_script(CHECK_INCREMENT, ["--base", "HEAD", "--staged", "--json"], repo)
        expect(proc.returncode == 0, "rename is a warning by default")
        expect(any("renamed file" in item for item in load_json(proc)["warnings"]), "rename warning expected")
        proc = run_script(
            CHECK_INCREMENT,
            ["--base", "HEAD", "--staged", "--json", "--strict"],
            repo,
        )
        expect(proc.returncode == 1, "--strict should fail on rename")

        expect(git(repo, "reset", "-q", "--hard", "HEAD").returncode == 0, "reset failed")
        proc = run_script(CHECK_INCREMENT, increment_args(), repo)
        expect(proc.returncode == 0, "no changes should pass")
        payload = load_json(proc)
        expect(payload["files"] == [], "no changes should return an empty file list")


def test_increment_invalid_base():
    with tempfile.TemporaryDirectory() as tmp:
        repo = make_git_repo(Path(tmp))
        proc = run_script(CHECK_INCREMENT, ["--base", "does-not-exist"], repo)
        expect(proc.returncode == 1, "invalid base should fail")
        expect("base revision not found" in proc.stderr, "invalid base message expected")


TESTS = [
    test_empty_repo,
    test_lite_added_change,
    test_goal_fallback,
    test_missing_goal,
    test_modified_requires_design,
    test_verify_requires_done_tasks,
    test_skip_specs_and_custom_schema,
    test_external_openspec_root,
    test_placeholder_detection,
    test_increment_small_and_planning_exclusion,
    test_increment_rewrite_and_delete,
    test_increment_rename_and_no_changes,
    test_increment_invalid_base,
]


def main() -> int:
    failed = 0
    for test in TESTS:
        try:
            test()
        except Exception as exc:  # noqa: BLE001 - selftest reports all failures
            failed += 1
            print(f"FAIL {test.__name__}: {exc}")
        else:
            print(f"PASS {test.__name__}")
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
