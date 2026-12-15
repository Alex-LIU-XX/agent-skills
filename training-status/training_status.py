#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""training_status.py — 临时记录/查询对话中启动的模型训练状态（固定模板）。

两个核心功能：
  1) record/update/finish：把训练名称、启动时间、执行命令、GPU 数量、计划时长、
     训练规划、排队情况写入固定模板 Markdown，并同步到公共目录；
  2) show：按固定看板模板回答「现在在训练什么 / 还要多久 / 几张卡 / 有没有排队 /
     最近一次训练是什么」。

文档位置：
  - 本地：<repo>/docs/local/training-status/<name>_<YYYY-MM-DD_HHMMSS>.md（默认）
  - 公共：--public-dir / TRAINING_STATUS_PUBLIC_DIR / docs/local/.../config.env /
          <docs/storage.md 的 root>/training-status（见 SKILL.md）
训练结束后自动清理：finish 默认把记录标记为终态、写入结束时间与时长到看板，
并删除本地/公共的临时训练文档；--keep 或 --retention-hours N 可保留一段时间。

用法:
  python3 training_status.py record --name NAME --command CMD --gpus 8 \
      --planned-duration 3h --objective "..." --plan "..." [选项]
  python3 training_status.py update --name NAME --progress "..." --notes "..."
  python3 training_status.py finish --name NAME [--status completed|failed|stopped]
  python3 training_status.py show [--json]
  python3 training_status.py prune [--force]
  python3 training_status.py --template | --demo | --selftest

退出码：0 成功；1 运行失败；2 参数/数据错误。
只依赖 Python 标准库。
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

SCHEMA_VERSION = 1
TEMPLATE_VERSION = 1
SCRIPT_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = SCRIPT_DIR / "templates"
DOC_TEMPLATE = TEMPLATE_DIR / "training-status.md"
BOARD_TEMPLATE = TEMPLATE_DIR / "training-board.md"
LAST_COMPLETED_NAME = ".last_completed.json"

ACTIVE_STATUSES = ("running", "queued")
TERMINAL_STATUSES = ("completed", "failed", "stopped")
ALL_STATUSES = ACTIVE_STATUSES + TERMINAL_STATUSES
STATUS_LABELS = {
    "running": "训练中",
    "queued": "排队中",
    "completed": "已完成",
    "failed": "失败",
    "stopped": "已停止",
}

# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def now_local() -> datetime:
    return datetime.now().astimezone().replace(microsecond=0)


def parse_dt(value, label="时间"):
    """解析 ISO / 'YYYY-MM-DD HH:MM:SS' / 'now'；naive 时间按本机时区。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        s = str(value).strip()
        if not s:
            return None
        if s.lower() == "now":
            return now_local()
        s = s.replace("/", "-")
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d_%H%M%S", "%Y-%m-%d %H:%M"):
            try:
                dt = datetime.strptime(s, fmt)
                break
            except ValueError:
                pass
        if dt is None:
            try:
                dt = datetime.fromisoformat(s)
            except ValueError as exc:
                raise ValueError(f"{label}格式无法识别: {value!r}") from exc
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.replace(microsecond=0)


def fmt_dt(value) -> str:
    dt = parse_dt(value) if value else None
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else "(未填写)"


def parse_duration_s(value, label="时长"):
    """解析 3h / 2h30m / 180m / 1.5h；纯数字按分钟。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        if value < 0:
            raise ValueError(f"{label}不能为负数: {value}")
        return int(round(float(value) * 60))
    s = str(value).strip().lower()
    if not s:
        return None
    s = re.sub(r"\s+", "", s)
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return int(round(float(s) * 60))
    parts = re.findall(r"(\d+(?:\.\d+)?)([smhd])", s)
    if not parts or "".join(a + b for a, b in parts) != s:
        raise ValueError(f"{label}格式无法识别: {value!r}（示例: 3h / 2h30m / 180m）")
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    total = sum(float(n) * mult[u] for n, u in parts)
    return int(round(total))


