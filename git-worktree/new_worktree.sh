#!/usr/bin/env bash
###############################################################################
# new_worktree.sh — 给一个分支开一个独立工作树（worktree），可选顺手装好环境
#
# 用途：
#   主工作区固定留在集成分支，每个 feature 分支开一个 worktree，
#   目录放在仓库目录树**之外**，互不干扰，切分支不影响当前改动。
#
# 用法：
#   bash <skills>/git-worktree/new_worktree.sh <branch> [选项]
#
#   参数：
#     <branch>               新分支名或已存在的分支名（feat/my-topic）
#     --base <ref>           新建分支的起点，默认 HEAD
#     --root <dir>           worktree 根目录，默认仓库同级的 <repo>.worktrees
#     --setup-cmd <cmd>      创建后在 worktree 内执行的命令（如装依赖）
#     --dry-run              只打印将要执行的命令，不落地
#     -h, --help             显示帮助
#
#   目录名 = 分支名里的 / 换成 -：
#     feat/my-topic  →  <root>/feat-my-topic
#
#   行为：
#     - 分支已存在 → 直接 checkout 到新 worktree
#     - 分支不存在 → 从 <base> 新建分支再 checkout
#     - 目标目录或 worktree 已存在 → 报错，退出码 1
#
# 退出码：
#   0  成功（或 --dry-run 演示成功）
#   1  目标已存在 / git 命令失败 / setup 命令失败
#   2  参数或环境错误
#
# 只依赖 bash + git，不联网。
###############################################################################
set -uo pipefail

PROG="$(basename "$0")"
BRANCH=""
BASE=""
ROOT=""
SETUP_CMD=""
DRY_RUN=0

usage() {
  sed -n '3,33p' "$0" | sed 's/^# \{0,1\}//'
  exit "${1:-0}"
}

die() { printf '%s: %s\n' "$PROG" "$*" >&2; exit 2; }
fail() { printf '%s: %s\n' "$PROG" "$*" >&2; exit 1; }

# ---------------------------------------------------------------- 参数解析
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help)      usage 0 ;;
    --base)         [ $# -ge 2 ] || die "--base 需要一个 ref"; BASE="$2"; shift 2 ;;
    --base=*)       BASE="${1#*=}"; shift ;;
    --root)         [ $# -ge 2 ] || die "--root 需要一个目录"; ROOT="$2"; shift 2 ;;
    --root=*)       ROOT="${1#*=}"; shift ;;
    --setup-cmd)    [ $# -ge 2 ] || die "--setup-cmd 需要一个命令"; SETUP_CMD="$2"; shift 2 ;;
    --setup-cmd=*)  SETUP_CMD="${1#*=}"; shift ;;
    --dry-run|-n)   DRY_RUN=1; shift ;;
    -*)             die "未知选项：$1（--help 看用法）" ;;
    *)              [ -z "$BRANCH" ] || die "只能给一个分支名"
                    BRANCH="$1"; shift ;;
  esac
done

[ -n "$BRANCH" ] || die "缺少分支名（--help 看用法）"
git rev-parse --git-dir >/dev/null 2>&1 || die "当前目录不在 git 仓库里"
git check-ref-format --branch "$BRANCH" >/dev/null 2>&1 \
  || die "非法分支名：$BRANCH"

TOPLEVEL="$(cd "$(git rev-parse --show-toplevel)" && pwd)" || die "无法定位仓库根"
REPO_NAME="$(basename "$TOPLEVEL")"

# 目录名：分支名里的 / 换成 -（目录名里不能有 /）
DIRNAME="${BRANCH//\//-}"
DIRNAME="${DIRNAME// /-}"

# 默认根：仓库同级 <repo>.worktrees —— 一定要在仓库目录树之外
if [ -z "$ROOT" ]; then
  ROOT="$(dirname "$TOPLEVEL")/${REPO_NAME}.worktrees"
