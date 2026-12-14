#!/usr/bin/env python3
"""audit_norm_stats.py —— 归一化统计量（norm stats）逐维审计

把「要审计的统计量文件」与「参考统计量」逐维对齐，算跨度比
    r = 文件跨度 / 参考跨度
与三个派生量：刻度占比 1/r（数据在 [-1, 1] 里占几成）、loss 有效权重 1/r²、
越界半幅 2/r。r 偏离 1 就说明这把尺子错了。

用法:
    python3 audit_norm_stats.py <stats-file.json> <reference-stats.json> \
        [--keys state,actions] [--min-r 0.8] [--max-r 1.25] [--strict] [--json <out.json>]

参数:
    <stats-file.json>        要审计的统计量文件（训练/推理实际加载的那份）
    <reference-stats.json>   参考统计量：在同一输入空间、用同一批数据重算的结果
    --keys                   要核对的段，逗号分隔（默认 state,actions）
    --min-r / --max-r        跨度比可接受区间（默认 0.8 ~ 1.25）
    --strict                 有维度越界 / 退化时退出码 1（只报不改）
    --json <path>            逐维结果另存 JSON，便于贴进报告或做回归比对
    -h, --help               显示本帮助

退出码:
    0  通过（--strict 下无越界维、无退化维）
    1  --strict 下存在越界维或退化维
    2  用法错误 / 文件缺失 / 段缺失 / 形状不一致

统计量文件形状（自动兼容外层 {"norm_stats": {...}} 包装）:
    {"norm_stats": {"state":  {"q01": [...], "q99": [...], "mean": [...], "std": [...]},
                    "actions": {...}}}
    q01/q99 缺任意一个 → 该段整体回退 min/max；两套都没有 → 退出码 2。
"""
import argparse
import json
import math
import os
import sys
import unicodedata

EPS = 1e-9


def die(msg):
    sys.stderr.write("ERROR: %s\n" % msg)
    sys.exit(2)


def load_json(path):
    if not os.path.isfile(path):
        die("找不到统计量文件: %s" % path)
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except OSError as exc:
        die("读不了统计量文件: %s (%s)" % (path, exc))
    except ValueError as exc:
        die("不是合法 JSON: %s (%s)" % (path, exc))


def unwrap(obj):
    """兼容 {"norm_stats": {...}} 与直接 {"state": ..., "actions": ...}。"""
    if isinstance(obj, dict) and isinstance(obj.get("norm_stats"), dict):
        return obj["norm_stats"]
    return obj


def is_stats_section(val):
    if not isinstance(val, dict):
        return False
    return any(isinstance(val.get(k), list) for k in ("q01", "q99", "min", "max", "mean", "std"))


def find_section(root, key):
    """按名字找段，容忍单复数差异（state/states、action/actions）。"""
    if not isinstance(root, dict):
        return None
    want = key.strip().lower()
    stem = want[:-1] if want.endswith("s") else want
    for cand in (want, stem, stem + "s"):
        for name, val in root.items():
            if is_stats_section(val) and name.lower() == cand:
                return name
    return None


def bounds(section):
    """取 (下界, 上界, 来源标签)；q01/q99 优先，缺则回退 min/max。"""
    if not isinstance(section, dict):
        return None
    for lo_k, hi_k, tag in (
        ("q01", "q99", "q01/q99"),
        ("q0.01", "q0.99", "q0.01/q0.99"),
        ("min", "max", "min/max"),
    ):
        lo, hi = section.get(lo_k), section.get(hi_k)
        if isinstance(lo, list) and isinstance(hi, list):
            try:
                return [float(v) for v in lo], [float(v) for v in hi], tag
            except (TypeError, ValueError):
                continue
    return None


