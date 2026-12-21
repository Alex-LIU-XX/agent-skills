#!/usr/bin/env python3
"""Compare two arms with bootstrap confidence intervals.

Reads a long-format CSV, e.g.:

    arm,metric,value,pair_id
    baseline,latency_ms,260.1,0
    candidate,latency_ms,471.8,0
    baseline,latency_ms,258.4,1
    candidate,latency_ms,469.7,1

When --pair-col is given, each pair id must have exactly one baseline and one
candidate row. The analysis resamples pairs (paired bootstrap); otherwise it
resamples each arm independently. It reports medians/means, the difference and
ratio of medians (plus means), 95% percentile intervals, and the paired win
rate. Effect direction and a minimum practical effect can be supplied.

Usage:
    python3 paired_bootstrap.py --csv trials.csv \
        --baseline A --candidate B --metric latency_ms \
        --direction lower --pair-col pair_id

Exit codes: 0 on success; 2 on missing/invalid input or unpaired pairs.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
import sys
from pathlib import Path
from typing import Any


def percentile(xs: list[float], q: float) -> float:
    if not xs:
        return float("nan")
    ys = sorted(xs)
    if len(ys) == 1:
        return ys[0]
    pos = (len(ys) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    if lo == hi:
        return ys[lo]
    return ys[lo] * (hi - pos) + ys[hi] * (pos - lo)


def median(xs: list[float]) -> float:
    return statistics.median(xs)


def mean(xs: list[float]) -> float:
    return statistics.fmean(xs)


def describe(xs: list[float]) -> dict[str, Any]:
    return {
        "n": len(xs),
        "mean": mean(xs),
        "median": median(xs),
        "p05": percentile(xs, 0.05),
        "p25": percentile(xs, 0.25),
        "p75": percentile(xs, 0.75),
        "p95": percentile(xs, 0.95),
        "min": min(xs),
        "max": max(xs),
        "sd": statistics.stdev(xs) if len(xs) > 1 else 0.0,
    }


def safe_ratio(num: float, den: float) -> float | None:
    if den is None or num is None:
        return None
    if abs(den) < 1e-12:
        return None
    return num / den


def fmt(x: Any, digits: int = 3) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "n/a"
    if isinstance(x, float):
        return f"{x:.{digits}f}"
    return str(x)


def ci(values: list[float], alpha: float) -> list[float] | None:
    vals = [v for v in values if v is not None and not math.isnan(v)]
    if not vals:
        return None
    return [percentile(vals, alpha / 2.0), percentile(vals, 1.0 - alpha / 2.0)]


def load_rows(args: argparse.Namespace) -> tuple[dict[str, dict[str, float]], bool]:
    path = Path(args.csv)
    if not path.is_file():
        raise ValueError(f"CSV not found: {path}")
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError("CSV has no header")
        needed = [args.arm_col, args.value_col]
        if args.metric and args.metric_col in (reader.fieldnames or []):
            needed.append(args.metric_col)
        if args.pair_col:
            needed.append(args.pair_col)
        missing = [c for c in needed if c not in reader.fieldnames]
        if missing:
            raise ValueError(f"CSV missing columns: {', '.join(missing)}")

        rows = list(reader)

    metrics = set()
    for row in rows:
        if args.metric and args.metric_col in row:
            metrics.add(row[args.metric_col])
    if args.metric:
        if metrics and args.metric not in metrics:
            raise ValueError(
                f"metric={args.metric!r} not found; available: {', '.join(sorted(metrics))}"
            )
        rows = [r for r in rows if not metrics or r.get(args.metric_col) == args.metric]
    elif len(metrics) > 1:
        raise ValueError(
            "CSV has multiple metrics; pass --metric. Available: " + ", ".join(sorted(metrics))
        )
    labeled_metric = args.metric or (next(iter(metrics)) if len(metrics) == 1 else args.value_col)

    data: dict[str, dict[str, float]] = {}
    seen: set[tuple[str, str]] = set()
    for i, row in enumerate(rows, start=2):
        arm = (row.get(args.arm_col) or "").strip()
        if arm not in (args.baseline, args.candidate):
            continue
        raw = (row.get(args.value_col) or "").strip()
        if raw == "":
            raise ValueError(f"row {i}: empty value")
        try:
            value = float(raw)
        except ValueError as exc:
            raise ValueError(f"row {i}: value is not numeric: {raw!r}") from exc
        if math.isnan(value) or math.isinf(value):
            raise ValueError(f"row {i}: non-finite value {raw!r}")
        if args.pair_col:
            pair = (row.get(args.pair_col) or "").strip()
            if pair == "":
                raise ValueError(f"row {i}: empty pair id")
            key = (arm, pair)
            if key in seen:
                raise ValueError(f"row {i}: duplicate arm/pair {key}")
            seen.add(key)
            data.setdefault(arm, {})[pair] = value
        else:
            data.setdefault(arm, {})[str(i)] = value

    for arm in (args.baseline, args.candidate):
        if not data.get(arm):
            raise ValueError(f"arm {arm!r} has no rows (available arms: {sorted(data)})")
    return data, labeled_metric


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Bootstrap effect sizes and CIs for a two-arm comparison in long CSV format.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Example: python3 paired_bootstrap.py --csv trials.csv --baseline A --candidate B "
            "--metric latency_ms --direction lower --pair-col pair_id\n"
            "Direction is the metric's quality direction: latency uses lower; accuracy uses higher."
        ),
    )
    ap.add_argument("--csv", required=True, type=Path, help="long-format trial CSV")
    ap.add_argument("--baseline", default="A", help="baseline arm name (default: A)")
    ap.add_argument("--candidate", default="B", help="candidate arm name (default: B)")
    ap.add_argument("--metric", default=None, help="metric value to select from --metric-col")
    ap.add_argument("--direction", choices=["lower", "higher"], default="lower",
                    help="whether lower or higher metric is better (default: lower)")
    ap.add_argument("--arm-col", default="arm", help="arm column (default: arm)")
    ap.add_argument("--value-col", default="value", help="numeric value column (default: value)")
    ap.add_argument("--metric-col", default="metric", help="metric name column (default: metric)")
    ap.add_argument("--pair-col", default=None, help="pair/block id column for paired bootstrap")
    ap.add_argument("--resamples", type=int, default=10000, help="bootstrap resamples (default: 10000)")
    ap.add_argument("--seed", type=int, default=0, help="bootstrap RNG seed (default: 0)")
    ap.add_argument("--alpha", type=float, default=0.05, help="CI level is 1-alpha (default: 0.05)")
    ap.add_argument("--min-effect", type=float, default=0.0,
                    help="minimum practical absolute difference for the verdict (default: 0)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)

    if args.resamples < 100:
        ap.error("--resamples must be >= 100")
    if not (0 < args.alpha < 1):
        ap.error("--alpha must be in (0,1)")
    if args.min_effect < 0:
        ap.error("--min-effect must be >= 0")

    try:
        data, metric_name = load_rows(args)
    except (OSError, ValueError) as exc:
        sys.stderr.write(f"ERROR: {exc}\n")
        return 2

    a = data[args.baseline]
    b = data[args.candidate]
    paired = bool(args.pair_col)
    if paired:
        common = sorted(set(a) & set(b))
        if not common:
            sys.stderr.write("ERROR: no common pair ids between the two arms\n")
            return 2
        only_a = sorted(set(a) - set(b))
        only_b = sorted(set(b) - set(a))
        if only_a or only_b:
            sys.stderr.write(
                "ERROR: pair ids must be complete on both arms; "
                f"missing on candidate={len(only_a)}, missing on baseline={len(only_b)}\n"
            )
            return 2
        pairs = common
        av = [a[p] for p in pairs]
        bv = [b[p] for p in pairs]
        unit_n = len(pairs)
    else:
        pairs = []
        av = list(a.values())
        bv = list(b.values())
        unit_n = None

    if len(av) < 2 or len(bv) < 2:
        sys.stderr.write("ERROR: each arm needs at least 2 observations\n")
        return 2

    da, db = describe(av), describe(bv)
    delta_mean = db["mean"] - da["mean"]
    delta_median = db["median"] - da["median"]
    ratio_mean = safe_ratio(db["mean"], da["mean"])
    ratio_median = safe_ratio(db["median"], da["median"])

    rng = random.Random(args.seed)
    boot: dict[str, list[float]] = {
        "delta_mean": [],
        "delta_median": [],
        "ratio_mean": [],
        "ratio_median": [],
        "win_rate": [],
    }
    if paired:
        for _ in range(args.resamples):
            picks = [pairs[rng.randrange(len(pairs))] for _ in pairs]
            aa = [a[p] for p in picks]
            bb = [b[p] for p in picks]
            ma, mb = median(aa), median(bb)
            xa, xb = mean(aa), mean(bb)
            boot["delta_mean"].append(xb - xa)
            boot["delta_median"].append(mb - ma)
            r1 = safe_ratio(xb, xa)
            r2 = safe_ratio(mb, ma)
            if r1 is not None:
                boot["ratio_mean"].append(r1)
            if r2 is not None:
                boot["ratio_median"].append(r2)
            if args.direction == "lower":
                boot["win_rate"].append(sum(1 for x, y in zip(bb, aa) if x < y) / len(picks))
            else:
                boot["win_rate"].append(sum(1 for x, y in zip(bb, aa) if x > y) / len(picks))
    else:
        for _ in range(args.resamples):
            aa = [av[rng.randrange(len(av))] for _ in av]
            bb = [bv[rng.randrange(len(bv))] for _ in bv]
            ma, mb = median(aa), median(bb)
            xa, xb = mean(aa), mean(bb)
            boot["delta_mean"].append(xb - xa)
            boot["delta_median"].append(mb - ma)
            r1 = safe_ratio(xb, xa)
            r2 = safe_ratio(mb, ma)
            if r1 is not None:
                boot["ratio_mean"].append(r1)
            if r2 is not None:
                boot["ratio_median"].append(r2)

    cis: dict[str, list[float] | None] = {
        k: ci(v, args.alpha) for k, v in boot.items()
    }

    if paired:
        wins = ties = losses = 0
        for x, y in zip(bv, av):
            if x == y:
                ties += 1
            elif (x < y) if args.direction == "lower" else (x > y):
                wins += 1
            else:
                losses += 1
        win_rate = wins / len(av)
        ties_rate = ties / len(av)
    else:
        wins = ties = losses = None
        win_rate = None
        ties_rate = None

    ci_delta = cis["delta_median"]
    if ci_delta is None:
        verdict = "not enough data for a bootstrap interval"
    elif ci_delta[0] > 0 or ci_delta[1] < 0:
        if abs(delta_median) < args.min_effect:
            verdict = "bootstrap CI excludes 0, but the point effect is below the practical threshold"
        else:
            verdict = "bootstrap CI excludes 0"
    else:
        verdict = "bootstrap CI includes 0; no stable difference detected at this sample size"

    if args.json:
        payload = {
            "metric": metric_name,
            "baseline": args.baseline,
            "candidate": args.candidate,
            "direction": args.direction,
            "paired": paired,
            "unit": "pair" if paired else "observation",
            "n": {"baseline": len(av), "candidate": len(bv), "pairs": unit_n},
            "stats": {"baseline": da, "candidate": db},
            "effect": {
                "delta_mean": delta_mean,
                "delta_median": delta_median,
                "ratio_mean": ratio_mean,
                "ratio_median": ratio_median,
                "win_rate": win_rate,
                "ties_rate": ties_rate,
                "ci": cis,
            },
            "verdict": verdict,
            "config": {
                "resamples": args.resamples,
                "seed": args.seed,
                "alpha": args.alpha,
                "min_effect": args.min_effect,
            },
        }
        json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
        return 0

    def pct_change(ratio: float | None) -> str:
        if ratio is None:
            return "n/a"
        return f"{100.0 * (ratio - 1.0):+.1f}%"

    print(f"metric: {metric_name}   direction: {'lower is better' if args.direction == 'lower' else 'higher is better'}")
    print(f"baseline {args.baseline}: n={len(av)}  median={fmt(da['median'])}  p95={fmt(da['p95'])}  mean={fmt(da['mean'])}")
    print(f"candidate {args.candidate}: n={len(bv)}  median={fmt(db['median'])}  p95={fmt(db['p95'])}  mean={fmt(db['mean'])}")
    print(f"design: {'paired on ' + args.pair_col if paired else 'unpaired'}"
          + (f"  pairs={unit_n}" if unit_n is not None else ""))
    print(f"delta median: {delta_median:+.3f}  CI {fmt(cis['delta_median'][0]) if cis['delta_median'] else 'n/a'} .. {fmt(cis['delta_median'][1]) if cis['delta_median'] else 'n/a'}")
    print(f"ratio median: {fmt(ratio_median)}  CI {fmt(cis['ratio_median'][0]) if cis['ratio_median'] else 'n/a'} .. {fmt(cis['ratio_median'][1]) if cis['ratio_median'] else 'n/a'}  ({pct_change(ratio_median)})")
    print(f"delta mean: {delta_mean:+.3f}  ratio mean: {fmt(ratio_mean)}")
    if paired:
        print(f"paired win rate ({args.candidate} better): {100.0 * win_rate:.1f}%  "
              f"(wins={wins}, ties={ties}, losses={losses})")
    print(f"verdict: {verdict}")
    if not paired:
        print("note: unpaired bootstrap; observations are assumed independent")
    if len(av) < 20 or len(bv) < 20:
        print("warning: n < 20 per arm; interval width may be under-estimated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
