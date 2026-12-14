#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gpu_status.py — GPU 使用情况采集 + 固定输出模板（schema 3 / 模板 v1）

一屏回答四个问题：谁在用卡 / 跑的什么 / 占多少 / 还剩多久。

**输出模板由本脚本规定**（agent 与人都按它读，不要另造格式）：
  结论 → 摘要 → 1) 显卡 → 2) 进程与脚本 → 3) 按用户汇总 → 4) 空闲卡
       → 5) 训练任务与 ETA → 6) 磁盘 → 7) 告警
段名、段序、字段是固定的：没数据时写「(无: 原因)」，不整段消失。
「结论」段固定四行（谁在占卡 / 跑的什么 / 卡况 / 还剩多久），agent 可直接引用。

用法:
  python3 gpu_status.py                  # 采集 + 渲染模板（默认采样 3 次 × 1s）
  python3 gpu_status.py --template       # 只打印空模板骨架（不碰硬件）
  python3 gpu_status.py --demo           # 用内置样例渲染模板（自测 / 看模板长什么样）
  python3 gpu_status.py --selftest       # 自检：日志解析 + 段序 + 空数据 + JSON 往返
  python3 gpu_status.py --json           # 只输出结构化快照（schema_version=3）
  python3 gpu_status.py --render f.json  # 用已保存快照重新渲染模板（不碰硬件）
  python3 gpu_status.py --user NAME      # 只看某用户的进程/任务
  python3 gpu_status.py --watch 5        # 每 5 秒刷新
  python3 gpu_status.py --no-procs       # 只统计卡，不展开进程
  python3 gpu_status.py --no-eta         # 跳过日志发现与 ETA（最快）
  python3 gpu_status.py --samples 6 --interval 2   # 采样更久，util 更稳
