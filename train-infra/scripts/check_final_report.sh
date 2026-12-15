#!/usr/bin/env bash
# 校验训练最终报告是否符合 train-infra 固定模板要求。
#
# 用法:
#   bash <skills>/train-infra/scripts/check_final_report.sh <report.md>
#   bash <skills>/train-infra/scripts/check_final_report.sh <report.md> --template <template.md>
#
# 检查项:
#   1) 固定章节 1–9 全部存在（标题不删不改）
#   2) 无未替换的 {{...}} 占位符
#   3) 必填主题：权重位置 / 训练数据集 / 基本训练参数 / 开环测试报告
#   4) 开环测试章节包含判定/指标/未执行说明之一
# 退出码: 0 通过；1 内容缺失/不符合；2 参数或文件错误。
set -uo pipefail

usage() {
  cat <<'USAGE'
用法: check_final_report.sh <report.md> [--template <template.md>]

校验最终训练报告是否包含 train-infra 固定模板的必备章节与必填项。
退出码: 0 通过；1 内容不符合；2 参数/文件错误。
USAGE
}

REPORT=""
TEMPLATE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/templates/training-final-report-template.md"
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --template) TEMPLATE="${2:?--template 需要文件路径}"; shift 2 ;;
    -*) echo "[error] 未知参数: $1" >&2; usage >&2; exit 2 ;;
    *)
      if [ -n "$REPORT" ]; then echo "[error] 多余参数: $1" >&2; usage >&2; exit 2; fi
      REPORT="$1"; shift ;;
  esac
done

[ -n "$REPORT" ] || { echo "[error] 缺少 <report.md>" >&2; usage >&2; exit 2; }
[ -f "$REPORT" ] || { echo "[error] 报告不存在: $REPORT" >&2; exit 2; }
[ -f "$TEMPLATE" ] || { echo "[error] 模板不存在: $TEMPLATE" >&2; exit 2; }

errors=0
err() { echo "✗ $*" >&2; errors=$((errors + 1)); }
ok() { echo "✓ $*"; }

# 1) 固定章节标题（从固定模板里提取一级二级章节，保持顺序一致）
expected_headings=(
  "## 1. 摘要"
  "## 2. 训练元信息"
  "## 3. 产物与权重位置"
  "## 4. 训练数据集"
  "## 5. 基本训练参数配置"
  "## 6. 训练结果"
  "## 7. 开环测试报告"
  "## 8. 问题、风险与未覆盖项"
  "## 9. 复现与附件"
)
for h in "${expected_headings[@]}"; do
  if grep -qF -- "$h" "$REPORT"; then :; else err "缺少固定章节: $h"; fi
done

# 2) 未替换占位符（{{...}}）
placeholder_hits=$(grep -nE '\{\{[^}]*\}\}' "$REPORT" || true)
if [ -n "$placeholder_hits" ]; then
  err "存在未替换的 {{...}} 占位符："
  echo "$placeholder_hits" | head -20 >&2
else
  ok "无未替换占位符"
fi

# 3) 必填主题与关键字段
section_of() { # $1=section heading, $2=next heading or empty
  awk -v start="$1" -v stop="$2" '
    $0 == start {on=1; next}
    stop != "" && $0 == stop {on=0}
    on {print}
  ' "$REPORT"
}

S2=$(section_of "## 2. 训练元信息" "## 3. 产物与权重位置")
S3=$(section_of "## 3. 产物与权重位置" "## 4. 训练数据集")
S4=$(section_of "## 4. 训练数据集" "## 5. 基本训练参数配置")
S5=$(section_of "## 5. 基本训练参数配置" "## 6. 训练结果")
S6=$(section_of "## 6. 训练结果" "## 7. 开环测试报告")
S7=$(section_of "## 7. 开环测试报告" "## 8. 问题、风险与未覆盖项")

[ -n "$S2" ] && grep -qE "commit|代码版本" <<< "$S2" || err "§2 缺代码版本/commit 信息"
[ -n "$S3" ] && grep -q "最终权重" <<< "$S3" || err "§3 缺最终权重位置（必填：权重位置）"
[ -n "$S3" ] && grep -qE "存在性|实际存放|路径" <<< "$S3" || err "§3 缺权重存在性/路径确认"
[ -n "$S4" ] && grep -q "数据集" <<< "$S4" || err "§4 缺训练数据集信息（必填）"
[ -n "$S5" ] && grep -qE "生效配置快照|effective" <<< "$S5" || err "§5 缺生效配置快照路径"
[ -n "$S5" ] && grep -qE "global batch|全局 batch|per-device batch" <<< "$S5" || err "§5 缺 batch/global batch 基本参数"
[ -n "$S6" ] && grep -qE "loss|吞吐|完成步数" <<< "$S6" || err "§6 缺训练结果指标"
if [ -n "$S7" ]; then
  if grep -qE "开环判定|指标|未执行" <<< "$S7"; then :; else err "§7 开环测试报告缺判定/指标/未执行说明"; fi
  if ! grep -qE "\|.*\|" <<< "$S7"; then err "§7 开环测试报告缺表格/结果（指标或未执行原因）"; fi
else
  err "§7 开环测试报告为空"
fi

# 4) 模板一致性检查（若提供了模板：检查模板中的固定章节标题均存在）
if [ -f "$TEMPLATE" ]; then
  tpl_headings=$(grep -E '^## [0-9]+\. ' "$TEMPLATE" || true)
  while IFS= read -r h; do
    [ -z "$h" ] && continue
    grep -qF -- "$h" "$REPORT" || err "模板章节缺失: $h"
  done <<< "$tpl_headings"
fi

if [ "$errors" -gt 0 ]; then
  echo "✗ 校验失败：$errors 项不符合：$REPORT" >&2
  exit 1
fi
ok "最终报告校验通过：$REPORT"
exit 0
