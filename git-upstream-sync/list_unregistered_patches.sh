#!/usr/bin/env bash
###############################################################################
# list_unregistered_patches.sh — 找出「改了上游文件、却忘了登记」的漏网之鱼
#
# 用途：
#   上游同步的冲突只会出现在补丁登记表里的文件。因此「相对基线改动过、且属于
#   上游的文件」必须 100% 出现在登记表里；差集就是漏登记，同步前必须补上。
#
# 用法：
#   bash <skills>/git-upstream-sync/list_unregistered_patches.sh <patch-registry> [选项]
#
#   参数：
#     <patch-registry>        补丁登记表（Markdown），表里用 `反引号` 写文件路径
#     --base <ref>            对比基线，默认 = git merge-base HEAD <upstream-ref>
#     --upstream-ref <ref>    上游 ref，默认取当前分支的上游（@{upstream}）
#     --quiet                 只打印未登记文件，不打印统计
#     -h, --help              显示帮助
#
#   判定逻辑：
#     1. changed  = git diff --name-only --no-renames <base>...HEAD
#     2. upstream = git ls-tree -r --name-only <base>        （基线里就有的文件）
#     3. 候选 M   = changed ∩ upstream                        （改了上游既有文件）
#     4. 未登记   = 候选 M - 登记表里反引号中的路径
#
# 退出码：
#   0  全部已登记（或本次没有改上游文件）
#   1  存在未登记的上游文件（需要补登记，或改成新增文件）
#   2  参数 / 仓库 / 登记表错误
#
# 只依赖 bash + git，不联网。
###############################################################################
set -uo pipefail

PROG="$(basename "$0")"
REGISTRY=""
BASE=""
UPSTREAM_REF=""
QUIET=0

usage() {
  sed -n '3,30p' "$0" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

die() { printf '%s: %s\n' "$PROG" "$*" >&2; exit 2; }

# ---------------------------------------------------------------- 参数解析
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help)       usage 0 ;;
    --base)          [ $# -ge 2 ] || die "--base 需要一个 ref"; BASE="$2"; shift 2 ;;
    --base=*)        BASE="${1#*=}"; shift ;;
    --upstream-ref)  [ $# -ge 2 ] || die "--upstream-ref 需要一个 ref"; UPSTREAM_REF="$2"; shift 2 ;;
    --upstream-ref=*) UPSTREAM_REF="${1#*=}"; shift ;;
    --quiet|-q)      QUIET=1; shift ;;
    -*)              die "未知选项：$1（--help 看用法）" ;;
    *)               [ -z "$REGISTRY" ] || die "只能给一个登记表文件"
                     REGISTRY="$1"; shift ;;
  esac
done

[ -n "$REGISTRY" ] || die "缺少补丁登记表参数（--help 看用法）"
[ -f "$REGISTRY" ] || die "登记表不存在：$REGISTRY"

# 登记表可能是相对路径，先转绝对，后面要 cd 到仓库根
REGISTRY_DIR="$(cd "$(dirname "$REGISTRY")" && pwd)" || die "无法访问登记表目录"
REGISTRY="$REGISTRY_DIR/$(basename "$REGISTRY")"

git rev-parse --git-dir >/dev/null 2>&1 || die "当前目录不在 git 仓库里"
cd "$(git rev-parse --show-toplevel)" || die "无法进入仓库根"

# ---------------------------------------------------------------- 解析基线
BASE_LABEL="$BASE"
if [ -n "$BASE" ]; then
  git rev-parse --verify --quiet "$BASE^{commit}" >/dev/null || die "无法解析基线：$BASE"
elif [ -z "$UPSTREAM_REF" ]; then
  UPSTREAM_REF="$(git rev-parse --abbrev-ref --symbolic-full-name '@{upstream}' 2>/dev/null)" \
    || die "当前分支没有上游跟踪分支，请用 --upstream-ref <ref> 或 --base <ref> 指定"
