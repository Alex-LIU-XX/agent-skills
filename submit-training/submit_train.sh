#!/usr/bin/env bash
# ============================================================================
# submit_train.sh — starVLA 跨云训练任务统一提交入口 (v1)
# ----------------------------------------------------------------------------
# 平台差异 (卡型/batch 定稿/凭证/挂载) 全部封装在这里; 底层仍调用各平台 launcher:
#   aihc → scripts/aihc/launch_train.sh (百度百舸, H800 80G, b16 定稿)
#   dlc  → scripts/dlc/launch_train.sh  (阿里 PAI-DLC, L20X 140G, b32 甜点)
#
# 用法:
#   bash submit_train.sh --platform aihc --run-id ID --yaml PATH [选项] [-- 启动器透传参数...]
#
# 必填:
#   --platform aihc|dlc   目标平台
#   --run-id ID           RUN_ID (模型输出目录名)
#   --yaml PATH           训练 yaml (repo 内相对路径或 CFS/CPFS 绝对路径)
# 常用:
#   --commit SHA          源码 commit (默认: aihc=3c768d9, dlc=latest; 强烈建议显式传)
#   --replicas N          节点数 (默认 2)
#   --batch N             每卡 batch (默认按平台: aihc=16 / dlc=32; 见下方决策警告)
#   --max-steps N         (默认 50000)
#   --save-every N        (默认 5000)
#   --skip-zip-check      跳过 commit zip 存在性检查 (默认强制检查, 防 latest 拉错代码)
#   --dry-run             aihc: 渲染 JSON 不提交; dlc: 透传 launcher --dry-run
# 其余参数原样透传给平台 launcher (--env/--mount-shared/--swanlab-key 等)。
#
# ⚠️ batch/步数决策 (baidu_training_assets.md §14.6): H800 80G 上限 b16, 与阿里 L20X
#    b32 的样本预算差一倍。做对比/复现实验时, 两臂全局 batch × 步数必须一致。
# ============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

PLATFORM="" RUN_ID="" YAML="" COMMIT="" REPLICAS="" BATCH="" MAX_STEPS="" SAVE_EVERY=""
SKIP_ZIP=0 DRY_RUN=0 PASS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --platform) PLATFORM="$2"; shift 2;;
    --run-id) RUN_ID="$2"; shift 2;;
    --yaml) YAML="$2"; shift 2;;
    --commit) COMMIT="$2"; shift 2;;
    --replicas) REPLICAS="$2"; shift 2;;
    --batch) BATCH="$2"; shift 2;;
    --max-steps) MAX_STEPS="$2"; shift 2;;
    --save-every) SAVE_EVERY="$2"; shift 2;;
    --skip-zip-check) SKIP_ZIP=1; shift;;
    --dry-run) DRY_RUN=1; PASS+=(--dry-run); shift;;
    --) shift; PASS+=("$@"); break;;
    *) PASS+=("$1"); shift;;
  esac
done

[ -n "$PLATFORM" ] && [ -n "$RUN_ID" ] && [ -n "$YAML" ] || {
  sed -n '2,20p' "$0" | grep -E "^#"; exit 1; }

REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
COMMIT_INPUT="${COMMIT:-}"    # 记录用户是否显式传了 commit (precheck 提醒用)
# ── 个人路径统一约定 (2026-11-24 定稿, 三处一个用户名贯穿) ─────────────────────
#   CFS  /mnt/cfs/data/<user>/{ckpts,datasets,jobs}   (开发机 = /mnt/cfs2/data/<user>/)
#   OSS  oss://algo-public0/orion/<user>/ckpts/<RUN_ID>/
#   BOS  bos://algo-public1/orion/<user>/ckpts/<RUN_ID>/   (umi-gripper 仅剩公用源:
#       starvla_res CI zip + Orion/pretrained 权重, 个人产物禁止再写 umi-gripper)
TRAINING_USER="${TRAINING_USER:-$(git -C "$REPO_ROOT" config user.name 2>/dev/null | tr 'A-Z' 'a-z' | tr -d ' ')}"
TRAINING_USER="${TRAINING_USER:-$(whoami | tr 'A-Z' 'a-z')}"

