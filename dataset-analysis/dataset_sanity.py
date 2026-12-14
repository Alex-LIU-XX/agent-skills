#!/usr/bin/env python3
"""dataset_sanity.py — LeRobot 风格数据集目录的结构体检（纯标准库，无网络）。

用法:
    python3 dataset_sanity.py <dataset-dir> [--json]
    python3 dataset_sanity.py <dataset-dir> --keys total_episodes,total_frames,fps
    python3 dataset_sanity.py --help

检查项:
    1 目录存在且是目录
    2 meta/info.json 存在
    3 meta/info.json 是合法 JSON 对象
    4 必需键位齐全（默认 total_episodes / total_frames / fps / robot_type，可用 --keys 覆盖）
    5 data/ 存在
    6 videos/ 存在
    7 data/ 下至少一个 parquet（chunk-*/file-*.parquet 约定）
    8 目录名像数据集 ID：<14 位时间戳>_<类型>_<8 位 hash>
    9 由 total_frames/fps 能算出正时长

    附加（只提示、不判负）：meta/episodes 是否存在、videos/ 下是否有 mp4

退出码:
    0  全部必需项通过
    1  有必需项未通过
    2  用法错误

说明:
    只读；不联网；不改任何文件。默认键名带常见别名回落（如 episodes -> total_episodes），
    用 --keys 显式覆盖时按字面检查，不做别名猜测。
"""

import argparse
import json
import os
import re
import sys

DEFAULT_KEYS = ["total_episodes", "total_frames", "fps", "robot_type"]

# 默认键位的常见别名：命中任意一个即算这项存在
ALIASES = {
    "total_episodes": ["total_episodes", "num_episodes", "episodes"],
    "total_frames": ["total_frames", "num_frames", "frames"],
    "fps": ["fps"],
    "robot_type": ["robot_type", "robot", "robot_name"],
}

# <14 位时间戳>_<类型>_<8 位 hash>
ID_RE = re.compile(r"(?<![0-9a-f])([0-9]{14})_([a-z][a-z0-9]*)_([0-9a-f]{8})(?![0-9a-f])")


class Check:
    def __init__(self, name, required=True, ok=False, detail="", hint=""):
        self.name = name
        self.required = required
        self.ok = ok
        self.detail = detail
        self.hint = hint

    def as_dict(self):
        return {
            "name": self.name,
            "required": self.required,
            "ok": self.ok,
            "detail": self.detail,
            "hint": self.hint,
        }


def human_bytes(n):
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "-"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1024.0 or unit == "TiB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "-"


def human_seconds(sec):
    if sec is None:
        return "-"
    if sec < 60:
        return "%.2f s" % sec
    if sec < 3600:
        return "%.2f min" % (sec / 60.0)
    return "%.2f h" % (sec / 3600.0)


def count_files(root, suffix):
    n = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for f in filenames:
            if f.endswith(suffix):
                n += 1
    return n


def count_standard_parquet(data_dir):
    """数 chunk-*/file-*.parquet 这种标准命名的文件。"""
    n = 0
    for dirpath, _dirnames, filenames in os.walk(data_dir):
        parent = os.path.basename(dirpath)
        if not parent.startswith("chunk-"):
            continue
        for f in filenames:
            if f.startswith("file-") and f.endswith(".parquet"):
                n += 1
    return n


def dir_size(root):
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for f in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, f))
            except OSError:
                pass
    return total


def resolve_key(info, key):
    """返回 (真实键名, 值)；找不到返回 (None, None)。"""
    for cand in ALIASES.get(key, [key]):
        if cand in info:
            return cand, info[cand]
    return None, None


def tidy_num(v):
    n = parse_number(v)
    if n is not None and float(n).is_integer():
        return int(n)
    return n


def parse_number(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.strip())
        except ValueError:
            return None
    return None


