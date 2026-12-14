#!/usr/bin/env python3
"""按 kernel 名字把 GPU 时间分类汇总（只读 Chrome trace，只用标准库）。

为什么需要它：内置分析器往往把「所有 GEMM 混一个桶」，还会把名字里带 `cutlass`
的 attention kernel 误算成 GEMM（`fmha_cutlassF_f32` 就是典型）。同一个 trace
换个归类口径再算一遍，常常就看出「跑错精度挡位」这件事。

用法:
    python3 kernel_classify.py <trace.json>                 # 类别汇总
    python3 kernel_classify.py <trace.json> --top 20        # 再看耗时 top20 的原始 kernel
    python3 kernel_classify.py <trace.json> --json out.json # 落一份机器可读结果

口径（很重要）:
  * 只统计 cat == "kernel" 的完整事件（ph == "X"）；cpu_op / cuda_runtime 也有 dur，
    混进来会让占比静默算歪（量纲差几千倍）。
  * 「求和」= 各类运算吃了多少设备时间，用于构成分析；
    「并集」= 墙钟里 GPU 到底忙了多久，用于忙碌度分析。并发时求和会偏高。
  * 所有百分比的分母都是 kernel 总时长，不是墙钟。要用墙钟口径请跑 trace_span.py。

退出码: 0 正常；1 文件不存在 / 不是合法 JSON / 没有 cat=kernel 事件；2 参数错误。
"""
import argparse
import collections
import json
import os
import sys
import unicodedata


def load_events(path):
    """读 trace，返回事件列表。兼容 {"traceEvents": [...]} 与裸列表两种导出。"""
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        data = json.load(f)
    events = data.get("traceEvents", []) if isinstance(data, dict) else data
    if not isinstance(events, list):
        raise ValueError("traceEvents 不是列表")
    return events


def _dw(s):
    """显示宽度：中日韩全角字符算 2 格，用来对齐中英混排的表头。"""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def pad(s, width, right=False):
    s = str(s)
    fill = " " * max(0, width - _dw(s))
    return fill + s if right else s + fill


def merge_busy(intervals):
    """区间并集（微秒）。多 stream 并发时 kernel 会重叠，直接求和会高估真实占用。"""
    if not intervals:
        return 0.0
    intervals = sorted(intervals)
    total = 0.0
    cur_s, cur_e = intervals[0]
    for s, e in intervals[1:]:
        if s > cur_e:                 # 有间隙 → 结算上一段
            total += cur_e - cur_s
            cur_s, cur_e = s, e
        else:                         # 重叠或首尾相接 → 合并
            cur_e = max(cur_e, e)
    return total + (cur_e - cur_s)


# 归类顺序：具体 → 笼统。
# attention 必须判在 gemm/cutlass 之前，否则 fmha_cutlassF_f32 会被算进 GEMM。
ATTN = ("fmha", "flash", "attention", "softmax_fused")
COMM = ("nccl", "allreduce", "allgather", "reducescatter", "ring_", "c10d")
TC16 = ("16816", "bf16gemm", "hgemm", "f16f16", "xmma_gemm_f16", "s8gemm")
TC32 = ("1688", "tf32")
FP32 = ("sgemm", "dgemm", "f32", "f32f32", "xmma_gemm_f32", "gemv")
SMALL = ("elementwise", "vectorized_elementwise", "reduce", "nonlinear", "norm",
         "copy", "cast", "fill", "cat", "slice", "embedding")
MEM = ("memcpy", "memset", "memmove")


def classify(name):
    """kernel 名 → 类别。没数字的 GEMM 视为 fp32（老式 SIMT GEMM）。"""
    n = name.lower()
    if any(k in n for k in COMM):
        return "comm"
    if any(k in n for k in ATTN):
        return "attention"
    if any(k in n for k in TC16):
        return "gemm_tc16"
    if any(k in n for k in TC32):
        return "gemm_tf32"
    if any(k in n for k in FP32):
        return "gemm_fp32"
    if any(k in n for k in MEM):
        return "memcpy"
    if any(k in n for k in SMALL):
        return "elementwise/reduce"
    return "other"


