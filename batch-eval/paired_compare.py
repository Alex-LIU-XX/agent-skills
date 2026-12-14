#!/usr/bin/env python3
"""paired_compare.py —— 两个批量评测 summary 的逐任务配对比较

读两份 summary 的 per_task.<task>.success_rate，把同一批任务的成功率差值当成配对样本：
    Δ  = mean(Δ_i)                 （宏观均值差，单位 pp）
    SE = stdev(Δ_i) / sqrt(n)
    t  = Δ / SE
再给同号比例和一句「是否超过误差量级」的结论。跨跑次 / 不同 episode 数的两个数字不能这样比。

用法:
    python3 paired_compare.py <baseline_summary.json> <candidate_summary.json> \
        [--min-effect 1.0] [--t-threshold 2] [--json]

参数:
    <baseline_summary.json>   基线 summary（改动前）
    <candidate_summary.json>  候选 summary（改动后）
    --task-field              逐任务字典字段名（默认 per_task，兜底 tasks）
    --rate-field              任务成功率字段名（默认 success_rate，兜底 success）
    --min-effect              误差量级阈值（pp，默认 1.0）：|Δ| 小于它一律不当结论
    --t-threshold             显著性阈值（默认 2）：|t| 小于它视为噪声
    --json                    机器可读输出
    -h, --help                显示本帮助

退出码:
    0  正常
    2  文件缺失 / 缺 per_task / 缺 success_rate / 两边任务集合不一致 / 任务数不足 2

口径提醒: 每任务 episode 数决定单任务误差量级（100 条量级 → 单任务约 ±10 pp），
整批 episode 数决定宏观误差量级（5000 条量级 → 约 ±0.7–1.0 pp）。先看量级再谈差异。
"""
import argparse
import json
import math
import os
import sys
import unicodedata


def die(msg):
    sys.stderr.write("ERROR: %s\n" % msg)
    sys.exit(2)


def dw(text):
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def pad(text, width, align=">"):
    gap = max(0, width - dw(text))
    return (" " * gap + text) if align == ">" else (text + " " * gap)


def render(headers, rows, aligns=None):
    aligns = aligns or [">"] * len(headers)
    widths = [max([dw(h)] + [dw(r[i]) for r in rows]) for i, h in enumerate(headers)]
    lines = ["  ".join(pad(headers[i], widths[i], aligns[i]) for i in range(len(headers))).rstrip()]
    lines.append("-" * dw(lines[0]))
    for row in rows:
        lines.append("  ".join(pad(row[i], widths[i], aligns[i]) for i in range(len(headers))).rstrip())
    return lines


def load(path):
    if not os.path.isfile(path):
        die("找不到 summary: %s" % path)
    try:
        with open(path, "r", encoding="utf-8") as f:
            obj = json.load(f)
    except (OSError, ValueError) as exc:
        die("读不了 summary: %s (%s)" % (path, exc))
    if not isinstance(obj, dict):
        die("summary 顶层必须是对象: %s" % path)
    return obj


def per_task(obj, field):
    for name in (field, "tasks", "per_task_stats"):
        val = obj.get(name)
        if isinstance(val, dict) and val:
            return val
    return None