# ── 平台常量与预检 ────────────────────────────────────────────────────────────
case "$PLATFORM" in
  aihc)
    LAUNCHER="$REPO_ROOT/scripts/aihc/launch_train.sh"
    # commit 默认 = 当前 repo HEAD (旧默认 3c768d9 已废弃 — 会静默跑旧代码, 1123 教训)
    COMMIT="${COMMIT:-$(git -C "$REPO_ROOT" rev-parse --short=12 HEAD 2>/dev/null || echo HEAD)}"; REPLICAS="${REPLICAS:-2}"
    BATCH="${BATCH:-16}"                    # H800 80G 定稿; b32 会 OOM
    MAX_STEPS="${MAX_STEPS:-50000}"; SAVE_EVERY="${SAVE_EVERY:-5000}"
    [ -x /usr/local/bin/aihc ] || command -v aihc >/dev/null || {
      echo "ERROR: aihc CLI 未安装: curl -o /usr/local/bin/aihc https://aihc-public.bj.bcebos.com/cli/release/v1.6.5/linux-amd64/aihc && chmod +x /usr/local/bin/aihc && aihc config --ak <AK> --sk <SK> --region cn-bj (AK/SK 用 /root/.bosenv)" >&2; exit 1; }
    [ -n "${AIHC_QUEUE:-}" ] || export AIHC_QUEUE=aihcq-bvc0ttg63ytk   # 训练-H卡 (开放队列)
    ZIP_CLOUD="bos"; ZIP_BUCKET="umi-gripper"
    ENV_FILE="/root/.bosenv"
    # 个人产物路径 (RUN_ROOT + 上传目标), 可被外部 env / 透传参数覆盖
    PASS+=(--env "RUN_ROOT_DIR=/mnt/cfs/data/${TRAINING_USER}/ckpts")
    PASS+=(--env "UPLOAD_DIR=bos://algo-public1/orion/${TRAINING_USER}/ckpts/${RUN_ID}/")
    # 数据根注入 (yaml 保持 repo 内真源; DATA_ROOT_DIR 由调用方按环境给定)
    if [ -n "${DATA_ROOT_DIR:-}" ]; then
      PASS+=(--env "DATA_ROOT_DIR=${DATA_ROOT_DIR}")
    else
      echo "   ⚠️ 未设 DATA_ROOT_DIR — 容器将使用 yaml 里的 data_root_dir (DLC 口径路径, 百度容器不存在); 百度任务请 export DATA_ROOT_DIR=/mnt/cfs/data/${TRAINING_USER}/datasets/<批次> 并先 prewarm_job.sh"
    fi
    ;;
  dlc)
    LAUNCHER="$REPO_ROOT/scripts/dlc/launch_train.sh"
    COMMIT="${COMMIT:-latest}"; REPLICAS="${REPLICAS:-2}"
    BATCH="${BATCH:-32}"                    # L20X 140G 甜点 (0926 sweep)
    MAX_STEPS="${MAX_STEPS:-50000}"; SAVE_EVERY="${SAVE_EVERY:-5000}"
    [ -d /mnt/data ] || echo "WARN: 提交机未见 /mnt/data (CPFS) — dlc launcher 需要它同步 train.sh" >&2
    # 个人产物路径: DLC launcher 认 DLC_CKPT_PREFIX / DLC_CPFS_USER 环境变量
    export DLC_CKPT_PREFIX="orion/${TRAINING_USER}/ckpts"
    export DLC_CPFS_USER="${TRAINING_USER}"
    # 数据口径: T0/store001 数据源在 bos, DLC 走 OSS 镜像重映射 + 双挂载 (0926 定稿)
    PASS+=(--cloud bos --mount-shared)
    if [ -f /root/.ossenv ]; then
      PASS+=(--env "DATA_URI_REMAP=bos://lakehouse-data1/=oss://algo-public0/orion/datasets/lakehouse-data1/,bos://lakehouse-data2/=oss://algo-public0/orion/datasets/lakehouse-data2/,bos://lakehouse-data3/=oss://algo-public0/orion/datasets/lakehouse-data3/,bos://robot-data-from-disk/=oss://algo-public0/orion/datasets/robot-data-from-disk/")
    fi
    ZIP_CLOUD="oss"; ZIP_BUCKET="algo-public0"
    ENV_FILE="/root/.ossenv"
    ;;
  *) echo "ERROR: --platform 必须是 aihc 或 dlc" >&2; exit 1;;
esac

[ -f "$LAUNCHER" ] || { echo "ERROR: launcher 不存在: $LAUNCHER (须在 repo root 下运行)" >&2; exit 1; }

