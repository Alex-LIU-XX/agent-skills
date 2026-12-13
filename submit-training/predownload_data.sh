#!/usr/bin/env bash
# ============================================================================
# predownload_data.sh — 排队期把任务数据预下载到 CFS (v1, 百度云开发机)
# ----------------------------------------------------------------------------
# 用法:
#   bash predownload_data.sh <任务 yaml 路径> [--data-root <容器 data_root_dir>]
#
# 原理: mixture 注册的是 bos:// 直链, 任务 rank0 会在容器内下载; 本脚本提前把数据
# 落到 CFS 上容器将看到的 data_root_dir (本开发机 = /mnt/cfs2/...), 任务启动时
# download_data.py 按 meta/info.json 幂等跳过, 直接进训练。
#
# ⚠️ 本开发机 /mnt/cfs 是本地 overlay 不是 CFS! 容器 /mnt/cfs/X ⟷ 开发机 /mnt/cfs2/X。
#    脚本自动把 yaml 里的 /mnt/cfs/data/... 改写到 /mnt/cfs2/data/... 再下载。
# 前提: repo checkout 在目标 commit (data_config 里才有对应 mixture), /root/.bosenv 有凭证。
# ============================================================================
set -euo pipefail
YAML="${1:?用法: bash predownload_data.sh <yaml> [--data-root /mnt/cfs/data/xxx]}"
shift || true
DATA_ROOT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --data-root) DATA_ROOT="$2"; shift 2;;
    *) shift;;
  esac
done
[ -f "$YAML" ] || { echo "ERROR: yaml 不存在: $YAML" >&2; exit 1; }
[ -f /root/.bosenv ] || { echo "ERROR: 缺 /root/.bosenv (BOS 凭证)" >&2; exit 1; }

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
[ -f "$REPO_ROOT/.venv/bin/python" ] || { echo "ERROR: 请在 repo root (目标 commit) 下运行, 且已建 .venv" >&2; exit 1; }

# 生成"本地路径变体 yaml": 容器路径 → 开发机 CFS 路径
TMP_YAML=$(mktemp /tmp/predl_XXXX.yaml)
if [ -n "$DATA_ROOT" ]; then
  LOCAL_ROOT="${DATA_ROOT/\/mnt\/cfs\//\/mnt\/cfs2\/}"
  sed "s|data_root_dir: *${DATA_ROOT}|data_root_dir: ${LOCAL_ROOT}|" "$YAML" > "$TMP_YAML"
else
  sed 's|data_root_dir: */mnt/cfs/data/|data_root_dir: /mnt/cfs2/data/|' "$YAML" > "$TMP_YAML"
fi
echo ">> 下载数据 (本地变体 yaml: $TMP_YAML)"
grep -E "data_root_dir|data_mix" "$TMP_YAML" | head -2

set -a; . /root/.bosenv; set +a
cd "$REPO_ROOT"
uv run --no-project --with boto3 --with oss2 python scripts/download_data.py "$TMP_YAML"
echo "✅ 预下载完成 (重复执行幂等)"