fi
# 相对 --root 相对当前目录解析，再转绝对；能 cd 就顺手规范化掉 ..
case "$ROOT" in
  /*) : ;;
  *)  ROOT="$(pwd)/$ROOT" ;;
esac
[ -d "$ROOT" ] && ROOT="$(cd "$ROOT" && pwd)"    # 已存在就规范化掉 ./ 和 ..
TARGET="${ROOT%/}/${DIRNAME}"

# 起点分支：默认 HEAD
if [ -z "$BASE" ]; then
  BASE="HEAD"
else
  git rev-parse --verify --quiet "$BASE^{commit}" >/dev/null \
    || die "无法解析起点：$BASE"
fi

# ---------------------------------------------------------------- 预检
# 目标路径已存在（目录或文件）→ 直接报错，绝不覆盖别人的东西
if [ -e "$TARGET" ]; then
  fail "目标已存在：$TARGET（先 git worktree remove 或换个分支名）"
fi
if git worktree list --porcelain | grep -qx "worktree $TARGET"; then
  fail "worktree 已登记：$TARGET（git worktree list 里能看到）"
fi

# 目录名落在仓库目录树内部 = 会被误提交，且这个设计本身就不对
case "$TARGET/" in
  "$TOPLEVEL"/*)
    printf '%s: 注意：%s 在仓库目录树内部，worktree 应建在仓库之外（见 SKILL.md）\n' \
      "$PROG" "$TARGET" >&2
    ;;
esac

BRANCH_EXISTS=0
git show-ref --verify --quiet "refs/heads/$BRANCH" && BRANCH_EXISTS=1

# 分支已被别的 worktree 占用（git 自己也会拒绝，这里提前给清楚的话）
if [ "$BRANCH_EXISTS" -eq 1 ]; then
  while IFS= read -r line; do
    case "$line" in
      "worktree "*)  wt="${line#worktree }" ;;
      "branch refs/heads/$BRANCH")
        fail "分支 $BRANCH 已被 worktree 占用：$wt（一个分支只能被一个 worktree checkout）" ;;
    esac
  done < <(git worktree list --porcelain)
fi

# ---------------------------------------------------------------- 执行
if [ "$BRANCH_EXISTS" -eq 1 ]; then
  ADD=(git worktree add "$TARGET" "$BRANCH")
else
  ADD=(git worktree add -b "$BRANCH" "$TARGET" "$BASE")
fi

run() {
  if [ "$DRY_RUN" -eq 1 ]; then
    printf '[dry-run] %s\n' "$*"
    return 0
  fi
  "$@"
}

if [ "$DRY_RUN" -eq 1 ]; then
  printf '# 仓库根   : %s\n' "$TOPLEVEL"
  printf '# worktree : %s\n' "$TARGET"
  printf '# 分支     : %s（%s）\n' "$BRANCH" \
    "$([ "$BRANCH_EXISTS" -eq 1 ] && echo 已存在，直接 checkout || echo "新建，起点 $BASE")"
  run mkdir -p "$ROOT"
  run "${ADD[@]}"
  [ -n "$SETUP_CMD" ] && printf '[dry-run] (cd %s && %s)\n' "$TARGET" "$SETUP_CMD"
  printf '[dry-run] 未做任何改动\n'
  exit 0
fi

mkdir -p "$ROOT" || die "无法创建 worktree 根目录：$ROOT"
"${ADD[@]}" || fail "git worktree add 失败（分支是否已被其他 worktree 占用？）"

printf '[ok] worktree 已创建\n'
printf '     路径 : %s\n' "$TARGET"
printf '     分支 : %s\n' "$BRANCH"

# ---------------------------------------------------------------- 环境
# 每个 worktree 独立环境，但包缓存要放大盘，否则多树会撑爆系统盘
if [ -n "$SETUP_CMD" ]; then
  printf '[..] 安装环境：%s\n' "$SETUP_CMD"
  if ( cd "$TARGET" && sh -c "$SETUP_CMD" ); then
    printf '[ok] 环境装好了\n'
  else
    printf '%s: 环境安装失败（worktree 已创建，可进去手动重跑）\n' "$PROG" >&2
    exit 1
  fi
fi

cat <<EOF

下一步：
  cd $TARGET
  激活环境后开工；缓存目录记得指向大盘：
    UV_CACHE_DIR=<cache-dir>/uv  PIP_CACHE_DIR=<cache-dir>/pip
  查看全部工作树：git worktree list
EOF
exit 0
