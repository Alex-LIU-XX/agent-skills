#!/usr/bin/env python3
"""Verify that training code uses the installed SwanLab API correctly.

The checker does three things:

1. Finds ``swanlab`` call sites with the Python AST.
2. Compares function names and keyword arguments with the signatures exposed by
   the Python interpreter that will run training.
3. Runs a no-network ``swanlab.init(..., mode='disabled')`` -> ``log`` ->
   ``finish`` probe in that interpreter.

It writes a JSON evidence file that the DLC plan can lock by sha256.  The check
is intentionally conservative: unresolved dynamic calls produce warnings, not
false passes, and unknown keyword arguments are reported.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import shutil
import subprocess
import sys
import tokenize
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from planlib import (  # noqa: E402
    atomic_write,
    display_path,
    find_repo_root,
    now_iso,
    sha256_file,
)

_PROBE_MARKER = "SWANLAB_DLC_SKILL_PROBE_JSON:"
_KNOWN_BAD_KWARGS = {
    "logdir": "log_dir",
    "project_name": "project",
    "run_name": "name",
    "experiment_name": "name",
    "entity": "workspace",
}
_SECRET_KWARGS = {
    "api_key",
    "access_key",
    "secret_key",
    "password",
    "token",
}
_LITERAL_KEEP = {
    "mode",
    "project",
    "name",
    "workspace",
    "log_dir",
    "save",
    "state",
    "step",
    "reinit",
}
_SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    ".tox",
    ".mypy_cache",
    "__pycache__",
    "node_modules",
    "site-packages",
    "data",
    "datasets",
    "checkpoints",
    "logs",
    "swanlog",
    "wandb",
}


PROBE_SCRIPT = r"""
import inspect
import json
import tempfile
import traceback

def emit(payload):
    print("SWANLAB_DLC_SKILL_PROBE_JSON:" + json.dumps(payload, ensure_ascii=False))

result = {
    "status": "failed",
    "python_version": "",
    "swanlab_version": "",
    "swanlab_file": "",
    "callables": [],
    "parameters": {},
    "probe": {},
    "error": "",
}
try:
    import platform
    import swanlab

    result["python_version"] = platform.python_version()
    result["swanlab_version"] = str(getattr(swanlab, "__version__", ""))
    result["swanlab_file"] = str(getattr(swanlab, "__file__", ""))

    names = []
    callables = {}
    params = {}
    for name in dir(swanlab):
        if name.startswith("_"):
            continue
        obj = getattr(swanlab, name)
        if not callable(obj):
            continue
        names.append(name)
        callables[name] = True
        try:
            sig = inspect.signature(obj)
        except Exception:
            params[name] = []
            continue
        collected = []
        for param in sig.parameters.values():
            collected.append({
                "name": param.name,
                "kind": param.kind.name,
                "required": (
                    param.default is inspect.Parameter.empty
                    and param.kind
                    not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
                ),
            })
        params[name] = collected

    with tempfile.TemporaryDirectory(prefix="swanlab-dlc-probe-") as tmp:
        run = swanlab.init(
            project="dlc-skill-api-probe",
            name="disabled-probe",
            mode="disabled",
            log_dir=tmp,
        )
        swanlab.log({"probe/loss": 0.0}, step=0)
        swanlab.finish()
        result["probe"] = {"run_type": type(run).__name__, "logged": True, "finished": True}

    result["callables"] = sorted(names)
    result["parameters"] = params
    result["status"] = "passed"
except Exception:
    result["error"] = traceback.format_exc(limit=8)
