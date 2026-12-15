#!/usr/bin/env bash
###############################################################################
# check_storage.sh — storage-planning Skill：确定性存储结构校验
#
# 具体路径与分类目录来自项目文档 <repo>/docs/storage.md 中的
# ```storage-config 代码块（root / tiers / extras / forbidden_prefixes /
# check_depth / check_broken_symlinks / ignore）。脚本不写死任何项目路径；
# 首次使用请先按 SKILL.md 询问使用者并生成该文档。
#
# 用法：
#   bash check_storage.sh [--doc PATH] [--root DIR] [--tiers a,b,c]
#   bash check_storage.sh --help
#
# 退出码：
#   0 = PASS（结构合规）
#   1 = FAIL（发现违规）
#   2 = 配置 / 参数错误（文档缺失、占位符未填、未知参数等）
###############################################################################

set -u

usage() {
  cat <<'EOF'
用法：
  bash check_storage.sh [选项]

选项：
  --doc PATH     存储规范文档路径（默认 <repo>/docs/storage.md）
  --root DIR     临时覆盖文档中的 root
  --tiers a,b,c  临时覆盖文档中的 tiers（逗号分隔）
  -h, --help     显示本帮助

校验项：
  1) 配置有效：文档存在，root / tiers 非空且已替换占位符
  2) 根与分类目录：root 存在，所有 tiers 目录都存在
  3) 顶层结构：只允许 tiers + extras（忽略 ignore 与点开头名字）
  4) 分类目录内容：顶层只能放目录；禁止前缀在 check_depth 层内 FAIL
  5) 破损软链：check_broken_symlinks=yes 时检查分类目录内破损软链
  6) 内容错放启发式告警：weights_tiers 中疑似数据集、datasets_tiers 中疑似权重（WARN）

退出码：0 = PASS；1 = FAIL（有违规）；2 = 配置 / 参数错误
EOF
}

# ---------- 参数解析 ----------
DOC=""
ROOT_OVERRIDE=""
TIERS_OVERRIDE=""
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
    --tiers)
      [ $# -ge 2 ] || { echo "[FAIL] --tiers 需要一个列表参数" >&2; exit 2; }
      TIERS_OVERRIDE="$2"; shift 2 ;;
    --tiers=*) TIERS_OVERRIDE="${1#*=}"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[FAIL] 未知参数: $1" >&2; usage >&2; exit 2 ;;
  esac
done

# ---------- 定位文档 ----------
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
  echo " 或使用 --doc <路径> 指定已有文档。" >&2
  exit 2
fi

# ---------- 读取 storage-config 块 ----------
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
TIERS="$TIERS_OVERRIDE"
[ -n "$TIERS" ] || TIERS="$(cfg_get tiers)"
EXTRAS="$(cfg_get extras)"
PREFIXES="$(cfg_get forbidden_prefixes)"
DEPTH="$(cfg_get check_depth)"
[ -n "$DEPTH" ] || DEPTH="2"
CHECK_BROKEN="$(cfg_get check_broken_symlinks)"
[ -n "$CHECK_BROKEN" ] || CHECK_BROKEN="no"
IGNORE="$(cfg_get ignore)"
WEIGHTS_TIERS="$(cfg_get weights_tiers)"
DATASETS_TIERS="$(cfg_get datasets_tiers)"

# 逗号列表 → 空格分隔
norm_list() { echo "$1" | tr ',' ' ' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//'; }
TIERS_SP="$(norm_list "$TIERS")"
EXTRAS_SP="$(norm_list "$EXTRAS")"
PREFIXES_SP="$(norm_list "$PREFIXES")"
IGNORE_SP="$(norm_list "$IGNORE")"
WEIGHTS_SP="$(norm_list "$WEIGHTS_TIERS")"
DATASETS_SP="$(norm_list "$DATASETS_TIERS")"

# ---------- 配置有效性 ----------
echo "=========================================="
echo " 存储结构校验  (check_storage.sh)"
echo " 文档 = $DOC"
echo " ROOT = ${ROOT:-<未配置>}"
echo " TIERS = ${TIERS:-<未配置>}"
echo "=========================================="

if [ -z "$ROOT" ] || [ -z "$TIERS_SP" ]; then
  echo "[FAIL] 文档缺少 storage-config 配置：root 与 tiers 均不能为空" >&2
  echo " 请按 SKILL.md 补全 docs/storage.md 的 storage-config 块。" >&2
  exit 2
fi

case "$ROOT" in
  *"<"*|*">"*)
    echo "[FAIL] root 仍包含占位符，未填写真实路径: $ROOT" >&2
    exit 2 ;;
