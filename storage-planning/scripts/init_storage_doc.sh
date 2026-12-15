#!/usr/bin/env bash
###############################################################################
# init_storage_doc.sh — storage-planning Skill：生成项目存储规范文档
#
# 交互式询问使用者存储规范，渲染 templates/storage.md 模板，写入
# <repo>/docs/storage.md（可用 --doc 改路径）。文档包含本机具体路径，
# 属于本地配置；脚本本身不写死任何具体路径。
#
# 安全约定：
#   - 目标文档已存在时默认拒绝覆盖（需显式 --force）
#   - 不会自动创建存储根目录；缺失的分类目录默认只提示，--create-dirs 才创建
#
# 用法：
#   bash init_storage_doc.sh                 # 交互式
#   bash init_storage_doc.sh --root DIR --tiers a,b,c --non-interactive
#   bash init_storage_doc.sh --help
#
# 退出码：0 = 生成成功；2 = 参数 / 校验 / 文件错误
###############################################################################

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEMPLATE="$SCRIPT_DIR/../templates/storage.md"

usage() {
  cat <<'EOF'
用法：
  bash init_storage_doc.sh [选项]
  bash init_storage_doc.sh --root DIR --tiers a,b,c --non-interactive

选项：
  --root DIR                  存储根目录（绝对路径，必填）
  --tiers a,b,c               顶层分类目录（逗号分隔，必填）
  --weights-tiers a,b         模型权重分类目录（须是 tiers 子集，可留空）
  --datasets-tiers a,b        数据集分类目录（须是 tiers 子集，可留空）
  --extras a,b                额外允许的顶层目录名（可留空）
  --forbidden-prefixes a,b    禁止的名字前缀（可留空）
  --check-depth N             禁止前缀扫描深度（默认 2）
  --check-broken-symlinks y|n 是否检查破损软链（yes/no，默认 no）
  --ignore a,b                忽略名字（可留空）
  --env-note TEXT             环境 / 挂载说明（默认「仅本机」）
  --doc PATH                  输出文档路径（默认 <repo>/docs/storage.md）
  --create-dirs               对确认要用的缺失分类目录执行 mkdir -p
  --force                     覆盖已存在的文档
  --non-interactive           不进入交互提问（缺必填项则报错退出）
  -h, --help                  显示本帮助

说明：
  - 选择"用到再建"的分类目录不要写进 tiers / extras，等实际创建后再补文档。
  - 存储根目录不存在时不会自动创建，只提示。
EOF
}

DOC=""
ROOT=""
TIERS=""
WEIGHTS_TIERS=""
DATASETS_TIERS=""
EXTRAS=""
PREFIXES=""
DEPTH="2"
CHECK_BROKEN="no"
IGNORE=""
ENV_NOTE=""
CREATE_DIRS=0
FORCE=0
NON_INTERACTIVE=0

die() { echo "[FAIL] $1" >&2; exit 2; }
trim() { local s="$1"; s="${s#"${s%%[![:space:]]*}"}"; s="${s%"${s##*[![:space:]]}"}"; printf '%s' "$s"; }

while [ $# -gt 0 ]; do
  key=""; val=""
  case "$1" in
    --doc|--root|--tiers|--weights-tiers|--datasets-tiers|--extras|\
    --forbidden-prefixes|--check-depth|--check-broken-symlinks|--ignore|--env-note)
      [ $# -ge 2 ] || die "参数 $1 需要一个值"
      key="$1"; val="$2"; shift 2 ;;
    --doc=*|--root=*|--tiers=*|--weights-tiers=*|--datasets-tiers=*|--extras=*|\
    --forbidden-prefixes=*|--check-depth=*|--check-broken-symlinks=*|--ignore=*|--env-note=*)
      key="${1%%=*}"; val="${1#*=}"; shift ;;
    --create-dirs) CREATE_DIRS=1; shift; continue ;;
    --force) FORCE=1; shift; continue ;;
    --non-interactive) NON_INTERACTIVE=1; shift; continue ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[FAIL] 未知参数: $1" >&2; usage >&2; exit 2 ;;
  esac
  case "$key" in
    --doc) DOC="$val" ;;
    --root) ROOT="$val" ;;
    --tiers) TIERS="$val" ;;
    --weights-tiers) WEIGHTS_TIERS="$val" ;;
    --datasets-tiers) DATASETS_TIERS="$val" ;;
    --extras) EXTRAS="$val" ;;
    --forbidden-prefixes) PREFIXES="$val" ;;
    --check-depth) DEPTH="$val" ;;
    --check-broken-symlinks) CHECK_BROKEN="$val" ;;
    --ignore) IGNORE="$val" ;;
    --env-note) ENV_NOTE="$val" ;;
  esac
