#!/usr/bin/env bash
###############################################################################
# clean_smoke_artifacts.sh — 冒烟产物清理 Skill：清理
#
# 用途：调用 scan_smoke_artifacts.sh 拿到残留清单，逐条过安全护栏后删除。
#       默认 **预演（dry-run）**，只打印 rm 命令与可回收空间；加 --apply 才真删。
#
# 用法：
#   bash .../clean_smoke_artifacts.sh                     # 预演 A 类
#   bash .../clean_smoke_artifacts.sh --apply             # 真删 A 类
#   bash .../clean_smoke_artifacts.sh --include-weights   # 连 B 类（权重/数据集）一起
#   bash .../clean_smoke_artifacts.sh --apply --min-age-days 0 --include-tmp
#
# 安全护栏（任一条不过即跳过并说明原因）：
#   1. 路径存在且不是软链
#   2. 必须落在白名单根内（DATA_ROOT/checkpoints|assets|datasets|smoke、repo/results|playground|swanlog|wandb、/tmp）
#   3. 不能等于白名单根本身
#   4. 位于 git 仓库内但已被 git 跟踪 → 拒绝（防止误删配置/文档）
#   5. 属主不是当前用户 → 跳过（/tmp 有 sticky 位，别人的文件删不掉）
#   6. 有进程的 cwd 在该路径内 → 拒绝（可能还在写）
#   7. C 类（未完成 run / lock / 在跑进程）永不删除，只提示
#
# 退出码：
#   0 —— 预演成功 / 清理后已干净
#   1 —— 仍有残留（被护栏拦下、或 --include-weights 未开）
#   2 —— 参数 / 环境错误
###############################################################################

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCAN="$SCRIPT_DIR/scan_smoke_artifacts.sh"
# 宿主仓库根：本 skill 自身是独立 git 仓库，故上推 3 级取宿主仓库根（勿用 git rev-parse）
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"

DATA_ROOT="${DATA_ROOT:-}"
MIN_AGE_DAYS=1
INCLUDE_WEIGHTS=0
REPORT_TMP=1
APPLY=0
FORCE=0

usage() {
  sed -n '2,27p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --apply) APPLY=1; shift ;;
    --include-weights) INCLUDE_WEIGHTS=1; shift ;;
    --include-tmp) REPORT_TMP=1; shift ;;
    --no-tmp) REPORT_TMP=0; shift ;;
    --min-age-days) MIN_AGE_DAYS="$2"; shift 2 ;;
    --data-root) DATA_ROOT="$2"; shift 2 ;;
    --repo) REPO_ROOT="$2"; shift 2 ;;
    --force) FORCE=1; shift ;;
    -h|--help) usage 0 ;;
    *) echo "未知参数: $1" >&2; usage 2 ;;
  esac
done

[ -x "$SCAN" ] || [ -f "$SCAN" ] || { echo "[ERR] 找不到扫描脚本: $SCAN" >&2; exit 2; }

human() {
  awk -v b="${1:-0}" 'BEGIN {
    split("B KB MB GB TB", u, " "); i = 1
    while (b >= 1024 && i < 5) { b /= 1024; i++ }
    printf (i == 1 ? "%d%s" : "%.1f%s"), b, u[i]
  }'
}

# ---------------------------------------------------------------------------
# 1. 取清单（scan 发现残留时退出码为 1，这里不能中断）
# ---------------------------------------------------------------------------
SCAN_ARGS=(--data-root "$DATA_ROOT" --repo "$REPO_ROOT" --min-age-days "$MIN_AGE_DAYS" --paths-only)
[ "$INCLUDE_WEIGHTS" = 1 ] && SCAN_ARGS+=(--include-weights)
[ "$REPORT_TMP" = 1 ] && SCAN_ARGS+=(--include-tmp) || SCAN_ARGS+=(--no-tmp)