esac
case "$TIERS" in
  *"<"*|*">"*)
    echo "[FAIL] tiers 仍包含占位符，未填写真实分类目录: $TIERS" >&2
    exit 2 ;;
esac
case "$DEPTH" in
  ''|*[!0-9]*) echo "[FAIL] check_depth 必须是正整数，当前值: $DEPTH" >&2; exit 2 ;;
esac
[ "$DEPTH" -ge 1 ] || { echo "[FAIL] check_depth 必须 >= 1" >&2; exit 2; }
case "$CHECK_BROKEN" in
  yes|no) ;;
  *) echo "[FAIL] check_broken_symlinks 只能是 yes 或 no，当前值: $CHECK_BROKEN" >&2; exit 2 ;;
esac

if [ ! -d "$ROOT" ]; then
  echo "[FAIL] 存储根目录不存在: $ROOT"
  echo " (如换机器/未挂载，请按 docs/storage.md 的环境说明核对；不要擅自创建根目录)"
  exit 1
fi

PASS=1
WARNINGS=0
note_fail() { echo "  [FAIL] $1"; PASS=0; }
note_warn() { echo "  [WARN] $1"; WARNINGS=$((WARNINGS+1)); }
body()      { echo "  $1"; }

list_has() { # list item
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

# ---------------------------------------------------------------------------
# [1/6] 配置有效（已在上方校验，这里只做展示）
# ---------------------------------------------------------------------------
echo "[1/6] 配置检查"
body "  ✓ 文档与 storage-config 配置有效"
body "  分类目录: $(echo $TIERS_SP)"
[ -n "$EXTRAS_SP" ] && body "  额外允许顶层目录: $(echo $EXTRAS_SP)"
[ -n "$PREFIXES_SP" ] && body "  禁止前缀: $(echo $PREFIXES_SP) (扫描深度 $DEPTH)"
body "  破损软链检查: $CHECK_BROKEN"

# ---------------------------------------------------------------------------
# [2/6] 根与分类目录存在性
# ---------------------------------------------------------------------------
echo "[2/6] 根与分类目录检查"
for t in $TIERS_SP; do
  if [ ! -d "$ROOT/$t" ]; then
    note_fail "缺少顶层分类目录: $t（如使用者已确认创建，请 mkdir -p；否则先与使用者确认）"
  fi
done
[ "$PASS" = "1" ] && body "  ✓ 根目录与全部分类目录存在"

# ---------------------------------------------------------------------------
# [3/6] 顶层结构：只允许 tiers + extras
# ---------------------------------------------------------------------------
echo "[3/6] 顶层结构检查"
count=0
for entry in "$ROOT"/*; do
  base="$(basename "$entry")"
  is_ignored "$base" && continue
  if list_has "$TIERS_SP $EXTRAS_SP" "$base"; then
    continue
  fi
  count=$((count+1))
  if [ -L "$entry" ]; then
    note_fail "顶层发现软链: $base -> $(readlink "$entry")"
  elif [ -f "$entry" ]; then
    note_fail "顶层发现散落文件: $base"
  else
    note_fail "顶层发现未归类目录: $base"
  fi
done
[ "$count" -eq 0 ] && body "  ✓ 顶层无未归类条目"
[ "$count" -ne 0 ] && body "  ✗ 发现 $count 个未归类顶层条目"

# ---------------------------------------------------------------------------
# [4/6] 分类目录内容 + 禁止前缀
# ---------------------------------------------------------------------------
echo "[4/6] 分类目录内容检查"
for t in $TIERS_SP; do
  [ -d "$ROOT/$t" ] || continue
  n=0
  for entry in "$ROOT/$t"/*; do
    base="$(basename "$entry")"
    is_ignored "$base" && continue
    n=$((n+1))
    if [ ! -d "$entry" ]; then
      note_fail "$t/$base 不是目录（不允许在分类目录顶层散放文件）"
    fi
  done
  body "  ✓ 已检查 $t 下 $n 个条目"
done

if [ -n "$PREFIXES_SP" ]; then
  echo "[4/6] 禁止前缀检查"
  for prefix in $PREFIXES_SP; do
    for t in $TIERS_SP; do
      [ -d "$ROOT/$t" ] || continue
      while IFS= read -r p; do
        [ -n "$p" ] || continue
        rel="${p#"$ROOT"/}"
        note_fail "名字命中禁止前缀 '$prefix': $rel"
      done < <(find "$ROOT/$t" -mindepth 1 -maxdepth "$DEPTH" -name "${prefix}*" 2>/dev/null)
    done
  done
fi

# ---------------------------------------------------------------------------
# [5/6] 破损软链（可选）
# ---------------------------------------------------------------------------
echo "[5/6] 破损软链检查"
if [ "$CHECK_BROKEN" = "yes" ]; then
  for t in $TIERS_SP; do
    [ -d "$ROOT/$t" ] || continue
    while IFS= read -r p; do
      [ -n "$p" ] || continue
      rel="${p#"$ROOT"/}"
      note_fail "破损软链: $rel -> $(readlink "$p")"
    done < <(find "$ROOT/$t" -type l 2>/dev/null | while IFS= read -r q; do
               [ -e "$q" ] || printf '%s\n' "$q"
             done)
  done
  body "  ✓ 破损软链检查完成"
else
  body "  - 文档未开启破损软链检查 (check_broken_symlinks=no)"
fi

# ---------------------------------------------------------------------------
# [6/6] 内容错放启发式告警（WARN，不阻塞 PASS，但需要提示使用者确认）
# ---------------------------------------------------------------------------
echo "[6/6] 内容错放检查（启发式告警）"

# 数据集特征：meta/info.json、episodes/ 目录、或 2 层内存在 *.parquet
is_dataset_like() {
  local d="$1"
  [ -f "$d/meta/info.json" ] && return 0
  [ -d "$d/episodes" ] && return 0
  if find "$d" -maxdepth 2 -type f -name '*.parquet' -print -quit 2>/dev/null | grep -q .; then
    return 0
  fi
  return 1
}

# 模型权重特征：2 层内存在权重文件
is_weight_like() {
  local d="$1"
  find "$d" -maxdepth 2 -type f \
    \( -name '*.pt' -o -name '*.pth' -o -name '*.ckpt' -o -name '*.safetensors' -o -name '*.onnx' \) \
    -print -quit 2>/dev/null | grep -q .
}

if [ -n "$WEIGHTS_SP" ] || [ -n "$DATASETS_SP" ]; then
  for t in $WEIGHTS_SP; do
    [ -d "$ROOT/$t" ] || continue
    for entry in "$ROOT/$t"/*; do
      base="$(basename "$entry")"
      is_ignored "$base" && continue
      [ -d "$entry" ] || continue
      if is_dataset_like "$entry"; then
        note_warn "疑似数据集放在模型权重目录: $t/$base（含 meta/info.json / episodes/ / *.parquet 等数据集特征）"
      fi
    done
  done
  for t in $DATASETS_SP; do
    [ -d "$ROOT/$t" ] || continue
    for entry in "$ROOT/$t"/*; do
      base="$(basename "$entry")"
      is_ignored "$base" && continue
      [ -d "$entry" ] || continue
      if is_weight_like "$entry"; then
        note_warn "疑似模型权重放在数据集目录: $t/$base（含 .pt/.pth/.ckpt/.safetensors/.onnx 等权重文件）"
      fi
    done
  done
  body "  ✓ 内容错放检查完成"
else
  body "  - 文档未配置 weights_tiers / datasets_tiers，跳过内容错放检查"
fi

# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
echo "=========================================="
if [ "$PASS" = "1" ]; then
  echo " 结果: PASS  存储结构符合规范 ✓"
  echo " (WARN: $WARNINGS 条, 建议查看但非阻塞)"
  exit 0
else
  echo " 结果: FAIL  存储结构存在违规 ✗ 请按上方 [FAIL] 项整理"
  echo " (WARN: $WARNINGS 条)"
  exit 1
fi
