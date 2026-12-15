#!/usr/bin/env bash
###############################################################################
# scan_smoke_artifacts.sh — 冒烟产物清理 Skill：扫描残留
#
# 用途：在开发机上找出「冒烟 / dry-run / canary 测试留下的产物」，只报告不删除。
#       产物的判定 = 位置白名单 ∩ 名字特征 ∩ 年龄门槛（/tmp 文件），
#       三个条件缺一不可，避免误伤正式实验。
#
# 用法：
#   bash <skills>/smoke-artifact-cleanup/scripts/scan_smoke_artifacts.sh --data-root "$DATA_ROOT"
#   bash .../scan_smoke_artifacts.sh --include-weights      # 连带权重/数据集文件一起报
#   bash .../scan_smoke_artifacts.sh --paths-only          # TSV，供 clean 脚本消费
#   bash .../scan_smoke_artifacts.sh --min-age-days 0      # /tmp 不限年龄
#
# 分类（clean 脚本按此决定能不能删）：
#   A  run / 调试输出 / tmp 日志  —— 默认可清理
#   B  权重、数据集等「文件级」产物 —— 默认只报告，需 --include-weights 才纳入
#   C  疑似未完成/中断的 run 目录、残留 lock —— 永远只报告，等人判断
#
# 退出码：
#   0 —— 干净（没有任何 A 类；--include-weights 时含 B 类）
#   1 —— 发现残留
#   2 —— 参数 / 环境错误
###############################################################################

set -uo pipefail

# ---------------------------------------------------------------------------
# 0. 参数解析
# ---------------------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# 宿主仓库根：本 skill 位于 <host-repo>/<skills>/<skill>/scripts/ 下，上推 3 级即宿主仓库根。
# 注意：本 skill 自身是独立 git 仓库，故不能用 git rev-parse --show-toplevel（会指到 skill 集合根）。
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"

DATA_ROOT="${DATA_ROOT:-}"
MIN_AGE_DAYS=1
REPORT_TMP=1
INCLUDE_WEIGHTS=0
PATHS_ONLY=0

usage() {
  sed -n '2,28p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --data-root) DATA_ROOT="$2"; shift 2 ;;
    --repo) REPO_ROOT="$2"; shift 2 ;;
    --min-age-days) MIN_AGE_DAYS="$2"; shift 2 ;;
    --include-weights) INCLUDE_WEIGHTS=1; shift ;;
    --include-tmp) REPORT_TMP=1; shift ;;
    --no-tmp) REPORT_TMP=0; shift ;;
    --paths-only) PATHS_ONLY=1; shift ;;
    -h|--help) usage 0 ;;
    *) echo "未知参数: $1" >&2; usage 2 ;;
  esac
done

[ -d "$REPO_ROOT" ] || { echo "[ERR] repo 不存在: $REPO_ROOT" >&2; exit 2; }

# 冒烟名字特征：smoke / smoketest / dryrun / dry-run / canary / sanity
SMOKE_RE='(^|[^[:alpha:]])(smoke|smoketest|dryrun|sanity|canary)([^[:alpha:]]|$)'
WEIGHT_RE='\.(pt|pth|ckpt|safetensors|bin)$'

# ---------------------------------------------------------------------------
# 1. 工具函数
# ---------------------------------------------------------------------------
# bash 内建正则：不 fork（/tmp 里几千个文件时 grep 逐条会慢十几秒）
is_smoke_name() {
  local n="${1,,}"
  [[ "$n" =~ $SMOKE_RE ]]
}

# 目录字节数（失败回 0）
dir_bytes() { du -sb "$1" 2>/dev/null | awk '{print $1}' || echo 0; }

human() {
  awk -v b="${1:-0}" 'BEGIN {
    split("B KB MB GB TB", u, " "); i = 1
    while (b >= 1024 && i < 5) { b /= 1024; i++ }
    printf (i == 1 ? "%d%s" : "%.1f%s"), b, u[i]
  }'
}

