#!/usr/bin/env bash
###############################################################################
# storage_stats.sh — storage-planning Skill：存储统计（模型权重 / 数据集等）
#
# 读取项目文档 <repo>/docs/storage.md 的 ```storage-config 块（root / tiers /
# weights_tiers / datasets_tiers / ignore），统计各分类目录下的条目数量与占用空间，
# 重点汇报当前有多少模型权重、多少个数据集。不写死任何项目路径。
#
# 用法：
#   bash storage_stats.sh [--doc PATH] [--root DIR] [--list]
#   bash storage_stats.sh --help
#
# 退出码：
#   0 = 统计成功
#   2 = 配置 / 参数错误（文档缺失、占位符未填、根目录不存在等）
###############################################################################

set -u

usage() {
  cat <<'EOF'
用法：
  bash storage_stats.sh [选项]

选项：
  --doc PATH   存储规范文档路径（默认 <repo>/docs/storage.md）
  --root DIR   临时覆盖文档中的 root
  --list       额外列出每个分类目录下的条目及大小（按大小降序）
  -h, --help   显示本帮助

统计口径：
  - 条目数 = 分类目录的直接子项数量（每个模型/数据集/资产算一个条目）
  - 大小 = 分类目录整棵子树占用（du -sb）
  - 角色标注来自 storage-config 的 weights_tiers / datasets_tiers

退出码：0 = 成功；2 = 配置 / 参数错误
EOF
}

DOC=""
ROOT_OVERRIDE=""
LIST=0
while [ $# -gt 0 ]; do
  case "$1" in
    --doc)
      [ $# -ge 2 ] || { echo "[FAIL] --doc 需要一个路径参数" >&2; exit 2; }
      DOC="$2"; shift 2 ;;
    --doc=*) DOC="${1#*=}"; shift ;;
    --root)
      [ $# -ge 2 ] || { echo "[FAIL] --root 需要一个目录参数" >&2; exit 2; }
      ROOT_OVERRIDE="$2"; shift 2 ;;
    --root=*) ROOT_OVERRIDE="${1#*=}"; shift ;;
    --list) LIST=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[FAIL] 未知参数: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if [ -z "$DOC" ]; then
  REPO=""
  if command -v git >/dev/null 2>&1; then
    REPO="$(git rev-parse --show-toplevel 2>/dev/null || true)"
  fi
  [ -n "$REPO" ] || REPO="$(pwd)"
  DOC="$REPO/docs/storage.md"
fi

if [ ! -f "$DOC" ]; then
  echo "[FAIL] 未找到存储规范文档: $DOC" >&2
  echo " 首次使用：请按 SKILL.md §1.2 询问使用者存储规范，并生成 docs/storage.md。" >&2
  exit 2
fi

cfg_get() {
  awk -v key="$1" '
    BEGIN { inb = 0 }
    {
      sub(/\r$/, "")
      line = $0
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", line)
      if (line ~ /^```storage-config$/) { inb = 1; next }
      if (inb && line ~ /^```$/) { inb = 0; next }
      if (!inb || line == "" || substr(line, 1, 1) == "#") next
      eq = index(line, "=")
      if (eq <= 0) next
      k = substr(line, 1, eq - 1)
      v = substr(line, eq + 1)
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", k)
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", v)
      if (k == key) { print v; exit }
    }
  ' "$DOC"
}

ROOT="$ROOT_OVERRIDE"
[ -n "$ROOT" ] || ROOT="$(cfg_get root)"
TIERS="$(cfg_get tiers)"
WEIGHTS_TIERS="$(cfg_get weights_tiers)"
DATASETS_TIERS="$(cfg_get datasets_tiers)"
IGNORE="$(cfg_get ignore)"

norm_list() { echo "$1" | tr ',' ' ' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//'; }
TIERS_SP="$(norm_list "$TIERS")"
WEIGHTS_SP="$(norm_list "$WEIGHTS_TIERS")"
DATASETS_SP="$(norm_list "$DATASETS_TIERS")"
IGNORE_SP="$(norm_list "$IGNORE")"

echo "=========================================="
echo " 存储统计  (storage_stats.sh)"
echo " 文档 = $DOC"
echo " ROOT = ${ROOT:-<未配置>}"
echo "=========================================="

if [ -z "$ROOT" ] || [ -z "$TIERS_SP" ]; then
  echo "[FAIL] 文档缺少 storage-config 配置：root 与 tiers 均不能为空" >&2
  exit 2
fi
case "$ROOT$TIERS" in
  *"<"*|*">"*) echo "[FAIL] 文档仍包含未替换的占位符: root=$ROOT tiers=$TIERS" >&2; exit 2 ;;
