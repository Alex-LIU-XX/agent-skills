#!/usr/bin/env python3
"""eval_progress.py —— 批量评测的实时进度汇总（分母只用 episodes）

扫描 <run-dir>/<suite>/shard*/progress.json，把各分片的「已结束 episode 数」当分母
算实时成功率，并粗略估 ETA。注意：实时进度只能用来估时间，不能当结论。

用法:
    python3 eval_progress.py <run-dir> [--suite-pattern '*-<suite>'] [--json]

参数:
    <run-dir>             评测输出根目录（下面一层是 <tag>-<suite>/ 这类目录）
    --suite-pattern       匹配 suite 目录的 glob（默认 '*-*'，只认含 '-' 的目录）
                          例：'*-<suite>' 只看一个 suite，'raw*-<suite>' 只看 raw 组
    --progress-name       分片进度文件名（默认 progress.json）
    --shard-glob          分片目录 glob（默认 'shard*'）
    --field-episodes      已结束 episode 数字段（默认 episodes；兜底 successes+failures）
    --field-successes     成功 episode 数字段（默认 successes）
    --field-total         计划 episode 数字段（默认 total_episodes）
    --field-elapsed       耗时字段，逗号分隔（默认 worker_elapsed_s,elapsed_s）
    --elapsed-s           直接给一个耗时（秒），覆盖从字段/时间戳推导
    --json                机器可读输出（字段：episodes / planned / successes / rate / eta_s）
    -h, --help            显示本帮助

口径（最容易看错的两处）:
    成功率 = sum(successes) / sum(episodes)
    episodes       = 已结束的 episode 数（successes + failures），**分母用它**
    completed_items= 已做完的队列条目数（一条可能含多个 episode），拿它当分母会 >100%

退出码:
    0  正常
    2  run-dir 不存在 / 没有匹配的 suite 目录 / 一个 progress.json 都没读到
"""
import argparse
import json
import os
import sys
import unicodedata
from glob import glob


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


def as_int(val):
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return int(val)
    return None


def pick_int(obj, field, fallback=()):
    for name in (field,) + tuple(fallback):
        got = as_int(obj.get(name))
        if got is not None:
            return got
    return None


def fmt_duration(sec):
    if sec is None:
        return "n/a"
    if sec < 90:
        return "%.0fs" % sec
    if sec < 5400:
        return "%.1fmin" % (sec / 60.0)
    return "%.2fh" % (sec / 3600.0)