退出码: 0 正常; 1 无可用 GPU 后端; 2 参数错误; 3 驱动在但设备不可见（容器/沙箱未透传）
"""
import argparse
import glob
import json
import os
import pwd
import shutil
import socket
import subprocess
import sys
import time
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import trainlog  # noqa: E402  (与脚本同目录，标准库实现)

SCHEMA_VERSION = 3
TEMPLATE_VERSION = 1
SECTION_ORDER = (
    "结论", "摘要", "1) 显卡", "2) 进程与脚本", "3) 按用户汇总",
    "4) 空闲卡", "5) 训练任务与 ETA", "6) 磁盘", "7) 告警",
)
NO_DATA = "(无: %s)"
NV_CMD = os.environ.get("GPU_STATUS_NV", "nvidia-smi")
GPU_FIELDS = (
    "index,uuid,name,utilization.gpu,memory.used,memory.total,"
    "temperature.gpu,power.draw,driver_version,pstate"
)
APP_FIELDS = "gpu_uuid,pid,used_memory,name"
MIB = 1024.0


class GpuError(Exception):
    """采集失败，带退出码。"""

    def __init__(self, message, code=1):
        super(GpuError, self).__init__(message)
        self.code = code


# --------------------------------------------------------------------------- #
# 采集：nvidia-smi / rocm-smi
# --------------------------------------------------------------------------- #
def _run(cmd, timeout=60):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None


def find_backend():
    if shutil.which(NV_CMD):
        return "nvidia"
    if shutil.which("rocm-smi"):
        return "amd"
    return None


def _visibility_hint():
    """区分「本机没卡」和「驱动在但设备节点不可见（容器/沙箱）」——这两种踩坑处理方式完全不同。"""
    gpu_dirs = glob.glob("/proc/driver/nvidia/gpus/*")
    dev_nodes = glob.glob("/dev/nvidia[0-9]*")
    if gpu_dirs and not dev_nodes:
        return (
            "驱动已加载（/proc/driver/nvidia/gpus 有 %d 张卡），但 /dev/nvidia* 不可见："
            "当前在容器 / 沙箱里，设备节点没透传。" % len(gpu_dirs)
        )
    if not gpu_dirs:
        return "本机没有 NVIDIA 显卡或驱动未加载（/proc/driver/nvidia/gpus 为空）"
    return "nvidia-smi 调用失败"


def _nvidia_query(fields, apps=False):
    flag = "--query-compute-apps=" if apps else "--query-gpu="
    return [NV_CMD, flag + fields, "--format=csv,noheader,nounits"]


def _csv_rows(stdout):
    rows = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line or line.lower().startswith("no running processes"):
            continue
        rows.append([cell.strip() for cell in line.split(",")])
    return rows


def _num(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _mib_to_gib(value):
    number = _num(value)
    return round(number / MIB, 2) if number is not None else None


def collect_nvidia(args):
    """多次采样 --query-gpu 求 util 均值/极值；再用 --query-compute-apps 拿进程→卡映射。"""
    per_index = {}
    order = []
    driver = None
    for sample in range(args.samples):
        proc = _run(_nvidia_query(GPU_FIELDS))
        if proc is None or proc.returncode != 0:
            raise GpuError("nvidia-smi 查询失败: %s" % _visibility_hint(), 3)
        for row in _csv_rows(proc.stdout):
            if len(row) < 8:
                continue
            index = int(row[0])
            if index not in per_index:
                per_index[index] = {
                    "index": index,
                    "uuid": row[1],
                    "name": row[2],
                    "mem_total_mib": _num(row[5]),
                    "pstate": row[9] if len(row) > 9 else None,
                    "util": [],
                    "mem_used": [],
                    "temp": [],
                    "power": [],
                }
                order.append(index)
            gpu = per_index[index]
            gpu["util"].append(_num(row[3]))
            gpu["mem_used"].append(_num(row[4]))
            gpu["temp"].append(_num(row[6]))
            gpu["power"].append(_num(row[7]))
            if len(row) > 8 and row[8]:
                driver = row[8]
        if sample + 1 < args.samples:
            time.sleep(max(0.0, args.interval))

    apps = []
    proc = _run(_nvidia_query(APP_FIELDS, apps=True))
    if proc is not None and proc.returncode == 0:
        for row in _csv_rows(proc.stdout):
            if len(row) < 4:
                continue
            apps.append({
                "gpu_uuid": row[0],
                "pid": int(_num(row[1]) or -1),
                "used_mib": _num(row[2]),
                "name": row[3],
            })

    gpus = []
    for index in order:
        raw = per_index[index]
        util = [v for v in raw["util"] if v is not None]
        temps = [v for v in raw["temp"] if v is not None]
        powers = [v for v in raw["power"] if v is not None]
        mem_used = [v for v in raw["mem_used"] if v is not None]
        used_mib = max(mem_used) if mem_used else None
        total_mib = raw["mem_total_mib"]
        gpus.append({
            "index": index,
            "uuid": raw["uuid"],
            "name": raw["name"],
            "pstate": raw["pstate"],
            "util_mean": round(sum(util) / len(util), 1) if util else None,
            "util_min": min(util) if util else None,
            "util_max": max(util) if util else None,
            "mem_used_g": round(used_mib / MIB, 2) if used_mib is not None else None,
            "mem_total_g": round(total_mib / MIB, 2) if total_mib else None,
            "mem_pct": round(used_mib / total_mib * 100.0, 1) if used_mib is not None and total_mib else None,
            "mem_free_g": round((total_mib - used_mib) / MIB, 2) if used_mib is not None and total_mib else None,
            "temp_min": min(temps) if temps else None,
            "temp_max": max(temps) if temps else None,
            "power_w": round(sum(powers) / len(powers), 1) if powers else None,
            "samples": len(raw["util"]),
        })
    meta = {
        "backend": "nvidia",
        "driver": driver,
        "gpu_model": gpus[0]["name"] if gpus else None,
        "samples": args.samples,
        "interval": args.interval,
    }
    return gpus, apps, meta


def collect_amd(args):
    """AMD 基础支持：只取 util / 显存 / 温度 / 进程，字段缺失的段显示 (无)。"""
    proc = _run(["rocm-smi", "--showuse", "--showmeminfo", "vram", "--json"])
    if proc is None or proc.returncode != 0:
        raise GpuError("rocm-smi 不可用或返回非 0", 1)
    try:
        data = json.loads(proc.stdout)
    except ValueError as exc:
        raise GpuError("rocm-smi JSON 解析失败: %s" % exc, 1)
    gpus = []
    apps = []
    for index, (_, card) in enumerate(sorted(data.items())):
        vram = card.get("VRAM", {}) or card.get("vram", {}) or {}
        total = _num(vram.get("total"))
        used = _num(vram.get("used"))
        util = _num(card.get("GPU use (%)"))
        temperature = _num(card.get("Temperature (Sensor edge) (C)"))
        gpus.append({
            "index": index,
            "uuid": None,
            "name": "AMD %s" % card.get("card series", "").strip(),
            "pstate": None,
            "util_mean": util, "util_min": util, "util_max": util,
            "mem_used_g": round(used / 1024.0 ** 3, 2) if used is not None else None,
            "mem_total_g": round(total / 1024.0 ** 3, 2) if total is not None else None,
            "mem_pct": round(used / total * 100.0, 1) if used is not None and total else None,
            "mem_free_g": round((total - used) / 1024.0 ** 3, 2) if used is not None and total else None,
            "temp_min": temperature, "temp_max": temperature,
            "power_w": None,
            "samples": 1,
        })
        for pid, info in (card.get("Processes", {}) or {}).items():
            apps.append({
                "gpu_uuid": str(index),
                "pid": int(pid),
                "used_mib": (_num(info.get("vram", 0)) or 0) * 1024.0 ** 2,
                "name": info.get("name", "?"),
            })
    uuid_to_index = {gpu["uuid"]: gpu["index"] for gpu in gpus}
    for app in apps:
        app["gpu_index"] = uuid_to_index.get(app["gpu_uuid"])
    meta = {"backend": "amd", "driver": None,
            "gpu_model": gpus[0]["name"] if gpus else None,
            "samples": 1, "interval": 0.0}
    return gpus, apps, meta


# --------------------------------------------------------------------------- #
# 采集：进程身份（/proc）
# --------------------------------------------------------------------------- #
def _proc_elapsed(pid):
    """进程已运行秒数：/proc/uptime - starttime/CLK_TCK。"""
    try:
        with open("/proc/%d/stat" % pid, "r") as handle:
            data = handle.read()
        rest = data[data.rindex(")") + 2:].split()
        start_ticks = int(rest[19])
        clock = float(os.sysconf("SC_CLK_TCK"))
        with open("/proc/uptime", "r") as handle:
            uptime = float(handle.read().split()[0])
        return max(0.0, uptime - start_ticks / clock)
    except (OSError, ValueError, IndexError):
        return None


def _proc_env(pid, keys):
    values = {}
    try:
        with open("/proc/%d/environ" % pid, "rb") as handle:
            raw = handle.read()
    except OSError:
        return values
    wanted = set(keys)
    for item in raw.split(b"\0"):
        if b"=" not in item:
            continue
        key, value = item.split(b"=", 1)
        key = key.decode("utf-8", "replace")
        if key in wanted:
            values[key] = value.decode("utf-8", "replace")
    return values


def proc_info(pid, light=False):
    """进程 → 用户 / 完整命令行 / cwd / 运行时长 / 分布式 rank（light=True 只取用户与运行时长）。"""
    info = {"pid": pid, "user": "?", "cmd": "", "cwd": "", "proc_name": "?",
            "elapsed_s": None, "rank": None, "world_size": None}
    try:
        info["user"] = pwd.getpwuid(os.stat("/proc/%d" % pid).st_uid).pw_name
    except (OSError, KeyError):
        pass
    info["elapsed_s"] = _proc_elapsed(pid)
    if light:
        return info
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as handle:
            raw = [part for part in handle.read().rstrip(b"\0").split(b"\0") if part]
        if raw:
            info["proc_name"] = os.path.basename(raw[0].decode("utf-8", "replace"))
        info["cmd"] = " ".join(part.decode("utf-8", "replace") for part in raw)
    except OSError:
        pass
    try:
        info["cwd"] = os.readlink("/proc/%d/cwd" % pid)
    except OSError:
        pass
    env = _proc_env(pid, ("RANK", "LOCAL_RANK", "WORLD_SIZE", "MASTER_ADDR"))
    rank = env.get("RANK") or env.get("LOCAL_RANK")
    if rank is not None:
        info["rank"] = rank
    world = env.get("WORLD_SIZE")
    if world is not None:
        info["world_size"] = world
    return info


SCRIPT_SUFFIXES = (".py", ".sh")
CONFIG_SUFFIXES = (".yaml", ".yml", ".json", ".toml")
CONFIG_FLAGS = ("--config_yaml", "--config", "--cfg", "-c")


def find_entry(cmd):
    """从命令行里挑出入口脚本与配置文件（含 `--config=path` 形式）。"""
    script = cfg = None
    tokens = cmd.split()
    for position, token in enumerate(tokens):
        value = None
        for flag in CONFIG_FLAGS:
            if token == flag and position + 1 < len(tokens):
                value = tokens[position + 1]
            elif token.startswith(flag + "="):
                value = token.split("=", 1)[1]
        if value and value.endswith(CONFIG_SUFFIXES) and cfg is None:
            cfg = value
        if script is None and token.endswith(SCRIPT_SUFFIXES):
            script = token
    return script, cfg


def enrich_procs(apps, gpus, args):
    """把 nvidia-smi 的 pid 补成「用户 + 命令行 + 运行时长」；--no-procs 时只计数。"""
    uuid_to_index = {gpu["uuid"]: gpu["index"] for gpu in gpus if gpu.get("uuid")}
    procs = []
    for app in apps:
        gpu_index = app.get("gpu_index")
        if gpu_index is None and app.get("gpu_uuid") is not None:
            gpu_index = uuid_to_index.get(app["gpu_uuid"])
        if gpu_index is None:
            continue
        if args.no_procs:
            info = proc_info(app["pid"], light=True)
            procs.append({
                "gpu": gpu_index, "pid": app["pid"], "user": info["user"],
                "proc_name": os.path.basename(app.get("name") or "?"),
                "used_mem_g": _mib_to_gib(app.get("used_mib")),
                "cmd": "", "cwd": "", "elapsed_s": info["elapsed_s"], "rank": None,
                "world_size": None, "script": None, "cfg": None,
            })
            continue
        info = proc_info(app["pid"])
        if not info["cmd"]:
            info["proc_name"] = app.get("name") or info["proc_name"]
        script, cfg = find_entry(info["cmd"])
        procs.append({
            "gpu": gpu_index,
            "pid": app["pid"],
            "user": info["user"],
            "proc_name": info["proc_name"],
            "used_mem_g": _mib_to_gib(app.get("used_mib")),
            "cmd": info["cmd"],
            "cwd": info["cwd"],
            "elapsed_s": info["elapsed_s"],
            "rank": info["rank"],
            "world_size": info["world_size"],
            "script": script,
            "cfg": cfg,
        })
    for gpu in gpus:
        gpu["proc_count"] = sum(1 for proc in procs if proc["gpu"] == gpu["index"])
    return procs


def _abs_config(cfg, cwd):
    if not cfg:
        return None
    if os.path.isabs(cfg):
        return cfg
    if cwd:
        return os.path.normpath(os.path.join(cwd, cfg))
    return cfg


# --------------------------------------------------------------------------- #
# 采集：任务 / ETA / 磁盘
# --------------------------------------------------------------------------- #
def build_jobs(procs, args):
    """按「入口脚本 + 配置文件」把进程聚成一个任务，再给它找日志、算 ETA。"""
    if args.no_eta:
        return []
    groups = {}
    for proc in procs:
        if not proc.get("script") and not proc.get("cfg"):
            continue
        cfg = _abs_config(proc.get("cfg"), proc.get("cwd"))
        key = (proc.get("script") or "", cfg or "")
        group = groups.setdefault(key, {
            "script": proc.get("script"), "config": cfg,
            "cwd": proc.get("cwd"), "pids": [], "gpus": set(),
            "users": set(), "max_elapsed": 0.0,
        })
        group["pids"].append(proc["pid"])
        group["gpus"].add(proc["gpu"])
        group["users"].add(proc["user"])
        if proc.get("elapsed_s") and proc["elapsed_s"] > group["max_elapsed"]:
            group["max_elapsed"] = proc["elapsed_s"]

    jobs = []
    for group in groups.values():
        log_info = {"log": args.log, "run_dir": None, "run_root": None, "run_id": None}
        if not args.log:
            log_info = trainlog.find_job_log(
                config_path=group["config"], cwd=group["cwd"], age_h=args.log_age_hours)
        job = {
            "id": None,
            "user": sorted(group["users"])[0] if group["users"] else "?",
            "gpus": sorted(group["gpus"]),
            "proc_count": len(group["pids"]),
            "script": group["script"],
            "config": group["config"],
            "cwd": group["cwd"],
            "elapsed_s": round(group["max_elapsed"], 1) if group["max_elapsed"] else None,
            "log": log_info.get("log"),
            "run_dir": log_info.get("run_dir"),
            "run_root": log_info.get("run_root"),
            "cur_step": None, "max_steps": None, "step_time_s": None,
            "max_steps_source": None, "step_time_source": None,
            "eta_s": None, "eta_source": None, "pct": None,
            "loss": None, "grad_norm": None, "val_loss": None,
            "log_age_s": None, "val_log": None,
        }
        if job["log"]:
            job["id"] = trainlog.job_id_from_log(job["log"], log_info.get("run_id"))
            config_max_steps = None
            if group["config"]:
                raw = trainlog.read_config_values(group["config"]).get("max_train_steps")
                if raw and raw.strip().isdigit():
                    config_max_steps = int(raw.strip())
            try:
                progress = trainlog.parse_log_file(job["log"],
                                                   max_steps=args.max_steps,
                                                   step_time=args.step_time,
                                                   fallback_max_steps=config_max_steps)
                job.update({
                    "cur_step": progress["cur_step"],
                    "max_steps": progress["max_steps"],
                    "max_steps_source": progress["max_steps_source"],
                    "step_time_s": progress["step_time_s"],
                    "step_time_source": progress["step_time_source"],
                    "eta_s": progress["eta_s"],
                    "eta_source": progress["eta_source"],
                    "pct": progress["pct"],
                    "loss": progress["loss"],
                    "grad_norm": progress["grad_norm"],
                    "log_age_s": round(progress["log_age_s"], 1) if progress["log_age_s"] is not None else None,
                })
            except OSError:
                pass
            summary = trainlog.find_summary(job["log"])
            if summary:
                job["val_log"] = summary
                job["val_loss"] = trainlog.read_summary(summary)["val_loss"]
        if not job["id"]:
            script = os.path.basename(job["script"] or "job")
            job["id"] = script
        if job["eta_s"] is not None:
            job["eta_at"] = time.strftime("%H:%M:%S", time.localtime(time.time() + job["eta_s"]))
        jobs.append(job)

    jobs.sort(key=lambda item: (item["eta_s"] is None, item["eta_s"] or 0))
    return jobs


def collect_disks(jobs, args):
    """统计任务日志所在的盘（同一块盘只报一次），给「还能不能存」一个判据。"""
    candidates = [args.disk] if args.disk else []
    for job in jobs:
        if job.get("log"):
            candidates.append(os.path.dirname(job["log"]))
    disks = []
    seen = set()
    for path in candidates:
        try:
            device = os.stat(path).st_dev
            stat = os.statvfs(path)
        except OSError:
            continue
        if device in seen:
            continue
        seen.add(device)
        total = stat.f_blocks * stat.f_frsize
        free = stat.f_bfree * stat.f_frsize
        avail = stat.f_bavail * stat.f_frsize
        if not total:
            continue
        used = total - free
        disks.append({
            "path": path,
            "total_g": round(total / 1024.0 ** 3, 1),
            "used_g": round(used / 1024.0 ** 3, 1),
            "avail_g": round(avail / 1024.0 ** 3, 1),
            "pct": round(used * 100.0 / total, 1),
        })
    return disks


# --------------------------------------------------------------------------- #
# 采集：用户汇总 / 告警
# --------------------------------------------------------------------------- #
def summarize_users(procs):
    users = {}
    for proc in procs:
        if proc["user"] == "?":
            continue
        entry = users.setdefault(proc["user"], {
            "gpu_count": 0, "gpus": set(), "mem_g": 0.0,
            "proc_count": 0, "max_elapsed_s": 0.0,
        })
        entry["gpus"].add(proc["gpu"])
        entry["mem_g"] += proc.get("used_mem_g") or 0.0
        entry["proc_count"] += 1
        if proc.get("elapsed_s") and proc["elapsed_s"] > entry["max_elapsed_s"]:
            entry["max_elapsed_s"] = proc["elapsed_s"]
    out = {}
    for user, entry in users.items():
        out[user] = {
            "gpu_count": len(entry["gpus"]),
            "gpus": sorted(entry["gpus"]),
            "mem_g": round(entry["mem_g"], 1),
            "proc_count": entry["proc_count"],
            "max_elapsed_s": round(entry["max_elapsed_s"], 1) if entry["max_elapsed_s"] else None,
        }
    return out


def build_alerts(snapshot, args):
    alerts = []
    for gpu in snapshot["gpus"]:
        util = gpu.get("util_mean")
        mem = gpu.get("mem_used_g") or 0.0
        if gpu.get("proc_count") and util is not None and util <= args.stuck_util and mem >= args.stuck_mem_g:
            alerts.append({
                "level": "error", "code": "STUCK", "gpu": gpu["index"],
                "message": "占卡不跑：显存 %.1fG 但 util 均值 %.0f%%（采样 %d 次）"
                           % (mem, util, gpu.get("samples") or args.samples),
            })
        if gpu.get("mem_pct") is not None and gpu["mem_pct"] >= args.vram_warn_pct:
            alerts.append({
                "level": "warn", "code": "VRAM_WALL", "gpu": gpu["index"],
                "message": "显存贴墙：%.1f/%.1fG（%.0f%%），再涨就 OOM"
                           % (gpu["mem_used_g"], gpu["mem_total_g"], gpu["mem_pct"]),
            })
        if gpu.get("temp_max") is not None and gpu["temp_max"] >= args.temp_warn_c:
            alerts.append({
                "level": "warn", "code": "HOT", "gpu": gpu["index"],
                "message": "温度 %dC ≥ %dC，注意降频" % (gpu["temp_max"], args.temp_warn_c),
            })
        if gpu.get("proc_count") and util is not None and 0 < util < args.low_util:
            alerts.append({
                "level": "info", "code": "LOW_UTIL", "gpu": gpu["index"],
                "message": "util 均值 %.0f%% 偏低：可能在等数据 / 通信，或采样期内有空档" % util,
            })
    for job in snapshot["jobs"]:
        if job.get("log_age_s") is not None and job["log_age_s"] > args.log_stale_min * 60:
            alerts.append({
                "level": "warn", "code": "STALLED",
                "message": "任务 %s 的日志已 %s 没更新：训练可能卡住"
                           % (job["id"], trainlog.format_duration_short(job["log_age_s"])),
            })
        if job.get("eta_s") is not None and job["eta_s"] <= args.eta_near_min * 60:
            alerts.append({
                "level": "info", "code": "ETA_NEAR",
                "message": "任务 %s 剩 %s，即将释放 %d 张卡"
                           % (job["id"], trainlog.format_duration_short(job["eta_s"]), len(job["gpus"])),
            })
        if job.get("log") and job.get("eta_s") is None:
            alerts.append({
                "level": "warn", "code": "NO_ETA",
                "message": "任务 %s 有日志但算不出 ETA（缺总步数/步时），用 --max-steps/--step-time 补"
                           % job["id"],
            })
    for disk in snapshot["disks"]:
        if disk["pct"] >= args.disk_warn_pct:
            alerts.append({
                "level": "warn", "code": "DISK_HIGH",
                "message": "%s 已用 %.0f%%，剩 %s" % (disk["path"], disk["pct"], _fmt_disk(disk["avail_g"])),
            })
    return alerts


def collect(args):
    backend = find_backend()
    if backend is None:
        raise GpuError("找不到 nvidia-smi 或 rocm-smi（本机无 GPU 或驱动未装）", 1)
    if backend == "nvidia":
        gpus, apps, meta = collect_nvidia(args)
    else:
        gpus, apps, meta = collect_amd(args)
    procs = enrich_procs(apps, gpus, args)
    jobs = build_jobs(procs, args)
    snapshot = {
        "schema_version": SCHEMA_VERSION,
        "template_version": TEMPLATE_VERSION,
        "tool": "gpu-status",
        "collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "host": {
            "name": socket.gethostname(),
            "backend": meta["backend"],
            "driver": meta["driver"],
            "gpu_model": meta["gpu_model"],
            "gpu_count": len(gpus),
            "samples": meta["samples"],
            "interval": meta["interval"],
        },
        "gpus": gpus,
        "procs": procs,
        "users": summarize_users(procs),
        "idle_gpus": [gpu["index"] for gpu in gpus if not gpu.get("proc_count")],
        "jobs": jobs,
        "disks": collect_disks(jobs, args),
        "alerts": [],
        "filters": {"no_procs": bool(args.no_procs), "no_eta": bool(args.no_eta)},
    }
    snapshot["alerts"] = build_alerts(snapshot, args)
    return snapshot


# --------------------------------------------------------------------------- #
# 渲染：固定模板
# --------------------------------------------------------------------------- #
def _width(text):
    """显示宽度：CJK 全角算 2 列，否则中文表头会歪。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in str(text))