def main():
    ap = argparse.ArgumentParser(
        description="按 kernel 名字归类 Chrome trace 里的 GPU 时间（只统计 cat=kernel）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="例: python3 kernel_classify.py <trace.json> --top 20\n"
               "判读: gemm_fp32 高 → 查精度；elementwise/reduce 高 → 派发税；"
               "comm 高 → 先做独立带宽基准，别急着调 NCCL。")
    ap.add_argument("trace", help="Chrome trace JSON 路径")
    ap.add_argument("--top", type=int, default=10,
                    help="额外打印耗时 top N 的原始 kernel 名（0 = 不打，默认 10）")
    ap.add_argument("--json", dest="json_out", default=None, help="结果另存为 JSON")
    ap.add_argument("--min-events", type=int, default=50,
                    help="事件少于该数时不给体检结论（冒烟 trace 易误报，默认 50）")
    args = ap.parse_args()

    if not os.path.isfile(args.trace):
        print("[!] 找不到 trace 文件: %s" % args.trace, file=sys.stderr)
        return 1
    try:
        events = load_events(args.trace)
    except (ValueError, OSError) as e:
        print("[!] 读不了 trace: %s (%s)" % (args.trace, e), file=sys.stderr)
        return 1

    kern = [e for e in events
            if e.get("cat") == "kernel" and e.get("ph", "X") == "X"
            and (e.get("dur") or 0) > 0]
    if not kern:
        print('[!] %s 里没有 cat=="kernel" 的事件；确认导 trace 时开了 CUDA activity。'
              % args.trace, file=sys.stderr)
        return 1

    total = sum(e["dur"] for e in kern)
    intervals = [(e["ts"], e["ts"] + e["dur"]) for e in kern if "ts" in e]
    busy = merge_busy(intervals)

    by_cat = collections.Counter()
    cnt_cat = collections.Counter()
    by_name = collections.Counter()
    cnt_name = collections.Counter()
    for e in kern:
        c = classify(e["name"])
        by_cat[c] += e["dur"]
        cnt_cat[c] += 1
        short = e["name"].split("\n")[0][:100]
        by_name[short] += e["dur"]
        cnt_name[short] += 1

    print()
    print("trace      : %s" % args.trace)
    print("kernel 事件: %d 个" % len(kern))
    print("耗时求和   : %.1f ms   (多 stream 重叠时偏大)" % (total / 1e3))
    if busy > 0:
        print("占用并集   : %.1f ms   <- 真实 GPU busy 时间" % (busy / 1e3))
        print("重叠系数   : %.2fx" % (total / busy))
    print()
    W = (22, 10, 8, 8)
    print(" | ".join([pad("类别", W[0]), pad("耗时(ms)", W[1], True),
                      pad("占GPU", W[2], True), pad("次数", W[3], True)]))
    print("-+-".join("-" * w for w in W))
    for c, us in by_cat.most_common():
        print(" | ".join([pad(c, W[0]), pad("%.1f" % (us / 1e3), W[1], True),
                          pad("%.1f%%" % (100.0 * us / total), W[2], True),
                          pad(cnt_cat[c], W[3], True)]))

    if args.top:
        print()
        print("--- 耗时 top %d 的原始 kernel ---" % args.top)
        W = (62, 10, 8, 8)
        print(" | ".join([pad("kernel 名", W[0]), pad("耗时(ms)", W[1], True),
                          pad("占GPU", W[2], True), pad("次数", W[3], True)]))
        print("-+-".join("-" * w for w in W))
        for name, us in by_name.most_common(args.top):
            print(" | ".join([pad(name[:62], W[0]),
                              pad("%.1f" % (us / 1e3), W[1], True),
                              pad("%.1f%%" % (100.0 * us / total), W[2], True),
                              pad(cnt_name[name], W[3], True)]))

    if args.json_out:
        payload = {
            "trace": args.trace,
            "kernel_events": len(kern),
            "kernel_time_sum_us": total,
            "gpu_busy_union_us": busy,
            "by_category": {c: {"us": us, "count": cnt_cat[c]}
                            for c, us in by_cat.most_common()},
            "by_name_top": {n: {"us": us, "count": cnt_name[n]}
                            for n, us in by_name.most_common(50)},
        }
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        print("\n[ok] 已写出 %s" % args.json_out)

    fp32 = by_cat.get("gemm_fp32", 0)
    tc = by_cat.get("gemm_tc16", 0)
    if len(kern) >= args.min_events and total and fp32 / total > 0.3 and tc / total < 0.2:
        print("\n[!] 体检: fp32 GEMM 占 %.1f%%，TensorCore GEMM 仅 %.1f%% → 疑似跑错精度挡位，"
              "查 autocast / dtype / 权重是否 fp32 常驻。" % (100.0 * fp32 / total,
                                                            100.0 * tc / total))
    return 0


if __name__ == "__main__":
    sys.exit(main())