emit(result)
"""


def _read_source(path: Path) -> str:
    with tokenize.open(path) as stream:
        return stream.read()


def _expr_name(node: ast.AST) -> Optional[str]:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _expr_name(node.value)
        if base:
            return f"{base}.{node.attr}"
    return None


def _literal(node: ast.AST) -> Tuple[bool, Any]:
    try:
        return True, ast.literal_eval(node)
    except Exception:
        return False, None


def _is_secret_name(name: str) -> bool:
    lowered = name.lower()
    return any(secret in lowered for secret in _SECRET_KWARGS)


def _call_target(
    node: ast.AST,
    module_aliases: Mapping[str, str],
    direct_aliases: Mapping[str, str],
    module_refs: Mapping[str, str],
) -> Optional[str]:
    name = _expr_name(node)
    if not name:
        return None
    if name in direct_aliases:
        return direct_aliases[name]

    for alias, module in sorted(module_aliases.items(), key=lambda item: -len(item[0])):
        if name == alias:
            return module
        if name.startswith(alias + "."):
            return module + name[len(alias) :]

    for ref, module in sorted(module_refs.items(), key=lambda item: -len(item[0])):
        if name == ref:
            return module
        if name.startswith(ref + "."):
            return module + name[len(ref) :]
    return None


def _collect_module_refs(tree: ast.AST, module_aliases: Mapping[str, str]) -> Dict[str, str]:
    refs: Dict[str, str] = {}

    def scan_target(target: ast.AST, value: ast.AST) -> None:
        if not isinstance(value, ast.Name):
            return
        module = module_aliases.get(value.id)
        if not module:
            return
        target_name = _expr_name(target)
        if target_name:
            refs[target_name] = module

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                scan_target(target, node.value)
        elif isinstance(node, ast.AnnAssign):
            scan_target(node.target, node.value)
    return refs


def _collect_dict_keys(tree: ast.AST) -> Dict[str, Set[str]]:
    """Collect statically visible keys for variables built with dict()/{}/subscripts."""
    values: Dict[str, Set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if not isinstance(target, ast.Name):
                continue
            keys: Set[str] = set()
            value = node.value
            if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "dict":
                for kw in value.keywords:
                    if kw.arg:
                        keys.add(kw.arg)
            elif isinstance(value, ast.Dict):
                for key in value.keys:
                    ok, literal = _literal(key) if key is not None else (False, None)
                    if ok and isinstance(literal, str):
                        keys.add(literal)
            if keys:
                values[target.id] = keys

    # Collect simple ``cfg["workspace"] = ...`` additions.
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):
                    ok, literal = _literal(target.slice)
                    if ok and isinstance(literal, str):
                        values.setdefault(target.value.id, set()).add(literal)
    return values


def _analyze_file(
    path: Path,
    repo: Path,
    errors: List[str],
    warnings: List[str],
) -> Tuple[List[Dict[str, Any]], bool, str]:
    rel = display_path(path, repo)
    try:
        tree = ast.parse(_read_source(path), filename=str(path))
    except (SyntaxError, OSError, UnicodeDecodeError) as exc:
        errors.append(f"{rel}: 无法解析 Python 源文件: {exc}")
        return [], False, rel

    module_aliases: Dict[str, str] = {}
    direct_aliases: Dict[str, str] = {}
    imported_names: Set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "swanlab":
                    local = alias.asname or "swanlab"
                    module_aliases[local] = "swanlab"
        elif isinstance(node, ast.ImportFrom):
            if node.module != "swanlab":
                continue
            for alias in node.names:
                if alias.name == "*":
                    continue
                local = alias.asname or alias.name
                direct_aliases[local] = f"swanlab.{alias.name}"
                imported_names.add(local)

    if not module_aliases and not direct_aliases:
        return [], False, rel

    module_refs = _collect_module_refs(tree, module_aliases)
    dict_keys = _collect_dict_keys(tree)
    calls: List[Dict[str, Any]] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        api = _call_target(node.func, module_aliases, direct_aliases, module_refs)
        if not api or not api.startswith("swanlab."):
            continue

        explicit_keywords: List[str] = []
        literal_keywords: Dict[str, Any] = {}
        for kw in node.keywords:
            if kw.arg is None:
                if isinstance(kw.value, ast.Name) and kw.value.id in dict_keys:
                    explicit_keywords.extend(sorted(dict_keys[kw.value.id]))
                else:
                    warnings.append(
                        f"{rel}:{node.lineno} {api}(**...) 的关键字参数无法静态确认"
                    )
                continue
            explicit_keywords.append(kw.arg)
            if kw.arg in _LITERAL_KEEP:
                ok, value = _literal(kw.value)
                if ok and isinstance(value, (str, bool, int, float)) and not _is_secret_name(kw.arg):
                    literal_keywords[kw.arg] = value

        starargs = any(isinstance(arg, ast.Starred) for arg in node.args)
        calls.append(
            {
                "file": rel,
                "line": node.lineno,
                "api": api,
                "positional": len(node.args),
                "keywords": sorted(set(explicit_keywords)),
                "literal_keywords": literal_keywords,
                "starargs": starargs,
                "dynamic_kwargs": any(kw.arg is None for kw in node.keywords),
            }
        )

    return calls, True, rel


def _discover_files(repo: Path, explicit: Sequence[str], root: Optional[str]) -> List[Path]:
    if explicit:
        files = []
        for raw in explicit:
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = repo / path
            files.append(path.resolve())
        return files

    scan_root = Path(root).expanduser().resolve() if root else repo
    files: List[Path] = []
    limit = 4000
    for dirpath, dirnames, filenames in os.walk(scan_root):
        dirnames[:] = [
            name
            for name in dirnames
            if name not in _SKIP_DIRS and not name.startswith(".venv")
        ]
        for filename in filenames:
            if not filename.endswith(".py"):
                continue
            path = Path(dirpath) / filename
            try:
                if path.stat().st_size > 2 * 1024 * 1024:
                    continue
                if "swanlab" not in _read_source(path):
                    continue
            except Exception:
                continue
            files.append(path.resolve())
            if len(files) >= limit:
                return files
    return files


def _run_probe(python: str, repo: Path) -> Tuple[Dict[str, Any], str]:
    env = dict(os.environ)
    env["SWANLAB_MODE"] = "disabled"
    env.setdefault("SWANLAB_DISABLE_TELEMETRY", "true")
    try:
        proc = subprocess.run(
            [python, "-c", PROBE_SCRIPT],
            cwd=str(repo),
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
        )
    except Exception as exc:
        return {
            "status": "failed",
            "error": f"无法启动 SwanLab runtime probe: {exc}",
        }, ""
    payload: Dict[str, Any] = {}
    for line in (proc.stdout or "").splitlines():
        if line.startswith(_PROBE_MARKER):
            try:
                payload = json.loads(line[len(_PROBE_MARKER) :])
            except json.JSONDecodeError as exc:
                payload = {"status": "failed", "error": f"probe JSON 解析失败: {exc}"}
    if not payload:
        payload = {
            "status": "failed",
            "error": (
                "probe 没有返回结果。\n"
                f"python={python}\nstdout:\n{(proc.stdout or '')[-2000:]}\n"
                f"stderr:\n{(proc.stderr or '')[-4000:]}"
            ),
        }
    return payload, (proc.stderr or "")


def _probe_params(probe: Mapping[str, Any], name: str) -> List[Dict[str, Any]]:
    params = (probe.get("parameters") or {}).get(name) or []
    if not isinstance(params, list):
        return []
    return [item for item in params if isinstance(item, dict)]


def _validate_call_against_probe(
    call: Mapping[str, Any],
    probe: Mapping[str, Any],
    errors: List[str],
    warnings: List[str],
) -> None:
    api = call["api"]
    parts = api.split(".")
    if len(parts) != 2:
        warnings.append(f"{call['file']}:{call['line']} 未自动校验嵌套 API: {api}")
        return
    name = parts[1]
    callables = set(probe.get("callables") or [])
    if name not in callables:
        errors.append(
            f"{call['file']}:{call['line']} 调用了当前 SwanLab 不存在的 API: {api}"
        )
        return
    params = _probe_params(probe, name)
    if not params and name not in {"init", "log", "finish", "login"}:
        return
    by_name = {param.get("name"): param for param in params}
    allowed = {
        param["name"]
        for param in params
        if param.get("kind") not in {"POSITIONAL_ONLY", "VAR_POSITIONAL"}
        and param.get("name") != "self"
    }
    has_var_kwargs = any(param.get("kind") == "VAR_KEYWORD" for param in params)
    keywords = list(call.get("keywords") or [])

    for key in keywords:
        if key in allowed:
            continue
        if key in _KNOWN_BAD_KWARGS:
            errors.append(
                f"{call['file']}:{call['line']} {api} 用了旧/错误参数 {key!r}，"
                f"应为 {_KNOWN_BAD_KWARGS[key]!r}"
            )
        elif has_var_kwargs:
            warnings.append(
                f"{call['file']}:{call['line']} {api} 的关键字 {key!r} 不在签名里，"
                "但函数接受 **kwargs；请确认不是拼写错误"
            )
        else:
            errors.append(
                f"{call['file']}:{call['line']} {api} 不接受参数 {key!r}"
            )

    positional_slots = [
        param
        for param in params
        if param.get("kind") in {"POSITIONAL_ONLY", "POSITIONAL_OR_KEYWORD"}
        and param.get("name") != "self"
    ]
    has_varargs = any(param.get("kind") == "VAR_POSITIONAL" for param in params)
    if not has_varargs and call.get("positional", 0) > len(positional_slots):
        errors.append(
            f"{call['file']}:{call['line']} {api} 位置参数过多："
            f"调用 {call.get('positional', 0)} 个，签名允许 {len(positional_slots)} 个"
        )

    if name == "init":
        if "project" not in keywords:
            if call.get("dynamic_kwargs"):
                warnings.append(
                    f"{call['file']}:{call['line']} swanlab.init 使用 **kwargs，"
                    "无法静态确认 project/name 是否传入"
                )
            else:
                warnings.append(
                    f"{call['file']}:{call['line']} swanlab.init 未显式传 project；"
                    "请确认实验归属不会落到默认项目"
                )
        mode = (call.get("literal_keywords") or {}).get("mode")
        if isinstance(mode, str) and mode not in {"online", "local", "disabled", "offline"}:
            errors.append(
                f"{call['file']}:{call['line']} swanlab.init(mode={mode!r}) 不是合法模式"
            )
    elif name == "log":
        has_data = (
            call.get("positional", 0) > 0
            or "data" in keywords
            or call.get("starargs")
            or call.get("dynamic_kwargs")
        )
        if not has_data:
            errors.append(
                f"{call['file']}:{call['line']} swanlab.log 缺少 data/metrics 参数"
            )
        if "data" in (call.get("literal_keywords") or {}):
            value = call["literal_keywords"]["data"]
            if not isinstance(value, dict):
                errors.append(
                    f"{call['file']}:{call['line']} swanlab.log 的 data 必须是 dict/Mapping"
                )


def _write_evidence(path: str, evidence: Mapping[str, Any]) -> None:
    text = json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    if path == "-":
        sys.stdout.write(text)
    else:
        atomic_write(path, text)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="核对训练代码中的 SwanLab API（静态签名 + disabled 运行探针）"
    )
    parser.add_argument("--repo", default=None, help="仓库根（默认 git root）")
    parser.add_argument(
        "--file",
        action="append",
        default=[],
        help="含 SwanLab 调用的 Python 文件，可重复；相对路径相对 --repo",
    )
    parser.add_argument(
        "--root",
        default=None,
        help="自动扫描该目录（仅在未传 --file 时使用）",
    )
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="训练环境 Python（必须已安装 swanlab）；默认当前 python",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="证据 JSON 输出路径；默认 <repo>/docs/dlc/swanlab-api-check.json",
    )
    parser.add_argument(
        "--no-runtime-probe",
        action="store_true",
        help="只做静态签名核对，不跑 disabled 运行探针（不建议）",
    )
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve() if args.repo else find_repo_root()
    python = shutil.which(args.python) or args.python
    files = _discover_files(repo, args.file, args.root)
    out = Path(args.out) if args.out else repo / "docs" / "dlc" / "swanlab-api-check.json"
    if str(out) != "-":
        out = out.expanduser()
        if not out.is_absolute():
            out = repo / out

    errors: List[str] = []
    warnings: List[str] = []
    checks: List[str] = []
    calls: List[Dict[str, Any]] = []
    analyzed: List[Path] = []
    used_files: List[Path] = []

    if not files:
        errors.append("没有找到 .py 文件；请用 --file 指定训练/logger 源码")
    for path in files:
        if not path.is_file():
            errors.append(f"source file 不存在: {path}")
            continue
        file_calls, used, rel = _analyze_file(path, repo, errors, warnings)
        analyzed.append(path)
        if used:
            used_files.append(path)
            calls.extend(file_calls)

    if not calls:
        errors.append(
            "没有找到 SwanLab API 调用；无法确认 API 正确。"
            "请用 --file 指向实际调用 swanlab 的训练/logger 文件，"
            "并确认不是完全没有任何 SwanLab 上报"
        )
    calls.sort(key=lambda item: (item["file"], item["line"], item["api"]))
    checks.append(f"source files analyzed: {len(analyzed)}; files with SwanLab calls: {len(used_files)}")

    probe: Dict[str, Any] = {"status": "skipped", "error": "runtime probe disabled"}
    if args.no_runtime_probe:
        errors.append(
            "已跳过 runtime probe：不能证明 init/log/finish 在当前 SwanLab 版本可运行；"
            "该证据不能通过 DLC 门禁"
        )
    else:
        probe, stderr = _run_probe(python, repo)
        if probe.get("status") != "passed":
            errors.append(
                "SwanLab disabled runtime probe 失败："
                f"{probe.get('error') or 'unknown error'}"
                + (f"\nstderr tail:\n{stderr[-2000:]}" if stderr else "")
            )
        else:
            checks.append(
                "runtime probe: init(mode=disabled) -> log -> finish PASS "
                f"(swanlab {probe.get('swanlab_version')})"
            )
            for api in ("init", "log", "finish", "login"):
                if api not in set(probe.get("callables") or []):
                    errors.append(f"当前 SwanLab 缺少必要 API: {api}")

    if probe.get("status") == "passed":
        for call in calls:
            _validate_call_against_probe(call, probe, errors, warnings)
        apis = {call["api"] for call in calls}
        if "swanlab.init" not in apis:
            errors.append("源码里没有 swanlab.init 调用")
        if "swanlab.log" not in apis:
            errors.append("源码里没有 swanlab.log 调用")
        if "swanlab.finish" not in apis:
            warnings.append(
                "源码里没有 swanlab.finish 调用；请确认训练结束/异常时仍会正确收尾"
            )

    evidence = {
        "schema_version": 1,
        "status": "passed" if not errors else "failed",
        "checked_at": now_iso(),
        "repo_commit": (subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip() or None),
        "swanlab_version": probe.get("swanlab_version") or "",
        "python_executable": python,
        "python_version": probe.get("python_version") or "",
        "swanlab_file": probe.get("swanlab_file") or "",
        "files": [
            {"path": display_path(path, repo), "sha256": sha256_file(path)}
            for path in sorted(used_files)
        ],
        "calls": calls,
        "checks": checks,
        "warnings": warnings,
        "errors": errors,
        "runtime_probe": probe,
    }

    _write_evidence(str(out), evidence)

    summary_stream = sys.stderr if str(out) == "-" else sys.stdout
    print("SwanLab API 核对", file=summary_stream)
    print(f"  repo    : {repo}", file=summary_stream)
    print(f"  python  : {python}", file=summary_stream)
    print(f"  version : {evidence['swanlab_version'] or 'unknown'}", file=summary_stream)
    print(f"  files   : {len(analyzed)} analyzed, {len(used_files)} with calls", file=summary_stream)
    print(f"  calls   : {len(calls)}", file=summary_stream)
    print(f"  status  : {evidence['status']}", file=summary_stream)
    if str(out) != "-":
        print(f"  evidence: {out}", file=summary_stream)
    for check in checks:
        print(f"  ✓ {check}", file=summary_stream)
    for warning in warnings:
        print(f"  WARN: {warning}", file=summary_stream)
    for error in errors:
        print(f"  FAIL: {error}", file=sys.stderr)
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