# 顶层命中剪枝：命中目录的子孙不再重复计入
TOP_HITS=()
prune_nested() {
  local cand="$1" acc
  for acc in "${TOP_HITS[@]:-}"; do
    [ -n "$acc" ] || continue
    case "$cand" in "$acc"/*) return 1 ;; esac
  done
  TOP_HITS+=("$cand")
  return 0
}

# ---------------------------------------------------------------------------
# 2. 结果收集（class \t rule \t bytes \t path）
# ---------------------------------------------------------------------------
RESULTS=()

add() { RESULTS+=("$1"$'\t'"$2"$'\t'"$3"$'\t'"$4"); }

# 2.1 A 类：名字含冒烟特征、且位于「run 产物根」下的目录
collect_run_dirs() {
  local root="$1" rule="$2" p base
  [ -d "$root" ] || return 0
  while IFS= read -r -d '' p; do
    base="$(basename "$p")"
    is_smoke_name "$base" || continue
    prune_nested "$p" || continue
    add A "$rule" "$(dir_bytes "$p")" "$p"
  done < <(find "$root" -maxdepth 4 -type d -print0 2>/dev/null)
}

for r in "$DATA_ROOT/checkpoints" "$REPO_ROOT/playground/Checkpoints" "$REPO_ROOT/swanlog" "$REPO_ROOT/wandb"; do
  collect_run_dirs "$r" "run_dir"
done

# 2.1.1 A 类：专用冒烟产物目录 $DATA_ROOT/smoke 下的顶层条目（白名单根本身不删）
if [ -d "$DATA_ROOT/smoke" ]; then
  while IFS= read -r -d '' p; do
    add A "smoke_store" "$(dir_bytes "$p")" "$p"
  done < <(find "$DATA_ROOT/smoke" -mindepth 1 -maxdepth 1 -print0 2>/dev/null)
fi

# 2.2 A 类：repo 本地调试输出（lerobot_datasets.py 冒烟固定写 results/debug）
if [ -d "$REPO_ROOT/results/debug" ]; then
  add A "repo_debug" "$(dir_bytes "$REPO_ROOT/results/debug")" "$REPO_ROOT/results/debug"
fi
if [ -d "$REPO_ROOT/results" ]; then
  while IFS= read -r -d '' p; do
    base="$(basename "$p")"
    [ "$base" = "debug" ] && continue
    is_smoke_name "$base" || continue
    add A "repo_run_dir" "$(dir_bytes "$p")" "$p"
  done < <(find "$REPO_ROOT/results" -maxdepth 1 -type d -print0 2>/dev/null)
fi

# 2.3 A 类：/tmp 下的冒烟日志 / 临时 yaml（有年龄门槛，避免删在跑的）
if [ "$REPORT_TMP" = 1 ] && [ -d /tmp ]; then
  while IFS= read -r -d '' p; do
    base="$(basename "$p")"
    is_smoke_name "$base" || continue
    add A "tmp_file" "$(stat -c %s "$p" 2>/dev/null || echo 0)" "$p"
  done < <(find /tmp -maxdepth 1 -type f -mmin "+$((MIN_AGE_DAYS * 1440))" \
             \( -iname '*smoke*' -o -iname '*dryrun*' -o -iname '*canary*' -o -iname '*sanity*' \) \
             -print0 2>/dev/null)
fi

# 2.4 B 类：名字含冒烟特征的权重文件 / 数据集目录（默认只报告）
if [ "$INCLUDE_WEIGHTS" = 1 ]; then
  if [ -d "$DATA_ROOT/checkpoints" ]; then
    while IFS= read -r -d '' p; do
      base="$(basename "$p")"
      is_smoke_name "$base" || continue
      [[ "${base,,}" =~ $WEIGHT_RE ]] || continue
      add B "weight_file" "$(stat -c %s "$p" 2>/dev/null || echo 0)" "$p"
    done < <(find "$DATA_ROOT/checkpoints" -maxdepth 4 -type f -print0 2>/dev/null)
  fi
  if [ -d "$DATA_ROOT/datasets" ]; then
    while IFS= read -r -d '' p; do
      base="$(basename "$p")"
      is_smoke_name "$base" || continue
      add B "dataset_dir" "$(dir_bytes "$p")" "$p"
    done < <(find "$DATA_ROOT/datasets" -maxdepth 3 -type d -print0 2>/dev/null)
  fi
fi

# 2.5 C 类：疑似时间戳 run 目录里没有权重（中断/空跑），以及残留 lock
if [ -d "$DATA_ROOT/checkpoints" ]; then
  while IFS= read -r -d '' p; do
    if ! find "$p" -maxdepth 3 -type f -name '*.pt' -print -quit 2>/dev/null | grep -q .; then
      add C "partial_run" "$(dir_bytes "$p")" "$p"
    fi
  done < <(find "$DATA_ROOT/checkpoints" -maxdepth 3 -type d -regextype posix-extended \
             -regex '.*/[0-9]{4}_[0-9]{6}' -print0 2>/dev/null)
fi
while IFS= read -r -d '' p; do
  add C "stale_lock" 0 "$p"
done < <(find "$DATA_ROOT/datasets" -maxdepth 4 -type f -name 'steps_data_index.lock' -size 0 -print0 2>/dev/null)

# 2.6 C 类：仍在跑的冒烟进程 / tmux 会话（清理前必须先停）
RUNNING_PROCS="$(pgrep -af '(^|/)[^/]*smoke' 2>/dev/null | grep -vF 'smoke-artifact-cleanup' || true)"
[ -n "${RUNNING_PROCS:-}" ] && add C "running_proc" 0 "$(echo "$RUNNING_PROCS" | head -1 | cut -c1-160)"
if command -v tmux >/dev/null 2>&1; then
  while IFS= read -r s; do
    [ -n "$s" ] || continue
    add C "tmux_session" 0 "$s"
  done < <(tmux ls 2>/dev/null | cut -d: -f1 | grep -iE "$SMOKE_RE" || true)
fi

# ---------------------------------------------------------------------------
# 3. 输出
# ---------------------------------------------------------------------------
if [ "$PATHS_ONLY" = 1 ]; then
  for row in "${RESULTS[@]:-}"; do
    [ -n "$row" ] || continue
    printf '%s\n' "$row"
  done
  # 退出码：A 类（以及被要求时的 B 类）非空即 1
  n=0
  for row in "${RESULTS[@]:-}"; do
    [ -n "$row" ] || continue
    case "${row%%$'\t'*}" in A|B) n=$((n + 1)) ;; esac
  done
  [ "$n" -eq 0 ] && exit 0 || exit 1