def _pad(text, width, align="l"):
    text = str(text)
    space = max(0, width - _width(text))
    if align == "r":
        return " " * space + text
    return text + " " * space


def _table(headers, rows, aligns=None):
    aligns = aligns or ["l"] * len(headers)
    widths = [_width(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], _width(cell))
    lines = ["  ".join(_pad(h, widths[i]) for i, h in enumerate(headers)).rstrip()]
    for row in rows:
        lines.append("  ".join(_pad(c, widths[i], aligns[i]) for i, c in enumerate(row)).rstrip())
    return lines


def _fmt_g(value):
    return "-" if value is None else "%.1fG" % value


def _fmt_range(low, high, unit="C"):
    if low is None or high is None:
        return "-"
    return "%d%s" % (low, unit) if low == high else "%d-%d%s" % (low, high, unit)


def _fmt_disk(gib):
    """磁盘量按量级选单位（内部统一用 GiB）。"""
    if gib is None:
        return "-"
    if gib >= 1024:
        return "%.1fT" % (gib / 1024.0)
    return "%.0fG" % gib


def _fmt_num(value, digits=5):
    if value is None:
        return "-"
    if value == 0:
        return "0"
    if abs(value) >= 1e-3:
        return ("%%.%df" % digits) % value
    return "%.2e" % value