def task_rate(entry, field):
    if isinstance(entry, (int, float)) and not isinstance(entry, bool):
        return float(entry)
    if isinstance(entry, dict):
        for name in (field, "success", "success_rate_mean", "rate"):
            val = entry.get(name)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return float(val)
        # 允许 {successes, episodes} 形式
        succ, ep = entry.get("successes"), entry.get("episodes")
        if isinstance(succ, (int, float)) and isinstance(ep, (int, float)) and ep:
            return float(succ) / float(ep)
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="paired_compare.py",
        description="两份 summary 的逐任务配对比较：Δ 表 / 宏观均值 Δ / SE / t / 同号比例",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="例: python3 paired_compare.py <base>/summary.json <cand>/summary.json --json\n"
               "门槛: |Δ| 小于误差量级或 |t| < 2 → 当作没差别，不要单独写进结论。",
    )
    ap.add_argument("baseline", help="基线 summary（<baseline_summary.json>）")
    ap.add_argument("candidate", help="候选 summary（<candidate_summary.json>）")
    ap.add_argument("--task-field", default="per_task", help="逐任务字段名（默认 per_task）")
    ap.add_argument("--rate-field", default="success_rate", help="单任务成功率字段名（默认 success_rate）")
    ap.add_argument("--min-effect", type=float, default=1.0, help="误差量级阈值，单位 pp（默认 1.0）")
    ap.add_argument("--t-threshold", type=float, default=2.0, help="显著性阈值（默认 2）")
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = ap.parse_args(argv)

    base = load(args.baseline)
    cand = load(args.candidate)
    bt = per_task(base, args.task_field)
    ct = per_task(cand, args.task_field)
    if bt is None:
        die("基线 summary 里没有 %s" % args.task_field)
    if ct is None:
        die("候选 summary 里没有 %s" % args.task_field)

    missing_b = sorted(set(ct) - set(bt))
    missing_c = sorted(set(bt) - set(ct))
    if missing_b or missing_c:
        die("任务集合不一致：候选多出 %s，候选缺少 %s"
            % (", ".join(missing_b) or "无", ", ".join(missing_c) or "无"))

    rows, skipped = [], []
    for task in sorted(bt):
        a = task_rate(bt[task], args.rate_field)
        b = task_rate(ct[task], args.rate_field)
        if a is None or b is None:
            skipped.append(task)
            continue
        rows.append({"task": task, "baseline": a, "candidate": b, "delta_pp": (b - a) * 100.0})
    if skipped:
        die("这些任务缺 %s: %s" % (args.rate_field, ", ".join(skipped)))
    if len(rows) < 2:
        die("可配对任务不足 2 个（当前 %d 个）" % len(rows))

    n = len(rows)
    deltas = [r["delta_pp"] for r in rows]
    mean_d = sum(deltas) / n
    var = sum((d - mean_d) ** 2 for d in deltas) / (n - 1)
    sd = math.sqrt(var)
    se = sd / math.sqrt(n)
    # 浮点误差会让「所有任务差值完全相同」得到 1e-18 量级的 SE，进而算出天文数字的 t。
    # 以 pp 为单位，SE 小于 1e-9 一律当作 0：此时 t 无定义，退化成按量级判断。
    if se > 1e-9:
        t_val = mean_d / se
        t_passes = abs(t_val) >= args.t_threshold
    else:
        # 所有任务差值完全相同（n 很小或数据退化）：没有可用的 t，退化成按量级判断
        t_val = None
        t_passes = abs(mean_d) >= args.min_effect
    nonzero = [d for d in deltas if abs(d) > 1e-9]
    same_sign = [d for d in nonzero if (d > 0) == (mean_d > 0)]
    up = sum(1 for d in deltas if d > 1e-9)
    down = sum(1 for d in deltas if d < -1e-9)
    flat = n - up - down

    if abs(mean_d) < args.min_effect:
        verdict = ("Δ = %+.2f pp 落在误差量级（<%.1f pp）内，当作没差别，不要下结论"
                   % (mean_d, args.min_effect))
        exceeds = False
    elif t_passes:
        if t_val is None:
            verdict = ("Δ = %+.2f pp，各任务 Δ 完全同向（SE=0），超过误差量级，可以下结论"
                       % mean_d)
        else:
            verdict = ("Δ = %+.2f pp，|t| = %.2f ≥ %.1f，超过误差量级，可以下结论"
                       % (mean_d, abs(t_val), args.t_threshold))
        exceeds = True
    else:
        verdict = ("Δ = %+.2f pp，|t| = %s < %.1f，方向一致但未过显著性，单独报不算证据"
                   % (mean_d, "n/a（SE=0）" if t_val is None else "%.2f" % abs(t_val),
                      args.t_threshold))
        exceeds = False

    ep_b, ep_c = base.get("episodes"), cand.get("episodes")
    ep_warn = (isinstance(ep_b, (int, float)) and isinstance(ep_c, (int, float)) and ep_b != ep_c)

    if args.json:
        payload = {
            "baseline": os.path.abspath(args.baseline),
            "candidate": os.path.abspath(args.candidate),
            "tasks": n,
            "episodes": {"baseline": ep_b, "candidate": ep_c},
            "delta_pp": mean_d,
            "sd_pp": sd,
            "se_pp": se,
            "t": t_val,
            "same_sign_ratio": (len(same_sign) / len(nonzero)) if nonzero else None,
            "counts": {"up": up, "down": down, "flat": flat},
            "min_effect_pp": args.min_effect,
            "t_threshold": args.t_threshold,
            "exceeds_noise": exceeds,
            "verdict": verdict,
            "per_task": rows,
        }
        json.dump(payload, sys.stdout, ensure_ascii=False, indent=1)
        sys.stdout.write("\n")
        return 0

    print("基线: %s%s" % (args.baseline, "" if ep_b is None else "  (episodes=%s)" % ep_b))
    print("候选: %s%s" % (args.candidate, "" if ep_c is None else "  (episodes=%s)" % ep_c))
    if ep_warn:
        print("WARN: 两边 episodes 不一致（%s vs %s），严格来说不能配对，先确认口径" % (ep_b, ep_c))

    table_rows = []
    for row in sorted(rows, key=lambda r: -r["delta_pp"]):
        table_rows.append([
            row["task"],
            "%.1f%%" % (100 * row["baseline"]),
            "%.1f%%" % (100 * row["candidate"]),
            "%+.1f" % row["delta_pp"],
            "↑" if row["delta_pp"] > 1e-9 else ("↓" if row["delta_pp"] < -1e-9 else "="),
        ])
    print("")
    for line in render(["任务", "基线", "候选", "Δ(pp)", "方向"], table_rows,
                       aligns=["<", ">", ">", ">", ">"]):
        print(line)

    print("")
    print("配对汇总: n=%d 任务  Δ 均值 %+.2f pp  sd %.2f pp  SE %.2f pp  t %s"
          % (n, mean_d, sd, se, "n/a" if t_val is None else "%+.2f" % t_val))
    print("同号比例: %s（%d 个非零任务；变好 %d / 变差 %d / 持平 %d）"
          % ("n/a" if not nonzero else "%.0f%%" % (100.0 * len(same_sign) / len(nonzero)),
             len(nonzero), up, down, flat))
    print("结论: %s" % verdict)
    if ep_warn:
        print("       （另：episodes 不一致，上面的 t 值仅供参考）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
