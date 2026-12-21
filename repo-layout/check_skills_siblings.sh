#!/usr/bin/env bash
# check_skills_siblings.sh — 检查 skills 文件夹所在目录是不是“只有文件夹”
#
# 适用：<skills>/（如 agent-skills/）与各项目文件夹同级；它们的共同父目录下
#       只允许出现文件夹（项目目录、skills 目录本身），不允许散落任何文件。
# 用法：
#   bash <skills>/repo-layout/check_skills_siblings.sh [<skills-parent>]
# 说明：
#   - 不传 <skills-parent> 时，默认取本脚本所在 git 仓库根目录的上一级。
#   - 只检查父目录第一层；目录内有什么不归本脚本管。
# 退出码：0 干净；1 发现散落文件；2 用法或环境错误。

set -u

usage() {
  cat <<'EOF'
用法: check_skills_siblings.sh [<skills-parent>]

检查 <skills> 所在目录（skills 与各项目文件夹的同级父目录）：
  - 父目录下只允许文件夹
  - 发现任何散落文件（含隐藏文件、指向文件的软链接）即失败

选项：
  -h, --help   显示本帮助
EOF
}

if [ "${BASH_VERSION:-}" = "" ]; then
  echo "错误：请用 bash 运行本脚本" >&2
  exit 2
fi

parent=""
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help)
      usage
      exit 0
      ;;
    -*)
      echo "错误：未知选项 $1" >&2
      usage >&2
      exit 2
      ;;
    *)
      if [ -n "$parent" ]; then
        echo "错误：只能指定一个目录" >&2
        usage >&2
        exit 2
      fi
      parent="$1"
      shift
      ;;
  esac
done

if [ -z "$parent" ]; then
  script_dir=$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd) || exit 2
  if git -C "$script_dir" rev-parse --show-toplevel >/dev/null 2>&1; then
    skills_root=$(git -C "$script_dir" rev-parse --show-toplevel) || exit 2
  else
    skills_root=$(CDPATH= cd -- "$script_dir/.." && pwd) || exit 2
  fi
  parent=$(dirname -- "$skills_root")
fi

if [ ! -d "$parent" ]; then
  echo "错误：目录不存在：$parent" >&2
  exit 2
fi
parent=$(CDPATH= cd -- "$parent" && pwd) || exit 2

violations=0
while IFS= read -r -d '' path; do
  # 软链接指向文件夹时也算文件夹；指向文件则算散落文件
  if [ -d "$path" ]; then
    continue
  fi
  name=$(basename -- "$path")
  printf 'VIOLATION file: %s\n' "$name"
  violations=$((violations + 1))
done < <(find "$parent" -mindepth 1 -maxdepth 1 ! -type d -print0)

if [ "$violations" -eq 0 ]; then
  echo "OK: skills 同目录只有文件夹：$parent"
  exit 0
fi

echo "FAIL: skills 同目录发现 $violations 个散落文件：$parent" >&2
echo "提示：用 grep -RIn '<关键词>' <parent>/<project> 定位归属项目，" >&2
echo "      中间产物放 <project>/tmp/<task>-<YYYYMMDD>/；规则见 repo-layout/SKILL.md §5。" >&2
exit 1