def _shorten(text, limit=64):
    text = str(text)
    return text if _width(text) <= limit else "…" + text[-(limit - 1):]


def _short_path(path, limit=52):
    """长路径只留「…/上一级/文件名」，保住可辨认的文件名。"""
    if not path or _width(path) <= limit:
        return path or ""
    base = os.path.basename(path)
    parent = os.path.basename(os.path.dirname(path))
    candidate = "…/%s/%s" % (parent, base)
    if _width(candidate) <= limit:
        return candidate
    return "…/" + base[-(limit - 3):]


def _section(lines, title):
    """模板里唯一的加段入口：段名与顺序只由 SECTION_ORDER 决定。"""
    lines.append("")
    lines.append("=== %s ===" % title)


def _by_gpu(procs):
    counts = {}
    for proc in procs:
        counts[proc.get("gpu")] = counts.get(proc.get("gpu"), 0) + 1
    return counts


def _gpu_proc_count(gpu, counts):
    if gpu.get("proc_count") is not None:
        return gpu["proc_count"]
    return counts.get(gpu.get("index"), 0)


def _conclusion_users(users):
    if not users:
        return NO_DATA % "没有进程占卡"
    names = sorted(users, key=lambda name: (-users[name].get("gpu_count", 0), name))
    return ", ".join(
        "%s %d卡/%.1fG" % (name, users[name].get("gpu_count", 0), users[name].get("mem_g") or 0.0)
        for name in names
    )


