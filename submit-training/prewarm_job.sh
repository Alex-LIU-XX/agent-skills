#!/usr/bin/env bash
# ============================================================================
# prewarm_job.sh — 提交前本地预热: 数据就绪校验 + norm stats 预计算 (v1, 开发机)
# ----------------------------------------------------------------------------
# 目的: 把容器内串行的两段非训练开销提前到提交前做掉, 任务被调度后直接进训练:
#   · 段3 数据校验  (<1min, 预下载后)  → 这里先校验数据完整性 (缺则提示 predownload)
#   · 段3.5 stats 预热 (首算 ~22min!)  → 用**容器同款 CFS repo checkout 的 venv** 在
#     开发机预计算 variants 缓存 (写进数据集 meta/, 容器内秒级 no-op)
#
# 用法:
#   bash prewarm_job.sh <任务 yaml> --repo-sha <训练 commit 前缀> [--splits train] [--skip-stats]
#
# 原理: warm_norm_stats.py 走 registry 扫描 + 数据集 transform, 与容器完全同代码同
# 数据 (CFS), 缓存 (<dataset>/meta/stats_gr00t_variants.json) 直接被容器命中。
# 开发机 CPU 即可 (单进程与容器段3.5 同款, 无 GPU 依赖)。
# ============================================================================
set -euo pipefail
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

SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ── 0. 数据根确定: DATA_ROOT_DIR env 优先 (与容器内覆盖机制同语义), 否则改写 yaml ──
TMP_YAML=$(mktemp /tmp/prewarm_XXXX.yaml)
if [ -n "${DATA_ROOT_DIR:-}" ]; then
  cp "$YAML" "$TMP_YAML"                       # yaml 原样, 数据根走 env (容器内同款机制)
  LOCAL_ROOT="${DATA_ROOT_DIR/\/mnt\/cfs\//\/mnt\/cfs2\/}"   # 容器视角 → 开发机
else
  sed 's|data_root_dir: */mnt/cfs/data/|data_root_dir: /mnt/cfs2/data/|' "$YAML" > "$TMP_YAML"
  LOCAL_ROOT=$(grep -oE "data_root_dir: */mnt/cfs2/data/[a-zA-Z0-9_]+" "$TMP_YAML" | head -1 | awk '{print $2}')
fi
DATA_MIX=$(grep -oE "data_mix: *[a-zA-Z0-9_]+" "$TMP_YAML" | head -1 | awk '{print $2}')
echo ">> [prewarm] data_mix=$DATA_MIX  local_root=$LOCAL_ROOT  (env DATA_ROOT_DIR=${DATA_ROOT_DIR:-未设})"

# ── 1. 数据完整性校验 (mixture entries vs CFS 实际) ───────────────────────────
set -a; [ -f /root/.bosenv ] && . /root/.bosenv; set +a
CHECK=$(uv run --no-project --with boto3 --with oss2 --with omegaconf \
  python - "$LOCAL_ROOT" "$DATA_MIX" "$REPO_SHA" <<'PYEOF'
import sys, os
from pathlib import Path
local_root, mix, sha = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, ".")
# registry 扫描 (与容器同代码): 用 CFS repo checkout 的 scripts/download_data 机制
repo = Path(f"/mnt/cfs2/code")
cands = sorted(repo.glob(f"repo_{sha}*"))
assert cands, f"no repo_{sha}* under {repo}"
sys.path.insert(0, str(cands[-1]))
sys.path.insert(0, str(cands[-1] / "scripts"))
from pathlib import Path as P
import importlib.util
spec = importlib.util.spec_from_file_location("dd", cands[-1] / "scripts" / "download_data.py")
dd = importlib.util.module_from_spec(spec); spec.loader.exec_module(dd)
# 直接 import 注册表 (repo 根在 path, registry 扫描 examples/**)
from starVLA.dataloader.gr00t_lerobot.registry import DATASET_NAMED_MIXTURES
entries = DATASET_NAMED_MIXTURES.get(mix) or []
root = Path(local_root)
total, ready = len(entries), 0
missing = []
for name, _w, _rt, *_ in entries:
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
  REPO_DIR=$(ls -d /mnt/cfs2/code/repo_"$REPO_SHA"* | head -1)
  VENV_PY="$REPO_DIR/.venv/bin/python"
  [ -x "$VENV_PY" ] || { echo "ERROR: 容器 venv 不存在: $VENV_PY (先提交过该 commit 的任务, 或跑 prebuild_venv.sh)" >&2; exit 1; }
  # oss2/boto3 顺带补齐 (段2 冷装 18min 的元凶; 开发机网络快得多)
  uv pip install --python "$VENV_PY" --quiet oss2 boto3 2>/dev/null \
    && echo ">> [prewarm] venv oss2/boto3 就绪" || echo "WARN: oss2/boto3 预装失败 (容器段2 会自行安装)" >&2
  echo ">> [prewarm] norm stats 预热开始 (首算约 20min/400 数据集; 已缓存则秒级)..."
  cd "$REPO_DIR"
  t0=$(date +%s)
  PYTHONPATH="$REPO_DIR" "$VENV_PY" scripts/warm_norm_stats.py --config "$TMP_YAML" --splits "$SPLITS" 2>&1 | tail -5
  t1=$(date +%s)
  echo "✅ [prewarm] stats 预热完成: $(( (t1-t0)/60 ))min $(( (t1-t0)%60 ))s — 容器段3.5 将秒级命中"
fi
echo "✅ prewarm 全部完成, 可提交任务"