def shard_elapsed(obj, fields):
    for name in fields:
        val = obj.get(name)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
            return float(val)
    for start, end in (("started_at", "updated_at"), ("start_ts", "update_ts"), ("t0", "t1")):
        a, b = obj.get(start), obj.get(end)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and b > a:
            return float(b - a)
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="eval_progress.py",
        description="汇总分片评测进度：用 episodes 当分母算实时成功率 + 粗略 ETA",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="例: python3 eval_progress.py <run-dir> --suite-pattern '*-<suite>'\n"
               "要点: 分母是 episodes（已结束 episode），不是 completed_items（队列条目）。",
    )
    ap.add_argument("run_dir", help="评测输出根目录 <run-dir>")
    ap.add_argument("--suite-pattern", default="*-*", help="suite 目录 glob（默认 '*-*'）")
    ap.add_argument("--progress-name", default="progress.json", help="分片进度文件名（默认 progress.json）")
    ap.add_argument("--shard-glob", default="shard*", help="分片目录 glob（默认 'shard*'）")
    ap.add_argument("--field-episodes", default="episodes", help="已结束 episode 数字段（默认 episodes）")
    ap.add_argument("--field-successes", default="successes", help="成功 episode 数字段（默认 successes）")
    ap.add_argument("--field-total", default="total_episodes", help="计划 episode 数字段（默认 total_episodes）")
    ap.add_argument("--field-elapsed", default="worker_elapsed_s,elapsed_s", help="耗时字段，逗号分隔")
    ap.add_argument("--elapsed-s", type=float, default=None, help="直接给耗时（秒），覆盖推导")
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = ap.parse_args(argv)

    if not os.path.isdir(args.run_dir):
        die("run 目录不存在: %s" % args.run_dir)
    elapsed_fields = [f.strip() for f in args.field_elapsed.split(",") if f.strip()]

    suite_dirs = sorted(p for p in glob(os.path.join(args.run_dir, args.suite_pattern)) if os.path.isdir(p))
    if not suite_dirs:
        die("在 %s 下找不到匹配 %r 的 suite 目录" % (args.run_dir, args.suite_pattern))

    suites = []
    parsed_any = False
    for suite_dir in suite_dirs:
        name = os.path.basename(suite_dir)
        shards = []
        for shard_dir in sorted(glob(os.path.join(suite_dir, args.shard_glob))):
            if not os.path.isdir(shard_dir):
                continue
            path = os.path.join(shard_dir, args.progress_name)
            if not os.path.isfile(path):
                continue
            try:
                with open(path, "r", encoding="utf-8") as f:
                    obj = json.load(f)
            except (OSError, ValueError) as exc:
                sys.stderr.write("WARN: 跳过读不了的分片进度 %s (%s)\n" % (path, exc))
                continue
            if not isinstance(obj, dict):
                sys.stderr.write("WARN: 跳过非对象进度 %s\n" % path)
                continue
            parsed_any = True
            episodes = pick_int(obj, args.field_episodes, ("finished_episodes", "episode_count"))
            successes = pick_int(obj, args.field_successes, ("success_episodes", "success"))
            planned = pick_int(obj, args.field_total, ("planned_episodes", "episodes_total"))
            if episodes is None:
                succ = successes or 0
                fails = pick_int(obj, "failures") or 0
                episodes = succ + fails
            shards.append({
                "shard": os.path.basename(shard_dir),
                "episodes": episodes,
                "successes": successes or 0,
                "planned": planned,
                "elapsed_s": shard_elapsed(obj, elapsed_fields),
            })

        episodes = sum(s["episodes"] for s in shards)
        successes = sum(s["successes"] for s in shards)
        planned = sum(s["planned"] or 0 for s in shards) or None
        elapsed = args.elapsed_s
        if elapsed is None:
            known = [s["elapsed_s"] for s in shards if s["elapsed_s"]]
            elapsed = max(known) if known else None
        rate = (episodes / elapsed) if (elapsed and episodes) else None
        eta = None
        if rate and planned and planned > episodes:
            eta = (planned - episodes) / rate
        suites.append({
            "name": name,
            "shards": shards,
            "episodes": episodes,
            "successes": successes,
            "planned": planned,
            "success_rate": (successes / episodes) if episodes else None,
            "rate_eps": rate,
            "eta_s": eta,
        })

    if not parsed_any:
        die("在 %s 下没读到任何 %s（suite glob=%r, shard glob=%r）"
            % (args.run_dir, args.progress_name, args.suite_pattern, args.shard_glob))

    total_ep = sum(s["episodes"] for s in suites)
    total_succ = sum(s["successes"] for s in suites)
    total_planned = sum(s["planned"] or 0 for s in suites) or None
    total_rate = sum(s["rate_eps"] or 0 for s in suites) or None
    total_eta = None
    if total_rate and total_planned and total_planned > total_ep:
        total_eta = (total_planned - total_ep) / total_rate

    if args.json:
        payload = {
            "run_dir": os.path.abspath(args.run_dir),
            "suites": suites,
            "total": {
                "episodes": total_ep,
                "planned": total_planned,
                "successes": total_succ,
                "success_rate": (total_succ / total_ep) if total_ep else None,
                "rate_eps": total_rate,
                "eta_s": total_eta,
            },
        }
        json.dump(payload, sys.stdout, ensure_ascii=False, indent=1)
        sys.stdout.write("\n")
        return 0

    for suite in suites:
        print("")
        print("[%s] %d/%d episodes, %d successes, 实时成功率 %s"
              % (suite["name"], suite["episodes"], suite["planned"] or 0,
                 suite["successes"],
                 "n/a" if suite["success_rate"] is None else "%.2f%%" % (100 * suite["success_rate"])))
        rows = []
        for shard in suite["shards"]:
            rate = (shard["episodes"] / shard["elapsed_s"]) if shard["elapsed_s"] and shard["episodes"] else None
            shrink = (shard["successes"] / shard["episodes"]) if shard["episodes"] else None
            rows.append([
                shard["shard"],
                "%d/%s" % (shard["episodes"], shard["planned"] if shard["planned"] is not None else "?"),
                str(shard["successes"]),
                "n/a" if shrink is None else "%.1f%%" % (100 * shrink),
                "n/a" if rate is None else "%.2f ep/s" % rate,
                fmt_duration(shard["elapsed_s"]),
            ])
        for line in render(["分片", "episodes", "成功", "成功率", "速率", "耗时"], rows,
                           aligns=["<", ">", ">", ">", ">", ">"]):
            print(line)

    print("")
    print("总计: %d/%d episodes, %d successes, 实时成功率 %s, 速率 %s, 粗略 ETA %s"
          % (total_ep, total_planned or 0, total_succ,
             "n/a" if not total_ep else "%.2f%%" % (100.0 * total_succ / total_ep),
             "n/a" if not total_rate else "%.2f ep/s" % total_rate,
             fmt_duration(total_eta)))
    print("提醒: 分片按任务切，先跑完的任务有偏；实时进度只用于估 ETA，不能当结论。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