def _conclusion_scripts(jobs, procs):
    """「跑的什么」按「用户 + 脚本/配置」去重；没有聚好的任务时退回进程命令行。"""
    items = []
    for job in jobs:
        detail = os.path.basename(job.get("script") or "") or "?"
        if job.get("config"):
            detail += " (%s)" % os.path.basename(job["config"])
        item = "%s: %s" % (job.get("user") or "?", detail)
        if item not in items:
            items.append(item)
    if not items:
        for proc in procs:
            detail = os.path.basename(proc.get("script") or "") or (proc.get("proc_name") or "?")
            if proc.get("cfg"):
                detail += " (%s)" % os.path.basename(proc["cfg"])
            item = "%s: %s" % (proc.get("user") or "?", detail)
            if item not in items:
                items.append(item)
    if not items:
        return NO_DATA % "没有识别到脚本入口/配置"
    text = " | ".join(items[:4])
    if len(items) > 4:
        text += " …(+%d)" % (len(items) - 4)
    return text


def _conclusion_cards(gpus, busy, idle):
    if not gpus:
        return NO_DATA % "未发现 GPU 设备"
    memory = sum(gpu.get("mem_used_g") or 0.0 for gpu in gpus)
    temps = [gpu["temp_max"] for gpu in gpus if gpu.get("temp_max") is not None]
    idle_text = " ".join("GPU%s" % index for index in idle) if idle else "无"
    return "%d/%d 卡被占, 空闲卡: %s | 显存合计 %.1fG | 最高温度 %s" % (
        busy, len(gpus), idle_text, memory, "%dC" % max(temps) if temps else "-")


def _conclusion_eta(jobs):
    if not jobs:
        return NO_DATA % "没有训练任务（进程里没有脚本入口/配置，或用 --log 指定日志）"
    timed = [job for job in jobs if job.get("eta_s") is not None]
    if not timed:
        return "无法估算（全部 %d 个任务都缺总步数/步时；用 --max-steps/--step-time 补）" % len(jobs)
    worst = max(timed, key=lambda job: job["eta_s"])
    text = "%s %s (预计结束 %s)" % (
        worst.get("id") or "?", trainlog.format_duration(worst["eta_s"]),
        worst.get("eta_at") or "-")
    missing = len(jobs) - len(timed)
    if missing:
        text += " | 另有 %d 个任务无 ETA" % missing
    return text


