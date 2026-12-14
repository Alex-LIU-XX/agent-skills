#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""trainlog.py — 训练日志的「发现 + 解析」（gpu-status skill 内部模块，仅标准库）

两个消费者：estimate_eta.py（命令行单次估算）、gpu_status.py（模板第 5 段的 ETA）。
抽成模块的原因：「当前步 / 总步 / 步时 / 剩余时间」这四个判据只该有一份实现。

通用判据（跨框架，不绑定任何项目的日志格式）：
  当前步   : 日志里最后一个 `Step N` / `step N` / `iter N`；jsonl 的 "step": N / "steps": N 也算
  每步耗时 : 依次找 `timing/model=` → `step_time=` → `Ns/step` → `Nms/step`；
             都没有就用相邻 step 行的时间戳差反推
  tqdm 兜底: 进度条 `[已用<剩余]` 里的剩余时间（日志没写步时也能给个数）
  总步数   : 命令行 > 日志里的 `max_steps=` / `MAX_STEPS=` / `--max-steps N`
             > 日志头的 `steps=NNN` > 训练配置的 `max_train_steps` > 文件名里的 `Nstep` / `Nk`

每个值都带 `*_source`（cli / config / log:... / timestamps / tqdm），
模板据此说明「这个数是从哪来的」——估错了能定位是判据问题还是日志没写。
"""
import datetime
import json
import os
import re
import time

STEP_RE = re.compile(r"\b(?:[Ss]tep|[Ii]ter)\s*[\"':=\s]*(\d+)")
STEP_JSON_RE = re.compile(r"\"steps?\"\s*:\s*(\d+)")
STEP_TIME_RES = [
    ("timing/model", re.compile(r"timing[/_](?:model|step|total)\s*[\"':=]+\s*([\d.eE+-]+)")),
    ("step_time", re.compile(r"step[_\s-]?time\s*[\"':=]+\s*([\d.eE+-]+)")),
    ("s/step", re.compile(r"(\d+(?:\.\d+)?)\s*(?:s|sec|second)s?/?(?:step|iter)\b")),
    ("ms/step", re.compile(r"(\d+(?:\.\d+)?)\s*ms/(?:step|iter)\b")),
]
MAX_STEPS_RES = [
    ("log:max_steps", re.compile(r"max[_\s-]?steps?\s*[\"':=]+\s*(\d+)", re.I)),
    ("log:--max-steps", re.compile(r"--max-steps[=\s]+(\d+)", re.I)),
    ("log:MAX_STEPS", re.compile(r"MAX_STEPS[=\s]+(\d+)", re.I)),
]
HEADER_STEPS_RES = [
    ("log:steps=", re.compile(r"(?:^|\s)steps?\s*[=:]\s*(\d+)")),
    ("log:global_batch", re.compile(r"(?:^|\s)global[_\s-]?batch[^0-9]*?(\d+)", re.I)),
]
FILENAME_STEPS_RES = [
    ("step", 1, re.compile(r"(?:^|[_\-. ])(\d+)[-_]?steps?(?:$|[_\-. ])", re.I)),
    ("k", 1000, re.compile(r"(?:^|[_\-. ])(\d+)k(?:$|[_\-. ])", re.I)),
]
SOURCE_LABELS = {
    "cli": "命令行参数",
    "config": "训练配置",
    "file": "日志文件名",
    "log:max_steps": "日志 max_steps=",
    "log:--max-steps": "日志 --max-steps",
    "log:MAX_STEPS": "日志 MAX_STEPS=",
    "log:steps=": "日志头 steps=",
    "log:global_batch": "日志 global_batch",
    "timing/model": "日志 timing/model=",
    "step_time": "日志 step_time=",
    "s/step": "日志 Ns/step",
    "ms/step": "日志 Nms/step",
    "timestamps": "日志时间戳差",
    "tqdm": "tqdm 进度条",
}
LOSS_RE = re.compile(r"\b(?:action_dit_loss|vla_loss|loss)\s*[=:]\s*([0-9.eE+-]+)")
GRAD_RE = re.compile(r"\bgrad_norm\s*[=:]\s*([0-9.eE+-]+)")
TQDM_RE = re.compile(r"\d+/\d+\s*\[(\d+:\d\d(?::\d\d)?)<(\d+:\d\d(?::\d\d)?)")
TS_RES = [
    re.compile(r"\[(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})"),
    re.compile(r"\[(\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\]"),
    re.compile(r"\[(\d{2}:\d{2}:\d{2})\]"),
]
LOG_EXT = (".log", ".out", ".txt", ".jsonl")
SKIP_DIR_NAMES = {".git", "node_modules", "__pycache__", ".venv", "venv", ".cache"}


# --------------------------------------------------------------------------- #
# 时间格式化
# --------------------------------------------------------------------------- #
def format_duration(seconds):
    """长格式：'1 day, 02:03:04' / '00:47:46'。"""
    if seconds is None:
        return "?"
    seconds = int(max(0, seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return "%d day%s, %02d:%02d:%02d" % (days, "s" if days > 1 else "", hours, minutes, secs)
    return "%02d:%02d:%02d" % (hours, minutes, secs)


def format_duration_short(seconds):
    """表格用短格式：'11h37m' / '47m' / '2d4h' / '<1m'。"""
    if seconds is None:
        return "?"
    seconds = int(max(0, seconds))
    if seconds < 60:
        return "<1m"
    minutes = seconds // 60
    if minutes < 60:
        return "%dm" % minutes
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return "%dh%02dm" % (hours, minutes)
    days, hours = divmod(hours, 24)
    return "%dd%02dh" % (days, hours)


def parse_duration(text):
    """把 '47:57'（分:秒）或 '11:36:09'（时:分:秒）转成秒。"""
    if not text:
        return None
    parts = [int(p) for p in text.split(":")]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return None


def _num(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _parse_ts(text):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%m-%d %H:%M:%S", "%H:%M:%S"):
        try:
            return datetime.datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


# --------------------------------------------------------------------------- #
# 日志解析
# --------------------------------------------------------------------------- #
def head(path, size=8_000):
    """只读文件头：有些框架把 steps=/max_steps= 打在启动头几行，光 tail 会漏。"""
    with open(path, "rb") as f:
        return f.read(size).decode("utf-8", "replace")


def tail(path, size=400_000):
    """只读文件尾（默认 400KB）：够长能算出步时，又不会把大日志读进内存。"""
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        total = f.tell()
        f.seek(max(0, total - size))
        return f.read().decode("utf-8", "replace")


def parse_log_text(text, max_steps=None, step_time=None, cur_step=None, header_text=None):
    """解析日志文本，返回进度字典（缺什么给 None，不臆造；每个值附带来源）。"""
    lines = text.splitlines()

    # 1) 当前步：取最后一个匹配
    if cur_step is None:
        for line in lines:
            match = STEP_RE.search(line) or STEP_JSON_RE.search(line)
            if match:
                cur_step = int(match.group(1))

    # 2) 每步耗时：按优先级取「最后一个」命中
    step_time_source = "cli" if step_time is not None else None
    if step_time is None:
        for name, pattern in STEP_TIME_RES:
            hit = None
            for line in lines:
                found = pattern.search(line)
                if found:
                    hit = found
            if hit:
                step_time = float(hit.group(1))
                if name == "ms/step":
                    step_time /= 1000.0
                step_time_source = name
                break

    # 3) 总步数（必须大于当前步，否则是误匹配）；日志头也参与匹配
    max_steps_source = "cli" if max_steps is not None else None
    if max_steps is None:
        sources = ([header_text] if header_text else []) + [text]
        for name, pattern in MAX_STEPS_RES + HEADER_STEPS_RES:
            for source in sources:
                for line in source.splitlines():
                    found = pattern.search(line)
                    if found:
                        candidate = int(found.group(1))
                        if candidate > (cur_step or 0):
                            max_steps = candidate
                            max_steps_source = name
                            break
                if max_steps:
                    break
            if max_steps:
                break

    # 4) 最新 loss / grad_norm（模板里展示收敛情况）
    loss = grad = None
    for line in lines:
        found = LOSS_RE.search(line)
        if found:
            loss = _num(found.group(1))
        found = GRAD_RE.search(line)
        if found:
            grad = _num(found.group(1))

    # 5) tqdm 进度条里的剩余时间（日志没写步时时的兜底）
    tqdm_remaining = None
    for line in lines:
        found = TQDM_RE.search(line)
        if found:
            tqdm_remaining = parse_duration(found.group(2))

    # 6) 时间戳差反推速度（只在没有步时字段时用）
    rate_spm = None
    if step_time is None:
        seen = []
        for line in lines:
            step_match = STEP_RE.search(line) or STEP_JSON_RE.search(line)
            if not step_match:
                continue
            ts_match = TS_RES[1].search(line) or TS_RES[0].search(line)
            if not ts_match:
                continue
            ts = _parse_ts(ts_match.group(1))
            if ts is not None:
                seen.append((ts, int(step_match.group(1))))
        if len(seen) >= 2:
            t_first, s_first = seen[0]
            t_last, s_last = seen[-1]
            dt = (t_last - t_first).total_seconds()
            if dt > 0 and s_last > s_first:
                step_time = dt / (s_last - s_first)
                rate_spm = (s_last - s_first) / dt * 60.0
                step_time_source = "timestamps"

    return _with_derived({
        "cur_step": cur_step,
        "max_steps": max_steps,
        "max_steps_source": max_steps_source,
        "step_time_s": round(step_time, 4) if step_time else None,
        "step_time_source": step_time_source,
        "rate_spm": round(rate_spm, 2) if rate_spm else None,
        "tqdm_remaining_s": tqdm_remaining,
        "eta_s": None,
        "eta_source": None,
        "pct": None,
        "loss": loss,
        "grad_norm": grad,
    })


def _with_derived(info):
    """由「当前步 / 总步 / 步时」推出 ETA 与进度；缺一个就不给（tqdm 剩余时间兜底）。"""
    eta = None
    source = None
    if info.get("max_steps") and info.get("step_time_s") and info.get("cur_step") is not None:
        eta = max(0.0, (info["max_steps"] - info["cur_step"]) * info["step_time_s"])
        source = "steps"
    elif info.get("tqdm_remaining_s") is not None:
        eta = float(info["tqdm_remaining_s"])
        source = "tqdm"
    if not info.get("rate_spm") and info.get("step_time_s"):
        info["rate_spm"] = round(60.0 / info["step_time_s"], 2)
    info["eta_s"] = round(eta, 1) if eta is not None else None
    info["eta_source"] = source
    info["pct"] = (round(100.0 * info["cur_step"] / info["max_steps"], 1)
                   if info.get("max_steps") and info.get("cur_step") is not None else None)
    return info


def _steps_from_filename(path, cur_step):
    """日志名里的总步数兜底：`run_20000step.log` / `run_20k.log`（最后才用，且必须大于当前步）。"""
    base = os.path.basename(path or "")
    if not base:
        return None
    for _, multiplier, pattern in FILENAME_STEPS_RES:
        for match in pattern.finditer(base):
            value = int(match.group(1)) * multiplier
            if value > (cur_step or 0):
                return value
    return None


def parse_log_file(path, max_steps=None, step_time=None, fallback_max_steps=None):
    """读文件头+尾解析；总步数优先级：命令行 > 日志 > 配置 > 文件名。"""
    info = parse_log_text(tail(path), max_steps=max_steps, step_time=step_time,
                          header_text=head(path))
    if info["max_steps"] is None and fallback_max_steps:
        info["max_steps"] = int(fallback_max_steps)
        info["max_steps_source"] = "config"
        info = _with_derived(info)
    if info["max_steps"] is None:
        guessed = _steps_from_filename(path, info.get("cur_step"))
        if guessed:
            info["max_steps"] = guessed
            info["max_steps_source"] = "file"
            info = _with_derived(info)
    info["log"] = path
    try:
        info["log_mtime"] = os.path.getmtime(path)
        info["log_age_s"] = max(0.0, time.time() - info["log_mtime"])
    except OSError:
        info["log_mtime"] = None
        info["log_age_s"] = None
    return info


def read_summary(path):
    """读 summary.jsonl（每行一个 {steps, loss, val_loss}），返回最后几个点。"""
    rows = []
    try:
        text = tail(path, 200_000)
    except OSError:
        return {"rows": [], "count": 0, "val_loss": None, "last_step": None}
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    val_loss = None
    last_step = None
    for row in rows:
        value = row.get("val_loss")
        if isinstance(value, (int, float)):
            val_loss = value
        step = row.get("steps", row.get("step"))
        if isinstance(step, (int, float)):
            last_step = int(step)
    return {"rows": rows[-5:], "count": len(rows), "val_loss": val_loss, "last_step": last_step}


# --------------------------------------------------------------------------- #
# 日志发现
# --------------------------------------------------------------------------- #
def _recent_log_files(root, age_h, depth):
    """返回 root 下 age_h 小时内变动过的日志文件（按 mtime 新→旧）。"""
    found = []
    stack = [(root, 0)]
    while stack:
        directory, level = stack.pop()
        try:
            entries = list(os.scandir(directory))
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith(".") or entry.name in SKIP_DIR_NAMES:
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    if level + 1 <= depth:
                        stack.append((entry.path, level + 1))
                    continue
                if not entry.name.endswith(LOG_EXT):
                    continue
                stat = entry.stat()
            except OSError:
                continue
            if age_h and (time.time() - stat.st_mtime) > age_h * 3600:
                continue
            found.append((stat.st_mtime, entry.path))
    found.sort(reverse=True)
    return [path for _, path in found]


def _pick_log(files, prefer):
    if not files:
        return None
    if prefer == "summary":
        for path in files:
            if os.path.basename(path).startswith("summary"):
                return path
        return files[0]
    for path in files:
        if not os.path.basename(path).startswith("summary"):
            return path
    return files[0]


def discover_log(target, age_h=6.0, prefer="step", depth=3):
    """--auto 语义：target 可以是日志文件 / 目录 / pid，返回最可能的日志路径或 None。"""
    if not target:
        return None
    if os.path.isfile(target):
        return target
    if str(target).isdigit():
        try:
            target = os.readlink("/proc/%s/cwd" % target)
        except OSError:
            return None
    if not os.path.isdir(target):
        return None
    return _pick_log(_recent_log_files(target, age_h, depth), prefer)


CONFIG_VALUE_RE = re.compile(
    r"^\s*[\"']?(run_root_dir|run_root|output_dir|output_root|run_id|max_train_steps)[\"']?\s*:\s*"
    r"[\"']?([^\"'\n#]+)",
    re.M,
)


def read_config_values(config_path):
    """从训练 yaml 里抠出 run_root_dir / run_id（不引 PyYAML，只认这两类键）。"""
    values = {}
    if not config_path or not os.path.isfile(config_path):
        return values
    try:
        with open(config_path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read(400_000)
    except OSError:
        return values
    for key, value in CONFIG_VALUE_RE.findall(text):
        values.setdefault(key, value.strip())
    return values


def find_job_log(config_path=None, cwd=None, age_h=6.0, prefer="step"):
    """按「配置里的 run_root_dir/run_id → run 根 → 进程 cwd」的顺序找活跃日志。

    返回 {"log", "run_dir", "run_root", "run_id", "config"}；找不到时 log=None。
    """
    info = {"log": None, "run_dir": None, "run_root": None, "run_id": None, "config": config_path}
    values = read_config_values(config_path)
    run_root = (
        values.get("run_root_dir")
        or values.get("run_root")
        or values.get("output_dir")
        or values.get("output_root")
    )
    run_id = values.get("run_id")
    info["run_root"] = run_root
    info["run_id"] = run_id

    candidates = []
    if run_root and run_id:
        candidates.append((os.path.join(run_root, run_id), 2))
    if run_root:
        candidates.append((run_root, 2))
    if cwd:
        candidates.append((cwd, 1))

    for directory, depth in candidates:
        if not os.path.isdir(directory):
            continue
        files = _recent_log_files(directory, age_h, depth)
        picked = _pick_log(files, prefer)
        if picked:
            info["log"] = picked
            info["run_dir"] = os.path.dirname(picked)
            break
    return info


def find_summary(log_path, age_h=24.0, depth=2):
    """在日志所在目录（及其上一级）里找最新的 summary.jsonl，用于取 val_loss。"""
    if not log_path:
        return None
    start = os.path.dirname(os.path.abspath(log_path))
    candidates = [start]
    parent = os.path.dirname(start)
    if parent and parent != start:
        candidates.append(parent)
    for directory in candidates:
        files = _recent_log_files(directory, age_h, depth)
        for path in files:
            if os.path.basename(path).startswith("summary"):
                return path
    return None


def source_label(source):
    """把 `*_source` 转成人话，模板里直接显示（未知来源显示「未知」）。"""
    return SOURCE_LABELS.get(source, source or "未知")


RUN_ID_RE = re.compile(r"\brun[_ ]?id\s*[=:]\s*([\w.\-]+)", re.I)


def job_id_from_log(log_path, config_run_id=None):
    """任务名：日志头 run_id（实际生效值）> 配置 run_id > 日志文件名。"""
    header = ""
    try:
        header = head(log_path, 4000)
    except OSError:
        pass
    match = RUN_ID_RE.search(header)
    if match:
        return match.group(1)
    if config_run_id:
        return config_run_id
    return os.path.splitext(os.path.basename(log_path))[0]
