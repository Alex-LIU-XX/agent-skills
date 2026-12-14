#!/usr/bin/env bash
###############################################################################
# check_storage.sh — 存储规划 Skill：确定性存储结构校验
#
# 校验 DATA_ROOT 是否符合三层存储规范：
#   checkpoints/   模型权重，每个模型一个子目录
#   datasets/      数据集，每个数据集一个子目录（语义名，不带 datasets-- 前缀）
#   assets/        仿真环境资产/基座工具，每个资产一个子目录
#
# 用法：
#   bash <skills>/storage-planning/scripts/check_storage.sh [DATA_ROOT]
#     缺省 DATA_ROOT 自动取 detect_env.sh 的输出
#
# 退出码：0 = 全部通过；1 = 发现违规
###############################################################################

set -u

# ---- 解析 DATA_ROOT ----
if [ $# -ge 1 ]; then
  DATA_ROOT="$1"
else
  OUT="$(bash "$(dirname "$0")/detect_env.sh" 2>/dev/null)"
  DATA_ROOT="$(echo "$OUT" | sed -n 's/.*DATA_ROOT[[:space:]]*:[[:space:]]*//p' | head -1)"
fi
DATA_ROOT="${DATA_ROOT:-}"

if [ -z "$DATA_ROOT" ]; then
  echo "[FAIL] 未确定 DATA_ROOT（detect_env.sh 未能辨识环境）"
  echo "  (可使用命令: bash check_storage.sh <DATA_ROOT> 手动指定)"
  exit 1
fi

if [ ! -d "$DATA_ROOT" ]; then
  echo "[FAIL] DATA_ROOT 不存在: $DATA_ROOT"
  echo "  (可使用命令: bash check_storage.sh <DATA_ROOT> 手动指定)"
  exit 1
fi

PASS=1
WARNINGS=0

note_fail() { echo "  [FAIL] $1"; PASS=0; }
note_warn() { echo "  [WARN] $1"; WARNINGS=$((WARNINGS+1)); }
body()      { echo "  $1"; }

echo "=========================================="
echo " 存储结构校验  (check_storage.sh)"
echo " DATA_ROOT = $DATA_ROOT"
echo "=========================================="

# ---------------------------------------------------------------------------
# 1. 顶层目录检查：只允许 checkpoints / datasets / assets
# ---------------------------------------------------------------------------
echo "[1/5] 顶层结构检查"
if [ -d "$DATA_ROOT/checkpoints" ] && [ -d "$DATA_ROOT/datasets" ] && [ -d "$DATA_ROOT/assets" ]; then
  body "  ✓ 三大功能目录齐全 (checkpoints/datasets/assets)"
else
  note_fail "缺少三大功能目录之一 (checkpoints/datasets/assets)"
fi

for entry in "$DATA_ROOT"/* "$DATA_ROOT"/.[!.]* "$DATA_ROOT"/..?*; do
  [ -e "$entry" ] || continue
  base="$(basename "$entry")"
  case "$base" in
    checkpoints|datasets|assets) continue ;;
  esac
  if [ -L "$entry" ]; then
    note_fail "顶层发现软链(应移除): $base -> $(readlink "$entry")"
  elif [ -f "$entry" ]; then
    note_fail "顶层发现散落文件(应移入对应分类): $base"
  else
    note_fail "顶层发现未归类目录(应移入 checkpoints/datasets/assets): $base"
  fi
done

# ---------------------------------------------------------------------------
# 2. checkpoints：每个子项应是模型权重目录
# ---------------------------------------------------------------------------
echo "[2/5] checkpoints 检查 (每个模型一个目录)"
CK_LIST="$(find "$DATA_ROOT/checkpoints" -mindepth 1 -maxdepth 1 ! -name '.*' 2>/dev/null)"
if [ -z "$CK_LIST" ]; then
  note_warn "checkpoints 为空或无内容"
fi
for d in $CK_LIST; do
  base="$(basename "$d")"
  if [ ! -d "$d" ]; then
    note_fail "checkpoints/$base 不是目录（不允许顶层散权重文件）"
    continue
  fi
  if [ -L "$d" ]; then
    note_warn "checkpoints/$base 为软链: $(readlink "$d")"
  fi
  # 内部应有权重文件或 snapshot 视图
  has_weight="$(find "$d" -type f \( -name '*.safetensors' -o -name '*.pt' -o -name '*.ckpt' -o -name '*.pth' -o -name '*.bin' -o -name '*.onnx' \) 2>/dev/null | head -1)"
  has_snap="$( [ -d "$d/snapshots" ] && echo yes || echo no )"
  if [ -z "$has_weight" ] && [ "$has_snap" = "no" ] && [ "$base" != "_hf-meta" ]; then
    note_warn "checkpoints/$base 内未发现权重文件或 snapshots 视图（可能是空目录/纯元数据）"
  fi
done
body "  ✓ 已检查 checkpoints 下 $(echo "$CK_LIST" | grep -c .) 个模型目录"

# ---------------------------------------------------------------------------
# 3. datasets：每个子项应是数据集目录，命名不带 datasets-- 前缀
# ---------------------------------------------------------------------------
echo "[3/5] datasets 检查"
DS_LIST="$(find "$DATA_ROOT/datasets" -mindepth 1 -maxdepth 1 ! -name '.*' 2>/dev/null)"
if [ -z "$DS_LIST" ]; then
  note_warn "datasets 为空（尚无数据集）"
else
  for d in $DS_LIST; do
    base="$(basename "$d")"
    if [ ! -d "$d" ]; then
      note_fail "datasets/$base 不是目录"
      continue
    fi
  done
  # 语义命名检查：顶层与分组目录(深度 2)内均不得出现 datasets-- 前缀
  while IFS= read -r bad; do
    [ -n "$bad" ] || continue
    base="$(basename "$bad")"
    note_warn "datasets/${bad#"$DATA_ROOT/datasets/"} 名字带 'datasets--' 前缀，应改为语义名: ${base##*--}"
  done < <(find "$DATA_ROOT/datasets" -mindepth 1 -maxdepth 2 -name 'datasets--*' 2>/dev/null)
  body "  ✓ 已检查 datasets 下 $(echo "$DS_LIST" | grep -c .) 个顶层目录"
fi

# ---------------------------------------------------------------------------
# 4. assets：每个子项应是资产目录
# ---------------------------------------------------------------------------
echo "[4/5] assets 检查"
AS_LIST="$(find "$DATA_ROOT/assets" -mindepth 1 -maxdepth 1 ! -name '.*' 2>/dev/null)"
if [ -z "$AS_LIST" ]; then
  note_warn "assets 为空（尚无仿真环境资产）"
else
  for d in $AS_LIST; do
    base="$(basename "$d")"
    if [ ! -d "$d" ]; then
      note_fail "assets/$base 不是目录"
    fi
  done
  body "  ✓ 已检查 assets 下 $(echo "$AS_LIST" | grep -c .) 个资产目录"
fi

# ---------------------------------------------------------------------------
# 5. snapshot 软链完整性抽查
# ---------------------------------------------------------------------------
echo "[5/5] snapshot 软链完整性抽查"
for snap in "$DATA_ROOT"/checkpoints/*/snapshots/*/; do
  [ -d "$snap" ] || continue
  cnt="$(find "$snap" -maxdepth 1 -type l ! -exec [ -e {} ] \; -print 2>/dev/null | wc -l)"
  if [ "$cnt" -gt 0 ]; then
    note_fail "$(basename "$(dirname "$(dirname "$snap")")")/$snap 有 $cnt 个破损软链"
  fi
done
body "  ✓ snapshot 软链检查完成"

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
  exit 1
fi