def render(snapshot, full=False, user=None):
    """按 SECTION_ORDER 渲染固定模板：段不增删、顺序不变、空数据写「(无: 原因)」。"""
    host = snapshot.get("host") or {}
    gpus = snapshot.get("gpus") or []
    all_procs = snapshot.get("procs") or []
    all_jobs = snapshot.get("jobs") or []
    disks = snapshot.get("disks") or []
    alerts = snapshot.get("alerts") or []
    filters = snapshot.get("filters") or {}

    procs = all_procs
    jobs = all_jobs
    if user:
        procs = [proc for proc in procs if proc.get("user") == user]
        jobs = [job for job in jobs if job.get("user") == user]
    users = summarize_users(procs) if user else snapshot.get("users")
    if users is None:
        users = summarize_users(procs)

    counts = _by_gpu(all_procs)
    busy = len([gpu for gpu in gpus if _gpu_proc_count(gpu, counts)])
    idle = [gpu["index"] for gpu in gpus if not _gpu_proc_count(gpu, counts)]

    lines = ["GPU 状态报告 · gpu-status v%s · 模板 v%d"
             % (snapshot.get("schema_version") or SCHEMA_VERSION, TEMPLATE_VERSION)]

    # ---------- 结论：四问四答（agent 直接引这四行） ----------
    _section(lines, "结论")
    lines.append("谁在占卡: %s" % _conclusion_users(users))
    lines.append("跑的什么: %s" % _conclusion_scripts(jobs, procs))
    lines.append("卡况: %s" % _conclusion_cards(gpus, busy, idle))
    lines.append("还剩多久: %s" % _conclusion_eta(jobs))

    # ---------- 摘要 ----------
    _section(lines, "摘要")
    mem_total = gpus[0].get("mem_total_g") if gpus else None
    lines.append("主机: %s | 显卡: %d × %s%s | 驱动: %s | 采样: %d 次 × %.1fs | %s"
                 % (host.get("name") or "?", len(gpus), host.get("gpu_model") or "?",
                    " (%.1fG/卡)" % mem_total if mem_total else "",
                    host.get("driver") or "-", host.get("samples") or 1,
                    host.get("interval") or 0.0,
                    snapshot.get("collected_at") or "-"))
    errors = len([alert for alert in alerts if alert.get("level") == "error"])
    lines.append("忙闲: %d/%d 卡被占, 空闲 %d | 用户: %d 个 | 训练任务: %d 个 | 告警: %d 条 (error %d)"
                 % (busy, len(gpus), len(idle), len(users), len(jobs), len(alerts), errors))
    if user:
        lines.append("筛选: 仅 USER=%s 的进程/任务（显卡、磁盘、告警为全局）" % user)

    # ---------- 1) 显卡 ----------
    _section(lines, "1) 显卡")
    if gpus:
        rows = []
        for gpu in gpus:
            util = "-"
            if gpu.get("util_mean") is not None:
                util = "%d%%" % round(gpu["util_mean"])
                if gpu.get("util_min") is not None and gpu["util_min"] != gpu["util_max"]:
                    util += " (%d/%d)" % (gpu["util_min"], gpu["util_max"])
            memory = "-"
            if gpu.get("mem_used_g") is not None and gpu.get("mem_total_g") is not None:
                memory = "%.1f/%.1fG" % (gpu["mem_used_g"], gpu["mem_total_g"])
            rows.append([
                gpu["index"], gpu.get("name") or "?",
                util, memory,
                "-" if gpu.get("mem_pct") is None else "%.0f%%" % gpu["mem_pct"],
                _fmt_g(gpu.get("mem_free_g")),
                _fmt_range(gpu.get("temp_min"), gpu.get("temp_max")),
                "-" if gpu.get("power_w") is None else "%.0fW" % gpu["power_w"],
                gpu.get("pstate") or "-",
                _gpu_proc_count(gpu, counts),
            ])
        lines.extend(_table(
            ["idx", "型号", "util", "显存(已用/总)", "占比", "余量", "温度", "功耗", "pstate", "进程"],
            rows,
            aligns=["r", "l", "r", "r", "r", "r", "r", "r", "l", "r"],
        ))
        if (host.get("samples") or 1) > 1:
            lines.append("注: util 为 %d 次采样均值(最低/最高)；单次采样在 step 边界会掉到 30%% 左右，属正常。"
                         % host["samples"])
    else:
        lines.append(NO_DATA % "未发现 GPU 设备")

    # ---------- 2) 进程与脚本 ----------
    _section(lines, "2) 进程与脚本")
    if procs:
        rows = []
        for proc in procs:
            entry = proc.get("script") or ""
            config = proc.get("cfg") or ""
            if full and proc.get("cmd"):
                entry = proc["cmd"]
            elif not entry:
                entry = _shorten(proc.get("cmd") or proc.get("proc_name") or "?", 60)
            detail = entry
            if not full and config:
                detail = "%s (%s)" % (entry, _short_path(config, 52))
            rank = "-"
            if proc.get("rank") is not None:
                rank = "%s/%s" % (proc["rank"], proc.get("world_size") or "?")
            rows.append([
                proc["gpu"], proc["pid"], proc.get("user") or "?",
                _fmt_g(proc.get("used_mem_g")),
                trainlog.format_duration_short(proc.get("elapsed_s")),
                rank, detail,
            ])
        lines.extend(_table(
            ["GPU", "PID", "USER", "显存", "运行", "rank", "入口 (配置)"],
            rows,
            aligns=["r", "r", "l", "r", "r", "r", "l"],
        ))
    elif filters.get("no_procs"):
        lines.append(NO_DATA % "已用 --no-procs 跳过 /proc 采集，只剩进程名")
    elif user:
        lines.append(NO_DATA % "该用户没有占卡进程")
    else:
        lines.append(NO_DATA % "没有进程占卡")

    # ---------- 3) 按用户汇总 ----------
    _section(lines, "3) 按用户汇总")
    if users:
        rows = []
        for name in sorted(users):
            entry = users[name]
            rows.append([
                name, entry.get("gpu_count", 0),
                "%.1fG" % (entry.get("mem_g") or 0.0),
                entry.get("proc_count", 0),
                trainlog.format_duration_short(entry.get("max_elapsed_s")),
            ])
        rows.sort(key=lambda row: (-row[1], -float(row[2][:-1])))
        lines.extend(_table(["USER", "卡数", "显存合计", "进程", "最长运行"], rows,
                            aligns=["l", "r", "r", "r", "r"]))
    else:
        lines.append(NO_DATA % "没有可汇总的占卡用户")

    # ---------- 4) 空闲卡 ----------
    _section(lines, "4) 空闲卡")
    if not gpus:
        lines.append(NO_DATA % "未发现 GPU 设备")
    elif idle:
        lines.append(" ".join("GPU%s" % index for index in idle) + "   (共 %d 张可用)" % len(idle))
    else:
        lines.append(NO_DATA % ("%d/%d 卡全忙" % (busy, len(gpus))))

    # ---------- 5) 训练任务与 ETA ----------
    _section(lines, "5) 训练任务与 ETA")
    if jobs:
        rows = []
        for job in jobs:
            step = "-"
            if job.get("cur_step") is not None:
                step = "%s/%s" % (job["cur_step"], job.get("max_steps") or "?")
            rows.append([
                _shorten(job.get("id") or "?", 34),
                step,
                "-" if job.get("pct") is None else "%.1f%%" % job["pct"],
                "-" if not job.get("step_time_s") else "%.2fs" % job["step_time_s"],
                trainlog.format_duration_short(job.get("elapsed_s")),
                trainlog.format_duration(job.get("eta_s")),
                _fmt_num(job.get("loss")),
                _fmt_num(job.get("val_loss")),
                job.get("eta_at") or "-",
            ])
        lines.extend(_table(
            ["任务", "当前/总步", "进度", "步时", "已运行", "剩余", "loss", "val_loss", "预计结束"],
            rows,
            aligns=["l", "r", "r", "r", "r", "r", "r", "r", "r"],
        ))
        for job in jobs:
            pieces = []
            if job.get("config"):
                pieces.append("cfg: %s" % job["config"])
            if job.get("log"):
                pieces.append("log: %s" % job["log"])
            if job.get("max_steps") is not None and job.get("max_steps_source"):
                pieces.append("总步数来源: %s" % trainlog.source_label(job["max_steps_source"]))
            if job.get("eta_source") == "tqdm":
                pieces.append("ETA 来源: 进度条兜底")
            if pieces:
                lines.append("  · %s  ← %s" % (job.get("id") or "?", " | ".join(pieces)))
    elif filters.get("no_eta"):
        lines.append(NO_DATA % "已用 --no-eta 跳过日志发现与 ETA")
    else:
        lines.append(NO_DATA % "进程里没有脚本入口/配置，或用 --log 指定日志")

    # ---------- 6) 磁盘 ----------
    _section(lines, "6) 磁盘")
    if disks:
        rows = []
        for disk in disks:
            rows.append([
                disk["path"], _fmt_disk(disk["total_g"]),
                _fmt_disk(disk["used_g"]), "%.0f%%" % disk["pct"],
                _fmt_disk(disk["avail_g"]),
            ])
        lines.extend(_table(["挂载点/目录", "总量", "已用", "占比", "剩余"], rows,
                            aligns=["l", "r", "r", "r", "r"]))
    else:
        lines.append(NO_DATA % "没有可统计的日志目录，可用 --disk <路径> 指定")

    # ---------- 7) 告警 ----------
    _section(lines, "7) 告警")
    if alerts:
        for alert in alerts:
            tag = alert.get("gpu")
            prefix = "GPU%s " % tag if tag is not None else ""
            lines.append("[%s] %s %s%s" % (alert.get("level", "warn"),
                                           alert.get("code", "?"), prefix,
                                           alert.get("message", "")))
    else:
        lines.append(NO_DATA % "未触发任何告警")
    return "\n".join(lines)


def empty_snapshot():
    """空快照：--template 与 selftest 用，保证「没数据时模板也不缺段」。"""
    return {
        "schema_version": SCHEMA_VERSION,
        "template_version": TEMPLATE_VERSION,
        "tool": "gpu-status",
        "collected_at": "-",
        "host": {"name": "-", "backend": None, "driver": None, "gpu_model": None,
                 "gpu_count": 0, "samples": 0, "interval": 0.0},
        "gpus": [], "procs": [], "users": {}, "idle_gpus": [],
        "jobs": [], "disks": [], "alerts": [],
        "filters": {"no_procs": False, "no_eta": False},
    }