ROWS="$(bash "$SCAN" "${SCAN_ARGS[@]}" 2>/dev/null || true)"
if [ -z "${ROWS:-}" ]; then
  echo "=========================================="
  echo " 冒烟产物清理  (clean_smoke_artifacts.sh)"
  echo "=========================================="
  echo "  结果: 没有发现冒烟产物残留 ✓"
  exit 0
fi

# ---------------------------------------------------------------------------
# 2. 白名单根（清理范围）
# ---------------------------------------------------------------------------
ALLOWED_ROOTS=(
  "$DATA_ROOT/checkpoints"
  "$DATA_ROOT/assets"
  "$DATA_ROOT/datasets"
  "$DATA_ROOT/smoke"
  "$REPO_ROOT/results"
  "$REPO_ROOT/playground"
  "$REPO_ROOT/swanlog"
  "$REPO_ROOT/wandb"
  "/tmp"
)

under_allowed_root() {
  local real="$1" root real_root
  for root in "${ALLOWED_ROOTS[@]}"; do
    [ -d "$root" ] || continue
    real_root="$(realpath -m "$root" 2>/dev/null)" || continue
    [ "$real" = "$real_root" ] && return 1          # 根目录本身不许删
    case "$real" in "$real_root"/*) return 0 ;; esac
  done
  return 1
}

is_git_tracked() {
  local p="$1"
  case "$p" in "$REPO_ROOT"/*) ;; *) return 1 ;; esac
  git -C "$REPO_ROOT" ls-files --error-unmatch -- "$p" >/dev/null 2>&1
}

# 进程 cwd 快照：整台机器只扫一遍（192 核机器上动辄上千进程，逐路径扫会卡死）
PROC_CWDS=()
snapshot_proc_cwds() {
  local d target
  for d in /proc/[0-9]*/cwd; do
    target="$(readlink -f "$d" 2>/dev/null)" || continue
    PROC_CWDS+=("$target")
  done
}

owned_by_me() {
  local p="$1" owner
  owner="$(stat -c %U "$p" 2>/dev/null || echo '')"
  [ "$owner" = "$(id -un)" ]
}