fi

echo "=========================================="
echo " 冒烟产物扫描  (scan_smoke_artifacts.sh)"
echo "=========================================="
echo "  REPO_ROOT     : $REPO_ROOT"
echo "  DATA_ROOT     : $DATA_ROOT"
echo "  /tmp 扫描     : $([ "$REPORT_TMP" = 1 ] && echo "开（>${MIN_AGE_DAYS} 天）" || echo "关")"
echo "  权重/数据集   : $([ "$INCLUDE_WEIGHTS" = 1 ] && echo "纳入报告 (B 类)" || echo "跳过（--include-weights 查看）")"
echo "------------------------------------------"

if [ "${#RESULTS[@]}" -eq 0 ]; then
  echo "  结果: 没有发现冒烟产物残留 ✓"
  echo "=========================================="
  exit 0
fi

CLASS_TITLE_A="A 类 · 可清理（run 目录 / 调试输出 / tmp 日志）"
CLASS_TITLE_B="B 类 · 需确认（权重 / 数据集文件）"
CLASS_TITLE_C="C 类 · 只报告（未完成 run / lock / 在跑的进程）"

for cls in A B C; do
  case "$cls" in
    A) title="$CLASS_TITLE_A" ;;
    B) title="$CLASS_TITLE_B" ;;
    C) title="$CLASS_TITLE_C" ;;
  esac
  idx=0
  total=0
  block=""
  for row in "${RESULTS[@]:-}"; do
    [ -n "$row" ] || continue
    IFS=$'\t' read -r c rule bytes path <<<"$row"
    [ "$c" = "$cls" ] || continue
    idx=$((idx + 1))
    total=$((total + bytes))
    block+="$(printf '  %2d) %-8s %10s  %s' "$idx" "$rule" "$(human "$bytes")" "$path")"$'\n'
  done
  [ "$idx" -eq 0 ] && continue
  echo " [$title]  共 ${idx} 项 / $(human "$total")"
  printf '%s' "$block"
  echo "------------------------------------------"
done

echo
echo " 清理：bash $(dirname "${BASH_SOURCE[0]}")/clean_smoke_artifacts.sh          # 预演"
echo "       bash $(dirname "${BASH_SOURCE[0]}")/clean_smoke_artifacts.sh --apply  # 真删"
echo "=========================================="

# 退出码：A 类（以及被要求时的 B 类）非空即 1
n=0
for row in "${RESULTS[@]:-}"; do
  [ -n "$row" ] || continue
  case "${row%%$'\t'*}" in A|B) n=$((n + 1)) ;; esac
done
[ "$n" -eq 0 ] && exit 0 || exit 1