# ── 提交前自检: 缺的信息自动检测并提醒 (WARN 不阻塞; 关键项缺失才拦截) ─────────
echo ">> [precheck]"
# 1) commit 未显式给 → 已自动取当前 HEAD, 提醒确认
if [ -z "$COMMIT_INPUT" ] && [ "$PLATFORM" = aihc ]; then
  echo "   提醒: 未传 --commit, 自动用当前 HEAD $COMMIT (须与 yaml/数据匹配; CI zip 需已构建, 下方 check 会验证)"
fi
# 2) 夹爪口径: 默认已切绝对夹爪 (2026-11-24), grip_rel 属于存疑口径
grep -qE "grip_rel|griprel" "$YAML" 2>/dev/null && \
  echo "   ⚠️ yaml 使用 grip_rel (相对夹爪) 口径 — 默认已改绝对夹爪, 确认这是有意的"
# 3) run 目录碰撞
for _rr in /mnt/cfs2/data/orion/ckpts /mnt/data/model_outputs; do
  [ -d "$_rr/$RUN_ID" ] && echo "   ⚠️ 产物目录已存在: $_rr/$RUN_ID (重跑会并列新时间戳目录; 想换名请改 --run-id)"
done
# 4) SwanLab key
[ -n "${SWANLAB_API_KEY:-}" ] || [ -f /root/.swanlab_env ] || \
  echo "   ⚠️ 未找到 SWANLAB_API_KEY (本机 env 与 /root/.swanlab_env) — 曲线会落到镜像内置账号, 传 --swanlab-key 或先 printf 到 /root/.swanlab_env"
# 5) epoch 估算提醒 (H800 vs L20X 差一倍, §14.6)
if [ "$PLATFORM" = aihc ]; then
  echo "   提醒: H800 b16×${REPLICAS}n 50k 步 = 全局样本 12.8M (~8x L20X b32 半价); 对比实验务必两臂 batch×steps 一致 (baidu_training_assets §14.6)"
fi

# ── commit zip 存在性检查 (防 --commit latest 静默拉到别人的代码) ─────────────
if [ "$SKIP_ZIP" = 0 ] && [ -n "$COMMIT" ] && [ "$COMMIT" != "latest" ]; then
  echo ">> [check] commit zip ($ZIP_CLOUD) : $COMMIT"
  set -a; [ -f "$ENV_FILE" ] && . "$ENV_FILE"; set +a
  FOUND=$(uv run --no-project --with boto3 --with oss2 python - "$ZIP_CLOUD" "$ZIP_BUCKET" "$COMMIT" <<'PYEOF'
import sys, os
cloud, bucket, sha = sys.argv[1], sys.argv[2], sys.argv[3].lower()
if cloud == "bos":
    import boto3
    s3 = boto3.client("s3", endpoint_url="https://s3.bj.bcebos.com",
        aws_access_key_id=os.environ["BOS_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["BOS_SECRET_ACCESS_KEY"])
    names = [k["Key"] for k in s3.list_objects_v2(Bucket=bucket, Prefix="starvla_res/").get("Contents", [])]
else:
    import oss2
    auth = oss2.Auth(os.environ["OSS_ACCESS_KEY_ID"], os.environ["OSS_ACCESS_KEY_SECRET"])
    b = oss2.Bucket(auth, os.environ.get("OSS_ENDPOINT", "https://oss-cn-beijing.aliyuncs.com"), bucket)
    names = [o.key for o in oss2.ObjectIterator(b, prefix="starvla_res/")]
hits = [n for n in names if n.endswith(".zip") and any(p.startswith(sha[:12]) or sha.startswith(p) for p in (n.rsplit("_",1)[-1][:-4].lower(),))]
print("OK" if hits else "MISS")
PYEOF
) || FOUND=ERR
  if [ "$FOUND" != "OK" ]; then
    echo "ERROR: 云端 starvla_res 找不到 commit $COMMIT 的 zip (CI 没跑完? push 了吗?). 跳过检查请用 --skip-zip-check" >&2
    exit 1
  fi
  echo ">> [check] zip OK"
fi

# ── 提交 ─────────────────────────────────────────────────────────────────────
echo ">> [$PLATFORM] 提交: $RUN_ID (replicas=$REPLICAS batch=$BATCH steps=$MAX_STEPS commit=$COMMIT)"
exec bash "$LAUNCHER" \
  --run-id "$RUN_ID" --yaml "$YAML" --commit "$COMMIT" \
  --replicas "$REPLICAS" --batch "$BATCH" --max-steps "$MAX_STEPS" --save-every "$SAVE_EVERY" \
  ${PASS+"${PASS[@]}"}