fi

if [ -z "$BASE" ]; then
  git rev-parse --verify --quiet "$UPSTREAM_REF^{commit}" >/dev/null \
    || die "无法解析上游 ref：$UPSTREAM_REF"
  BASE="$(git merge-base HEAD "$UPSTREAM_REF" 2>/dev/null)" \
    || die "HEAD 与 $UPSTREAM_REF 没有共同祖先（merge-base 失败）"
  [ -n "$BASE" ] || die "merge-base 为空：HEAD 与 $UPSTREAM_REF 无共同祖先"
  BASE_LABEL="merge-base(HEAD, $UPSTREAM_REF)"
fi

# ---------------------------------------------------------------- 收集两类文件
tmpdir="$(mktemp -d 2>/dev/null || mktemp -d -t patches)" || die "无法创建临时目录"
trap 'rm -rf "$tmpdir"' EXIT

# 1) 相对基线改动过的文件；--no-renames 让"删旧名 + 加新名"两边都露面
git diff --name-only --no-renames "$BASE"...HEAD | sort -u > "$tmpdir/changed" \
  || die "git diff 失败"

# 2) 基线里就存在的文件 = 上游文件
git ls-tree -r --name-only "$BASE" | sort -u > "$tmpdir/upstream" || die "git ls-tree 失败"

# 3) 候选 M 文件
comm -12 "$tmpdir/changed" "$tmpdir/upstream" > "$tmpdir/modified"

# 4) 登记表里的路径：取所有 `反引号` 内容，只保留长得像路径的
grep -o '`[^`]*`' "$REGISTRY" 2>/dev/null | tr -d '`' > "$tmpdir/tokens" || true
: > "$tmpdir/registered"
while IFS= read -r tok; do
  case "$tok" in
    ''|*' '*|*$'\t'*) continue ;;                 # 命令、句子，不是路径
  esac
  case "$tok" in
    */*) : ;;                                     # 含 / —— 十之八九是路径
    *.*) : ;;                                     # pyproject.toml 这类单段文件名
    *)   continue ;;
  esac
  printf '%s\n' "${tok#./}" >> "$tmpdir/registered"
done < "$tmpdir/tokens"
sort -u "$tmpdir/registered" -o "$tmpdir/registered"

# 5) 差集 = 漏登记
comm -23 "$tmpdir/modified" "$tmpdir/registered" > "$tmpdir/missing"

n_upstream="$(wc -l < "$tmpdir/upstream" | tr -d ' ')"
n_changed="$(wc -l < "$tmpdir/changed" | tr -d ' ')"
n_mod="$(wc -l < "$tmpdir/modified" | tr -d ' ')"
n_missing="$(wc -l < "$tmpdir/missing" | tr -d ' ')"

# ---------------------------------------------------------------- 输出
if [ "$QUIET" -eq 0 ]; then
  printf '基线        : %s (%s)\n' "$BASE_LABEL" "$(git rev-parse --short "$BASE")"
  printf '上游文件    : %s 个\n' "$n_upstream"
  printf '本次改动    : %s 个\n' "$n_changed"
  printf '改到的上游文件: %s 个\n' "$n_mod"
  printf '登记表      : %s\n' "$REGISTRY"
  printf '\n'
fi

if [ "$n_missing" -gt 0 ]; then
  printf '未登记的上游文件（%s 个）：\n' "$n_missing"
  sed 's/^/  - /' "$tmpdir/missing"
  if [ "$QUIET" -eq 0 ]; then
    printf '\n处理：① 补一行到 %s（Patch ID / 文件 / 原因 / 类型 / 规模 / 负责人）\n' \
      "$(basename "$REGISTRY")"
    printf '      ② 或者改成"新增文件"，回退对上游文件的修改（首选）\n'
  fi
  exit 1
fi

[ "$QUIET" -eq 0 ] && printf '[ok] 所有改到的上游文件都已登记\n'
exit 0