def demo_snapshot(args=None):
    """内置样例：三张卡——一张在训练、一张空、一张「占卡不跑」，用来演示模板与告警。"""
    now = time.time()
    snapshot = {
        "schema_version": SCHEMA_VERSION,
        "template_version": TEMPLATE_VERSION,
        "tool": "gpu-status",
        "collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)),
        "host": {"name": "demo-host", "backend": "nvidia", "driver": "5xx.xx",
                 "gpu_model": "NVIDIA GeForce RTX 4090", "gpu_count": 3,
                 "samples": 3, "interval": 1.0},
        "gpus": [
            {"index": 0, "uuid": "GPU-0", "name": "NVIDIA GeForce RTX 4090", "pstate": "P2",
             "util_mean": 88.0, "util_min": 55, "util_max": 100,
             "mem_used_g": 10.0, "mem_total_g": 24.0, "mem_pct": 41.7, "mem_free_g": 14.0,
             "temp_min": 41, "temp_max": 50, "power_w": 109.0, "samples": 3, "proc_count": 1},
            {"index": 1, "uuid": "GPU-1", "name": "NVIDIA GeForce RTX 4090", "pstate": "P8",
             "util_mean": 0.0, "util_min": 0, "util_max": 0,
             "mem_used_g": 0.0, "mem_total_g": 24.0, "mem_pct": 0.0, "mem_free_g": 24.0,
             "temp_min": 30, "temp_max": 30, "power_w": 20.0, "samples": 3, "proc_count": 0},
            {"index": 2, "uuid": "GPU-2", "name": "NVIDIA GeForce RTX 4090", "pstate": "P8",
             "util_mean": 1.3, "util_min": 0, "util_max": 4,
             "mem_used_g": 21.7, "mem_total_g": 24.0, "mem_pct": 90.4, "mem_free_g": 2.3,
             "temp_min": 38, "temp_max": 39, "power_w": 45.0, "samples": 3, "proc_count": 1},
        ],
        "procs": [
            {"gpu": 0, "pid": 4242, "user": "alice", "proc_name": "python3",
             "used_mem_g": 10.0, "cmd": "python3 train.py --config cfg/a.yaml",
             "cwd": "/data/exp/a", "elapsed_s": 41820.0, "rank": "0", "world_size": "8",
             "script": "train.py", "cfg": "cfg/a.yaml"},
            {"gpu": 2, "pid": 7777, "user": "bob", "proc_name": "python3",
             "used_mem_g": 21.7, "cmd": "python3 infer.py",
             "cwd": "/data/exp/b", "elapsed_s": 5400.0, "rank": None, "world_size": None,
             "script": "infer.py", "cfg": None},
        ],
        "users": {
            "alice": {"gpu_count": 1, "gpus": [0], "mem_g": 10.0, "proc_count": 1, "max_elapsed_s": 41820.0},
            "bob": {"gpu_count": 1, "gpus": [2], "mem_g": 21.7, "proc_count": 1, "max_elapsed_s": 5400.0},
        },
        "idle_gpus": [1],
        "jobs": [{
            "id": "demo_run", "user": "alice", "gpus": [0], "proc_count": 1,
            "script": "train.py", "config": "/data/exp/a/cfg/a.yaml", "cwd": "/data/exp/a",
            "elapsed_s": 41820.0, "log": "/data/exp/a/train.log", "run_dir": "/data/exp/a",
            "cur_step": 18751, "max_steps": 20000, "step_time_s": 2.29,
            "max_steps_source": "config", "step_time_source": "timing/model", "pct": 93.8,
            "eta_s": 2866.0, "eta_source": "steps", "eta_at": time.strftime(
                "%H:%M:%S", time.localtime(now + 2866)), "loss": 0.0023563,
            "grad_norm": 0.18662, "val_loss": 0.000407, "log_age_s": 3.0,
        }],
        "disks": [{"path": "/data/exp/a", "total_g": 7168.0, "used_g": 5734.4,
                   "avail_g": 1126.4, "pct": 80.0}],
        "alerts": [],
        "filters": {"no_procs": False, "no_eta": False},
    }
    if args is not None:
        snapshot["alerts"] = build_alerts(snapshot, args)
    return snapshot


# --------------------------------------------------------------------------- #
# 自检（--selftest）：不碰硬件、不写文件，验证解析与模板本身
# --------------------------------------------------------------------------- #
SELFTEST_LOGS = {
    "steps": (
        "[2026-12-14 10:00:00] INFO | >> Step 1790 | action_dit_loss=0.0041 grad_norm=0.17 "
        "timing/data=0.0004 timing/model=2.29\n"
        "[2026-12-14 10:00:02] INFO | >> Step 1800 | action_dit_loss=0.0039 grad_norm=0.18 "
        "timing/data=0.0005 timing/model=2.29\n"
        "1800/2000 [00:33:00<07:38,  2.29s/it]\n"
    ),
    "header_steps": (
        ">> run_id=demo_run steps=20000 gpus=8\n"
        "12/14 [10:00:00] INFO | >> Step 18750 | action_dit_loss=0.0024 grad_norm=0.19 timing/model=2.29\n"
    ),
    "tqdm_only": (
        "12/14 [10:00:00] INFO | >> Step 18751 | action_dit_loss=0.0024\n"
        "18751/20000 [11:37:19<47:57,  2.30s/it]\n"
    ),
}


def _section_names(text):
    """抽出模板里的段名（selftest 用它校验段名与段序）。"""
    return [line[4:-4] for line in text.splitlines()
            if line.startswith("=== ") and line.endswith(" ===")]


