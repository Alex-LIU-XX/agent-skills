#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""estimate_eta.py — 从训练日志估算剩余训练时间（gpu-status skill）

解析判据全在 trainlog.py（与 gpu_status.py 共用一份），本文件只负责「找日志 + 渲染固定模板」。

**输出模板由本脚本规定**（段名/段序不要改）：
  结论 → 1) 进度 → 2) 数据来源
没数据写「(无: 原因)」；缺总步数/步时就写「无法估算」，不编数。
「数据来源」段说明每个数是从哪来的（命令行 / 日志 / 配置 / 文件名），估错了能定位。

用法:
  python3 estimate_eta.py <日志文件> [--max-steps N] [--step-time SEC]
  python3 estimate_eta.py --auto <目录|训练进程 pid> [--max-steps N]
  python3 estimate_eta.py <日志文件> --json          # 结构化输出（schema_version=1）
  python3 estimate_eta.py --template                 # 打印空模板骨架
  python3 estimate_eta.py --selftest                 # 自检（不读写真实日志）
退出码: 0 正常; 1 找不到日志或解析不出步数; 2 参数错误。
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import trainlog  # noqa: E402

TEMPLATE_VERSION = 1
SECTION_ORDER = ("结论", "1) 进度", "2) 数据来源")
NO_DATA = "(无: %s)"


# --------------------------------------------------------------------------- #
# 渲染：固定模板
# --------------------------------------------------------------------------- #
def _section(lines, title):
    """模板里唯一的加段入口：段名与顺序只由 SECTION_ORDER 决定。"""
    lines.append("")
    lines.append("=== %s ===" % title)


def _fmt_num(value, digits=5):
    if value is None:
        return "-"
    if value == 0:
        return "0"
    if abs(value) >= 1e-3:
        return ("%%.%df" % digits) % value
    return "%.2e" % value


def _eta_at(info):
    if info.get("eta_s") is None:
        return "-"
    return time.strftime("%H:%M:%S", time.localtime(time.time() + info["eta_s"]))


def _fmt_eta(info):
    if info.get("eta_s") is None:
        return "无法估算（缺总步数或每步耗时，用 --max-steps/--step-time 补）"
    return "%s (约 %.2fh)" % (trainlog.format_duration(info["eta_s"]),
                             info["eta_s"] / 3600.0)


def _eta_source_label(source):
    labels = {"steps": "当前步/总步/每步耗时", "tqdm": "tqdm 进度条兜底"}
    return labels.get(source, "无法估算")


def _conclusion(info):
    step = "?"
    if info.get("cur_step") is not None:
        step = "%s/%s" % (info["cur_step"], info.get("max_steps") or "?")
    if info.get("pct") is not None:
        step += " (%.1f%%)" % info["pct"]
    parts = [
        "任务: %s" % (info.get("job_id") or "?"),
        "进度: %s" % step,
        "剩余: %s" % ("无法估算" if info.get("eta_s") is None
                    else trainlog.format_duration(info["eta_s"])),
        "预计结束: %s" % _eta_at(info),
    ]
    return " | ".join(parts)


def _progress_lines(info, path):
    lines = ["日志: %s" % (path or NO_DATA % "未指定日志")]
    lines.append("当前步: %s" % (info["cur_step"] if info.get("cur_step") is not None else "?"))
    lines.append("总步数: %s" % (info["max_steps"] if info.get("max_steps") else "?"))
    lines.append("每步耗时: %s" % ("%.3fs" % info["step_time_s"]
                                  if info.get("step_time_s") else "未知"))
    lines.append("速度: %s" % ("%.2f steps/min" % info["rate_spm"]
                              if info.get("rate_spm") else "未知"))
    lines.append("进度: %s" % ("%.1f%%" % info["pct"] if info.get("pct") is not None else "?"))
    lines.append("剩余时间: %s" % _fmt_eta(info))
    lines.append("预计结束: %s" % _eta_at(info))
    return lines


