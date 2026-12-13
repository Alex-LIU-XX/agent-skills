#!/usr/bin/env bash
# ============================================================================
# salvage_run.sh — 训后卡死任务的离线补救 (v1, 在开发机 A100 上跑)
# ----------------------------------------------------------------------------
# 场景: 训练已完成 (CFS 有 final_model/) 但任务在训后段挂死 (无 open_eval/report/
# BOS 产物)。先手动 aihc job stop 停掉任务释放卡, 再用本脚本补齐三件套:
#   开环评测 → 报告 → 上传 BOS
#
# 用法:
#   bash salvage_run.sh <instance_dir> [--target bos://umi-gripper/alex/<RUN_ID>/]
#                       [--eval-n 5] [--gpu 0] [--skip-eval] [--skip-upload]
#
# <instance_dir> = {run_root}/{RUN_ID}/{时间戳}, 含 config.full.yaml + final_model/
# 前提: repo checkout 在训练用的 commit (.venv 可用); 本机 /mnt/cfs2 挂着训练 CFS。
# ============================================================================
set -euo pipefail
INSTANCE="${1:?用法: bash salvage_run.sh <instance_dir> [--target URI] [--eval-n N] [--gpu N] [--skip-eval] [--skip-upload]}"
shift || true
TARGET="" EVAL_N=5 GPU=0 SKIP_EVAL=0 SKIP_UPLOAD=0
while [ $# -gt 0 ]; do
  case "$1" in
    --target) TARGET="$2"; shift 2;;
    --eval-n) EVAL_N="$2"; shift 2;;
    --gpu) GPU="$2"; shift 2;;
    --skip-eval) SKIP_EVAL=1; shift;;
    --skip-upload) SKIP_UPLOAD=1; shift;;
    *) shift;;
  esac
done
[ -d "$INSTANCE" ] || { echo "ERROR: 实例目录不存在: $INSTANCE" >&2; exit 1; }
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"

# ── 1. 路径抹平: 容器视角 (config.full.yaml 里写死的) → 开发机 CFS ────────────
#    /root/data            (pretrain_models)  → /mnt/cfs2/data
#    /mnt/cfs/data/<数据集> → /mnt/cfs2/data/<数据集>
DATA_ROOT=$(grep -oE "data_root_dir: */mnt/cfs/data/[a-zA-Z0-9_]+" \
  "$INSTANCE/config.full.yaml" | head -1 | awk '{print $2}' || true)
ln -sfn /mnt/cfs2/data /root/data
if [ -n "$DATA_ROOT" ] && [ ! -e "$DATA_ROOT" ]; then
  mkdir -p "$(dirname "$DATA_ROOT")"
  ln -sfn "${DATA_ROOT/\/mnt\/cfs\//\/mnt\/cfs2\/}" "$DATA_ROOT"
  echo ">> [path] 软链: $DATA_ROOT -> ${DATA_ROOT/\/mnt\/cfs\//\/mnt\/cfs2\/}"
fi

# ── 2. 开环评测 (本机单卡) ────────────────────────────────────────────────────
if [ "$SKIP_EVAL" = 0 ] && [ ! -f "$INSTANCE/open_eval/summary.json" ]; then
  echo ">> [eval] AUTO_EVAL_N=$EVAL_N gpu=$GPU"
  AUTO_EVAL_N="$EVAL_N" AUTO_EVAL_VIS=0 CUDA_VISIBLE_DEVICES="$GPU" \
    timeout 7200 bash "$REPO_ROOT/scripts/auto_eval.sh" "$INSTANCE"
elif [ "$SKIP_EVAL" = 0 ]; then
  echo ">> [eval] summary.json 已存在, 跳过"
fi

# ── 3. 报告 ───────────────────────────────────────────────────────────────────
if [ ! -f "$INSTANCE/report/report.md" ]; then
  echo ">> [report] 生成"
  bash "$REPO_ROOT/scripts/post_train_report.sh" "$INSTANCE"
else
  echo ">> [report] 已存在, 跳过"
fi

# ── 4. 上传 BOS (幂等) ────────────────────────────────────────────────────────
if [ "$SKIP_UPLOAD" = 0 ]; then
  RUN_DIR=$(dirname "$INSTANCE")
  RUN_ID=$(basename "$RUN_DIR")
  TRAINING_USER="${TRAINING_USER:-$(git config user.name 2>/dev/null | tr 'A-Z' 'a-z' | tr -d ' ')}"
  TRAINING_USER="${TRAINING_USER:-$(whoami | tr 'A-Z' 'a-z')}"
  TARGET="${TARGET:-bos://algo-public1/orion/${TRAINING_USER}/ckpts/${RUN_ID}/}"
  echo ">> [upload] $TARGET"
  set -a; [ -f /root/.bosenv ] && . /root/.bosenv; set +a
  bash "$REPO_ROOT/scripts/dev/reupload_run.sh" "$RUN_DIR" --target "$TARGET"
fi

echo "✅ 补救完成: $INSTANCE"
echo "   eval:  $INSTANCE/open_eval/summary.json"
echo "   report: $INSTANCE/report/report.md"