def run_checks(root, keys, strict_keys):
    checks = []
    name = os.path.basename(os.path.normpath(root))

    # 1 目录
    is_dir = os.path.isdir(root)
    checks.append(Check("目录存在且是目录", True, is_dir, root if is_dir else "不存在：" + root))

    info_path = os.path.join(root, "meta", "info.json")
    info = None

    # 2 info.json 存在
    has_info = is_dir and os.path.isfile(info_path)
    checks.append(Check("meta/info.json 存在", True, has_info,
                        info_path if has_info else "缺失：" + info_path,
                        "解压不全或目录名多套了一层（<id>/<id>/meta）"))

    # 3 info.json 可解析
    if has_info:
        try:
            with open(info_path, "r", encoding="utf-8") as fh:
                parsed = json.load(fh)
            if isinstance(parsed, dict):
                info = parsed
                ok3, d3 = True, "顶层是对象，共 %d 个键" % len(parsed)
            else:
                ok3, d3 = False, "顶层不是 JSON 对象"
        except (OSError, ValueError) as exc:
            ok3, d3 = False, "解析失败：%s" % exc
    else:
        ok3, d3 = False, "文件不存在，跳过解析"
    checks.append(Check("meta/info.json 是合法 JSON 对象", True, ok3, d3))

    # 4 必需键
    found_keys, missing = {}, []
    for k in keys:
        if info is None:
            missing.append(k)
            continue
        if strict_keys:
            real, val = (k, info[k]) if k in info else (None, None)
        else:
            real, val = resolve_key(info, k)
        if real is None:
            missing.append(k)
        else:
            found_keys[k] = (real, val)
    detail = ("命中：" + ", ".join("%s→%s" % (k, v[0]) for k, v in found_keys.items())) if found_keys else "无"
    if missing:
        detail += "；缺：" + ", ".join(missing)
    checks.append(Check("必需键位齐全（%d 项）" % len(keys), True, not missing, detail,
                        "键名不同就用 --keys 显式指定，别凭感觉改数据"))

    # 5/6 子目录
    for sub, label in (("data", "data/ 存在"), ("videos", "videos/ 存在")):
        p = os.path.join(root, sub)
        ok = os.path.isdir(p)
        checks.append(Check(label, True, ok, p if ok else "缺失：" + p,
                            "目录不全 = 包没解压完或不是这个格式"))

    # 7 parquet（标准 chunk-*/file-*.parquet；旧版布局只做提示）
    data_dir = os.path.join(root, "data")
    n_parquet = count_files(data_dir, ".parquet") if os.path.isdir(data_dir) else 0
    n_std = count_standard_parquet(data_dir) if os.path.isdir(data_dir) else 0
    if n_std > 0:
        p_detail = "%d 个 parquet（其中 %d 个符合 chunk-*/file-*.parquet）" % (n_parquet, n_std)
        p_hint = ""
    elif n_parquet > 0:
        p_detail = "%d 个 parquet，但不符合 chunk-*/file-*.parquet 命名" % n_parquet
        p_hint = "旧版布局（如 chunk-*/episode_*.parquet）也能用，确认加载器支持即可"
    else:
        p_detail = "没有 .parquet"
        p_hint = "空 data/ 说明只有视频或解压中断"
    checks.append(Check("data/ 下至少有 1 个 parquet", True, n_parquet > 0, p_detail, p_hint))

    # 8 目录名
    m = ID_RE.search(name)
    strict_name = bool(ID_RE.fullmatch(name))
    if m and strict_name:
        ok8, d8 = True, "数据集 ID = %s_%s_%s" % m.groups()
    elif m:
        ok8, d8 = True, "含 ID 但有多余前后缀：%s_%s_%s（建议收敛成纯 ID）" % m.groups()
    else:
        ok8, d8 = False, "不符合 <14 位时间戳>_<类型>_<8 位 hash>"
    checks.append(Check("目录名像数据集 ID", True, ok8, d8,
                        "加载侧按 data_root_dir/<dataset_id> 找目录，名字不收敛就对不上"))

    # 9 时长
    frames = fps = None
    if "total_frames" in found_keys:
        frames = parse_number(found_keys["total_frames"][1])
    if "fps" in found_keys:
        fps = parse_number(found_keys["fps"][1])
    duration = None
    dur_relevant = ("total_frames" in keys and "fps" in keys)
    if frames is not None and fps is not None and fps > 0 and frames > 0:
        duration = frames / fps
        ok9 = True
        d9 = "%s 帧 / %g fps = %s" % (int(frames), fps, human_seconds(duration))
    else:
        ok9 = False
        d9 = "无法计算（total_frames=%s, fps=%s）" % (frames, fps)
    checks.append(Check("frames/fps 能得到正时长", dur_relevant, ok9, d9,
                        "总时长只用 frames/fps，别用 Σdt；不查这条就 --keys 里去掉 frames/fps"))

    # 附加提示
    ep_dir = os.path.join(root, "meta", "episodes")
    checks.append(Check("meta/episodes 存在（提示）", False, os.path.isdir(ep_dir),
                        ep_dir if os.path.isdir(ep_dir) else "没有；旧版布局可忽略"))
    vid_dir = os.path.join(root, "videos")
    n_mp4 = count_files(vid_dir, ".mp4") if os.path.isdir(vid_dir) else 0
    checks.append(Check("videos/ 下有 mp4（提示）", False, n_mp4 > 0,
                        "找到 %d 个 .mp4" % n_mp4,
                        "无视频 = 纯状态数据集，视频章节留空即可"))

    meta = {
        "dir": os.path.realpath(root),
        "name": name,
        "dataset_id": m.group(0) if m else None,
        "json_keys_found": {k: v[0] for k, v in found_keys.items()},
        "total_episodes": (tidy_num(found_keys["total_episodes"][1])
                           if "total_episodes" in found_keys else None),
        "total_frames": tidy_num(frames),
        "fps": tidy_num(fps),
        "duration_sec": duration,
        "parquet_files": n_parquet,
        "mp4_files": n_mp4,
        "dir_bytes": dir_size(root) if is_dir else 0,
    }
    return checks, meta


