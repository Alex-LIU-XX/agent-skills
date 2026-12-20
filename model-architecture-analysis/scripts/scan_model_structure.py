#!/usr/bin/env python3
"""Static model-structure scanner for Python model repositories.

This tool is a navigation aid, not a proof. It indexes candidate model classes,
constructor wiring, forward/generation methods, config files and entrypoints so
an agent can quickly find what to read. Always confirm conclusions in source.

Usage:
    python3 scan_model_structure.py [ROOT]
    python3 scan_model_structure.py [ROOT] --json
    python3 scan_model_structure.py [ROOT] --limit 30 --include-vendor

Only the Python standard library is required.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    "site-packages",
    "dist",
    "build",
    "egg-info",
}
VENDOR_DIRS = {"third_party", "third-party", "vendor", "external", "extern", "submodules"}

MODEL_NAME_TOKENS = (
    "model",
    "block",
    "layer",
    "encoder",
    "decoder",
    "attention",
    "transformer",
    "backbone",
    "head",
    "expert",
    "mixer",
    "network",
    "unet",
    "critic",
    "actor",
    "projector",
    "adapter",
)

INTERESTING_METHODS = {
    "forward",
    "__call__",
    "generate",
    "prefill",
    "decode",
    "encode",
    "infer",
    "inference",
    "predict",
    "sample",
    "denoise",
    "step",
    "rollout",
    "train_step",
    "compute_loss",
    "loss",
}
INTERESTING_PREFIXES = (
    "forward_",
    "encode_",
    "decode_",
    "generate_",
    "infer_",
    "sample_",
    "predict_",
)
NOISY_CALLS = {
    "len",
    "range",
    "print",
    "isinstance",
    "issubclass",
    "getattr",
    "setattr",
    "hasattr",
    "super",
    "enumerate",
    "zip",
    "int",
    "float",
    "bool",
    "str",
    "list",
    "dict",
    "tuple",
    "set",
    "min",
    "max",
    "sum",
    "abs",
    "type",
    "repr",
    "next",
    "iter",
}
CONFIG_EXTENSIONS = {".yaml", ".yml", ".json", ".toml", ".ini", ".cfg"}


@dataclass
class MethodInfo:
    name: str
    line: int
    calls: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class ClassInfo:
    path: str
    line: int
    name: str
    bases: List[str]
    decorators: List[str]
    methods: List[MethodInfo]
    init_attrs: List[Dict[str, Any]]
    score: int
    has_forward: bool
    interesting_methods: List[MethodInfo]
    is_candidate: bool


@dataclass
class FunctionInfo:
    path: str
    line: int
    name: str
    decorators: List[str]
    calls: List[Dict[str, Any]]


def _is_interesting_method(name: str) -> bool:
    if name in INTERESTING_METHODS:
        return True
    return any(name.startswith(prefix) for prefix in INTERESTING_PREFIXES)


def _ast_unparse(node: ast.AST, limit: int = 160) -> str:
    try:
        text = ast.unparse(node)
    except Exception:
        text = type(node).__name__
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[: limit - 3] + "..."
    return text


def _call_target(node: ast.Call) -> Optional[str]:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        parts = [func.attr]
        cur: ast.AST = func.value
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
        return ".".join(reversed(parts))
    return None


def _collect_calls(node: ast.AST, limit: int = 80) -> List[Dict[str, Any]]:
    found: List[Tuple[int, str]] = []
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        target = _call_target(child)
        if not target:
            continue
        if target in NOISY_CALLS:
            continue
        if target.startswith("self.") and len(target) > 5:
            pass
        found.append((getattr(child, "lineno", 0), target))
    found.sort(key=lambda item: (item[0], item[1]))
    result: List[Dict[str, Any]] = []
    seen = set()
    for line, target in found:
        if target in seen:
            continue
        seen.add(target)
        result.append({"target": target, "line": line})
        if len(result) >= limit:
            break
    return result


def _classify_class(
    path: str,
    node: ast.ClassDef,
    file_has_torch: bool,
) -> ClassInfo:
    bases = [_ast_unparse(base, 80) for base in node.bases]
    decorators = [_ast_unparse(dec, 80) for dec in node.decorator_list]
    methods: List[MethodInfo] = []
    interesting: List[MethodInfo] = []
    init_attrs: List[Dict[str, Any]] = []

    for child in node.body:
        if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        line = getattr(child, "lineno", node.lineno)
        method = MethodInfo(name=child.name, line=line)
        if _is_interesting_method(child.name):
            method.calls = _collect_calls(child)
            interesting.append(method)
        methods.append(method)
        if child.name == "__init__":
            for sub in ast.walk(child):
                targets: List[ast.AST] = []
                if isinstance(sub, ast.Assign):
                    targets = list(sub.targets)
                elif isinstance(sub, ast.AnnAssign):
                    targets = [sub.target]
                if not targets:
                    continue
                for target in targets:
                    if not (
                        isinstance(target, ast.Attribute)
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "self"
                    ):
                        continue
                    value = getattr(sub, "value", None)
                    if value is None:
                        continue
                    expr = _ast_unparse(value)
                    init_attrs.append(
                        {
                            "name": target.attr,
                            "line": getattr(sub, "lineno", line),
                            "expr": expr,
                        }
                    )

    name_lower = node.name.lower()
    name_is_model = any(token in name_lower for token in MODEL_NAME_TOKENS)
    has_forward = any(m.name in {"forward", "__call__"} for m in methods)
    base_is_model = any(
        any(
            token in base.lower()
            for token in ("module", "model", "block", "layer", "encoder", "decoder")
        )
        for base in bases
    )
    ctor_hint = any(
        any(token in attr["expr"].lower() for token in MODEL_NAME_TOKENS)
        for attr in init_attrs
    )

    score = 0
    if has_forward:
        score += 5
    if name_is_model:
        score += 3
    if base_is_model:
        score += 2
    if file_has_torch:
        score += 1
    if ctor_hint:
        score += 1
    if interesting:
        score += 1

    is_candidate = has_forward or (name_is_model and score >= 3) or any(
        m.name in {"generate", "prefill", "infer", "predict", "sample"}
        for m in interesting
    )
    return ClassInfo(
        path=path,
        line=getattr(node, "lineno", 0),
        name=node.name,
        bases=bases,
        decorators=decorators,
        methods=methods,
        init_attrs=init_attrs,
        score=score,
        has_forward=has_forward,
        interesting_methods=interesting,
        is_candidate=is_candidate,
    )


def _file_entry_reasons(tree: ast.AST, text: str) -> List[str]:
    reasons: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and isinstance(node.test, ast.Compare):
            left = node.test.left
            comparators = node.test.comparators
            if (
                isinstance(left, ast.Name)
                and left.id == "__name__"
                and comparators
                and isinstance(comparators[0], ast.Constant)
                and comparators[0].value == "__main__"
            ):
                reasons.append("if __name__ == '__main__'")
                break
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                dec_text = _ast_unparse(dec, 120).lower()
                for key in ("hydra.main", "click.command", "typer", "click.commands", "command"):
                    if key in dec_text:
                        reasons.append(f"decorator {key}")
                        break
            if node.name in {"main", "serve", "run", "cli", "app"}:
                reasons.append(f"function {node.name}()")
    if "argparse.ArgumentParser" in text or "argparse.ArgumentParser" in text.replace(
        " ", ""
    ):
        if "parse_args" in text:
            reasons.append("argparse")
    for key in ("fastapi.FastAPI", "FastAPI(", "uvicorn.run", "websockets.serve"):
        if key in text:
            reasons.append(key)
    # de-duplicate while preserving order
    seen = set()
    out = []
    for reason in reasons:
        if reason not in seen:
            seen.add(reason)
            out.append(reason)
    return out


def _is_config_candidate(path: str) -> bool:
    name = os.path.basename(path).lower()
    ext = os.path.splitext(name)[1]
    if ext not in CONFIG_EXTENSIONS:
        return False
    parts = [part.lower() for part in os.path.dirname(path).split(os.sep) if part]
    in_config_dir = any(
        part in {"config", "configs", "conf", "configuration", "configurations"}
        for part in parts
    )
    name_hint = any(
        token in name for token in ("config", "model", "arch", "hparams", "settings", "params")
    )
    return in_config_dir or name_hint


def _iter_files(root: str, include_vendor: bool, max_file_size: int) -> Iterable[str]:
    excludes = set(SKIP_DIRS)
    if not include_vendor:
        excludes |= VENDOR_DIRS
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in excludes
            and not d.endswith(".egg-info")
            and not d.startswith(".git")
        )
        for filename in sorted(files):
            full = os.path.join(current, filename)
            try:
                if os.path.getsize(full) > max_file_size:
                    continue
            except OSError:
                continue
            yield full


def scan(root: str, include_vendor: bool, max_file_size: int) -> Dict[str, Any]:
    py_files: List[str] = []
    config_files: List[str] = []
    for full in _iter_files(root, include_vendor, max_file_size):
        if full.endswith(".py"):
            py_files.append(full)
        if _is_config_candidate(full):
            config_files.append(full)

    classes: List[ClassInfo] = []
    functions: List[FunctionInfo] = []
    entrypoints: List[Dict[str, Any]] = []
    parse_errors: List[Dict[str, Any]] = []

    for full in py_files:
        rel = os.path.relpath(full, root)
        try:
            with open(full, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError as exc:
            parse_errors.append({"path": rel, "line": 0, "error": f"read error: {exc}"})
            continue
        try:
            tree = ast.parse(text, filename=rel)
        except SyntaxError as exc:
            parse_errors.append(
                {
                    "path": rel,
                    "line": exc.lineno or 0,
                    "error": f"syntax error: {exc.msg}",
                }
            )
            continue

        file_has_torch = any(
            marker in text
            for marker in ("torch", "nn.Module", "PreTrainedModel", "ModuleList", "ModuleDict")
        )
        reasons = _file_entry_reasons(tree, text)
        if reasons:
            entrypoints.append({"path": rel, "reasons": reasons})

        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                info = _classify_class(rel, node, file_has_torch)
                if info.is_candidate:
                    classes.append(info)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if _is_interesting_method(node.name) and not node.name.startswith("__"):
                    decorators = [_ast_unparse(dec, 80) for dec in node.decorator_list]
                    functions.append(
                        FunctionInfo(
                            path=rel,
                            line=getattr(node, "lineno", 0),
                            name=node.name,
                            decorators=decorators,
                            calls=_collect_calls(node),
                        )
                    )

    classes.sort(key=lambda c: (-c.score, c.path, c.line, c.name))
    config_files.sort()
    entrypoints.sort(key=lambda e: e["path"])

    return {
        "root": os.path.abspath(root),
        "python_files": len(py_files),
        "config_candidates": [os.path.relpath(p, root) for p in config_files],
        "parse_errors": parse_errors,
        "candidate_model_classes": classes,
        "interesting_functions": functions,
        "entrypoints": entrypoints,
    }


def _class_to_dict(c: ClassInfo, include_methods: bool = True) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "path": c.path,
        "line": c.line,
        "name": c.name,
        "bases": c.bases,
        "decorators": c.decorators,
        "score": c.score,
        "has_forward": c.has_forward,
        "init_attrs": c.init_attrs,
        "interesting_methods": [
            {"name": m.name, "line": m.line, "calls": m.calls} for m in c.interesting_methods
        ],
    }
    if include_methods:
        payload["methods"] = [{"name": m.name, "line": m.line} for m in c.methods]
    return payload


def _function_to_dict(f: FunctionInfo) -> Dict[str, Any]:
    return {
        "path": f.path,
        "line": f.line,
        "name": f.name,
        "decorators": f.decorators,
        "calls": f.calls,
    }


def to_json(result: Dict[str, Any]) -> str:
    payload = {
        "root": result["root"],
        "python_files": result["python_files"],
        "config_candidates": result["config_candidates"],
        "parse_errors": result["parse_errors"],
        "candidate_model_classes": [
            _class_to_dict(c) for c in result["candidate_model_classes"]
        ],
        "interesting_functions": [
            _function_to_dict(f) for f in result["interesting_functions"]
        ],
        "entrypoints": result["entrypoints"],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _format_calls(method: MethodInfo, limit: int = 12) -> str:
    targets = [call["target"] for call in method.calls[:limit]]
    if len(method.calls) > limit:
        targets.append(f"... (+{len(method.calls) - limit})")
    return ", ".join(targets) if targets else "(no calls detected)"


def _format_class(c: ClassInfo, index: int, detail: bool) -> List[str]:
    lines = [f"[{index}] {c.path}:{c.line} {c.name}  score={c.score}"]
    if c.bases:
        lines.append(f"    bases: {', '.join(c.bases)}")
    if detail:
        interesting = ", ".join(
            f"{m.name}@{m.line}" for m in c.interesting_methods
        ) or "-"
        lines.append(f"    interesting methods: {interesting}")
        attrs = [
            f"self.{attr['name']} = {attr['expr']}" for attr in c.init_attrs[:12]
        ]
        if len(c.init_attrs) > 12:
            attrs.append(f"... (+{len(c.init_attrs) - 12} more)")
        lines.append(f"    init attrs: {'; '.join(attrs) if attrs else '-'}")
        for method in c.interesting_methods[:3]:
            lines.append(f"    {method.name} calls: {_format_calls(method)}")
    return lines


def to_text(result: Dict[str, Any], limit: int, detail: bool) -> str:
    lines: List[str] = []
    classes: List[ClassInfo] = result["candidate_model_classes"]
    functions: List[FunctionInfo] = result["interesting_functions"]
    configs: List[str] = result["config_candidates"]
    entrypoints: List[Dict[str, Any]] = result["entrypoints"]
    errors: List[Dict[str, Any]] = result["parse_errors"]

    lines.append("# Model structure scan")
    lines.append(f"root: {result['root']}")
    lines.append(
        "python_files: {python} | candidate_model_classes: {classes} | "
        "interesting_functions: {funcs} | config_candidates: {configs} | "
        "entrypoints: {entries} | parse_errors: {errors}".format(
            python=result["python_files"],
            classes=len(classes),
            funcs=len(functions),
            configs=len(configs),
            entries=len(entrypoints),
            errors=len(errors),
        )
    )
    lines.append("")
    lines.append("NOTE: static candidates only; confirm with source calls and config values.")
    lines.append("")

    lines.append(f"## Candidate model classes (showing {min(len(classes), limit)} of {len(classes)})")
    if not classes:
        lines.append("(none found; try --include-vendor or inspect non-Python model definitions)")
    for idx, cls in enumerate(classes[:limit], 1):
        lines.extend(_format_class(cls, idx, detail))
    if len(classes) > limit:
        lines.append(f"... (+{len(classes) - limit} more; use --limit 0 or --json)")
    lines.append("")

    lines.append(
        f"## Interesting top-level functions (showing {min(len(functions), limit)} of {len(functions)})"
    )
    if not functions:
        lines.append("(none found)")
    for idx, func in enumerate(functions[:limit], 1):
        lines.append(f"[{idx}] {func.path}:{func.line} {func.name}()")
        if func.decorators:
            lines.append(f"    decorators: {', '.join(func.decorators)}")
        targets = [call["target"] for call in func.calls[:12]]
        if len(func.calls) > 12:
            targets.append(f"... (+{len(func.calls) - 12})")
        lines.append(f"    calls: {', '.join(targets) if targets else '(no calls detected)'}")
    if len(functions) > limit:
        lines.append(f"... (+{len(functions) - limit} more; use --limit 0 or --json)")
    lines.append("")

    lines.append(
        f"## Config candidates (showing {min(len(configs), limit)} of {len(configs)})"
    )
    if not configs:
        lines.append("(none found)")
    for path in configs[:limit]:
        lines.append(f"- {path}")
    if len(configs) > limit:
        lines.append(f"... (+{len(configs) - limit} more; use --json)")
    lines.append("")

    lines.append(
        f"## Entrypoint candidates (showing {min(len(entrypoints), limit)} of {len(entrypoints)})"
    )
    if not entrypoints:
        lines.append("(none found)")
    for entry in entrypoints[:limit]:
        lines.append(f"- {entry['path']}: {', '.join(entry['reasons'])}")
    if len(entrypoints) > limit:
        lines.append(f"... (+{len(entrypoints) - limit} more; use --json)")
    lines.append("")

    lines.append(f"## Parse errors ({len(errors)})")
    if not errors:
        lines.append("(none)")
    for error in errors[:limit]:
        lines.append(f"- {error['path']}:{error['line']} {error['error']}")
    if len(errors) > limit:
        lines.append(f"... (+{len(errors) - limit} more; use --json)")

    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Static model-structure scanner. Finds candidate model classes, "
            "constructor wiring, forward/generate methods, configs and entrypoints."
        )
    )
    parser.add_argument("root", nargs="?", default=".", help="Repository or subdirectory to scan")
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON instead of text (full candidate list).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=60,
        help="Maximum entries to print per section in text mode; 0 means no limit.",
    )
    parser.add_argument(
        "--details",
        action="store_true",
        help="Text mode: show init attrs and call targets for candidate classes.",
    )
    parser.add_argument(
        "--include-vendor",
        action="store_true",
        help="Include vendor/third_party/external directories (excluded by default).",
    )
    parser.add_argument(
        "--max-file-size",
        type=int,
        default=2_000_000,
        help="Skip files larger than this many bytes (default: 2000000).",
    )
    args = parser.parse_args(argv)

    root = os.path.abspath(os.path.expanduser(args.root))
    if not os.path.isdir(root):
        print(f"error: root is not a directory: {args.root}", file=sys.stderr)
        return 2
    if args.limit < 0:
        print("error: --limit must be >= 0", file=sys.stderr)
        return 2

    result = scan(root, args.include_vendor, args.max_file_size)
    if result["python_files"] == 0:
        print(
            "error: no Python files found under this root. "
            "Use manual analysis for non-Python models.",
            file=sys.stderr,
        )
        return 2

    if args.json:
        print(to_json(result))
        return 0

    limit = len(result["candidate_model_classes"]) + len(result["interesting_functions"]) + len(
        result["config_candidates"]
    ) + len(result["entrypoints"]) + len(result["parse_errors"]) + 1 if args.limit == 0 else args.limit
    print(to_text(result, limit, args.details))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
