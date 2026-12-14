#!/usr/bin/env bash
# testing-layers / suggest_layer.sh — 按改动文件给出「这次要跑哪几层测试」
#
# 用一列文件路径（或 git diff 输出）查规则表，输出最轻但要够的层，并提示先轻后重。
# 规则表在下面 load_rules() 里，自上而下、**第一个命中生效**；用 --rules FILE 可整表替换。
#
# 用法：
#   bash <skills>/testing-layers/suggest_layer.sh --help
#   bash <skills>/testing-layers/suggest_layer.sh <changed-file>...
#   bash <skills>/testing-layers/suggest_layer.sh --explain <changed-file>...
#   bash <skills>/testing-layers/suggest_layer.sh --rules ./my-rules.txt --explain <changed-file>...
#
# 规则文件格式（每行一条，`#` 开头为注释）：
#   <层列表> <正则> <说明>
#   - 层列表用逗号分隔，可选：unit / smoke / overfit / short / full / none
#   - 正则里**不要有空格**（空白是字段分隔符）；按 bash `[[ =~ ]]` 语法写
#   例：
#     unit,overfit   (^|/)mylib/      我的库：单测 + 过拟合
#     short          (^|/)deploy/     部署脚本：短全链路
#
# 退出码：0 已给出建议；2 参数错误 / 规则文件不可读或含非法层名。
set -uo pipefail

PROG="${0##*/}"
EXPLAIN=0
RULES_FILE=""
NFILES=0
FILES=()
WANT_UNIT=0
WANT_SMOKE=0
WANT_OVERFIT=0
WANT_SHORT=0
WANT_FULL=0
WANT_NONE=0

# ---------------------------------------------------------------- 规则表
# 顺序 = 优先级：自上而下，第一个命中生效。
load_rules() {
  if [ -n "$RULES_FILE" ]; then
    [ -r "$RULES_FILE" ] || bad_usage "规则文件不可读：$RULES_FILE"
    cat "$RULES_FILE"
    return
  fi
  cat <<'RULES'
# <层>            <正则>                                                              <说明>
none              (^|/)([Dd]ocs?|README|CHANGELOG|CONTRIBUTING|LICENSE)(/|\.|$)        文档：不跑测试
unit              (^|/)(tests?|__tests__|specs?)/                                      测试目录：跑它覆盖的层
unit              (^|/)conftest\.py$                                                   测试夹具
unit              (^|/)test_[^/]*\.(py|ts|js|sh)$                                      测试文件本身
short             (^|/)\.gitlab-ci\.yml$                                               打包/CI：验证打包与取数链路
short             (^|/)\.github/workflows/                                             打包/CI
short             (^|/)(Makefile|Dockerfile)$                                          构建/镜像
short             (^|/)(ci|packaging|build|deploy|release)/                            打包/CI 目录
short             (^|/)(pack|upload|download|fetch|cloud|data_io)[^/]*\.(sh|py)$        取数/产物搬运
overfit,short     (^|/)(train|trainer|launcher|launch|entrypoint|run_train)[^/]*\.(sh|py)$  训练入口/循环
unit,overfit      (^|/)(transforms?|geometry|rotation|quaternion|normaliz|losses?|metrics?|math)/  数学/transform 目录
unit,overfit      (^|/)(transform|transforms|geometry|rotation|quaternion|normaliz|loss|metric|math)[^/]*\.(py|ts)$  数学/transform 文件
unit,overfit      (^|/)configs?/|\.(ya?ml|toml|ini)$|(^|/)(schema|settings)[^/]*\.(py|json)$  配置/schema
smoke,overfit     (^|/)(dataloaders?|datasets?|models?|policies|policy|backbone|forward)/  框架目录：forward/dataloader
smoke,overfit     (^|/)(dataloader|dataset|data_config|forward|model|models|policy|backbone)[^/]*\.(py|ts)$  框架文件：forward/dataloader
RULES
}

usage() {
  cat <<'EOF'
用法：suggest_layer.sh [--explain] [--rules FILE] <changed-file>...

输入改动过的文件路径，输出这次该跑哪几层（单元 / 模块 smoke / overfit / 短全链路 / 完整训练），
并给出「先轻后重」的执行顺序。规则表在脚本内，可用 --rules FILE 覆盖。

选项：
  --explain       打印命中的规则（层 + 正则 + 说明），否则只给结论
  --rules FILE    用外部规则表替换内置表
  -h, --help      显示本帮助并以 0 退出

层名（规则文件里用）：
  unit     单元测试        秒级 / CPU
  smoke    模块 smoke      秒~分 / 1 GPU
  overfit  过拟合 smoke    分 / 1 GPU
  short    短全链路        十分钟量级 / 1 GPU
  full     完整训练        小时级 / 多卡
  none     不跑（仅文档）

示例：
  bash <skills>/testing-layers/suggest_layer.sh src/transforms/rotation.py
  git diff --name-only HEAD~1 | xargs bash <skills>/testing-layers/suggest_layer.sh

退出码：0 已给出建议；2 参数错误 / 规则文件不可读或含非法层名。
EOF
}

bad_usage() {
  printf '[%s] %s\n' "$PROG" "$*" >&2
  printf '[%s] 用 --help 看用法\n' "$PROG" >&2
  exit 2
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --explain)  EXPLAIN=1; shift ;;
    --rules)    [ "$#" -ge 2 ] || bad_usage "--rules 需要一个文件路径"
                RULES_FILE="$2"; shift 2 ;;
    --rules=*)  RULES_FILE="${1#*=}"; shift ;;
    -*)         bad_usage "未知参数：$1" ;;
    *)          FILES+=("$1"); NFILES=$((NFILES + 1)); shift ;;
  esac