def fmt_duration(seconds) -> str:
    if seconds is None:
        return "(未填写)"
    sec = int(round(seconds))
    sign = "-" if sec < 0 else ""
    sec = abs(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{sign}{h}h {m:02d}m"
    if m:
        return f"{sign}{m}m {s:02d}s" if s else f"{sign}{m}m"
    return f"{sign}{s}s"


def safe_slug(name: str) -> str:
    s = str(name).strip().replace(" ", "_")
    s = re.sub(r"[^\w.\-]+", "_", s, flags=re.UNICODE)
    s = s.strip("._-") or "training"
    return s[:80]


def filename_for(rec: dict) -> str:
    start = parse_dt(rec.get("start_time")) or now_local()
    ts = start.astimezone().strftime("%Y-%m-%d_%H%M%S")
    return f"{safe_slug(rec.get('training_name', 'training'))}_{ts}.md"


def md_cell(value) -> str:
    s = "" if value is None else str(value)
    s = s.replace("\n", "<br>").replace("|", "\\|")
    return s.strip() or "—"


def one_line(value, limit=160) -> str:
    s = " ".join(str(value or "").split())
    if len(s) > limit:
        return s[: limit - 1] + "…"
    return s


def yaml_scalar(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def yaml_block(value) -> str:
    text = "" if value is None else str(value)
    lines = text.splitlines()
    if not lines:
        return "  "
    return "\n".join("  " + line for line in lines)


def _parse_scalar(raw: str):
    raw = raw.strip()
    if raw in ("null", "~", ""):
        return None if raw != "" else ""
    if raw.startswith('"') or raw.startswith("["):
        try:
            return json.loads(raw)
        except Exception:
            return raw
    if raw.startswith("'") and raw.endswith("'") and len(raw) >= 2:
        return raw[1:-1].replace("''", "'")
    if raw in ("true", "false"):
        return raw == "true"
    try:
        return int(raw)
    except ValueError:
        return raw


def parse_front_matter(text: str):
    """解析本脚本生成的 front matter（支持 | 多行块与 JSON 风格字符串）。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return None
    data = {}
    i = 1
    key_re = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):(?:\s*(.*))?$")
    while i < end:
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        m = key_re.match(line)
        if not m:
            i += 1
            continue
        key, raw = m.group(1), (m.group(2) or "").strip()
        if raw in ("|", "|-", "|+", ">", ">-", ">+"):
            block = []
            i += 1
            while i < end:
                nxt = lines[i]
                if nxt.startswith("  "):
                    block.append(nxt[2:])
                elif nxt.startswith("\t"):
                    block.append(nxt[1:])
                elif nxt.strip() == "":
                    block.append("")
                else:
                    break
                i += 1
            joined = "\n".join(block) if raw.startswith("|") else " ".join(x.strip() for x in block)
            data[key] = joined.rstrip("\n")
            continue
        data[key] = _parse_scalar(raw)
        i += 1
    return data


def _parse_bool(value, default=False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def normalize_record(fm: dict) -> dict:
    rec = {
        "record_type": "training-status",
        "training_name": str(fm.get("training_name") or fm.get("name") or ""),
        "status": str(fm.get("status") or "running"),
        "start_time": fm.get("start_time"),
        "end_time": fm.get("end_time"),
        "planned_duration_s": fm.get("planned_duration_s"),
        "gpus": fm.get("gpus"),
        "gpu_type": str(fm.get("gpu_type") or ""),
        "owner": str(fm.get("owner") or ""),
        "platform": str(fm.get("platform") or ""),
        "objective": str(fm.get("objective") or ""),
        "command": str(fm.get("command") or ""),
        "plan": str(fm.get("plan") or ""),
        "queue_note": str(fm.get("queue_note") or ""),
        "progress": str(fm.get("progress") or ""),
        "log_path": str(fm.get("log_path") or ""),
        "notes": str(fm.get("notes") or ""),
        "keep": _parse_bool(fm.get("keep"), False),
        "retain_until": fm.get("retain_until"),
        "created_at": fm.get("created_at"),
        "updated_at": fm.get("updated_at"),
    }
    if rec["planned_duration_s"] is not None:
        try:
            rec["planned_duration_s"] = int(rec["planned_duration_s"])
        except (TypeError, ValueError):
            rec["planned_duration_s"] = None
    if rec["gpus"] is not None:
        try:
            rec["gpus"] = int(rec["gpus"])
        except (TypeError, ValueError):
            rec["gpus"] = None
    return rec


def record_to_front_matter(rec: dict) -> str:
    return "\n".join(
        [
            "---",
            "record_type: training-status",
            f"training_name: {yaml_scalar(rec.get('training_name'))}",
            f"status: {yaml_scalar(rec.get('status'))}",
            f"start_time: {yaml_scalar(rec.get('start_time'))}",
            f"end_time: {yaml_scalar(rec.get('end_time'))}",
            f"planned_duration_s: {yaml_scalar(rec.get('planned_duration_s'))}",
            f"gpus: {yaml_scalar(rec.get('gpus'))}",
            f"gpu_type: {yaml_scalar(rec.get('gpu_type'))}",
            f"owner: {yaml_scalar(rec.get('owner'))}",
            f"platform: {yaml_scalar(rec.get('platform'))}",
            f"objective: {yaml_scalar(rec.get('objective'))}",
            "command: |",
            yaml_block(rec.get("command")),
            "plan: |",
            yaml_block(rec.get("plan")),
            f"queue_note: {yaml_scalar(rec.get('queue_note'))}",
            f"progress: {yaml_scalar(rec.get('progress'))}",
            f"log_path: {yaml_scalar(rec.get('log_path'))}",
            f"notes: {yaml_scalar(rec.get('notes'))}",
            f"keep: {yaml_scalar(bool(rec.get('keep')))}",
            f"retain_until: {yaml_scalar(rec.get('retain_until'))}",
            f"created_at: {yaml_scalar(rec.get('created_at'))}",
            f"updated_at: {yaml_scalar(rec.get('updated_at'))}",
            "---",
        ]
    )


# --------------------------------------------------------------------------- #
# 时间/进度展示
# --------------------------------------------------------------------------- #
def actual_duration_s(rec: dict, now: datetime):
    start = parse_dt(rec.get("start_time")) if rec.get("start_time") else None
    if not start:
        return None
    end = parse_dt(rec.get("end_time")) if rec.get("end_time") else None
    if end:
        return (end - start).total_seconds()
    if rec.get("status") in ACTIVE_STATUSES:
        return (now - start).total_seconds()
    return None


def planned_duration_s(rec: dict):
    val = rec.get("planned_duration_s")
    if isinstance(val, int) and val > 0:
        return val
    return None


def eta_short(rec: dict, now: datetime) -> str:
    status = rec.get("status")
    if status == "queued":
        return "排队中，待启动"
    if status in TERMINAL_STATUSES:
        return "已结束"
    start = parse_dt(rec.get("start_time")) if rec.get("start_time") else None
    planned = planned_duration_s(rec)
    if not start or not planned:
        return "未知（未填写计划时长）"
    end_plan = start + timedelta(seconds=planned)
    remaining = (end_plan - now).total_seconds()
    if remaining >= 0:
        return f"剩余 {fmt_duration(remaining)}（预计 {end_plan.strftime('%m-%d %H:%M')}）"
    return f"已超过计划 {fmt_duration(-remaining)}（原预计 {end_plan.strftime('%m-%d %H:%M')}）"


def duration_display(rec: dict, now: datetime) -> str:
    status = rec.get("status")
    dur = actual_duration_s(rec, now)
    if status in TERMINAL_STATUSES:
        if dur is None:
            return "已结束（缺少启动/结束时间）"
        return f"{fmt_duration(dur)}（已结束）"
    if status == "queued":
        return f"排队中（已等待 {fmt_duration(dur)}）" if dur is not None else "排队中"
    if dur is not None:
        return f"已运行 {fmt_duration(dur)}"
    return "(未填写)"


def gpu_display(rec: dict) -> str:
    gpus = rec.get("gpus")
    gpu_type = str(rec.get("gpu_type") or "").strip()
    if gpus is None and not gpu_type:
        return "(未填写)"
    count = f"{gpus} 张" if gpus is not None else "GPU 数量未填写"
    return f"{count} {gpu_type}".strip()


def active_sort_key(rec: dict):
    rank = 0 if rec.get("status") == "running" else 1
    try:
        start = parse_dt(rec.get("start_time")).timestamp()
    except Exception:
        start = 0.0
    return (rank, start, str(rec.get("training_name") or ""))


def queue_summary(active, current=None) -> tuple[str, str]:
    n_run = sum(1 for r in active if r.get("status") == "running")
    n_q = sum(1 for r in active if r.get("status") == "queued")
    if not active:
        return "(无: 当前没有进行中或排队中的任务)", ""
    if len(active) == 1:
        if active[0].get("status") == "queued":
            return "否（当前仅此 1 个任务，正在排队）", ""
        return "否（当前仅此 1 个任务在训练）", ""
    cur_label = ""
    if current is not None:
        cur_label = f"；本任务状态：{STATUS_LABELS.get(current.get('status'), current.get('status'))}"
    return f"是（并行运行 {n_run} 个，排队 {n_q} 个，共 {len(active)} 个）{cur_label}", ""


# --------------------------------------------------------------------------- #
# 模板渲染
# --------------------------------------------------------------------------- #
def render_template(template_path: Path, mapping: dict) -> str:
    raw = template_path.read_text(encoding="utf-8")
    for key, value in mapping.items():
        raw = raw.replace("{{" + key + "}}", "" if value is None else str(value))
    leftovers = sorted(set(re.findall(r"\{\{[^{}]+\}\}", raw)))
    if leftovers:
        raise RuntimeError(f"模板 {template_path.name} 存在未填充占位符: {leftovers}")
    return raw


def build_record_doc(rec: dict, all_records: list[dict], now: datetime) -> str:
    active = sorted([r for r in all_records if r.get("status") in ACTIVE_STATUSES], key=active_sort_key)
    rows = []
    for r in active:
        marker = "（当前）" if r is rec else ""
        rows.append(
            "| {name}{marker} | {status} | {gpu} | {start} | {eta} |".format(
                name=md_cell(r.get("training_name")),
                marker=marker,
                status=md_cell(STATUS_LABELS.get(r.get("status"), r.get("status"))),
                gpu=md_cell(gpu_display(r)),
                start=md_cell(fmt_dt(r.get("start_time"))),
                eta=md_cell(eta_short(r, now)),
            )
        )
    if not rows:
        rows.append("| (无: 暂无进行中或排队中的任务) | — | — | — | — |")
    qsummary, _ = queue_summary(active, current=rec)
    qnote = str(rec.get("queue_note") or "").strip() or "(未填写)"
    body = render_template(
        DOC_TEMPLATE,
        {
            "training_name": rec.get("training_name", ""),
            "status_label": STATUS_LABELS.get(rec.get("status"), rec.get("status")),
            "start_time_display": fmt_dt(rec.get("start_time")),
            "end_time_display": fmt_dt(rec.get("end_time")) if rec.get("end_time") else "(未结束)",
            "duration_display": duration_display(rec, now),
            "planned_display": (
                f"约 {fmt_duration(planned_duration_s(rec))}"
                if planned_duration_s(rec)
                else "(未填写)"
            ),
            "eta_display": eta_short(rec, now),
            "gpu_display": gpu_display(rec),
            "owner_display": str(rec.get("owner") or "").strip() or "(未填写)",
            "platform_display": str(rec.get("platform") or "").strip() or "(未填写)",
            "objective_display": str(rec.get("objective") or "").strip() or "(未填写)",
            "progress_display": str(rec.get("progress") or "").strip() or "(未填写)",
            "command": str(rec.get("command") or "").strip() or "(未填写)",
            "plan": str(rec.get("plan") or "").strip() or "(未填写)",
            "queue_rows": "\n".join(rows),
            "queue_summary": qsummary,
            "queue_note_display": qnote,
            "log_path_display": str(rec.get("log_path") or "").strip() or "(未填写)",
            "notes_display": str(rec.get("notes") or "").strip() or "(未填写)",
            "updated_at_display": fmt_dt(now),
            "training_name_yaml": yaml_scalar(rec.get("training_name")),
            "status_yaml": yaml_scalar(rec.get("status")),
            "start_time_yaml": yaml_scalar(rec.get("start_time")),
            "end_time_yaml": yaml_scalar(rec.get("end_time")),
            "planned_duration_s_yaml": yaml_scalar(rec.get("planned_duration_s")),
            "gpus_yaml": yaml_scalar(rec.get("gpus")),
            "gpu_type_yaml": yaml_scalar(rec.get("gpu_type")),
            "owner_yaml": yaml_scalar(rec.get("owner")),
            "platform_yaml": yaml_scalar(rec.get("platform")),
            "objective_yaml": yaml_scalar(rec.get("objective")),
            "command_yaml_block": yaml_block(rec.get("command")),
            "plan_yaml_block": yaml_block(rec.get("plan")),
            "queue_note_yaml": yaml_scalar(rec.get("queue_note")),
            "progress_yaml": yaml_scalar(rec.get("progress")),
            "log_path_yaml": yaml_scalar(rec.get("log_path")),
            "notes_yaml": yaml_scalar(rec.get("notes")),
            "keep_yaml": yaml_scalar(bool(rec.get("keep"))),
            "created_at_yaml": yaml_scalar(rec.get("created_at")),
            "updated_at_yaml": yaml_scalar(rec.get("updated_at")),
        },
    )
    # 用脚本生成的 front matter 覆盖模板里的 front matter，保证可机器解析。
    if body.startswith("---\n"):
        closing = body.find("\n---\n", 4)
        if closing != -1:
            body = record_to_front_matter(rec) + "\n" + body[closing + 5 :]
    return body if body.endswith("\n") else body + "\n"


def build_board(local_dir: Path, public_dir: Path | None, records: list[dict], last_completed, now: datetime) -> str:
    active = sorted([r for r in records if r.get("status") in ACTIVE_STATUSES], key=active_sort_key)
    if active:
        training = "；".join(
            f"{r.get('training_name')}（{STATUS_LABELS.get(r.get('status'), r.get('status'))}）"
            for r in active
        )
        objective = "；".join(
            f"{r.get('training_name')}: {one_line(r.get('objective') or '(未填写)', 80)}" for r in active
        )
        plans = "；".join(
            f"{r.get('training_name')}: {one_line(r.get('plan') or '(未填写)', 100)}" for r in active
        )
        gpu_items = []
        total_gpus = 0
        for r in active:
            gpu_items.append(f"{r.get('training_name')} {gpu_display(r)}")
            if isinstance(r.get("gpus"), int):
                total_gpus += r["gpus"]
        gpu = ("合计 %d 张（%s）" % (total_gpus, "；".join(gpu_items))) if total_gpus else "；".join(gpu_items)
        n_run = sum(1 for r in active if r.get("status") == "running")
        n_q = sum(1 for r in active if r.get("status") == "queued")
        queued_names = [str(r.get("training_name")) for r in active if r.get("status") == "queued"]
        if n_q:
            queue = f"并行运行 {n_run} 个，排队 {n_q} 个（{'、'.join(queued_names)}）"
        else:
            queue = f"并行运行 {n_run} 个，无任务排队"
    else:
        training = "(无: 当前没有进行中或排队中的训练)"
        objective = "(无: 当前没有进行中或排队中的训练)"
        plans = "(无: 当前没有进行中或排队中的训练)"
        gpu = "(无: 当前没有进行中或排队中的训练)"
        queue = "(无: 当前没有进行中或排队中的任务)"

    if last_completed:
        last = "{name} | {status} | {start} → {end} | 时长 {dur} | {gpu}".format(
            name=last_completed.get("training_name", "?"),
            status=STATUS_LABELS.get(last_completed.get("status"), last_completed.get("status")),
            start=fmt_dt(last_completed.get("start_time")),
            end=fmt_dt(last_completed.get("end_time")),
            dur=fmt_duration(actual_duration_s(last_completed, now)),
            gpu=gpu_display(last_completed),
        )
        last_rows = "| {name} | {status} | {start} | {end} | {dur} | {gpu} | {result} |".format(
            name=md_cell(last_completed.get("training_name")),
            status=md_cell(STATUS_LABELS.get(last_completed.get("status"), last_completed.get("status"))),
            start=md_cell(fmt_dt(last_completed.get("start_time"))),
            end=md_cell(fmt_dt(last_completed.get("end_time"))),
            dur=md_cell(fmt_duration(actual_duration_s(last_completed, now))),
            gpu=md_cell(gpu_display(last_completed)),
            result=md_cell(last_completed.get("objective") or last_completed.get("notes") or "—"),
        )
    else:
        last = "(无: 暂无已结束的训练)"
        last_rows = "| (无: 暂无已结束的训练) | — | — | — | — | — | — |"

    active_rows = []
    for r in active:
        fname = Path(r.get("_path", "")).name
        detail = f"[查看]({fname})" if fname and Path(r.get("_path", "")).is_file() else "—"
        active_rows.append(
            "| {name} | {status} | {gpu} | {start} | {elapsed} | {eta} | {detail} |".format(
                name=md_cell(r.get("training_name")),
                status=md_cell(STATUS_LABELS.get(r.get("status"), r.get("status"))),
                gpu=md_cell(gpu_display(r)),
                start=md_cell(fmt_dt(r.get("start_time"))),
                elapsed=md_cell(duration_display(r, now)),
                eta=md_cell(eta_short(r, now)),
                detail=detail,
            )
        )
    if not active_rows:
        active_rows.append("| (无: 当前没有进行中或排队中的训练) | — | — | — | — | — | — |")

    return render_template(
        BOARD_TEMPLATE,
        {
            "updated_at": fmt_dt(now),
            "conclusion_training": training,
            "conclusion_objective": objective,
            "conclusion_plan": plans,
            "conclusion_gpu": gpu,
            "conclusion_queue": queue,
            "conclusion_last": last,
            "active_rows": "\n".join(active_rows),
            "last_rows": last_rows,
            "local_dir": str(local_dir),
            "public_dir": str(public_dir) if public_dir else "(未配置，仅写本地)",
        },
    )


# --------------------------------------------------------------------------- #
# 目录解析与文件读写
# --------------------------------------------------------------------------- #
def find_repo_root() -> Path:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        if out:
            return Path(out)
    except Exception:
        pass
    return Path.cwd()


def parse_storage_root(storage_doc: Path):
    try:
        lines = storage_doc.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    in_block = False
    for line in lines:
        stripped = line.strip()
        if stripped == "```storage-config":
            in_block = True
            continue
        if in_block and stripped == "```":
            in_block = False
            continue
        if in_block and "=" in stripped and not stripped.startswith("#"):
            key, value = stripped.split("=", 1)
            if key.strip() == "root":
                value = value.strip()
                if value and "<" not in value and ">" not in value:
                    return value
    return None


def parse_env_file(path: Path):
    cfg = {}
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            cfg[key] = value
    except OSError:
        return {}
    return cfg


def resolve_dirs(args):
    docs_dir = Path(args.docs_dir).expanduser() if getattr(args, "docs_dir", None) else (
        find_repo_root() / "docs" / "local" / "training-status"
    )
    no_public = bool(getattr(args, "no_public", False))
    explicit = getattr(args, "public_dir", None)
    if no_public and explicit:
        raise ValueError("--public-dir 与 --no-public 不能同时使用")
    if no_public:
        return docs_dir.resolve(), None
    if explicit:
        return docs_dir.resolve(), Path(explicit).expanduser().resolve()
    env = os.environ.get("TRAINING_STATUS_PUBLIC_DIR")
    if env:
        return docs_dir.resolve(), Path(env).expanduser().resolve()
    cfg = parse_env_file(docs_dir / "config.env")
    if cfg.get("TRAINING_STATUS_PUBLIC_DIR"):
        return docs_dir.resolve(), Path(cfg["TRAINING_STATUS_PUBLIC_DIR"]).expanduser().resolve()
    storage = find_repo_root() / "docs" / "storage.md"
    root = parse_storage_root(storage)
    if root:
        return docs_dir.resolve(), (Path(root) / "training-status").resolve()
    return docs_dir.resolve(), None


def resolve_retention_hours(args) -> float:
    value = getattr(args, "retention_hours", None)
    if value is None:
        value = os.environ.get("TRAINING_STATUS_RETENTION_HOURS", "0")
    try:
        hours = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"retention-hours 必须是数字: {value!r}") from exc
    if hours < 0:
        raise ValueError("retention-hours 不能为负数")
    return hours


def load_records(docs_dir: Path) -> list[dict]:
    records = []
    if not docs_dir.is_dir():
        return records
    for p in sorted(docs_dir.glob("*.md")):
        if p.name == "README.md":
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:
            continue
        fm = parse_front_matter(text)
        if not fm or fm.get("record_type") != "training-status":
            continue
        rec = normalize_record(fm)
        rec["_path"] = p
        records.append(rec)
    records.sort(key=active_sort_key)
    return records


def write_local(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


_PUBLIC_WARNED = set()


def _warn_public(path: Path, exc: Exception):
    key = str(path)
    if key not in _PUBLIC_WARNED:
        _PUBLIC_WARNED.add(key)
        print(f"WARN: 公共目录写入失败，已跳过（本地记录不受影响）: {path} ({exc})", file=sys.stderr)


def write_public(public_dir: Path | None, name: str, text: str):
    if public_dir is None:
        return False
    target = public_dir / name
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return True
    except OSError as exc:
        _warn_public(target, exc)
        return False


def remove_public(public_dir: Path | None, name: str):
    if public_dir is None:
        return
    target = public_dir / name
    try:
        if target.exists():
            target.unlink()
    except OSError as exc:
        _warn_public(target, exc)


def print_public_status(public_dir: Path | None, filename: str):
    if public_dir is None:
        return
    target = public_dir / filename
    if target.is_file():
        print(f"PUBLIC: {target}")
    else:
        print(f"PUBLIC (skipped): {target}")


def load_last_completed(docs_dir: Path, public_dir: Path | None):
    for d in (docs_dir, public_dir):
        if not d:
            continue
        p = d / LAST_COMPLETED_NAME
        try:
            if p.is_file():
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("training_name"):
                    return data
        except Exception:
            pass
    return None


def save_last_completed(rec: dict, docs_dir: Path, public_dir: Path | None):
    data = {k: v for k, v in rec.items() if not k.startswith("_")}
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    try:
        docs_dir.mkdir(parents=True, exist_ok=True)
        (docs_dir / LAST_COMPLETED_NAME).write_text(text, encoding="utf-8")
    except OSError as exc:
        print(f"WARN: 写入 last_completed 失败: {exc}", file=sys.stderr)
    if public_dir is not None:
        try:
            public_dir.mkdir(parents=True, exist_ok=True)
            (public_dir / LAST_COMPLETED_NAME).write_text(text, encoding="utf-8")
        except OSError as exc:
            _warn_public(public_dir / LAST_COMPLETED_NAME, exc)


def sync_all(records: list[dict], docs_dir: Path, public_dir: Path | None, now: datetime):
    """重写所有记录（让排队表/ETA 保持一致）、看板与公共副本。"""
    docs_dir.mkdir(parents=True, exist_ok=True)
    last_completed = load_last_completed(docs_dir, public_dir)
    for rec in records:
        path = rec.get("_path")
        if not isinstance(path, Path):
            path = docs_dir / filename_for(rec)
            rec["_path"] = path
        doc = build_record_doc(rec, records, now)
        write_local(path, doc)
        write_public(public_dir, path.name, doc)
    board = build_board(docs_dir, public_dir, records, last_completed, now)
    write_local(docs_dir / "README.md", board)
    write_public(public_dir, "README.md", board)
    return board


def prune_records(records: list[dict], docs_dir: Path, public_dir: Path | None, retention_hours: float, force: bool, now: datetime):
    kept, removed = [], []
    for rec in records:
        if rec.get("status") not in TERMINAL_STATUSES:
            kept.append(rec)
            continue
        if rec.get("keep") and not force:
            kept.append(rec)
            continue
        expired = force
        if not expired and rec.get("retain_until"):
            try:
                expired = now >= parse_dt(rec.get("retain_until"))
            except ValueError:
                expired = True
        else:
            end = None
            for key in ("end_time", "updated_at", "start_time"):
                if rec.get(key):
                    try:
                        end = parse_dt(rec.get(key))
                        break
                    except ValueError:
                        pass
            if not expired:
                expired = retention_hours <= 0
            if not expired and end is not None:
                expired = (now - end).total_seconds() >= retention_hours * 3600
        if expired:
            path = rec.get("_path")
            try:
                if isinstance(path, Path) and path.exists():
                    path.unlink()
            except OSError as exc:
                print(f"WARN: 删除本地记录失败: {path} ({exc})", file=sys.stderr)
                kept.append(rec)
                continue
            if isinstance(path, Path):
                remove_public(public_dir, path.name)
            removed.append(rec)
        else:
            kept.append(rec)
    return kept, removed


# --------------------------------------------------------------------------- #
# 业务操作
# --------------------------------------------------------------------------- #
def find_record(records: list[dict], name: str, active_only=False):
    matches = [r for r in records if r.get("training_name") == name]
    if active_only:
        matches = [r for r in matches if r.get("status") in ACTIVE_STATUSES]
    if not matches:
        return None
    return max(matches, key=lambda r: (str(r.get("start_time") or ""), str(r.get("created_at") or "")))


def set_field(rec: dict, key: str, value):
    rec[key] = value


def apply_common_updates(rec: dict, args):
    if getattr(args, "command", None) is not None:
        rec["command"] = args.command
    if getattr(args, "gpus", None) is not None:
        if args.gpus < 0:
            raise ValueError("--gpus 不能为负数")
        rec["gpus"] = args.gpus
    for opt, key in (
        ("gpu_type", "gpu_type"),
        ("owner", "owner"),
        ("platform", "platform"),
        ("objective", "objective"),
        ("plan", "plan"),
        ("queue_note", "queue_note"),
        ("progress", "progress"),
        ("log_path", "log_path"),
        ("notes", "notes"),
    ):
        val = getattr(args, opt, None)
        if val is not None:
            rec[key] = val
    if getattr(args, "planned_duration", None) is not None:
        rec["planned_duration_s"] = parse_duration_s(args.planned_duration, "计划时长")
    if getattr(args, "keep", False):
        rec["keep"] = True
    if getattr(args, "start", None) is not None:
        if not rec.get("start_time") or args.start:
            rec["start_time"] = parse_dt(args.start, "启动时间").isoformat(timespec="seconds")


def apply_retention(rec: dict, retention_hours: float, now: datetime, explicit: bool):
    if rec.get("keep"):
        rec["retain_until"] = None
        return
    if explicit or retention_hours > 0:
        rec["retain_until"] = (
            (now + timedelta(hours=retention_hours)).isoformat(timespec="seconds")
            if retention_hours > 0
            else None
        )


def finalize_record(rec: dict, docs_dir: Path, public_dir: Path | None, records: list[dict], now: datetime, retention_hours: float):
    status = rec.get("status")
    if status not in TERMINAL_STATUSES:
        raise ValueError(f"终态必须是 {TERMINAL_STATUSES} 之一")
    if not rec.get("end_time"):
        rec["end_time"] = now.isoformat(timespec="seconds")
    start = parse_dt(rec.get("start_time")) if rec.get("start_time") else None
    end = parse_dt(rec.get("end_time"))
    if start and end and end < start:
        raise ValueError("结束时间不能早于启动时间")
    rec["updated_at"] = now.isoformat(timespec="seconds")
    save_last_completed(rec, docs_dir, public_dir)
    # 先写一份终态文档（保留期 > 0 或 --keep 时可见），随后按保留策略清理。
    path = rec["_path"]
    write_local(path, build_record_doc(rec, records, now))
    write_public(public_dir, path.name, build_record_doc(rec, records, now))
    kept, removed = prune_records(records, docs_dir, public_dir, retention_hours, force=False, now=now)
    board = sync_all(kept, docs_dir, public_dir, now)
    return kept, removed, board


def cmd_record(args, now: datetime):
    docs_dir, public_dir = resolve_dirs(args)
    retention = resolve_retention_hours(args)
    records = load_records(docs_dir)
    records, _ = prune_records(records, docs_dir, public_dir, retention, force=False, now=now)

    existing = find_record(records, args.name, active_only=True)
    action = "CREATED"
    if existing is not None and not getattr(args, "new", False):
        rec = existing
        action = "UPDATED"
        apply_common_updates(rec, args)
        if args.status is not None:
            rec["status"] = args.status
        if args.end is not None:
            rec["end_time"] = parse_dt(args.end, "结束时间").isoformat(timespec="seconds")
        if rec["status"] in TERMINAL_STATUSES:
            if not rec.get("end_time"):
                rec["end_time"] = now.isoformat(timespec="seconds")
            if not rec.get("command"):
                raise ValueError("缺少执行命令，请传 --command")
            rec["updated_at"] = now.isoformat(timespec="seconds")
            apply_retention(rec, retention, now, getattr(args, "retention_hours", None) is not None)
            save_last_completed(rec, docs_dir, public_dir)
            write_local(rec["_path"], build_record_doc(rec, records, now))
            write_public(public_dir, rec["_path"].name, build_record_doc(rec, records, now))
            kept, removed = prune_records(records, docs_dir, public_dir, retention, force=False, now=now)
            board = sync_all(kept, docs_dir, public_dir, now)
            return report_finish(rec, kept, removed, docs_dir, public_dir, board)
        rec["updated_at"] = now.isoformat(timespec="seconds")
        sync_all(records, docs_dir, public_dir, now)
    else:
        if not args.command:
            raise ValueError("新建记录必须传 --command（执行命令）")
        status = args.status or "running"
        if status not in ALL_STATUSES:
            raise ValueError(f"未知状态: {status}")
        start_dt = parse_dt(args.start, "启动时间") if args.start else now
        rec = normalize_record(
            {
                "record_type": "training-status",
                "training_name": args.name,
                "status": status,
                "start_time": start_dt.isoformat(timespec="seconds"),
                "end_time": parse_dt(args.end, "结束时间").isoformat(timespec="seconds") if args.end else None,
                "planned_duration_s": parse_duration_s(args.planned_duration, "计划时长"),
                "gpus": args.gpus,
                "gpu_type": args.gpu_type or "",
                "owner": args.owner or getpass.getuser(),
                "platform": args.platform or "",
                "objective": args.objective or "",
                "command": args.command or "",
                "plan": args.plan or "",
                "queue_note": args.queue_note or "",
                "progress": args.progress or "",
                "log_path": args.log_path or "",
                "notes": args.notes or "",
                "keep": bool(args.keep),
                "created_at": now.isoformat(timespec="seconds"),
                "updated_at": now.isoformat(timespec="seconds"),
            }
        )
        if rec["status"] in TERMINAL_STATUSES and not rec.get("end_time"):
            rec["end_time"] = now.isoformat(timespec="seconds")
        if rec.get("end_time"):
            start = parse_dt(rec["start_time"])
            end = parse_dt(rec["end_time"])
            if end < start:
                raise ValueError("结束时间不能早于启动时间")
        base = docs_dir / filename_for(rec)
        target = base
        idx = 2
        while target.exists():
            target = base.with_name(base.stem + f"-{idx:02d}" + base.suffix)
            idx += 1
        rec["_path"] = target
        records.append(rec)
        if rec["status"] in TERMINAL_STATUSES:
            apply_retention(rec, retention, now, True)
            save_last_completed(rec, docs_dir, public_dir)
            write_local(target, build_record_doc(rec, records, now))
            write_public(public_dir, target.name, build_record_doc(rec, records, now))
            kept, removed = prune_records(records, docs_dir, public_dir, retention, force=False, now=now)
            board = sync_all(kept, docs_dir, public_dir, now)
            return report_finish(rec, kept, removed, docs_dir, public_dir, board)
        sync_all(records, docs_dir, public_dir, now)

    rec = find_record(load_records(docs_dir), rec["training_name"], active_only=False)
    print(f"{action}: {rec['training_name']} -> {rec['_path']}")
    print_public_status(public_dir, Path(rec["_path"]).name)
    print(f"STATUS: {STATUS_LABELS.get(rec['status'], rec['status'])}")
    return 0


def report_finish(rec, kept, removed, docs_dir, public_dir, board):
    name = rec.get("training_name")
    status = STATUS_LABELS.get(rec.get("status"), rec.get("status"))
    dur = actual_duration_s(rec, now_local())
    print(f"FINISHED: {name} | {status} | 结束时间 {fmt_dt(rec.get('end_time'))} | 时长 {fmt_duration(dur)}")
    print(f"BOARD: {docs_dir / 'README.md'}")
    print_public_status(public_dir, "README.md")
    if any(r.get("training_name") == name for r in removed):
        print("CLEANUP: 终态记录已自动删除（结束时间/时长保留在最近一次训练看板中）")
    elif any(r.get("training_name") == name for r in kept):
        print("KEEP: 终态记录已保留（--keep / --retention-hours）")
    return 0


def cmd_update(args, now: datetime):
    docs_dir, public_dir = resolve_dirs(args)
    retention = resolve_retention_hours(args)
    records = load_records(docs_dir)
    rec = find_record(records, args.name, active_only=False)
    if rec is None:
        raise ValueError(f"找不到训练记录: {args.name}")
    old_status = rec.get("status")
    old_start = rec.get("start_time")
    apply_common_updates(rec, args)
    if args.status is not None:
        if args.status not in ALL_STATUSES:
            raise ValueError(f"未知状态: {args.status}（可选: {', '.join(ALL_STATUSES)}）")
        rec["status"] = args.status
    if args.end is not None:
        rec["end_time"] = parse_dt(args.end, "结束时间").isoformat(timespec="seconds")
    if rec["status"] in TERMINAL_STATUSES and not rec.get("end_time"):
        rec["end_time"] = now.isoformat(timespec="seconds")
    if rec.get("end_time"):
        start = parse_dt(rec.get("start_time")) if rec.get("start_time") else None
        end = parse_dt(rec.get("end_time"))
        if start and end and end < start:
            raise ValueError("结束时间不能早于启动时间")
    rec["updated_at"] = now.isoformat(timespec="seconds")

    # 启动时间变更时同步重命名（保持「训练名称 + 时间」命名约定）
    if rec.get("start_time") != old_start:
        new_path = rec["_path"].parent / filename_for(rec)
        if new_path != rec["_path"]:
            try:
                if rec["_path"].exists():
                    rec["_path"].rename(new_path)
            except OSError as exc:
                raise ValueError(f"更新启动时间后重命名失败: {exc}") from exc
            remove_public(public_dir, rec["_path"].name)
            rec["_path"] = new_path

    if rec["status"] in TERMINAL_STATUSES and old_status != rec["status"]:
        apply_retention(rec, retention, now, getattr(args, "retention_hours", None) is not None)
        save_last_completed(rec, docs_dir, public_dir)
        write_local(rec["_path"], build_record_doc(rec, records, now))
        write_public(public_dir, rec["_path"].name, build_record_doc(rec, records, now))
        kept, removed = prune_records(records, docs_dir, public_dir, retention, force=False, now=now)
        board = sync_all(kept, docs_dir, public_dir, now)
        return report_finish(rec, kept, removed, docs_dir, public_dir, board)

    if rec["status"] in TERMINAL_STATUSES:
        save_last_completed(rec, docs_dir, public_dir)
    sync_all(records, docs_dir, public_dir, now)
    print(f"UPDATED: {rec['training_name']} -> {rec['_path']}")
    print_public_status(public_dir, rec["_path"].name)
    print(f"STATUS: {STATUS_LABELS.get(rec['status'], rec['status'])}")
    return 0


def cmd_finish(args, now: datetime):
    docs_dir, public_dir = resolve_dirs(args)
    retention = resolve_retention_hours(args)
    records = load_records(docs_dir)
    rec = find_record(records, args.name, active_only=False)
    if rec is None:
        raise ValueError(f"找不到训练记录: {args.name}")
    if rec.get("status") in TERMINAL_STATUSES and rec.get("status") != (args.status or "completed"):
        # 允许修正终态，但默认按本次传入状态覆盖
        pass
    rec["status"] = args.status or "completed"
    if rec["status"] not in TERMINAL_STATUSES:
        raise ValueError("finish 的 --status 只能是 completed / failed / stopped")
    apply_common_updates(rec, args)
    rec["end_time"] = parse_dt(args.end, "结束时间").isoformat(timespec="seconds") if args.end else now.isoformat(timespec="seconds")
    start = parse_dt(rec.get("start_time")) if rec.get("start_time") else None
    end = parse_dt(rec.get("end_time"))
    if start and end and end < start:
        raise ValueError("结束时间不能早于启动时间")
    rec["updated_at"] = now.isoformat(timespec="seconds")
    apply_retention(rec, retention, now, True)
    save_last_completed(rec, docs_dir, public_dir)
    write_local(rec["_path"], build_record_doc(rec, records, now))
    write_public(public_dir, rec["_path"].name, build_record_doc(rec, records, now))
    kept, removed = prune_records(records, docs_dir, public_dir, retention, force=False, now=now)
    board = sync_all(kept, docs_dir, public_dir, now)
    return report_finish(rec, kept, removed, docs_dir, public_dir, board)


def cmd_show(args, now: datetime):
    docs_dir, public_dir = resolve_dirs(args)
    retention = resolve_retention_hours(args)
    records = load_records(docs_dir)
    records, removed = prune_records(records, docs_dir, public_dir, retention, force=False, now=now)
    board = sync_all(records, docs_dir, public_dir, now)
    last = load_last_completed(docs_dir, public_dir)
    active = sorted([r for r in records if r.get("status") in ACTIVE_STATUSES], key=active_sort_key)
    if getattr(args, "json", False):
        def clean(r):
            return {k: v for k, v in r.items() if not k.startswith("_")}
        payload = {
            "schema_version": SCHEMA_VERSION,
            "template_version": TEMPLATE_VERSION,
            "generated_at": now.isoformat(timespec="seconds"),
            "docs_dir": str(docs_dir),
            "public_dir": str(public_dir) if public_dir else None,
            "active": [clean(r) for r in active],
            "queued": [clean(r) for r in active if r.get("status") == "queued"],
            "running": [clean(r) for r in active if r.get("status") == "running"],
            "records": [clean(r) for r in records],
            "last_completed": clean(last) if last else None,
            "removed": [r.get("training_name") for r in removed],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if getattr(args, "name", None):
        rec = find_record(records, args.name, active_only=False)
        if rec is not None:
            print(rec["_path"].read_text(encoding="utf-8"))
            return 0
        if last and last.get("training_name") == args.name:
            print(f"最近一次训练: {last.get('training_name')} | "
                  f"{STATUS_LABELS.get(last.get('status'), last.get('status'))} | "
                  f"启动 {fmt_dt(last.get('start_time'))} | 结束 {fmt_dt(last.get('end_time'))} | "
                  f"时长 {fmt_duration(actual_duration_s(last, now))} | {gpu_display(last)}")
            return 0
        raise ValueError(f"找不到训练记录: {args.name}")
    print(board, end="" if board.endswith("\n") else "\n")
    return 0


def cmd_prune(args, now: datetime):
    docs_dir, public_dir = resolve_dirs(args)
    retention = resolve_retention_hours(args)
    records = load_records(docs_dir)
    kept, removed = prune_records(records, docs_dir, public_dir, retention, force=bool(args.force), now=now)
    board = sync_all(kept, docs_dir, public_dir, now)
    print(f"PRUNED: {len(removed)} 条终态记录")
    for r in removed:
        print(f"  - {r.get('training_name')} ({Path(r.get('_path', '')).name})")
    print(f"REMAINING: {len(kept)} 条记录；看板: {docs_dir / 'README.md'}")
    return 0


def cmd_template():
    if not DOC_TEMPLATE.is_file() or not BOARD_TEMPLATE.is_file():
        raise RuntimeError(f"模板缺失: {TEMPLATE_DIR}")
    print("===== 训练状态文档模板（templates/training-status.md）=====")
    print(DOC_TEMPLATE.read_text(encoding="utf-8"))
    print("===== 公共看板模板（templates/training-board.md）=====")
    print(BOARD_TEMPLATE.read_text(encoding="utf-8"))
    return 0


def demo_board_and_doc():
    now = now_local()
    a = normalize_record(
        {
            "record_type": "training-status",
            "training_name": "pi05_demo_10k",
            "status": "running",
            "start_time": (now - timedelta(hours=1, minutes=20)).isoformat(timespec="seconds"),
            "end_time": None,
            "planned_duration_s": 3 * 3600,
            "gpus": 8,
            "gpu_type": "H800",
            "owner": "demo",
            "platform": "aihc",
            "objective": "验证 pi05 10k step 复现",
            "command": "bash scripts/submit_train.sh --platform aihc --run-id pi05_demo_10k \\\n  --yaml configs/demo.yaml --replicas 1 --max-steps 10000",
            "plan": "1) 跑满 10k step\n2) 看 loss / val_loss\n3) 产出评测报告",
            "queue_note": "AIHC 队列空闲",
            "progress": "4200/10000 steps",
            "log_path": "/data/model_outputs/pi05_demo_10k/train.log",
            "notes": "示例数据，仅用于预览模板",
            "keep": False,
            "created_at": now.isoformat(timespec="seconds"),
            "updated_at": now.isoformat(timespec="seconds"),
        }
    )
    q = normalize_record(
        {
            "record_type": "training-status",
            "training_name": "pi05_demo_20k",
            "status": "queued",
            "start_time": now.isoformat(timespec="seconds"),
            "planned_duration_s": 4 * 3600,
            "gpus": 8,
            "gpu_type": "H800",
            "owner": "demo",
            "platform": "aihc",
            "objective": "下一阶段 20k step 训练",
            "command": "bash scripts/submit_train.sh --platform aihc --run-id pi05_demo_20k --yaml configs/demo.yaml --max-steps 20000",
            "plan": "等 10k 完成后接力",
            "queue_note": "AIHC 队列第 2 位",
            "progress": "",
            "log_path": "",
            "notes": "",
            "keep": False,
            "created_at": now.isoformat(timespec="seconds"),
            "updated_at": now.isoformat(timespec="seconds"),
        }
    )
    a["_path"] = Path("/tmp/pi05_demo_10k_example.md")
    q["_path"] = Path("/tmp/pi05_demo_20k_example.md")
    records = [a, q]
    last = normalize_record(
        {
            "record_type": "training-status",
            "training_name": "pi05_demo_baseline",
            "status": "completed",
            "start_time": (now - timedelta(hours=8)).isoformat(timespec="seconds"),
            "end_time": (now - timedelta(hours=5)).isoformat(timespec="seconds"),
            "planned_duration_s": 3 * 3600,
            "gpus": 8,
            "gpu_type": "H800",
            "objective": "baseline 对照",
            "command": "bash scripts/submit_train.sh --platform aihc --run-id pi05_demo_baseline",
            "plan": "baseline",
            "queue_note": "",
            "progress": "10000/10000",
            "log_path": "",
            "notes": "",
            "keep": False,
            "created_at": now.isoformat(timespec="seconds"),
            "updated_at": now.isoformat(timespec="seconds"),
        }
    )
    print("===== 训练状态文档示例 =====")
    print(build_record_doc(a, records, now))
    print("===== 公共看板示例 =====")
    print(build_board(Path("<local-docs>"), Path("<public-dir>"), records, last, now))


def cmd_demo():
    demo_board_and_doc()
    return 0


def cmd_selftest():
    script = Path(__file__).resolve()
    env = {k: v for k, v in os.environ.items() if k not in ("TRAINING_STATUS_PUBLIC_DIR", "TRAINING_STATUS_RETENTION_HOURS")}
    with tempfile.TemporaryDirectory(prefix="training-status-selftest-") as td:
        docs = Path(td) / "docs"
        pub = Path(td) / "public"

        def run(*args, expect=0):
            cmd = [sys.executable, str(script), *args, "--docs-dir", str(docs), "--public-dir", str(pub)]
            p = subprocess.run(cmd, capture_output=True, text=True, env=env)
            if p.returncode != expect:
                raise AssertionError(
                    f"命令失败 (expect {expect}, got {p.returncode}): {' '.join(args)}\n"
                    f"STDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
                )
            return p

        run("record", "--name", "demo_queued", "--status", "queued",
            "--start", "2026-01-01 09:00:00", "--command", "bash scripts/submit_train.sh --run-id demo_queued",
            "--gpus", "4", "--gpu-type", "H800", "--planned-duration", "2h",
            "--objective", "排队任务", "--plan", "等资源", "--queue-note", "AIHC 队列第 2 位")
        run("record", "--name", "demo_run", "--status", "running",
            "--start", "2026-01-01 10:00:00", "--command", "bash scripts/submit_train.sh --replicas 2 --gpus 4",
            "--gpus", "8", "--gpu-type", "H800", "--planned-duration", "3h",
            "--objective", "训练目标", "--plan", "1) 跑满 10k 步\n2) 出报告", "--log-path", "/tmp/train.log")
        doc = docs / "demo_run_2026-01-01_100000.md"
        assert doc.is_file(), f"缺少记录文件: {doc}"
        assert (pub / doc.name).is_file(), "公共副本未生成"
        text = doc.read_text(encoding="utf-8")
        for needle in ("2026-01-01 10:00:00", "bash scripts/submit_train.sh --replicas 2 --gpus 4",
                       "8 张 H800", "训练目标", "demo_queued", "排队中", "1) 跑满 10k 步"):
            assert needle in text, f"文档缺少字段: {needle}"
        board = (docs / "README.md").read_text(encoding="utf-8")
        assert "训练状态看板" in board and "demo_run" in board and "demo_queued" in board, "看板缺少任务"
        run("update", "--name", "demo_run", "--progress", "5000/10000 steps", "--notes", "loss 正常")
        assert "5000/10000 steps" in doc.read_text(encoding="utf-8")
        assert "loss 正常" in doc.read_text(encoding="utf-8")
        out = run("show").stdout
        assert "训练状态看板" in out and "demo_run" in out and "排队" in out
        run("finish", "--name", "demo_run", "--status", "completed", "--end", "2026-01-01 12:30:00")
        assert not doc.exists(), "完成后的本地临时文档未自动删除"
        assert not (pub / doc.name).exists(), "完成后的公共临时文档未自动删除"
        board = (docs / "README.md").read_text(encoding="utf-8")
        assert "demo_run" in board and "2026-01-01 12:30:00" in board and "2h 30m" in board
        assert (docs / LAST_COMPLETED_NAME).is_file(), "缺少 last_completed 状态"
        run("finish", "--name", "demo_queued", "--status", "failed", "--end", "2026-01-01 09:30:00", "--keep")
        kept_doc = docs / "demo_queued_2026-01-01_090000.md"
        assert kept_doc.is_file() and "2026-01-01 09:30:00" in kept_doc.read_text(encoding="utf-8")
        run("prune", "--force")
        assert not kept_doc.exists(), "prune --force 未清理保留文档"
        out_json = json.loads(run("show", "--json").stdout)
        assert out_json["schema_version"] == SCHEMA_VERSION
        assert out_json["active"] == []
        assert out_json["last_completed"]["training_name"] == "demo_queued"
        # 失败路径
        run("record", "--name", "bad_missing_command", expect=2)
        run("update", "--name", "not_exist", expect=2)
        # 模板/示例路径
        p = subprocess.run([sys.executable, str(script), "--template"], capture_output=True, text=True, env=env)
        assert p.returncode == 0 and "训练状态" in p.stdout
        p = subprocess.run([sys.executable, str(script), "--demo"], capture_output=True, text=True, env=env)
        assert p.returncode == 0 and "public-dir" in p.stdout and "{{" not in p.stdout
    print("SELFTEST OK: record/update/show/finish/auto-prune/keep/json/template/demo 全部通过")
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def add_common(p):
    p.add_argument("--docs-dir", default=None, help="本地状态目录（默认 <repo>/docs/local/training-status）")
    p.add_argument("--public-dir", default=None, help="公共目录（默认解析 env/config/storage.md）")
    p.add_argument("--no-public", action="store_true", help="只写本地，不发布到公共目录")
    p.add_argument("--retention-hours", default=None, help="终态记录保留小时数；0=完成即自动删除（默认 0）")


def add_update_fields(p):
    p.add_argument("--command", default=None, help="执行命令（新建必填）")
    p.add_argument("--gpus", type=int, default=None, help="GPU 卡数")
    p.add_argument("--gpu-type", default=None, help="GPU 型号，如 H800")
    p.add_argument("--owner", default=None, help="提交人")
    p.add_argument("--platform", default=None, help="平台/队列，如 aihc / dlc")
    p.add_argument("--objective", default=None, help="训练目标/内容")
    p.add_argument("--plan", default=None, help="训练规划（可多行）")
    p.add_argument("--queue-note", default=None, help="队列备注（如队列名/位置）")
    p.add_argument("--progress", default=None, help="当前进度（如 5000/10000 steps）")
    p.add_argument("--log-path", default=None, help="日志/产物路径")
    p.add_argument("--notes", default=None, help="备注")
    p.add_argument("--start", default=None, help="启动/提交时间（默认 now）")
    p.add_argument("--end", default=None, help="结束时间（终态）")
    p.add_argument("--planned-duration", default=None, help="计划时长，如 3h / 2h30m / 180m")
    p.add_argument("--keep", action="store_true", help="完成后保留临时文档（不自动删除）")


def build_parser():
    ap = argparse.ArgumentParser(
        description="临时记录/查询模型训练状态（固定模板 Markdown）",
        epilog="文档命名: <训练名称>_<YYYY-MM-DD_HHMMSS>.md；训练完成自动清理。",
    )
    ap.add_argument("--template", action="store_true", help="打印固定模板")
    ap.add_argument("--demo", action="store_true", help="打印示例（不写文件）")
    ap.add_argument("--selftest", action="store_true", help="运行自测")
    sub = ap.add_subparsers(dest="cmd")

    r = sub.add_parser("record", help="记录最近一次/当前训练（同名进行中任务默认更新）")
    add_common(r)
    add_update_fields(r)
    r.add_argument("--name", required=True, help="训练名称（RUN_ID 或模型/实验名）")
    r.add_argument("--status", default=None, choices=ALL_STATUSES, help="状态（默认 running）")
    r.add_argument("--new", action="store_true", help="同名进行中任务已存在时仍新建一条")

    u = sub.add_parser("update", help="更新当前训练（状态/进度/规划/备注等）")
    add_common(u)
    add_update_fields(u)
    u.add_argument("--name", required=True, help="训练名称")
    u.add_argument("--status", default=None, choices=ALL_STATUSES, help="新状态")

    f = sub.add_parser("finish", help="结束训练并写入结束时间/时长（默认自动清理临时文档）")
    add_common(f)
    add_update_fields(f)
    f.add_argument("--name", required=True, help="训练名称")
    f.add_argument("--status", default="completed", choices=TERMINAL_STATUSES, help="终态（默认 completed）")

    s = sub.add_parser("show", help="按固定看板模板查看当前/排队/最近一次训练")
    add_common(s)
    s.add_argument("--json", action="store_true", help="输出结构化 JSON")
    s.add_argument("--name", default=None, help="只看某个训练（已清理的显示最近一次摘要）")

    pr = sub.add_parser("prune", help="手动清理终态记录")
    add_common(pr)
    pr.add_argument("--force", action="store_true", help="忽略 --keep 与保留期，强制清理所有终态记录")
    return ap


def main(argv=None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    try:
        if args.selftest:
            return cmd_selftest()
        if args.template:
            return cmd_template()
        if args.demo:
            return cmd_demo()
        if not getattr(args, "cmd", None):
            ap.print_help()
            return 2
        now = now_local()
        if args.cmd == "record":
            return cmd_record(args, now)
        if args.cmd == "update":
            return cmd_update(args, now)
        if args.cmd == "finish":
            return cmd_finish(args, now)
        if args.cmd == "show":
            return cmd_show(args, now)
        if args.cmd == "prune":
            return cmd_prune(args, now)
        ap.print_help()
        return 2
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
