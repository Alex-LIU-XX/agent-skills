#!/usr/bin/env python3
"""固定窗口测「稳态评测吞吐」，用于扫出最快的并发配置。

为什么不用「跑完一整轮再算总时长」：分片跑短了会被每次 episode 的 reset/加载摊薄
（同样的 K，5 条口径可能只有长跑的一半 steps/s），跑长了又浪费时间。这里先用
**步数**做热身（等累计步数越过 --warm-steps，避开策略加载与首批 env 初始化），
再在 --measure 秒窗口里数步数增量，得到稳态吞吐，且每个配置的墙钟被硬性封顶。

用法
----
    python3 measure_throughput.py \\
      --ks 4,5,6 --gs 1 --shards 8 \\
      --warm-steps 1200 --measure 150 \\
      --out-root /tmp/eval-speed \\
      --cmd '<评测命令，含 {gpu} {shard} {shards} {k} {g} {out}>'

占位符：{gpu} {shard} {shards} {k} {g} {out}
  - {gpu} 默认等于 {shard}（单机一卡一分片；不同拓扑请自行在命令里映射）

退出码：0 正常；2 环境不满足（卡被占/卡数不足）；1 某档无法测量
依赖：Python 标准库 + `sh` / `nvidia-smi`（缺失则跳过空闲检查）。
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path


def parse_list(text: str) -> list[int]:
    return [int(x) for x in str(text).replace(" ", "").split(",") if x]


def gpu_free_mib() -> list[int] | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run(
            [exe, "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            check=True, capture_output=True, text=True, timeout=30,
        ).stdout
        return [int(x) for x in out.split()]
    except Exception:  # noqa: BLE001
        return None


def read_progress(progress: Path) -> tuple[int, int, int]:
    """progress.json -> (episodes, successes, total_steps)；缺失/半写入按 0。"""
    if not progress.is_file():
        return 0, 0, 0
    try:
        data = json.loads(progress.read_text())
    except Exception:  # noqa: BLE001
        return 0, 0, 0
    return (int(data.get("episodes") or 0),
            int(data.get("successes") or 0),
            int(data.get("total_steps") or 0))


def sum_progress(out_root: Path, shards: int) -> tuple[int, int, int]:
    e = s = t = 0
    for i in range(shards):
        a, b, c = read_progress(out_root / f"shard{i}" / "progress.json")
        e += a
        s += b
        t += c
    return e, s, t


def terminate_group(popen: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(popen.pid), signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        popen.wait(timeout=25)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(popen.pid), signal.SIGKILL)
        except ProcessLookupError:
            pass


def sweep_leftovers(marker: str) -> int:
    """按命令行里的唯一标记清理遗留进程。

    评测驱动会把仿真 worker / 策略服务放进**它们自己的会话**，所以 killpg 抓不到；
    这里用本次配置独有的 output-dir 路径做标记精确清扫，不误伤别人的进程。
    """
    killed = 0
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == os.getpid():
            continue
        try:
            cmdline = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="ignore")
        except Exception:  # noqa: BLE001 - 进程已退出
            continue
        if marker in cmdline:
            try:
                os.kill(pid, signal.SIGKILL)
                killed += 1
            except ProcessLookupError:
                pass
    return killed


def wait_gpu_free(need: int, timeout: float = 120.0, poll: float = 5.0) -> bool:
    """等每张卡空闲显存都回到 need 以上；进程退出后显存释放有几秒延迟。"""
    if gpu_free_mib() is None:
        return True
    t0 = time.time()
    while time.time() - t0 < timeout:
        free = gpu_free_mib() or []
        if free and min(free) >= need:
            return True
        time.sleep(poll)
    return False


def run_config(
    cmd_template: str,
    *,
    shards: int,
    k: int,
    g: int,
    out_root: Path,
    warm_steps: int,
    warm_timeout: float,
    measure: float,
    poll: float,
    stagger: float,
) -> dict:
    if out_root.exists():
        shutil.rmtree(out_root)
    out_root.mkdir(parents=True, exist_ok=True)

    procs: list[subprocess.Popen] = []
    handles = []
    try:
        for shard in range(shards):
            cmd = cmd_template.format(
                gpu=shard, shard=shard, shards=shards, k=k, g=g,
                out=out_root / f"shard{shard}",
            )
            log = open(out_root / f"shard{shard}.log", "wb")  # noqa: SIM115 - 由 finally 关闭
            handles.append(log)
            procs.append(subprocess.Popen(
                ["sh", "-c", cmd], stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True,
            ))
            if stagger and shard != shards - 1:
                time.sleep(stagger)

        # ---- 热身：等累计步数越过阈值（或超时 / 进程全死）
        t_warm = time.time()
        while True:
            if time.time() - t_warm > warm_timeout:
                break
            if sum_progress(out_root, shards)[2] >= warm_steps:
                break
            if all(p.poll() is not None for p in procs):
                break
            time.sleep(poll)

        ep0, _, st0 = sum_progress(out_root, shards)
        t0 = time.time()
        while time.time() < t0 + measure:
            time.sleep(poll)
        ep1, succ1, st1 = sum_progress(out_root, shards)
        t1 = time.time()

        alive = sum(1 for p in procs if p.poll() is None)
        return {
            "k": k, "g": g, "workers": shards * k, "shards": shards,
            "steps_per_s": (st1 - st0) / max(t1 - t0, 1e-6),
            "episodes_per_s": (ep1 - ep0) / max(t1 - t0, 1e-6),
            "steps_total": st1,
            "warm_s": round(t0 - t_warm, 1),
            "alive": alive,
            "state": "ok" if alive == shards else f"仅 {alive}/{shards} 存活",
        }
    finally:
        for popen in procs:
            terminate_group(popen)
        left = sweep_leftovers(str(out_root))
        for handle in handles:
            handle.close()
        if left:
            print(f"  (清扫遗留进程 {left} 个)", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cmd", required=True, help="命令模板，见文件头占位符说明")
    ap.add_argument("--ks", default="4", help="每卡并发 K 列表，逗号分隔")
    ap.add_argument("--gs", default="1", help="每卡策略副本 G 列表，逗号分隔")
    ap.add_argument("--shards", type=int, default=8, help="分片数（通常 = GPU 数）")
    ap.add_argument("--warm-steps", type=int, default=1200, help="累计步数超过它才开始计时")
    ap.add_argument("--warm-timeout", type=float, default=600.0, help="热身上限秒数")
    ap.add_argument("--measure", type=float, default=150.0, help="测量窗口秒数")
    ap.add_argument("--poll", type=float, default=5.0)
    ap.add_argument("--stagger", type=float, default=15.0, help="分片错峰启动秒数（同时起会抢初始化）")
    ap.add_argument("--out-root", type=Path, required=True)
    ap.add_argument("--min-free-mib", type=int, default=12000, help="每卡最小空闲显存，低于则拒测")
    ap.add_argument("--json-out", type=Path)
    args = ap.parse_args()

    free = gpu_free_mib()
    if free is not None:
        if len(free) < args.shards:
            print(f"❌ 只有 {len(free)} 张卡，要求 {args.shards} 个分片", file=sys.stderr)
            return 2
        low = [i for i, f in enumerate(free[: args.shards]) if f < args.min_free_mib]
        if low:
            print(f"❌ GPU {low} 空闲显存低于 {args.min_free_mib} MiB，拒绝测量", file=sys.stderr)
            print("   free:", free, file=sys.stderr)
            return 2

    rows = []
    for k, g in itertools.product(parse_list(args.ks), parse_list(args.gs)):
        print(f"\n▶ K={k} G={g} shards={args.shards} warm_steps={args.warm_steps} measure={args.measure:.0f}s", flush=True)
        if not wait_gpu_free(args.min_free_mib):
            print(f"⚠️ GPU 显存未在等待窗口内回到 {args.min_free_mib} MiB 以上，仍尝试测量", flush=True)
        row = run_config(
            args.cmd, shards=args.shards, k=k, g=g,
            out_root=args.out_root / f"k{k}_g{g}",
            warm_steps=args.warm_steps, warm_timeout=args.warm_timeout,
            measure=args.measure, poll=args.poll, stagger=args.stagger,
        )
        rows.append(row)
        print(f"  → {row['steps_per_s']:.0f} steps/s  (热身 {row['warm_s']}s, {row['state']})", flush=True)

    rows.sort(key=lambda r: -r["steps_per_s"])
    print("\n" + "=" * 70)
    print(f"{'K':>3} {'G':>3} {'workers':>8} {'steps/s':>9} {'eps/s':>7} {'热身s':>7}  状态")
    print("-" * 70)
    for r in rows:
        print(f"{r['k']:>3} {r['g']:>3} {r['workers']:>8} {r['steps_per_s']:>9.0f} "
              f"{r['episodes_per_s']:>7.2f} {r['warm_s']:>7.1f}  {r['state']}")
    best = rows[0]
    print("-" * 70)
    print(f"最优：K={best['k']} G={best['g']} → {best['steps_per_s']:.0f} steps/s")
    if args.json_out:
        args.json_out.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
