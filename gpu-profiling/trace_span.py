#!/usr/bin/env python3
"""给一段 trace，回答「窗口多长、GPU 到底忙了多久、空隙都多长」。

两个分母回答两个问题：
  * kernel 求和 Σdur —— 各类运算吃了多少设备时间（构成分析，用 kernel_classify.py）
  * kernel 并集      —— 墙钟里 GPU 有几成在干活（忙碌度分析，本脚本）
并发（多 stream、通信藏计算）时求和会大于并集，差多少看「重叠系数」。

用法:
    python3 trace_span.py <trace.json>
    python3 trace_span.py <trace.json> --top-gaps 5      # 看最长的 5 个空隙及其前后 kernel
    python3 trace_span.py <trace.json> --json out.json

判读:
  * <0.1ms + 0.1-1ms 占空隙大头 → 派发税（host 侧发得太慢，融合/编译/加大 batch）
  * >=1ms 占大头，且周期性出现 → 数据供给 / 通信 / 锁
  * GPU 忙时占比 < 40% → 先别优化 kernel，先查「在等谁」

退出码: 0 正常；1 文件不存在 / 非法 JSON / 没有 cat=kernel 事件；2 参数错误。
"""
import argparse
import json
import os
import sys
import unicodedata


def _dw(s):
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def pad(s, width, right=False):
    s = str(s)
    fill = " " * max(0, width - _dw(s))
    return fill + s if right else s + fill


def load_events(path):
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        data = json.load(f)
    events = data.get("traceEvents", []) if isinstance(data, dict) else data
    if not isinstance(events, list):
        raise ValueError("traceEvents 不是列表")
    return events


def kernel_intervals(events):
    """只保留 cat=kernel 的完整事件，返回按开始时间排序的 (start, end, name)。"""
    out = []
    for e in events:
        if e.get("cat") != "kernel" or e.get("ph", "X") != "X":
            continue
        dur = e.get("dur") or 0
        if dur <= 0 or "ts" not in e:
            continue
        out.append((float(e["ts"]), float(e["ts"]) + float(dur),
                    e.get("name", "")[:60]))
    out.sort(key=lambda x: x[0])
    return out


def main():
    ap = argparse.ArgumentParser(
        description="统计 trace 窗口墙钟、GPU 忙时占比、kernel 求和/并集、gap 分桶",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="gap 分桶默认 <0.1ms / 0.1-1ms / >=1ms（Chrome trace 的 ts/dur 单位是微秒）。")
    ap.add_argument("trace", help="Chrome trace JSON 路径")
    ap.add_argument("--top-gaps", type=int, default=0,
                    help="额外打印最长的 N 个空隙（0 = 不打，默认 0）")
    ap.add_argument("--json", dest="json_out", default=None, help="结果另存为 JSON")
    args = ap.parse_args()

    if not os.path.isfile(args.trace):
        print("[!] 找不到 trace 文件: %s" % args.trace, file=sys.stderr)
        return 1
    try:
        events = load_events(args.trace)
    except (ValueError, OSError) as e:
        print("[!] 读不了 trace: %s (%s)" % (args.trace, e), file=sys.stderr)
        return 1

    kern = kernel_intervals(events)
    if not kern:
        print('[!] %s 里没有 cat=="kernel" 的有效事件；确认导 trace 时开了 CUDA activity。'
              % args.trace, file=sys.stderr)
        return 1

    total = sum(e - s for s, e, _ in kern)
    union = 0.0
    gaps = []                       # (gap_us, prev_name, next_name)
    cur_s, cur_e = kern[0][0], kern[0][1]
    prev_name = kern[0][2]
    for s, e, name in kern[1:]:
        if s > cur_e:
            union += cur_e - cur_s
            gaps.append((s - cur_e, prev_name, name))
            cur_s, cur_e = s, e
        else:
            cur_e = max(cur_e, e)
        prev_name = name
    union += cur_e - cur_s

    span = kern[-1][1] - kern[0][0]
    gap_sum = sum(g for g, _, _ in gaps)

    def bucket(g):
        if g < 100:
            return "<0.1ms"
        if g < 1000:
            return "0.1-1ms"
        return ">=1ms"

    by_bucket = {"<0.1ms": [0.0, 0], "0.1-1ms": [0.0, 0], ">=1ms": [0.0, 0]}
    for g, _, _ in gaps:
        k = bucket(g)
        by_bucket[k][0] += g
        by_bucket[k][1] += 1

    print()
    print("trace        : %s" % args.trace)
    print("kernel 事件  : %d 个" % len(kern))
    print("窗口墙钟     : %.1f ms   (首个 kernel 起点 → 末个 kernel 终点)" % (span / 1e3))
    print("kernel 求和  : %.1f ms   (Σdur，并发时偏大)" % (total / 1e3))
    print("占用并集     : %.1f ms   <- GPU 真实忙时" % (union / 1e3))
    print("GPU 忙时占比 : %.1f%%" % (100.0 * union / span if span else 0.0))
    if union > 0:
        print("重叠系数     : %.2fx" % (total / union))
    print("空隙合计     : %.1f ms  (%.1f%% 墙钟)"
          % (gap_sum / 1e3, 100.0 * gap_sum / span if span else 0.0))
    print()
    W = (10, 12, 8, 8)
    print(" | ".join([pad("gap 分桶", W[0]), pad("总量(ms)", W[1], True),
                      pad("占空隙", W[2], True), pad("次数", W[3], True)]))
    print("-+-".join("-" * w for w in W))
    for k in ("<0.1ms", "0.1-1ms", ">=1ms"):
        us, n = by_bucket[k]
        share = 100.0 * us / gap_sum if gap_sum else 0.0
        print(" | ".join([pad(k, W[0]), pad("%.3f" % (us / 1e3), W[1], True),
                          pad("%.1f%%" % share, W[2], True), pad(n, W[3], True)]))

    small, big = by_bucket["<0.1ms"][0] + by_bucket["0.1-1ms"][0], by_bucket[">=1ms"][0]
    if gap_sum and small / gap_sum > 0.5:
        print("\n[判读] 小 gap 占空隙大头 → 派发税：融合路径 / 编译 / CUDA Graphs / 加大 batch 摊薄")
    elif gap_sum and big / gap_sum > 0.5:
        print("\n[判读] 大 gap 占空隙大头 → 数据供给 / 通信 / 锁；先做固定 batch 隔离实验")
    if span and union / span < 0.4:
        print("[判读] GPU 忙时占比 < 40% → 别急着优化 kernel，先查它在等谁")

    if args.top_gaps and gaps:
        print("\n--- 最长的 %d 个空隙 ---" % min(args.top_gaps, len(gaps)))
        for g, prev, nxt in sorted(gaps, reverse=True)[:args.top_gaps]:
            print("  %9.1f ms   前: %-40s 后: %s" % (g / 1e3, prev, nxt))

    if args.json_out:
        payload = {
            "trace": args.trace,
            "kernel_events": len(kern),
            "wall_span_us": span,
            "kernel_time_sum_us": total,
            "gpu_busy_union_us": union,
            "busy_ratio": (union / span) if span else 0.0,
            "gap_total_us": gap_sum,
            "gaps_by_bucket": {k: {"us": v[0], "count": v[1]}
                               for k, v in by_bucket.items()},
        }
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        print("\n[ok] 已写出 %s" % args.json_out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