def selftest():
    args = build_parser().parse_args([])
    failures = []

    def check(name, condition, detail=""):
        if not condition:
            failures.append("%s%s" % (name, (" << %s" % detail) if detail != "" else ""))

    # ---- 日志解析 + 来源 ----
    info = trainlog.parse_log_text(SELFTEST_LOGS["steps"], max_steps=2000)
    check("解析:当前步", info["cur_step"] == 1800, info["cur_step"])
    check("解析:总步数", info["max_steps"] == 2000, info["max_steps"])
    check("解析:步时", info["step_time_s"] == 2.29, info["step_time_s"])
    check("解析:ETA", info["eta_s"] == 458.0, info["eta_s"])
    check("解析:loss", info["loss"] == 0.0039, info["loss"])
    check("解析:来源(参数)", info["max_steps_source"] == "cli", info["max_steps_source"])
    check("解析:来源(timing/model)", info["step_time_source"] == "timing/model",
          info["step_time_source"])

    header = trainlog.parse_log_text(SELFTEST_LOGS["header_steps"])
    check("解析:日志头 steps=", header["max_steps"] == 20000, header["max_steps"])
    check("解析:ETA(日志头)", header["eta_s"] == 2862.5, header["eta_s"])
    check("解析:来源(日志头)", header["max_steps_source"] == "log:steps=",
          header["max_steps_source"])

    tqdm_only = trainlog.parse_log_text(SELFTEST_LOGS["tqdm_only"])
    check("解析:tqdm 兜底", tqdm_only["eta_source"] == "tqdm" and tqdm_only["eta_s"] == 2877,
          (tqdm_only["eta_source"], tqdm_only["eta_s"]))
    check("解析:文件名兜底", trainlog._steps_from_filename("/x/run_20k.log", 100) == 20000,
          trainlog._steps_from_filename("/x/run_20k.log", 100))

    check("入口识别", find_entry("python3 train.py --config cfg/a.yaml") == ("train.py", "cfg/a.yaml"))
    check("时长格式", trainlog.format_duration(2866) == "00:47:46", trainlog.format_duration(2866))
    check("来源可读", trainlog.source_label("config") == "训练配置",
          trainlog.source_label("config"))

    # ---- 模板：段名 / 段序 / 结论 / 空数据 ----
    snapshot = demo_snapshot(args)
    text = render(snapshot)
    check("模板:段名与段序", _section_names(text) == list(SECTION_ORDER), _section_names(text))
    for label in ("谁在占卡:", "跑的什么:", "卡况:", "还剩多久:"):
        check("模板:结论 %s" % label, label in text)
    check("模板:任务行", "demo_run" in text)
    check("模板:总步数来源", "总步数来源: 训练配置" in text)

    empty = render(empty_snapshot())
    check("模板:空快照段数", _section_names(empty) == list(SECTION_ORDER), _section_names(empty))
    check("模板:空快照写「无」", "(无: 未发现 GPU 设备)" in empty)
    check("模板:空快照结论", "谁在占卡: (无: " in empty and "还剩多久: (无: " in empty)

    partial = render({"gpus": snapshot["gpus"], "procs": snapshot["procs"]})
    check("模板:缺字段仍 9 段", _section_names(partial) == list(SECTION_ORDER), _section_names(partial))
    check("模板:缺 users 时能从 procs 汇总", "alice" in partial)

    filtered = render(snapshot, user="alice")
    check("模板:--user 过滤进程", "4242" in filtered and "7777" not in filtered)
    check("模板:--user 过滤任务", "demo_run" in filtered and "筛选: 仅 USER=alice" in filtered)

    # ---- 告警 / JSON ----
    check("模板:STUCK 告警", any(alert["code"] == "STUCK" for alert in snapshot["alerts"]))
    required = ("schema_version", "template_version", "host", "gpus", "procs", "users",
                "idle_gpus", "jobs", "disks", "alerts", "filters")
    missing = [key for key in required if key not in snapshot]
    check("JSON:必需字段", not missing, missing)
    roundtrip = json.loads(json.dumps(snapshot))
    check("JSON 往返", roundtrip == snapshot)
    check("render(JSON) 一致", render(roundtrip) == text)

    if failures:
        print("selftest FAILED (%d 项):" % len(failures))
        for item in failures:
            print("  - %s" % item)
        return 1
    print("selftest OK: 日志解析 + 模板 9 段/段序 + 结论 + 空数据 + --user + JSON 往返 全部通过")
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser():
    parser = argparse.ArgumentParser(
        description="GPU 使用情况采集 + 固定输出模板（谁在用/跑的什么/占多少/还剩多久）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="固定模板 9 段: 结论 / 摘要 / 1 显卡 / 2 进程与脚本 / 3 按用户汇总 / 4 空闲卡 "
               "/ 5 训练任务与 ETA / 6 磁盘 / 7 告警\n"
               "没数据写「(无: 原因)」，段不增删；--template 可看空骨架",
    )
    parser.add_argument("--user", help="只看某用户名的进程/任务")
    parser.add_argument("--json", action="store_true", help="输出结构化快照(schema_version=3)")
    parser.add_argument("--template", action="store_true", help="打印空模板骨架(不碰硬件)")
    parser.add_argument("--render", metavar="FILE", help="用已保存的快照 JSON 重新渲染模板")
    parser.add_argument("--demo", action="store_true", help="用内置样例渲染模板(自测)")
    parser.add_argument("--selftest", action="store_true", help="跑内置自检(解析/段序/空数据/JSON)")
    parser.add_argument("--watch", type=float, metavar="SEC", help="每 N 秒刷新一次")
    parser.add_argument("--full", action="store_true", help="进程段显示完整命令行")
    parser.add_argument("--samples", type=int, default=3, help="util 采样次数(默认 3，至少 1)")
    parser.add_argument("--interval", type=float, default=1.0, help="采样间隔秒(默认 1.0)")
    parser.add_argument("--no-procs", action="store_true",
                        help="跳过 /proc 命令行采集(进程表只留进程名，快)")
    parser.add_argument("--no-eta", action="store_true", help="跳过日志发现与 ETA")
    parser.add_argument("--log", help="ETA 用的日志路径(默认自动发现)")
    parser.add_argument("--log-age-hours", type=float, default=6.0,
                        help="日志发现只认这么多小时内更新过的文件(默认 6)")
    parser.add_argument("--max-steps", type=int, help="总步数(日志里没有时补)")
    parser.add_argument("--step-time", type=float, help="每步耗时秒(日志里没有时补)")
    parser.add_argument("--disk", help="额外统计的磁盘路径(默认统计日志所在盘)")
    parser.add_argument("--stuck-util", type=float, default=5.0,
                        help="占卡不跑判据: util 均值 %% ≤ 此值(默认 5)")
    parser.add_argument("--stuck-mem-g", type=float, default=1.0,
                        help="占卡不跑判据: 显存 ≥ 此值 GiB(默认 1.0)")
    parser.add_argument("--vram-warn-pct", type=float, default=90.0, help="显存告警线 %%")
    parser.add_argument("--temp-warn-c", type=float, default=85.0, help="温度告警线 C")
    parser.add_argument("--low-util", type=float, default=30.0, help="低利用告警线 %%")
    parser.add_argument("--log-stale-min", type=float, default=10.0, help="日志停更告警线 分钟")
    parser.add_argument("--eta-near-min", type=float, default=10.0, help="即将结束提示线 分钟")
    parser.add_argument("--disk-warn-pct", type=float, default=90.0, help="磁盘告警线 %%")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.samples < 1:
        parser.error("--samples 必须 >= 1")
    if args.interval < 0:
        parser.error("--interval 必须 >= 0")
    if args.watch is not None and args.watch < 1:
        parser.error("--watch 必须 >= 1")

    if args.selftest:
        return selftest()

    if args.template:
        print(render(empty_snapshot()))
        print("\n(--template: 空骨架；真实查询直接运行 gpu_status.py，字段含义见 SKILL.md)")
        return 0

    if args.demo:
        snapshot = demo_snapshot(args)
        if args.json:
            print(json.dumps(snapshot, ensure_ascii=False, indent=2))
            return 0
        print(render(snapshot, full=args.full, user=args.user))
        print("\n(--demo: 内置样例数据，不是真实机器)")
        return 0

    if args.render:
        try:
            with open(args.render, "r", encoding="utf-8") as handle:
                snapshot = json.load(handle)
        except (OSError, ValueError) as exc:
            print("ERROR: 读不了快照 %s: %s" % (args.render, exc), file=sys.stderr)
            return 2
        version = snapshot.get("schema_version")
        if version != SCHEMA_VERSION:
            print("WARN: 快照 schema_version=%s，当前 %d；缺的字段按空值渲染"
                  % (version, SCHEMA_VERSION), file=sys.stderr)
        print(render(snapshot, full=args.full, user=args.user))
        return 0

    if args.json and args.watch:
        while True:
            try:
                snapshot = collect(args)
            except GpuError as exc:
                print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
                return exc.code
            print(json.dumps(snapshot, ensure_ascii=False))
            sys.stdout.flush()
            time.sleep(args.watch)

    if args.json:
        try:
            snapshot = collect(args)
        except GpuError as exc:
            print("ERROR: %s" % exc, file=sys.stderr)
            return exc.code
        print(json.dumps(snapshot, ensure_ascii=False, indent=2))
        return 0

    while True:
        try:
            snapshot = collect(args)
        except GpuError as exc:
            print("ERROR: %s" % exc, file=sys.stderr)
            return exc.code
        if args.watch:
            print("\033[H\033[J", end="")
        print(render(snapshot, full=args.full, user=args.user))
        if not args.watch:
            return 0
        try:
            time.sleep(args.watch)
        except KeyboardInterrupt:
            print()
            return 0


if __name__ == "__main__":
    sys.exit(main())
