#!/usr/bin/env bash
# ============================================================================
# prewarm_job.sh — 提交前本地预热: 数据就绪校验 + norm stats 预计算 (v1, 开发机)
# ----------------------------------------------------------------------------
# 目的: 把容器内串行的两段非训练开销提前到提交前做掉, 任务被调度后直接进训练。
# 项目特定取值集中在下方「项目约定配置」块；详见 SKILL.md §6。
#
# 用法:
#   bash prewarm_job.sh <任务 yaml> --repo-sha <训练 commit 前缀> [--splits train] [--skip-stats]
# ============================================================================
set -euo pipefail

# ── 项目约定配置（真实取值见 SKILL.md §6）────────────────────────────────────
CFS_CONTAINER="${CFS_CONTAINER:-/mnt/cfs}"        # 容器视角共享盘
CFS_HOST="${CFS_HOST:-/mnt/cfs2}"                 # 开发机视角共享盘
BOS_CRED_FILE="${BOS_CRED_FILE:-$HOME/.bosenv}"
REPO_CHECKOUT_DIR="${REPO_CHECKOUT_DIR:-${CFS_HOST}/code}"   # 容器同款 repo checkout 根
REGISTRY_MODULE="${REGISTRY_MODULE:-<framework>.dataloader.<pkg>.registry}"  # 数据注册表模块
REGISTRY_MAP="${REGISTRY_MAP:-<DATASET_NAMED_MIXTURES>}"      # 注册表里的 mixture dict
DOWNLOAD_DATA_SCRIPT="${DOWNLOAD_DATA_SCRIPT:-scripts/download_data.py}"
WARM_STATS_SCRIPT="${WARM_STATS_SCRIPT:-scripts/warm_norm_stats.py}"

YAML="${1:?用法: bash prewarm_job.sh <yaml> --repo-sha <sha前缀> [--skip-stats]}"
shift || true
REPO_SHA="" SPLITS="train" SKIP_STATS=0
while [ $# -gt 0 ]; do
  case "$1" in
    --repo-sha) REPO_SHA="$2"; shift 2;;
    --splits) SPLITS="$2"; shift 2;;
    --skip-stats) SKIP_STATS=1; shift;;
    *) shift;;
  esac
done
[ -f "$YAML" ] || { echo "ERROR: yaml 不存在: $YAML" >&2; exit 1; }

# ── 0. 数据根确定: DATA_ROOT_DIR env 优先 (与容器内覆盖机制同语义), 否则改写 yaml ──
TMP_YAML=$(mktemp /tmp/prewarm_XXXX.yaml)
if [ -n "${DATA_ROOT_DIR:-}" ]; then
  cp "$YAML" "$TMP_YAML"                       # yaml 原样, 数据根走 env (容器内同款机制)
  LOCAL_ROOT="${DATA_ROOT_DIR/${CFS_CONTAINER}\//${CFS_HOST}/}"   # 容器视角 → 开发机
else
  sed "s|data_root_dir: *${CFS_CONTAINER}/data/|data_root_dir: ${CFS_HOST}/data/|" "$YAML" > "$TMP_YAML"
  LOCAL_ROOT=$(grep -oE "data_root_dir: *${CFS_HOST}/data/[a-zA-Z0-9_]+" "$TMP_YAML" | head -1 | awk '{print $2}')
fi
DATA_MIX=$(grep -oE "data_mix: *[a-zA-Z0-9_]+" "$TMP_YAML" | head -1 | awk '{print $2}')
echo ">> [prewarm] data_mix=$DATA_MIX  local_root=$LOCAL_ROOT  (env DATA_ROOT_DIR=${DATA_ROOT_DIR:-未设})"

# ── 1. 数据完整性校验 (mixture entries vs 共享盘实际) ─────────────────────────
set -a; [ -f "$BOS_CRED_FILE" ] && . "$BOS_CRED_FILE"; set +a
CHECK=$(uv run --no-project --with boto3 --with oss2 --with omegaconf \
  python - "$LOCAL_ROOT" "$DATA_MIX" "$REPO_SHA" "$REPO_CHECKOUT_DIR" "$REGISTRY_MODULE" "$REGISTRY_MAP" "$DOWNLOAD_DATA_SCRIPT" <<'PYEOF'
import sys, os, importlib.util
from pathlib import Path
local_root, mix, sha, checkout_dir, reg_module, reg_map, dd_script = sys.argv[1:8]
repo = Path(checkout_dir)
cands = sorted(repo.glob(f"repo_{sha}*"))
assert cands, f"no repo_{sha}* under {repo}"
repo_dir = cands[-1]
sys.path.insert(0, str(repo_dir))
sys.path.insert(0, str(repo_dir / "scripts"))
spec = importlib.util.spec_from_file_location("dd", repo_dir / dd_script)
dd = importlib.util.module_from_spec(spec); spec.loader.exec_module(dd)
mod_name, attr = reg_module.rsplit(".", 1)
mod = importlib.import_module(mod_name)
entries = getattr(mod, attr).get(mix) or []
root = Path(local_root)
total, ready = len(entries), 0
missing = []
for name, *_rest in entries:
    if (root / name / "meta" / "info.json").exists(): ready += 1
    else: missing.append(name)
print(f"READY {ready}/{total}")
if missing: print("MISSING " + " ".join(missing[:5]) + (" ..." if len(missing) > 5 else ""))
PYEOF
) || CHECK="ERR"
echo "$CHECK" | head -3
echo "$CHECK" | grep -q "^READY" || { echo "ERROR: 数据校验失败 (见上; 缺数据先跑 predownload_data.sh)" >&2; exit 1; }
READY_N=$(echo "$CHECK" | head -1 | awk '{print $2}')
TOTAL_N=$(echo "$CHECK" | head -1 | awk '{print $2}' | cut -d/ -f2)
[ "$READY_N" = "$TOTAL_N" ] || { echo "ERROR: 数据不全 ($CHECK) — 先跑 predownload_data.sh" >&2; exit 1; }
echo ">> [prewarm] 数据就绪 $CHECK"

# ── 2. norm stats 预热 (容器同款 venv + 同代码) ──────────────────────────────
if [ "$SKIP_STATS" = 0 ]; then
  REPO_DIR=$(ls -d "${REPO_CHECKOUT_DIR}/repo_${REPO_SHA}"* | head -1)
  VENV_PY="$REPO_DIR/.venv/bin/python"
  [ -x "$VENV_PY" ] || { echo "ERROR: 容器 venv 不存在: $VENV_PY (先提交过该 commit 的任务, 或跑 prebuild_venv.sh)" >&2; exit 1; }
  uv pip install --python "$VENV_PY" --quiet oss2 boto3 2>/dev/null \
    && echo ">> [prewarm] venv oss2/boto3 就绪" || echo "WARN: oss2/boto3 预装失败 (容器段2 会自行安装)" >&2
  echo ">> [prewarm] norm stats 预热开始 (首算约 20min; 已缓存则秒级)..."
  cd "$REPO_DIR"
  t0=$(date +%s)
  PYTHONPATH="$REPO_DIR" "$VENV_PY" "$WARM_STATS_SCRIPT" --config "$TMP_YAML" --splits "$SPLITS" 2>&1 | tail -5
  t1=$(date +%s)
  echo "✅ [prewarm] stats 预热完成: $(( (t1-t0)/60 ))min $(( (t1-t0)%60 ))s — 容器段3.5 将秒级命中"
fi
echo "✅ prewarm 全部完成, 可提交任务"