def _source_lines(info, path=None):
    age = info.get("log_age_s")
    lines = [
        "总步数来源: %s" % trainlog.source_label(info.get("max_steps_source")),
        "步时来源: %s" % trainlog.source_label(info.get("step_time_source")),
        "ETA 来源: %s" % _eta_source_label(info.get("eta_source")),
        "日志更新: %s" % ("%s 前" % trainlog.format_duration_short(age)
                         if age is not None else "未知"),
    ]
    summary = info.get("summary")
    if summary:
        lines.append("summary: %s (val_loss=%s)"
                     % (summary.get("path") or "?", _fmt_num(summary.get("val_loss"))))
    else:
        reason = "日志目录里没有 summary.jsonl" if path else "未指定日志"
        lines.append("summary: %s" % (NO_DATA % reason))
    return lines


def render(info, path=None):
    """按 SECTION_ORDER 渲染固定模板：段不增删、顺序不变、空数据写「(无: 原因)」。"""
    lines = ["训练进度与 ETA · estimate_eta · 模板 v%d" % TEMPLATE_VERSION]
    _section(lines, "结论")
    lines.append(_conclusion(info))
    _section(lines, "1) 进度")
    lines.extend(_progress_lines(info, path))
    _section(lines, "2) 数据来源")
    lines.extend(_source_lines(info, path))
    return "\n".join(lines)


def empty_info():
    """空进度：--template 与 selftest 用，保证「没数据时模板也不缺段」。"""
    return {
        "job_id": None, "cur_step": None, "max_steps": None,
        "max_steps_source": None, "step_time_s": None, "step_time_source": None,
        "rate_spm": None, "eta_s": None, "eta_source": None, "pct": None,
        "log_age_s": None, "summary": None,
    }


# --------------------------------------------------------------------------- #
# 自检（--selftest）：不碰真实日志、不写文件
# --------------------------------------------------------------------------- #
SELFTEST_LOG = (
    "[2026-12-14 10:00:00] INFO | >> Step 1790 | action_dit_loss=0.0041 grad_norm=0.17 "
    "timing/data=0.0004 timing/model=2.29\n"
    "[2026-12-14 10:00:02] INFO | >> Step 1800 | action_dit_loss=0.0039 grad_norm=0.18 "
    "timing/data=0.0005 timing/model=2.29\n"
    "1800/2000 [00:33:00<07:38,  2.29s/it]\n"
)
SELFTEST_TQDM_LOG = (
    "12/14 [10:00:00] INFO | >> Step 18751\n"
    "18751/20000 [11:37:19<47:57,  2.30s/it]\n"
)


def _section_names(text):
    """抽出模板里的段名（selftest 用它校验段名与段序）。"""
    return [line[4:-4] for line in text.splitlines()
            if line.startswith("=== ") and line.endswith(" ===")]