done

if [ "$NFILES" -eq 0 ]; then
  usage >&2
  printf '[%s] 至少要给一个改动文件路径\n' "$PROG" >&2
  exit 2
fi

if [ -n "$RULES_FILE" ] && [ ! -r "$RULES_FILE" ]; then
  bad_usage "规则文件不可读：$RULES_FILE"
fi

# 层名校验放在载入阶段：错在规则表里就不要等到匹配到一半才炸
valid_layer() {
  case "$1" in
    unit|smoke|overfit|short|full|none) return 0 ;;
    *) return 1 ;;
  esac
}

RE_LAYERS=()
RE_PAT=()
RE_DESC=()
RCOUNT=0
while IFS= read -r line; do
  case "$line" in ''|'#'*) continue ;; esac
  layers=""; pat=""; desc=""
  read -r layers pat desc <<< "$line"
  [ -n "$layers" ] && [ -n "$pat" ] || continue
  for l in ${layers//,/ }; do
    valid_layer "$l" || bad_usage "规则里出现未知层名：$l（可用：unit/smoke/overfit/short/full/none）"
  done
  RE_LAYERS+=("$layers")
  RE_PAT+=("$pat")
  RE_DESC+=("${desc:-（无说明）}")
  RCOUNT=$((RCOUNT + 1))
done < <(load_rules)

if [ "$RCOUNT" -eq 0 ]; then
  bad_usage "规则表为空：${RULES_FILE:-（内置）}"
fi

# ---------------------------------------------------------------- 层元数据
layer_cn() {
  case "$1" in
    unit)    echo "单元测试" ;;
    smoke)   echo "模块 smoke" ;;
    overfit) echo "overfit smoke" ;;
    short)   echo "短全链路" ;;
    full)    echo "完整训练" ;;
    none)    echo "不跑（仅文档）" ;;
    *)       return 1 ;;
  esac
}

layer_cost() {
  case "$1" in
    unit)    echo "秒级 / CPU" ;;
    smoke)   echo "秒~分 / 1 GPU" ;;
    overfit) echo "分 / 1 GPU" ;;
    short)   echo "十分钟量级 / 1 GPU" ;;
    full)    echo "小时级 / 多卡" ;;
    none)    echo "0" ;;
  esac
}

layer_cmd() {
  case "$1" in
    unit)    echo "<test-cmd>" ;;
    smoke)   echo "<smoke-cmd>" ;;
    overfit) echo "<overfit-cmd>" ;;
    short)   echo "<train-cmd> MAX_STEPS=50" ;;
    full)    echo "<train-cmd>" ;;
    none)    echo "-" ;;
  esac
}

add_layers() {
  local l
  for l in ${1//,/ }; do
    case "$l" in
      unit)    WANT_UNIT=1 ;;
      smoke)   WANT_SMOKE=1 ;;
      overfit) WANT_OVERFIT=1 ;;
      short)   WANT_SHORT=1 ;;
      full)    WANT_FULL=1 ;;
      none)    WANT_NONE=1 ;;
      *)       bad_usage "规则里出现未知层名：$l（可用：unit/smoke/overfit/short/full/none）" ;;
    esac
  done
}

# ---------------------------------------------------------------- 逐文件匹配
printf '每个文件命中的规则：\n'
i=0
while [ "$i" -lt "$NFILES" ]; do
  f="${FILES[$i]}"
  norm="${f#./}"
  hit=0
  r=0
  while [ "$r" -lt "$RCOUNT" ]; do
    if [[ "$norm" =~ ${RE_PAT[$r]} ]]; then
      add_layers "${RE_LAYERS[$r]}"
      if [ "$EXPLAIN" = "1" ]; then
        printf '  %-46s → %-18s [%s]  re=%s\n' "$norm" "${RE_LAYERS[$r]}" "${RE_DESC[$r]}" "${RE_PAT[$r]}"
      else
        printf '  %-46s → %-18s [%s]\n' "$norm" "${RE_LAYERS[$r]}" "${RE_DESC[$r]}"
      fi
      hit=1
      break
    fi
    r=$((r + 1))
  done
  if [ "$hit" -eq 0 ]; then
    add_layers "unit,overfit"
    printf '  %-46s → %-18s [未命中规则：兜底，请人工判断]\n' "$norm" "unit,overfit"
  fi
  i=$((i + 1))
done

# ---------------------------------------------------------------- 汇总
printf '\n建议（合并去重，先轻后重）：\n'
n=0
for l in unit smoke overfit short full; do
  case "$l" in
    unit)    want=$WANT_UNIT ;;
    smoke)   want=$WANT_SMOKE ;;
    overfit) want=$WANT_OVERFIT ;;
    short)   want=$WANT_SHORT ;;
    full)    want=$WANT_FULL ;;
  esac
  [ "$want" -eq 1 ] || continue
  n=$((n + 1))
  printf '  %d. %s（%s）→ %s\n' "$n" "$(layer_cn "$l")" "$(layer_cost "$l")" "$(layer_cmd "$l")"
done

if [ "$n" -eq 0 ]; then
  if [ "$WANT_NONE" -eq 1 ]; then
    printf '  只改了文档 → 不跑测试（格式化/lint 仍然要过）。\n'
  else
    printf '  （无建议：请检查输入路径）\n'
  fi
fi

printf '\n决策：先跑第 1 层，过了再往上；能本地跑就不上集群；只有正式实验才跑完整训练。\n'
printf '详情与判据见 SKILL.md §1（五层表）与 §2（改动 → 层矩阵）。\n'
exit 0
