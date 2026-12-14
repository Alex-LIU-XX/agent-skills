#!/usr/bin/env python3
"""从训练日志算稳态吞吐：每优化步毫秒 + samples/s（只依赖标准库）。

默认匹配这类行（第一次跑先 --print-regex 把正则打出来，对不上日志就换 --pattern/--format）:

    Step 12 | loss 0.83 | timing/data=0.083 timing/model=0.719 | ...

口径（和 SKILL.md 的 Step 0 一致）:
  * 只取 Step >= --skip 的稳态区间（前几步含编译/autotune/权重加载，会永久污染均值）。
  * 每优化步耗时 = Σ(timing/data + timing/model)；--micro-per-step 用来把梯度累积的
    多个微步行合成一个优化步（日志里同一 Step 号出现 M 次）。
  * samples/s 的分母是「一个优化步的墙钟」，分子是「一个优化步吃多少样本」（--batch，全局）。

用法:
    python3 steady_throughput.py <log> --batch 32
    python3 steady_throughput.py <log> --batch 128 --skip 6 --micro-per-step 4
    python3 steady_throughput.py <log> --batch 32 --format "Step {step} | timing/data={data} timing/model={model}"
    python3 steady_throughput.py <log> --batch 32 --json out.json

退出码: 0 正常；1 文件不存在 / 一行都没匹配上 / 没有满足条件的稳态步；2 参数错误。
"""
import argparse
import json
import os
import re
import statistics
import sys

NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
DEFAULT_PATTERN = (r"Step\s+(?P<step>\d+).*?timing/data=(?P<data>" + NUM +
                   r").*?timing/model=(?P<model>" + NUM + r")")
DEFAULT_FORMAT = "Step {step} .* timing/data={data} .* timing/model={model}"
FIELDS = {"step": r"\d+", "data": NUM, "model": NUM}


def format_to_regex(fmt):
    """把 `Step {step} .* timing/data={data}` 这种模板转成正则。

    除占位符外都是字面量（会被转义）；需要通配时写 `.*`，本函数会保留它。
    """
    parts, pos = [], 0
    for m in re.finditer(r"\{(\w+)\}", fmt):
        if m.group(1) not in FIELDS:
            raise ValueError("模板里不认识的占位符 {%s}，只支持 {step} {data} {model}"
                             % m.group(1))
        parts.append(_escape_keep_wildcard(fmt[pos:m.start()]))
        parts.append("(?P<%s>%s)" % (m.group(1), FIELDS[m.group(1)]))
        pos = m.end()
    parts.append(_escape_keep_wildcard(fmt[pos:]))
    return re.compile("".join(parts))


def _escape_keep_wildcard(text):
    return re.escape(text).replace(r"\.\*", ".*").replace(r"\.\+", ".+")


