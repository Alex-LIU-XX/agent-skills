#!/usr/bin/env bash
# ============================================================================
# predownload_data.sh — 排队期把任务数据预下载到共享盘 (v1)
# ----------------------------------------------------------------------------
# 原理: mixture 注册的是对象存储直链, 任务 rank0 会在容器内下载; 本脚本提前把数据
# 落到共享盘上容器将看到的 data_root_dir, 任务启动时 download_data.py 按
# meta/info.json 幂等跳过, 直接进训练。
# 项目特定取值集中在下方「项目约定配置」块；详见 SKILL.md §6。
#
# 用法:
#   bash predownload_data.sh <任务 yaml 路径> [--data-root <容器 data_root_dir>]
# ============================================================================
set -euo pipefail

# ── 项目约定配置（真实取值见 SKILL.md §6）────────────────────────────────────
CFS_CONTAINER="${CFS_CONTAINER:-/mnt/cfs}"        # 容器视角共享盘
CFS_HOST="${CFS_HOST:-/mnt/cfs2}"                 # 开发机视角共享盘
BOS_CRED_FILE="${BOS_CRED_FILE:-$HOME/.bosenv}"
DOWNLOAD_DATA_SCRIPT="${DOWNLOAD_DATA_SCRIPT:-scripts/download_data.py}"

YAML="${1:?用法: bash predownload_data.sh <yaml> [--data-root ${CFS_CONTAINER}/data/xxx]}"
shift || true
DATA_ROOT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --data-root) DATA_ROOT="$2"; shift 2;;
    *) shift;;
  esac
done
[ -f "$YAML" ] || { echo "ERROR: yaml 不存在: $YAML" >&2; exit 1; }
[ -f "$BOS_CRED_FILE" ] || { echo "ERROR: 缺 $BOS_CRED_FILE (对象存储凭证)" >&2; exit 1; }

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
[ -f "$REPO_ROOT/.venv/bin/python" ] || { echo "ERROR: 请在 repo root (目标 commit) 下运行, 且已建 .venv" >&2; exit 1; }

# 生成"本地路径变体 yaml": 容器路径 → 开发机共享盘路径
TMP_YAML=$(mktemp /tmp/predl_XXXX.yaml)
if [ -n "$DATA_ROOT" ]; then
  LOCAL_ROOT="${DATA_ROOT/${CFS_CONTAINER}\//${CFS_HOST}/}"
  sed "s|data_root_dir: *${DATA_ROOT}|data_root_dir: ${LOCAL_ROOT}|" "$YAML" > "$TMP_YAML"
else
  sed "s|data_root_dir: *${CFS_CONTAINER}/data/|data_root_dir: ${CFS_HOST}/data/|" "$YAML" > "$TMP_YAML"
fi
echo ">> 下载数据 (本地变体 yaml: $TMP_YAML)"
grep -E "data_root_dir|data_mix" "$TMP_YAML" | head -2

set -a; . "$BOS_CRED_FILE"; set +a
cd "$REPO_ROOT"
uv run --no-project --with boto3 --with oss2 python "$DOWNLOAD_DATA_SCRIPT" "$TMP_YAML"
echo "✅ 预下载完成 (重复执行幂等)"