esac
if [ ! -d "$ROOT" ]; then
  echo "[FAIL] 存储根目录不存在: $ROOT" >&2
  exit 2
fi

human() {
  awk -v b="${1:-0}" 'BEGIN {
    split("B KiB MiB GiB TiB", u, " "); i = 1
    while (b >= 1024 && i < 5) { b /= 1024; i++ }
    printf (i == 1 ? "%d%s" : "%.1f%s"), b, u[i]
  }'
}

list_has() {
  local item="$2" x
  for x in $1; do
    [ "$x" = "$item" ] && return 0
  done
  return 1
}

is_ignored() {
  local name="$1" ig
  case "$name" in .*) return 0 ;; esac
  for ig in $IGNORE_SP; do
    [ "$ig" = "$name" ] && return 0
  done
  return 1
}

shopt -s nullglob dotglob

TOTAL_W=0; TOTAL_D=0; TOTAL_O=0
SIZE_W=0; SIZE_D=0; SIZE_O=0

for t in $TIERS_SP; do
  dir="$ROOT/$t"
  if [ ! -d "$dir" ]; then
    printf ' [%-8s] %-20s : 目录不存在\n' "缺失" "$t"
    continue
  fi

  role="其他"; key=O
  if list_has "$WEIGHTS_SP" "$t"; then role="模型权重"; key=W; fi
  if list_has "$DATASETS_SP" "$t"; then role="数据集"; key=D; fi

  n=0; n_dirs=0; n_files=0
  for entry in "$dir"/*; do
    base="$(basename "$entry")"
    is_ignored "$base" && continue
    n=$((n + 1))
    if [ -d "$entry" ]; then n_dirs=$((n_dirs + 1)); else n_files=$((n_files + 1)); fi
  done
  bytes="$(du -sb "$dir" 2>/dev/null | awk '{print $1}')"
  bytes="${bytes:-0}"

  case "$key" in
    W) TOTAL_W=$((TOTAL_W + n_dirs)); SIZE_W=$((SIZE_W + bytes)) ;;
    D) TOTAL_D=$((TOTAL_D + n_dirs)); SIZE_D=$((SIZE_D + bytes)) ;;
    O) TOTAL_O=$((TOTAL_O + n_dirs)); SIZE_O=$((SIZE_O + bytes)) ;;
  esac

  printf ' [%-8s] %-20s : %3d 个条目 (%d 目录 / %d 文件)  总计 %s\n' \
    "$role" "$t" "$n" "$n_dirs" "$n_files" "$(human "$bytes")"

  if [ "$LIST" = 1 ] && [ "$n" -gt 0 ]; then
    while IFS= read -r line; do
      [ -n "$line" ] || continue
      eb="${line%%$'\t'*}"
      ename="${line#*$'\t'}"
      printf '      - %-40s %10s\n' "$ename" "$(human "$eb")"
    done < <(
      for entry in "$dir"/*; do
        base="$(basename "$entry")"
        is_ignored "$base" && continue
        eb="$(du -sb "$entry" 2>/dev/null | awk '{print $1}')"
        printf '%s\t%s\n' "${eb:-0}" "$base"
      done | sort -nr
    )
  fi
done

# 若文档未标注角色，至少把含 "dataset" 字样的 tier 识别出来做提示
if [ -z "$WEIGHTS_SP" ] && [ -z "$DATASETS_SP" ]; then
  echo "------------------------------------------"
  echo " 文档未配置 weights_tiers / datasets_tiers："
  echo " 以上按分类目录统计；如需单独汇总模型权重与数据集，请在 storage-config 中补齐角色。"
fi

echo "------------------------------------------"
echo " 汇总："
echo "   模型权重 : $TOTAL_W 个   $(human "$SIZE_W")"
echo "   数据集   : $TOTAL_D 个   $(human "$SIZE_D")"
echo "   其他     : $TOTAL_O 个   $(human "$SIZE_O")"
echo "=========================================="
exit 0