def main():
    ap = argparse.ArgumentParser(
        description="从训练日志算每优化步毫秒与 samples/s（自动跳过前几步冷启）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="例: python3 steady_throughput.py <log> --batch 32 --skip 5\n"
               "    python3 steady_throughput.py <log> --batch 128 --micro-per-step 4")
    ap.add_argument("log", help="训练日志文件（stdout 落盘的那份）")
    ap.add_argument("--batch", type=float, default=None,
                    help="一个优化步吃多少样本（全局有效 batch）；不给则只算毫秒")
    ap.add_argument("--skip", type=int, default=5,
                    help="跳过前 K 步冷启（默认 5；有编译/autotune 的用 6）")
    ap.add_argument("--micro-per-step", type=int, default=1,
                    help="一个优化步对应几行日志（梯度累积微步数，默认 1）")
    ap.add_argument("--unit", choices=("s", "ms"), default="s",
                    help="日志里 timing 字段的单位（默认 s = 秒）")
    ap.add_argument("--stat", choices=("mean", "median"), default="mean",
                    help="用均值还是中位数作为稳态值（默认 mean）")
    ap.add_argument("--pattern", default=None,
                    help="完整正则，需含命名组 (?P<step>..) (?P<data>..) (?P<model>..)")
    ap.add_argument("--format", default=None,
                    help='模板式正则，如 "%s"（与 --pattern 二选一；.* 会被保留）'
                         % DEFAULT_FORMAT)
    ap.add_argument("--print-regex", action="store_true", help="只打印最终正则后退出")
    ap.add_argument("--json", dest="json_out", default=None, help="结果另存为 JSON")
    args = ap.parse_args()

    if args.pattern and args.format:
        print("[!] --pattern 与 --format 只能给一个", file=sys.stderr)
        return 2
    try:
        rx = re.compile(args.pattern) if args.pattern else (
            format_to_regex(args.format) if args.format
            else re.compile(DEFAULT_PATTERN))
    except (re.error, ValueError) as e:
        print("[!] 正则/模板不合法: %s" % e, file=sys.stderr)
        return 2
    if not {"step", "data", "model"} <= set(rx.groupindex):
        print("[!] 正则缺少命名组，需要 step / data / model 三个", file=sys.stderr)
        return 2
    if args.print_regex:
        print(rx.pattern)
        return 0
    if not os.path.isfile(args.log):
        print("[!] 找不到日志: %s" % args.log, file=sys.stderr)
        return 1

    scale = 1000.0 if args.unit == "s" else 1.0     # 统一换成毫秒
    per_step = {}
    hits = 0
    try:
        with open(args.log, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                m = rx.search(line)
                if not m:
                    continue
                hits += 1
                step = int(m.group("step"))
                per_step.setdefault(step, []).append(
                    (float(m.group("data")), float(m.group("model"))))
    except OSError as e:
        print("[!] 读不了日志: %s (%s)" % (args.log, e), file=sys.stderr)
        return 1

    if not hits:
        print("[!] 一行都没匹配上。先把正则打出来对照日志：\n    %s"
              % rx.pattern, file=sys.stderr)
        print("    对不上就用 --pattern/--format 指定，先看日志实际长什么样：",
              file=sys.stderr)
        shown = 0
        try:
            for line in open(args.log, "r", encoding="utf-8", errors="ignore"):
                if line.strip() and "Step" in line:
                    print("    " + line.strip()[:160], file=sys.stderr)
                    shown += 1
                    if shown >= 2:
                        break
        except OSError:
            pass
        return 1

    vals, dropped = [], 0
    for step in sorted(per_step):
        if step < args.skip:
            continue
        rows = per_step[step]
        if len(rows) != args.micro_per_step:
            dropped += 1
            continue
        vals.append(sum(d + mo for d, mo in rows) * scale)
    if not vals:
        print("[!] 没有满足条件的稳态步：命中 %d 行，--skip %d，--micro-per-step %d，"
              "丢弃 %d 步（行数不匹配）。是不是累积步数填错了？"
              % (hits, args.skip, args.micro_per_step, dropped), file=sys.stderr)
        return 1

    mean = statistics.mean(vals)
    med = statistics.median(vals)
    std = statistics.pstdev(vals) if len(vals) > 1 else 0.0
    main_val = mean if args.stat == "mean" else med
    noise = 100.0 * std / mean if mean else 0.0

    print()
    print("log          : %s" % args.log)
    print("匹配行数     : %d   稳态步数: %d   (--skip %d, micro/步 %d, 丢弃 %d 步)"
          % (hits, len(vals), args.skip, args.micro_per_step, dropped))
    print("每优化步     : %.1f ms  (%s)   median %.1f   std %.1f   ±%.1f%%"
          % (main_val, args.stat, med, std, noise))
    print("范围         : %.1f ~ %.1f ms" % (min(vals), max(vals)))
    if args.batch:
        sps = args.batch / (main_val / 1000.0)
        print("samples/s    : %.1f   (global batch %g, %.3f s/步)"
              % (sps, args.batch, main_val / 1000.0))
    else:
        sps = None
        print("samples/s    : 未计算（加 --batch <一个优化步的全局样本数>）")
    if noise > 10:
        print("[!] 噪声 ±%.0f%% 偏大：可能有 GC / 数据尖刺 / 主机抢占，先看方差再比快慢。" % noise)
    if len(vals) < 5:
        print("[!] 稳态步数 < 5，结论不稳；至少跑 12~20 步再下判断。")

    if args.json_out:
        payload = {
            "log": args.log,
            "regex": rx.pattern,
            "matched_lines": hits,
            "steady_steps": len(vals),
            "dropped_steps": dropped,
            "step_ms_mean": mean,
            "step_ms_median": med,
            "step_ms_std": std,
            "step_ms_min": min(vals),
            "step_ms_max": max(vals),
            "noise_pct": noise,
            "batch": args.batch,
            "samples_per_s": sps,
        }
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        print("[ok] 已写出 %s" % args.json_out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