cwd_in_use() {
  local p="$1" target
  for target in "${PROC_CWDS[@]:-}"; do
    [ -n "$target" ] || continue
    case "$target" in "$p"|"$p"/*) return 0 ;; esac
  done
  return 1
}

# ---------------------------------------------------------------------------
# 3. 逐条过护栏
# ---------------------------------------------------------------------------
snapshot_proc_cwds

PLAN=()
SKIP=()
TOTAL=0
N_A=0
N_B=0
N_C=0

# SKIP 每条格式为 "原因<TAB>路径"，便于删除后过滤掉已失效的行
skip() { SKIP+=("$1"$'\t'"$2"); }

while IFS=$'\t' read -r cls rule bytes path; do
  [ -n "${cls:-}" ] || continue
  case "$cls" in
    A) N_A=$((N_A + 1)) ;;
    B) N_B=$((N_B + 1)) ;;
    C) N_C=$((N_C + 1)); skip "C 类只报告" "$path"; continue ;;
    *) skip "未知类型 $cls" "$path"; continue ;;
  esac
  if [ "$cls" = "B" ] && [ "$INCLUDE_WEIGHTS" != 1 ]; then
    skip "B 类需 --include-weights" "$path"
    continue
  fi

  if [ ! -e "$path" ]; then skip "已不存在" "$path"; continue; fi
  if [ -L "$path" ]; then skip "软链不删" "$path"; continue; fi

  real="$(realpath -m "$path" 2>/dev/null || echo "")"
  [ -n "$real" ] || { skip "无法解析路径" "$path"; continue; }

  if ! under_allowed_root "$real"; then skip "不在白名单根内" "$path"; continue; fi
  if is_git_tracked "$path"; then skip "git 已跟踪，拒绝删除" "$path"; continue; fi
  if ! owned_by_me "$path"; then
    skip "属主是 $(stat -c %U "$path" 2>/dev/null)，需 sudo 或本人清理" "$path"
    continue
  fi
  if cwd_in_use "$real"; then
    if [ "$FORCE" = 1 ]; then
      skip "[--force] 进程 cwd 在路径内仍删除" "$path"
    else
      skip "有进程 cwd 在路径内，疑似仍在写" "$path"
      continue
    fi
  fi

  PLAN+=("$cls"$'\t'"$rule"$'\t'"$bytes"$'\t'"$path")
  TOTAL=$((TOTAL + bytes))
done <<<"$ROWS"

# ---------------------------------------------------------------------------
# 4. 输出计划 / 执行
# ---------------------------------------------------------------------------
echo "=========================================="
echo " 冒烟产物清理  (clean_smoke_artifacts.sh)"
echo "=========================================="
echo "  模式          : $([ "$APPLY" = 1 ] && echo "APPLY（真删）" || echo "DRY-RUN（只预演，加 --apply 才删）")"
echo "  REPO_ROOT     : $REPO_ROOT"
echo "  DATA_ROOT     : $DATA_ROOT"
echo "  扫描到        : A=${N_A}  B=${N_B}  C=${N_C}"
echo "  计划删除      : ${#PLAN[@]} 项 / $(human "$TOTAL")"
echo "------------------------------------------"

if [ "${#PLAN[@]}" -eq 0 ]; then
  echo "  没有可删除项。"
else
  i=0
  for row in "${PLAN[@]}"; do
    IFS=$'\t' read -r cls rule bytes path <<<"$row"
    i=$((i + 1))
    printf '  %2d) [%s/%s] %10s  %s\n' "$i" "$cls" "$rule" "$(human "$bytes")" "$path"
  done
  echo "------------------------------------------"
  if [ "$APPLY" = 1 ]; then
    freed=0
    fail=0
    for row in "${PLAN[@]}"; do
      IFS=$'\t' read -r cls rule bytes path <<<"$row"
      before="$(du -sb "$path" 2>/dev/null | awk '{print $1}' || echo 0)"
      if rm -rf -- "$path"; then
        freed=$((freed + before))
        echo "  ✓ 已删 $(human "$before")  $path"
      else
        fail=$((fail + 1))
        echo "  ✗ 删除失败（权限/不可变属性？可试 sudo rm -rf）  $path" >&2
      fi
    done
    echo "------------------------------------------"
    echo "  已回收 $(human "$freed")；失败 ${fail} 项"
  else
    echo "  预演结束，未删除任何文件。真删：加 --apply"
  fi
fi

LIVE_SKIP=()
for row in "${SKIP[@]:-}"; do
  [ -n "$row" ] || continue
  IFS=$'\t' read -r msg spath <<<"$row"
  # 路径已被本次删除（或本来就不存在）→ 不再刷屏
  if [ -n "${spath:-}" ] && [ ! -e "$spath" ]; then continue; fi
  LIVE_SKIP+=("$msg${spath:+: $spath}")
done
if [ "${#LIVE_SKIP[@]}" -gt 0 ]; then
  echo "------------------------------------------"
  echo "  跳过 / 需人工确认（${#LIVE_SKIP[@]} 项）："
  for s in "${LIVE_SKIP[@]}"; do echo "   - $s"; done
fi
echo "=========================================="

# ---------------------------------------------------------------------------
# 5. 收尾：--apply 后复查
# ---------------------------------------------------------------------------
if [ "$APPLY" = 1 ]; then
  ROWS2="$(bash "$SCAN" "${SCAN_ARGS[@]}" 2>/dev/null || true)"
  left=$(printf '%s' "$ROWS2" | grep -c "^[AB]" 2>/dev/null || true)
  if [ "${left:-0}" -eq 0 ]; then
    echo "  复扫: 干净 ✓（A/B 类已无残留）"
    exit 0
  fi
  echo "  复扫: 仍有 ${left} 项 A/B 类残留（多半是 C 类或护栏拦下的）"
  exit 1
fi

[ "${#PLAN[@]}" -eq 0 ] && exit 0 || exit 1