done

# 语义别名：--check-broken-symlinks y|n 归一化
case "$CHECK_BROKEN" in
  y|Y|yes|YES|true|1) CHECK_BROKEN="yes" ;;
  n|N|no|NO|false|0) CHECK_BROKEN="no" ;;
  *) die "check-broken-symlinks 只能是 yes 或 no，当前: $CHECK_BROKEN" ;;
esac

# ---------- 定位输出文档 ----------
if [ -z "$DOC" ]; then
  REPO=""
  if command -v git >/dev/null 2>&1; then
    REPO="$(git rev-parse --show-toplevel 2>/dev/null || true)"
  fi
  [ -n "$REPO" ] || REPO="$(pwd)"
  DOC="$REPO/docs/storage.md"
fi

if [ ! -f "$TEMPLATE" ]; then
  die "模板不存在: $TEMPLATE"
fi
if [ -e "$DOC" ] && [ "$FORCE" != "1" ]; then
  die "文档已存在: $DOC（拒绝覆盖；确需覆盖请加 --force）"
fi

# ---------- 工具函数 ----------
norm_csv() {
  echo "$1" | tr ',' '\n' | while IFS= read -r x; do
    x="$(trim "$x")"
    [ -n "$x" ] && printf '%s\n' "$x"
  done | awk '!seen[$0]++' | paste -sd, -
}
list_has() {
  local item="$2" x
  for x in $1; do [ "$x" = "$item" ] && return 0; done
  return 1
}
validate_name() { # value kind
  local v="$1" kind="$2"
  case "$v" in
    ""|"."|"..") die "$kind 含非法名字: '$v'" ;;
    */*|*[[:space:]]*) die "$kind 名字不能含斜杠或空白: '$v'" ;;
  esac
}

# ---------- 交互式提问 ----------
in_interactive() { [ "$NON_INTERACTIVE" != "1" ] && [ -t 0 ]; }
ask() { # prompt varname default
  local prompt="$1" __var="$2" def="${3:-}" ans=""
  in_interactive || return 0
  if [ -n "$def" ]; then
    IFS= read -r -p "$prompt [$def]: " ans || true
  else
    IFS= read -r -p "$prompt: " ans || true
  fi
  ans="${ans:-$def}"
  printf -v "$__var" '%s' "$ans"
}

if in_interactive; then
  echo "=========================================="
  echo " 生成存储规范文档 (init_storage_doc.sh)"
  echo " 输出: $DOC"
  echo "=========================================="
  while [ -z "$ROOT" ]; do
    IFS= read -r -p "1) 存储根目录（绝对路径）: " ROOT || die "取消输入"
    ROOT="$(trim "$ROOT")"
    [ -n "$ROOT" ] || echo "  根目录不能为空，请重新输入。"
  done
  ask "2) 顶层分类目录（逗号分隔，常见: checkpoints,datasets,assets,smoke）" TIERS "${TIERS:-checkpoints,datasets,assets,smoke}"
fi

# ---------- 校验 root ----------
ROOT="$(trim "$ROOT")"
[ -n "$ROOT" ] || die "缺少 --root（存储根目录绝对路径）"
case "$ROOT" in
  /*) ;;
  *) die "root 必须是绝对路径: $ROOT" ;;
esac
[ "$ROOT" != "/" ] || die "root 不能是 /"
case "$ROOT" in
  *"<"*|*">"*|*"{{"*|*"}}"*) die "root 不能包含占位符或尖括号: $ROOT" ;;
esac

# ---------- 校验 tiers ----------
TIERS="$(norm_csv "$TIERS")"
[ -n "$TIERS" ] || die "缺少 --tiers（顶层分类目录，逗号分隔）"
TIERS_SP="${TIERS//,/ }"
for t in $TIERS_SP; do validate_name "$t" "tiers"; done

# 交互：在知道 tiers 后推导角色默认值
if in_interactive; then
  if [ -z "$WEIGHTS_TIERS" ]; then
    for t in $TIERS_SP; do
      case "$t" in *checkpoint*|*weight*|*model*) WEIGHTS_TIERS="${WEIGHTS_TIERS:+$WEIGHTS_TIERS,}$t" ;; esac
    done
  fi
  if [ -z "$DATASETS_TIERS" ]; then
    for t in $TIERS_SP; do
      case "$t" in *dataset*) DATASETS_TIERS="${DATASETS_TIERS:+$DATASETS_TIERS,}$t" ;; esac
    done
  fi
  ask "3) 模型权重分类目录（逗号分隔，可留空）" WEIGHTS_TIERS "$WEIGHTS_TIERS"
  ask "4) 数据集分类目录（逗号分隔，可留空）" DATASETS_TIERS "$DATASETS_TIERS"
  ask "5) 额外允许的顶层目录名（逗号分隔，可留空）" EXTRAS "$EXTRAS"
  ask "6) 禁止的名字前缀（逗号分隔，可留空）" PREFIXES "$PREFIXES"
  ask "7) 禁止前缀扫描深度" DEPTH "$DEPTH"
  ask "8) 是否检查破损软链 (yes/no)" CHECK_BROKEN "$CHECK_BROKEN"
  ask "9) 忽略的名字（逗号分隔，可留空）" IGNORE "$IGNORE"
  ask "10) 环境 / 挂载说明" ENV_NOTE "${ENV_NOTE:-仅本机}"
fi

# ---------- 交互后归一化 ----------
case "$CHECK_BROKEN" in
  y|Y|yes|YES|true|1) CHECK_BROKEN="yes" ;;
  n|N|no|NO|false|0) CHECK_BROKEN="no" ;;
esac

# ---------- 归一化与角色校验 ----------
WEIGHTS_TIERS="$(norm_csv "$WEIGHTS_TIERS")"
DATASETS_TIERS="$(norm_csv "$DATASETS_TIERS")"
EXTRAS="$(norm_csv "$EXTRAS")"
PREFIXES="$(norm_csv "$PREFIXES")"
IGNORE="$(norm_csv "$IGNORE")"

for r in ${WEIGHTS_TIERS//,/ }; do
  list_has "$TIERS_SP" "$r" || die "weights_tiers 中的 '$r' 不在 tiers 中"
done
for r in ${DATASETS_TIERS//,/ }; do
  list_has "$TIERS_SP" "$r" || die "datasets_tiers 中的 '$r' 不在 tiers 中"
done
for e in ${EXTRAS//,/ }; do
  validate_name "$e" "extras"
  list_has "$TIERS_SP" "$e" && die "extras 中的 '$e' 已在 tiers 中"
done
for p in ${PREFIXES//,/ }; do
  validate_name "$p" "forbidden_prefixes"
done
for ig in ${IGNORE//,/ }; do
  validate_name "$ig" "ignore"
done
case "$DEPTH" in
  ''|*[!0-9]*) die "check_depth 必须是正整数，当前: $DEPTH" ;;
esac
[ "$DEPTH" -ge 1 ] || die "check_depth 必须 >= 1"
case "$CHECK_BROKEN" in
  yes|no) ;;
  *) die "check_broken_symlinks 只能是 yes 或 no" ;;
esac
ENV_NOTE="$(trim "${ENV_NOTE:-仅本机}")"

# ---------- 缺失目录提示 / 可选创建 ----------
if [ ! -d "$ROOT" ]; then
  if [ "$CREATE_DIRS" = "1" ]; then
    die "存储根目录不存在，不会自动创建根目录: $ROOT"
  fi
  echo "[WARN] 存储根目录当前不存在（可能未挂载 / 在另一台机器）: $ROOT" >&2
  echo "       仍生成文档；请确认路径后可稍后运行 check_storage.sh 校验。" >&2
else
  MISSING=()
  for t in $TIERS_SP; do
    [ -d "$ROOT/$t" ] || MISSING+=("$t")
  done
  if [ "${#MISSING[@]}" -gt 0 ]; then
    echo "[WARN] 以下分类目录尚不存在: ${MISSING[*]}" >&2
    if [ "$CREATE_DIRS" = "1" ]; then
      for t in "${MISSING[@]}"; do
        mkdir -p "$ROOT/$t" || die "创建目录失败: $ROOT/$t"
        echo "  [已创建] $ROOT/$t"
      done
    elif in_interactive; then
      ans=""
      IFS= read -r -p "是否现在创建以上分类目录? [y/N]: " ans || true
      case "$ans" in
        y|Y|yes|YES)
          for t in "${MISSING[@]}"; do
            mkdir -p "$ROOT/$t" || die "创建目录失败: $ROOT/$t"
            echo "  [已创建] $ROOT/$t"
          done ;;
        *) echo "  保持未创建；文档中仍保留这些分类，稍后创建后校验会 PASS。" ;;
      esac
    else
      echo "  未加 --create-dirs：保持未创建（文档中仍保留这些分类）。" >&2
    fi
  fi
fi

# ---------- 构造模板变量 ----------
role_of() {
  local t="$1"
  if list_has "$WEIGHTS_TIERS" "$t"; then echo "模型权重"
  elif list_has "$DATASETS_TIERS" "$t"; then echo "数据集"
  else echo "其他分类"
  fi
}

MAXLEN=0
for t in $TIERS_SP; do
  [ "${#t}" -gt "$MAXLEN" ] && MAXLEN="${#t}"
done
MAXLEN=$((MAXLEN + 2))

TIER_TREE=""
TIERS_INLINE=""
CLASSIFICATION_ROWS=""
idx=0
total=0
for _t in $TIERS_SP; do total=$((total + 1)); done
for t in $TIERS_SP; do
  idx=$((idx + 1))
  if [ "$idx" -eq 1 ] && [ "$total" -eq 1 ]; then branch="└── "
  elif [ "$idx" -eq "$total" ]; then branch="└── "
  else branch="├── "; fi
  role="$(role_of "$t")"
  TIER_TREE+="$(printf '%s%-*s # %s' "$branch" "$MAXLEN" "$t/" "$role")"$'\n'
  TIERS_INLINE="${TIERS_INLINE:+$TIERS_INLINE、}\`$t/\`"
  CLASSIFICATION_ROWS+="$(printf '| %s内容 | `%s/` | 每个主体一个子目录（按项目实际补充） |' "$role" "$t")"$'\n'
done
TIER_TREE="${TIER_TREE%$'\n'}"
CLASSIFICATION_ROWS="${CLASSIFICATION_ROWS%$'\n'}"

NAMING_RULES="- **一个子目录一个主体**，目录名使用语义化名字。
- 分类目录顶层只能放子目录，不散放文件。
- 权重 / 数据等实体文件直接放在对应子目录内。
- 禁止在存储根目录顶层散落文件、软链或未归类目录。"
if [ -n "$PREFIXES" ]; then
  NAMING_RULES+=$'\n'"- 名称不得以下列前缀开头：$(for p in ${PREFIXES//,/ }; do printf '`%s` ' "$p"; done | sed 's/ $//')。"
fi
NAMING_RULES+=$'\n'"- 其他项目特有命名约定请在此补充。"

EXEMPTIONS="- 以 \`.\` 开头的隐藏文件 / 目录不参与结构校验。"
if [ -n "$IGNORE" ]; then
  EXEMPTIONS+=$'\n'"- 忽略以下名字：$(for ig in ${IGNORE//,/ }; do printf '`%s` ' "$ig"; done | sed 's/ $//')。"
fi
EXEMPTIONS+=$'\n'"- 其他豁免（免检目录、元数据占位目录、允许软链的位置等）请在此补充。"

HARD_CONSTRAINTS="- 顶层只允许 $(for t in $TIERS_SP; do printf '`%s/` ' "$t"; done | sed 's/ $//')${EXTRAS:+（及 extras 中登记的 $(for e in ${EXTRAS//,/ }; do printf '\`%s\` ' "$e"; done | sed 's/ $//')）}，不得出现散落文件、软链或未归类目录。
- 分类目录顶层只能放目录，不得散放文件。"
if [ -n "$PREFIXES" ]; then
  HARD_CONSTRAINTS+=$'\n'"- 名称不得命中禁止前缀：$(for p in ${PREFIXES//,/ }; do printf '`%s` ' "$p"; done | sed 's/ $//')。"
fi
if [ "$CHECK_BROKEN" = "yes" ]; then
  HARD_CONSTRAINTS+=$'\n'"- 不得存在破损软链。"
fi
HARD_CONSTRAINTS+=$'\n'"- 临时 / 冒烟等测试产物应进入对应分类目录，不混入正式权重与数据集目录。"

# ---------- 渲染模板 ----------
mkdir -p "$(dirname "$DOC")" || die "无法创建输出目录: $(dirname "$DOC")"
TMP="$DOC.tmp.$$"
trap 'rm -f "$TMP"' EXIT
DATE_STR="$(date +%F)"

while IFS= read -r line || [ -n "$line" ]; do
  line="${line//"{{ROOT}}"/"$ROOT"}"
  line="${line//"{{TIERS}}"/"$TIERS"}"
  line="${line//"{{WEIGHTS_TIERS}}"/"$WEIGHTS_TIERS"}"
  line="${line//"{{DATASETS_TIERS}}"/"$DATASETS_TIERS"}"
  line="${line//"{{EXTRAS}}"/"$EXTRAS"}"
  line="${line//"{{FORBIDDEN_PREFIXES}}"/"$PREFIXES"}"
  line="${line//"{{CHECK_DEPTH}}"/"$DEPTH"}"
  line="${line//"{{CHECK_BROKEN}}"/"$CHECK_BROKEN"}"
  line="${line//"{{IGNORE}}"/"$IGNORE"}"
  line="${line//"{{ENV_NOTE}}"/"$ENV_NOTE"}"
  line="${line//"{{TIER_TREE}}"/"$TIER_TREE"}"
  line="${line//"{{TIERS_INLINE}}"/"$TIERS_INLINE"}"
  line="${line//"{{CLASSIFICATION_ROWS}}"/"$CLASSIFICATION_ROWS"}"
  line="${line//"{{NAMING_RULES}}"/"$NAMING_RULES"}"
  line="${line//"{{EXEMPTIONS}}"/"$EXEMPTIONS"}"
  line="${line//"{{HARD_CONSTRAINTS}}"/"$HARD_CONSTRAINTS"}"
  line="${line//"{{DATE}}"/"$DATE_STR"}"
  printf '%s\n' "$line"
done < "$TEMPLATE" > "$TMP" || die "渲染模板失败"

if grep -qE '\{\{[A-Z_]+\}\}' "$TMP"; then
  die "渲染结果仍有未替换的模板占位符，请检查模板与脚本"
fi
mv "$TMP" "$DOC" || die "写入失败: $DOC"
trap - EXIT

echo "=========================================="
echo " 已生成存储规范文档"
echo "   $DOC"
echo "=========================================="
echo " 下一步："
echo "   bash \"$SCRIPT_DIR/check_storage.sh\" --doc \"$DOC\""
echo "   bash \"$SCRIPT_DIR/storage_stats.sh\" --doc \"$DOC\""
echo " 文档中的分类规则 / 豁免 / 命名规则可按项目实际继续编辑。"
exit 0