def dw(text):
    """终端显示宽度（CJK 记 2），只用于对齐。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def pad(text, width, align=">"):
    gap = max(0, width - dw(text))
    return (" " * gap + text) if align == ">" else (text + " " * gap)


def render(headers, rows, aligns=None):
    aligns = aligns or [">"] * len(headers)
    widths = [max([dw(h)] + [dw(r[i]) for r in rows]) for i, h in enumerate(headers)]
    out = [pad(headers[i], widths[i], aligns[i]) for i in range(len(headers))]
    lines = ["  ".join(out).rstrip()]
    lines.append("-" * dw(lines[0]))
    for row in rows:
        lines.append("  ".join(pad(row[i], widths[i], aligns[i]) for i in range(len(headers))).rstrip())
    return lines


def num(v, width=0, signed=False):
    if v is None:
        return pad("-", max(width, 1))
    text = ("%+.4g" if signed else "%.4g") % v
    return pad(text, max(width, 1))


def audit_key(name, file_sec, ref_sec, min_r, max_r):
    fb = bounds(file_sec)
    rb = bounds(ref_sec)
    if fb is None:
        die("段 %s 在文件里没有 q01/q99，也没有 min/max" % name)
    if rb is None:
        die("段 %s 在参考统计量里没有 q01/q99，也没有 min/max" % name)
    f_lo, f_hi, f_tag = fb
    r_lo, r_hi, r_tag = rb
    if len(f_lo) != len(f_hi) or len(r_lo) != len(r_hi):
        die("段 %s 的下界/上界长度不一致" % name)
    if len(f_lo) != len(r_lo):
        die("段 %s 维度不一致: 文件 %d 维 vs 参考 %d 维" % (name, len(f_lo), len(r_lo)))

    dims = []
    table_rows = []
    for i in range(len(f_lo)):
        span_f = f_hi[i] - f_lo[i]
        span_r = r_hi[i] - r_lo[i]
        row = {
            "dim": i,
            "file_q01": f_lo[i],
            "file_q99": f_hi[i],
            "ref_q01": r_lo[i],
            "ref_q99": r_hi[i],
            "d_q01": f_lo[i] - r_lo[i],
            "d_q99": f_hi[i] - r_hi[i],
            "file_span": span_f,
            "ref_span": span_r,
            "ratio": None,
            "resolution": None,
            "weight": None,
            "reach": None,
            "degenerate": False,
            "verdict": "OK",
        }
        if span_r <= EPS or span_f <= EPS:
            row["degenerate"] = True
            row["verdict"] = "退化(跨度≈0)"
        else:
            ratio = span_f / span_r
            row["ratio"] = ratio
            row["resolution"] = 1.0 / ratio          # 数据在 [-1,1] 里占的比例
            row["reach"] = 2.0 / ratio               # 越界半幅（归一化单位）
            row["weight"] = 1.0 / (ratio * ratio)    # loss 有效权重
            if ratio > max_r:
                row["verdict"] = "跨度偏大"
            elif ratio < min_r:
                row["verdict"] = "跨度偏小"
        dims.append(row)

        ratio_cell = num(row["ratio"], 6)
        res_cell = "-" if row["resolution"] is None else pad("%.0f%%" % (100.0 * row["resolution"]), 6)
        w_cell = "-" if row["weight"] is None else pad("%.2fx" % row["weight"], 6)
        reach_cell = num(row["reach"], 6)
        table_rows.append([
            str(i),
            num(row["file_q01"], 8), num(row["file_q99"], 8),
            num(row["ref_q01"], 8), num(row["ref_q99"], 8),
            num(row["d_q01"], 8, signed=True), num(row["d_q99"], 8, signed=True),
            ratio_cell, res_cell, w_cell, reach_cell, row["verdict"],
        ])

    live = [d for d in dims if d["ratio"] is not None]
    bad = [d for d in live if d["verdict"] != "OK"]
    degen = [d for d in dims if d["degenerate"]]
    worst = max(live, key=lambda d: abs(math.log(d["ratio"]))) if live else None
    mean_r = sum(d["ratio"] for d in live) / len(live) if live else None

    print("")
    print("[%s] 边界来源: 文件=%s  参考=%s  维度=%d"
          % (name, f_tag, r_tag, len(dims)))
    for line in render(
        ["维", "文件 q01", "文件 q99", "参考 q01", "参考 q99",
         "Δq01", "Δq99", "r", "占比1/r", "权重1/r²", "2/r", "判定"],
        table_rows,
        aligns=[">"] * 7 + [">", ">", ">", ">", "<"],
    ):
        print(line)
    return {
        "key": name,
        "file_bounds": f_tag,
        "ref_bounds": r_tag,
        "dims": dims,
        "mean_ratio": mean_r,
        "worst_dim": None if worst is None else worst["dim"],
        "worst_ratio": None if worst is None else worst["ratio"],
        "bad_dims": [d["dim"] for d in bad],
        "degenerate_dims": [d["dim"] for d in degen],
    }


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="audit_norm_stats.py",
        description="归一化统计量逐维审计：跨度比 r / 刻度占比 / 有效权重 / 越界半幅",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="例: python3 audit_norm_stats.py <stats-file>.json <reference-stats>.json --strict\n"
               "     --json 的产物可直接贴进报告，便于下次回归对比。",
    )
    ap.add_argument("stats_file", help="要审计的统计量文件（<stats-file>.json）")
    ap.add_argument("reference", help="参考统计量文件（同输入空间、同批数据重算）")
    ap.add_argument("--keys", default="state,actions", help="要核对的段，逗号分隔（默认 state,actions）")
    ap.add_argument("--min-r", type=float, default=0.8, help="跨度比下限（默认 0.8）")
    ap.add_argument("--max-r", type=float, default=1.25, help="跨度比上限（默认 1.25）")
    ap.add_argument("--strict", action="store_true", help="有越界维/退化维时退出码 1")
    ap.add_argument("--json", dest="json_out", default=None, metavar="PATH", help="逐维结果另存 JSON")
    args = ap.parse_args(argv)

    if args.min_r <= 0 or args.max_r <= args.min_r:
        die("阈值不合法: 需要 0 < --min-r < --max-r")
    keys = [k.strip() for k in args.keys.split(",") if k.strip()]
    if not keys:
        die("--keys 为空")

    file_root = unwrap(load_json(args.stats_file))
    ref_root = unwrap(load_json(args.reference))
    if not isinstance(file_root, dict) or not isinstance(ref_root, dict):
        die("统计量文件顶层必须是对象（dict）")

    reports = []
    for key in keys:
        f_name = find_section(file_root, key)
        r_name = find_section(ref_root, key)
        if f_name is None:
            die("文件里找不到段 %s（现有段: %s）" % (key, ", ".join(sorted(file_root)) or "无"))
        if r_name is None:
            die("参考统计量里找不到段 %s（现有段: %s）" % (key, ", ".join(sorted(ref_root)) or "无"))
        reports.append(audit_key(key, file_root[f_name], ref_root[r_name], args.min_r, args.max_r))

    total_dims = sum(len(r["dims"]) for r in reports)
    bad_dims = sum(len(r["bad_dims"]) for r in reports)
    degen_dims = sum(len(r["degenerate_dims"]) for r in reports)
    need_recompute = (bad_dims + degen_dims) > 0

    print("")
    print("汇总")
    for rep in reports:
        if rep["mean_ratio"] is None:
            print("  %-8s 平均 r: n/a（全部退化）" % rep["key"])
            continue
        worst = "dim%d r=%.2f" % (rep["worst_dim"], rep["worst_ratio"])
        print("  %-8s 平均 r: %.3f   最差维: %s   越界维: %s   退化维: %s"
              % (rep["key"], rep["mean_ratio"], worst,
                 ",".join(map(str, rep["bad_dims"])) or "无",
                 ",".join(map(str, rep["degenerate_dims"])) or "无"))
    print("  维度总数: %d   越界: %d   退化: %d   阈值: r ∈ [%.2f, %.2f]"
          % (total_dims, bad_dims, degen_dims, args.min_r, args.max_r))
    print("  注: 2/r = 数据在归一化轴上的跨度；r<1 时即越界幅度上限 ±2/r，"
          "r>1 时读作数据只用了 1/r 的刻度")
    print("  是否需要重算统计量: %s" % ("YES —— 先在模型输入空间重算，再训练/评测" if need_recompute else "NO —— 尺子与数据一致"))

    if args.json_out:
        payload = {
            "stats_file": os.path.abspath(args.stats_file),
            "reference": os.path.abspath(args.reference),
            "thresholds": {"min_r": args.min_r, "max_r": args.max_r},
            "sections": reports,
            "summary": {
                "dims": total_dims,
                "bad": bad_dims,
                "degenerate": degen_dims,
                "need_recompute": need_recompute,
            },
        }
        out_dir = os.path.dirname(os.path.abspath(args.json_out))
        if out_dir and not os.path.isdir(out_dir):
            die("输出目录不存在: %s" % out_dir)
        try:
            with open(args.json_out, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=1)
        except OSError as exc:
            die("写不了 JSON: %s (%s)" % (args.json_out, exc))
        print("  JSON 已写入: %s" % args.json_out)

    if args.strict and need_recompute:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
