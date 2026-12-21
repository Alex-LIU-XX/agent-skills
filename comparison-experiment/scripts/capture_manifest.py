#!/usr/bin/env python3
"""Capture the provenance of a comparison experiment.

Records git commit/dirty diff, host/GPU/software versions, selected runtime
environment variables, and fingerprints for the artifacts being compared.
The manifest intentionally avoids dumping the full environment (which may
contain secrets); only an allowlist of runtime variables is kept.

Usage:
    python3 capture_manifest.py --out <artifact>/manifest.json \
        --label "latency A/B" --artifact <ckpt-A> --artifact <ckpt-B>

Exit codes: 0 on success, 2 on invalid arguments or unwritable output.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ENV_ALLOWLIST = [
    "CUDA_VISIBLE_DEVICES",
    "CUDA_DEVICE_ORDER",
    "CUDA_CACHE_PATH",
    "CUBLAS_WORKSPACE_CONFIG",
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "PYTHONHASHSEED",
    "PYTORCH_CUDA_ALLOC_CONF",
    "TOKENIZERS_PARALLELISM",
    "HF_HUB_OFFLINE",
    "TRANSFORMERS_OFFLINE",
]


def run(cmd: list[str], cwd: Path | None = None, timeout: int = 60) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
        return {
            "cmd": " ".join(cmd),
            "returncode": proc.returncode,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip(),
        }
    except FileNotFoundError:
        return {"cmd": " ".join(cmd), "returncode": 127, "stdout": "", "stderr": "not found"}
    except subprocess.TimeoutExpired:
        return {"cmd": " ".join(cmd), "returncode": 124, "stdout": "", "stderr": "timeout"}


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def sha256_file(path: Path, mode: str, head_bytes: int) -> dict[str, Any]:
    h = hashlib.sha256()
    size = path.stat().st_size
    with path.open("rb") as f:
        if mode == "full":
            while True:
                chunk = f.read(8 * 1024 * 1024)
                if not chunk:
                    break
                h.update(chunk)
            return {"sha256": h.hexdigest(), "hash_scope": "full", "bytes": size}
        data = f.read(head_bytes)
    h.update(data)
    return {
        "sha256": h.hexdigest(),
        "hash_scope": f"head_{head_bytes}",
        "bytes": size,
    }


def artifact_info(path: Path, mode: str, head_bytes: int) -> dict[str, Any]:
    info: dict[str, Any] = {"path": str(path.resolve()), "exists": path.exists()}
    if not path.exists():
        return info
    info["kind"] = "dir" if path.is_dir() else "file"
    if path.is_file():
        info["bytes"] = path.stat().st_size
        info["mtime"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime))
        if mode != "none":
            info.update(sha256_file(path, mode, head_bytes))
        return info

    files = sorted(p for p in path.rglob("*") if p.is_file())
    tree_lines = []
    total = 0
    for p in files:
        rel = p.relative_to(path).as_posix()
        size = p.stat().st_size
        total += size
        tree_lines.append(f"{rel}\t{size}\n")
    info["file_count"] = len(files)
    info["bytes"] = total
    info["tree_sha256"] = sha256_text("".join(tree_lines))
    if mode == "full":
        # Full directory hashing is expensive; keep the tree manifest hash and
        # hash each small file only. Large files should be passed explicitly.
        file_hashes = []
        for p in files:
            rel = p.relative_to(path).as_posix()
            if p.stat().st_size <= 256 * 1024 * 1024:
                file_hashes.append({"file": rel, "sha256": sha256_file(p, "full", head_bytes)["sha256"]})
            else:
                file_hashes.append({"file": rel, "sha256": None, "note": ">256MiB; hash explicitly"})
        info["files"] = file_hashes
    return info


def git_info(repo: Path) -> dict[str, Any]:
    r = run(["git", "rev-parse", "--is-inside-work-tree"], cwd=repo)
    if r["returncode"] != 0 or r["stdout"].strip() != "true":
        return {"available": False, "detail": r.get("stderr", "")}
    root = run(["git", "rev-parse", "--show-toplevel"], cwd=repo).get("stdout", "")
    commit = run(["git", "rev-parse", "HEAD"], cwd=repo).get("stdout", "")
    branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo).get("stdout", "")
    status = run(["git", "status", "--porcelain=v1"], cwd=repo)
    status_text = status.get("stdout", "")
    lines = [x for x in status_text.splitlines() if x.strip()]
    unstaged = run(["git", "diff", "--binary"], cwd=repo).get("stdout", "")
    staged = run(["git", "diff", "--cached", "--binary"], cwd=repo).get("stdout", "")
    return {
        "available": True,
        "root": root,
        "commit": commit,
        "branch": branch,
        "dirty": bool(lines),
        "status_count": len(lines),
        "status_lines": lines[:100],
        "status_truncated": max(0, len(lines) - 100),
        "status_sha256": sha256_text(status_text),
        "unstaged_diff_sha256": sha256_text(unstaged),
        "staged_diff_sha256": sha256_text(staged),
        "note": "dirty=true means the working tree differs from commit; use the diff hashes for provenance.",
    }


def nvidia_info() -> dict[str, Any]:
    if shutil.which("nvidia-smi") is None:
        return {"available": False, "detail": "nvidia-smi not found"}
    query = (
        "index,name,driver_version,memory.total,memory.used,utilization.gpu,"
        "temperature.gpu,power.draw,power.limit"
    )
    r = run(
        ["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"],
        timeout=30,
    )
    gpus: list[dict[str, Any]] = []
    for line in r.get("stdout", "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 9:
            continue
        keys = [
            "index",
            "name",
            "driver_version",
            "memory_total_mib",
            "memory_used_mib",
            "utilization_gpu_pct",
            "temperature_c",
            "power_draw_w",
            "power_limit_w",
        ]
        gpus.append(dict(zip(keys, parts)))
    procs = run(
        [
            "nvidia-smi",
            "--query-compute-apps=pid,process_name,used_memory",
            "--format=csv,noheader,nounits",
        ],
        timeout=30,
    )
    return {
        "available": r["returncode"] == 0 and bool(gpus),
        "gpus": gpus,
        "compute_apps": [x.strip() for x in procs.get("stdout", "").splitlines() if x.strip()],
        "error": r.get("stderr", ""),
    }


def torch_info() -> dict[str, Any]:
    try:
        import torch  # type: ignore
    except Exception as exc:  # pragma: no cover - depends on host
        return {"available": False, "detail": f"{type(exc).__name__}: {exc}"}
    info: dict[str, Any] = {
        "available": True,
        "version": torch.__version__,
        "cuda_version": torch.version.cuda,
        "cudnn_version": torch.backends.cudnn.version(),
        "cuda_available": torch.cuda.is_available(),
    }
    if torch.cuda.is_available():
        info["device_count"] = torch.cuda.device_count()
        info["devices"] = [
            {
                "index": i,
                "name": torch.cuda.get_device_name(i),
                "total_memory_mib": round(torch.cuda.get_device_properties(i).total_memory / 1024**2, 1),
            }
            for i in range(torch.cuda.device_count())
        ]
    return info


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Capture git/host/GPU/software/artifact provenance for a comparison experiment.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Example: python3 capture_manifest.py --out run/manifest.json --artifact ckpt_a.pt",
    )
    ap.add_argument("--out", type=Path, required=True, help="manifest JSON output path")
    ap.add_argument("--label", default="", help="human-readable experiment label")
    ap.add_argument("--repo", type=Path, default=Path.cwd(), help="git repository to inspect (default: cwd)")
    ap.add_argument("--artifact", type=Path, action="append", default=[], help="checkpoint/file/dir to fingerprint; repeatable")
    ap.add_argument("--hash-mode", choices=["none", "prefix", "full"], default="prefix", help="artifact hash mode (default: prefix)")
    ap.add_argument("--head-bytes", type=int, default=16 * 1024 * 1024, help="bytes hashed for prefix mode")
    ap.add_argument("--note", default="", help="free-form note")
    args = ap.parse_args(argv)

    if args.head_bytes <= 0:
        ap.error("--head-bytes must be positive")
    try:
        args.out.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        sys.stderr.write(f"ERROR: cannot create output directory: {exc}\n")
        return 2

    manifest: dict[str, Any] = {
        "schema_version": 1,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "label": args.label,
        "note": args.note,
        "cwd": str(Path.cwd()),
        "argv": sys.argv,
        "host": {
            "hostname": platform.node(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "processor": platform.processor(),
            "cpu_count": os.cpu_count(),
            "python": sys.version,
            "python_executable": sys.executable,
        },
        "env_allowlist": {k: os.environ.get(k) for k in ENV_ALLOWLIST if k in os.environ},
        "git": git_info(args.repo),
        "gpu": nvidia_info(),
        "torch": torch_info(),
        "artifacts": [
            artifact_info(p.expanduser(), args.hash_mode, args.head_bytes) for p in args.artifact
        ],
    }

    try:
        args.out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        sys.stderr.write(f"ERROR: cannot write manifest: {exc}\n")
        return 2
    sys.stdout.write(f"wrote {args.out}\n")
    git = manifest["git"]
    if git.get("available"):
        sys.stdout.write(
            f"git: {git.get('commit', '')[:12]} dirty={git.get('dirty')} "
            f"status={git.get('status_count')} files\n"
        )
    gpu = manifest["gpu"]
    if gpu.get("available"):
        for g in gpu["gpus"]:
            sys.stdout.write(
                f"gpu {g.get('index')}: {g.get('name')} "
                f"{g.get('memory_used_mib')}/{g.get('memory_total_mib')} MiB "
                f"util={g.get('utilization_gpu_pct')}%\n"
            )
    for a in manifest["artifacts"]:
        sys.stdout.write(
            f"artifact: {a.get('path')} exists={a.get('exists')} "
            f"bytes={a.get('bytes')} sha={a.get('sha256', '')[:12]}\n"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