def selftest():
    failures = []

    def check(name, condition, detail=""):
        if not condition:
            failures.append("%s%s" % (name, (" << %s" % detail) if detail != "" else ""))

    info = trainlog.parse_log_text(SELFTEST_LOG, max_steps=2000)
    info.update({"job_id": "demo_run", "log_age_s": 3.0, "summary": None})
    check("解析:当前步", info["cur_step"] == 1800, info["cur_step"])
    check("解析:总步数", info["max_steps"] == 2000, info["max_steps"])
    check("解析:步时", info["step_time_s"] == 2.29, info["step_time_s"])
    check("解析:ETA", info["eta_s"] == 458.0, info["eta_s"])
    check("解析:来源(参数)", info["max_steps_source"] == "cli", info["max_steps_source"])
    check("解析:来源(timing/model)", info["step_time_source"] == "timing/model",
          info["step_time_source"])

    text = render(info, "demo.log")
    check("模板:段名与段序", _section_names(text) == list(SECTION_ORDER), _section_names(text))
    check("模板:结论行", "任务: demo_run | 进度: 1800/2000 (90.0%) | 剩余: 00:07:38" in text)
    check("模板:进度明细", "每步耗时: 2.290s" in text and "总步数: 2000" in text)
    check("模板:来源明细", "总步数来源: 命令行参数" in text and "日志更新: <1m 前" in text)
    check("模板:无 summary", "(无: 日志目录里没有 summary.jsonl)" in text)

    info["summary"] = {"path": "summary.jsonl", "val_loss": 0.001}
    check("模板:summary", "val_loss=0.001" in render(info, "demo.log"))

    tqdm_info = trainlog.parse_log_text(SELFTEST_TQDM_LOG)
    tqdm_info.update({"job_id": "tqdm_run", "log_age_s": None, "summary": None})
    tqdm_text = render(tqdm_info, "tqdm.log")
    check("模板:tqdm 兜底", "ETA 来源: tqdm 进度条兜底" in tqdm_text)
    check("模板:tqdm 剩余", "剩余: 00:47:57" in tqdm_text, tqdm_text)

    empty = render(empty_info(), None)
    check("模板:空快照段数", _section_names(empty) == list(SECTION_ORDER), _section_names(empty))
    check("模板:空快照无法估算", "无法估算" in empty and "(无: 未指定日志)" in empty)

    check("文件名兜底", trainlog._steps_from_filename("/x/run_20k.log", 100) == 20000,
          trainlog._steps_from_filename("/x/run_20k.log", 100))

    roundtrip = json.loads(json.dumps(info))
    check("JSON 往返", render(roundtrip, "demo.log") == render(info, "demo.log"))

    if failures:
        print("selftest FAILED (%d 项):" % len(failures))
        for item in failures:
            print("  - %s" % item)
        return 1
    print("selftest OK: 日志解析/来源 + 模板 3 段/段序 + 空数据 + JSON 往返 全部通过")
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser():
    parser = argparse.ArgumentParser(
        description="从训练日志估算剩余训练时间（固定 3 段模板）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="固定模板: 结论 / 1) 进度 / 2) 数据来源；没数据写「(无: 原因)」\n"
               "--template 可看空骨架，--json 给脚本/agent 消费",
    )
    parser.add_argument("target", nargs="?", help="日志文件路径；配合 --auto 时可以是目录或训练进程 pid")
    parser.add_argument("--auto", action="store_true", help="自动发现日志(目录/pid)")
    parser.add_argument("--max-steps", type=int, help="总步数(日志里没有时补)")
    parser.add_argument("--step-time", type=float, help="每步耗时秒(日志里没有时补)")
    parser.add_argument("--log-age-hours", type=float, default=24.0,
                        help="--auto 时只认这么多小时内更新过的日志(默认 24)")
    parser.add_argument("--template", action="store_true", help="打印空模板骨架后退出")
    parser.add_argument("--selftest", action="store_true", help="跑内置自检(不读写真实日志)")
    parser.add_argument("--json", action="store_true", help="输出 JSON(schema_version=1)")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.selftest:
        return selftest()

    if args.template:
        print(render(empty_info(), None))
        print("\n(--template: 空骨架；真实查询: estimate_eta.py <日志> --max-steps N)")
        return 0

    if not args.target:
        parser.error("需要日志文件或 --auto 目标，或用 --template / --selftest")

    path = trainlog.discover_log(args.target, age_h=args.log_age_hours) if args.auto else args.target
    if not path or not os.path.isfile(path):
        print("ERROR: 找不到日志: %s" % args.target, file=sys.stderr)
        return 1

    try:
        info = trainlog.parse_log_file(path, max_steps=args.max_steps, step_time=args.step_time)
    except OSError as exc:
        print("ERROR: 读不了日志 %s: %s" % (path, exc), file=sys.stderr)
        return 1

    if info["cur_step"] is None:
        print("ERROR: 日志里没找到 Step/iter 计数: %s" % path, file=sys.stderr)
        return 1

    info["job_id"] = trainlog.job_id_from_log(path)
    info["summary"] = None
    summary_path = trainlog.find_summary(path)
    if summary_path:
        info["summary"] = {"path": summary_path}
        info["summary"].update(trainlog.read_summary(summary_path))

    if args.json:
        info["schema_version"] = 1
        info["template_version"] = TEMPLATE_VERSION
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    print(render(info, path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