def main(argv):
    ap = argparse.ArgumentParser(
        prog="dataset_sanity.py",
        description="LeRobot 风格数据集目录的结构体检（只读、纯标准库）。",
        epilog="示例: python3 dataset_sanity.py <dataset-dir> --json",
    )
    ap.add_argument("dataset_dir", help="数据集目录（落盘后应为 <data-root>/<dataset_id>/）")
    ap.add_argument("--json", action="store_true", help="只输出 JSON（机器可读），不打印清单")
    ap.add_argument("--keys", default=None,
                    help="逗号分隔的必需键名，覆盖默认（默认 %s）" % ",".join(DEFAULT_KEYS))
    args = ap.parse_args(argv)

    if args.keys:
        keys = [k.strip() for k in args.keys.split(",") if k.strip()]
        if not keys:
            ap.error("--keys 不能为空")
        strict_keys = True
    else:
        keys = list(DEFAULT_KEYS)
        strict_keys = False

    if not args.dataset_dir:
        ap.error("必须给一个数据集目录")

    checks, meta = run_checks(args.dataset_dir, keys, strict_keys)
    passed = sum(1 for c in checks if c.ok)
    failed = [c for c in checks if c.required and not c.ok]
    warned = [c for c in checks if not c.required and not c.ok]
    total = len(checks)
    ok = not failed

    result = {
        "ok": ok,
        "dir": meta["dir"],
        "name": meta["name"],
        "dataset_id": meta["dataset_id"],
        "summary": {"total": total, "passed": passed,
                    "failed": len(failed), "warned": len(warned)},
        "meta": {k: meta[k] for k in ("json_keys_found", "total_episodes", "total_frames",
                                      "fps", "duration_sec", "parquet_files", "mp4_files",
                                      "dir_bytes")},
        "checks": [c.as_dict() for c in checks],
    }

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    print("[dataset_sanity] dir = %s" % meta["dir"])
    print("[dataset_sanity] name = %s | dataset_id = %s" % (meta["name"], meta["dataset_id"] or "（未识别）"))
    missing = [c for c in checks if not c.ok]
    print("[dataset_sanity] %d/%d 通过，%d 必需项未过，%d 提示项" % (
        passed, total, len(failed), len(warned)))
    print()
    for i, c in enumerate(checks, 1):
        tag = "[ OK ]" if c.ok else ("[FAIL]" if c.required else "[WARN]")
        print("[%d/%d] %s %s — %s" % (i, total, tag, c.name, c.detail))
        if not c.ok and c.hint:
            print("        ↳ %s" % c.hint)

    print()
    if duration_sec_ok(meta):
        print("[dataset_sanity] 规模：%s episode / %s 帧 / %g fps / %s" % (
            int(meta["total_episodes"]) if meta["total_episodes"] else "-",
            int(meta["total_frames"]) if meta["total_frames"] else "-",
            meta["fps"], human_seconds(meta["duration_sec"])))
    if meta["parquet_files"] or meta["mp4_files"]:
        print("[dataset_sanity] 文件：%d parquet / %d mp4 / 落盘 %s" % (
            meta["parquet_files"], meta["mp4_files"], human_bytes(meta["dir_bytes"])))

    if ok:
        print("[dataset_sanity] 结论：结构可用，可以进入分析 / 训练前冒烟")
        return 0
    print("[dataset_sanity] 结论：%d 项必需项未通过——先修结构，别急着分析或开训" % len(failed))
    for c in failed:
        print("  - %s：%s" % (c.name, c.detail))
    return 1


def duration_sec_ok(meta):
    return bool(meta.get("duration_sec")) and bool(meta.get("total_frames"))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
