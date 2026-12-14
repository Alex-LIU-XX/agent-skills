#!/usr/bin/env bash
# ============================================================================
# submit_train.sh — 跨云训练任务统一提交入口 (v1)
# ----------------------------------------------------------------------------
# 平台差异 (卡型/batch 定稿/凭证/挂载) 全部封装在这里; 底层仍调用各平台 launcher。
# 项目特定取值集中在下方「项目约定配置」块，用环境变量覆盖；详见 SKILL.md §6。
#
# 用法:
#   bash submit_train.sh --platform <p1|p2> --run-id ID --yaml PATH [选项] [-- 启动器透传参数...]
#
# 必填:
#   --platform <p1|p2>   目标平台
#   --run-id ID          RUN_ID (模型输出目录名)
#   --yaml PATH          训练 yaml (repo 内相对路径或共享盘绝对路径)
# 常用:
#   --commit SHA         源码 commit (默认: p1=当前 HEAD, p2=latest; 强烈建议显式传)
#   --replicas N         节点数 (默认 2)
#   --batch N            每卡 batch (默认按平台: p1=16 / p2=32; 见下方决策警告)
#   --max-steps N        (默认 50000)
#   --save-every N       (默认 5000)
#   --skip-zip-check     跳过 commit zip 存在性检查 (默认强制检查, 防 latest 拉错代码)
#   --dry-run            渲染/校验不提交 (透传 launcher)
# 其余参数原样透传给平台 launcher (--env/--mount-shared/--swanlab-key 等)。
# ============================================================================
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ── 项目约定配置（按部署环境覆盖；真实取值见 SKILL.md §6）────────────────────
CFS_CONTAINER="${CFS_CONTAINER:-/mnt/cfs}"        # 平台 p1 容器视角共享盘
CFS_HOST="${CFS_HOST:-/mnt/cfs2}"                 # 平台 p1 开发机视角共享盘
BOS_CRED_FILE="${BOS_CRED_FILE:-$HOME/.bosenv}"   # 平台 p1 对象存储凭证
BOS_ZIP_BUCKET="${BOS_ZIP_BUCKET:-<bos-zip-bucket>}"
BOS_UPLOAD_PREFIX="${BOS_UPLOAD_PREFIX:-<bos>://<upload-bucket>/<ckpt-prefix>}"
OSS_CPFS="${OSS_CPFS:-/mnt/data}"                 # 平台 p2 提交机挂载
OSS_CRED_FILE="${OSS_CRED_FILE:-$HOME/.ossenv}"   # 平台 p2 对象存储凭证
OSS_ZIP_BUCKET="${OSS_ZIP_BUCKET:-<oss-zip-bucket>}"
OSS_CKPT_PREFIX="${OSS_CKPT_PREFIX:-<ckpt-prefix>}"
OSS_DATA_REMAP="${OSS_DATA_REMAP:-}"              # DATA_URI_REMAP 字符串（可留空）
ZIP_PREFIX="${ZIP_PREFIX:-<ci-zip-prefix>}"       # CI 产物前缀
SWANLAB_CRED_FILE="${SWANLAB_CRED_FILE:-$HOME/.swanlab_env}"
AIHC_QUEUE_DEFAULT="${AIHC_QUEUE_DEFAULT:-<queue>}"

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
  sed -n '2,24p' "$0" | grep -E "^#"; exit 1; }

REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
COMMIT_INPUT="${COMMIT:-}"    # 记录用户是否显式传了 commit (precheck 提醒用)
# ── 个人路径统一约定：一个用户名贯穿所有产物目录 ─────────────────────────────
TRAINING_USER="${TRAINING_USER:-$(git -C "$REPO_ROOT" config user.name 2>/dev/null | tr 'A-Z' 'a-z' | tr -d ' ')}"
TRAINING_USER="${TRAINING_USER:-$(whoami | tr 'A-Z' 'a-z')}"

# ── 平台常量与预检 ────────────────────────────────────────────────────────────
case "$PLATFORM" in
  aihc)
    LAUNCHER="$REPO_ROOT/scripts/aihc/launch_train.sh"
    # commit 默认 = 当前 repo HEAD（不回退历史 commit，避免静默跑旧代码）
    COMMIT="${COMMIT:-$(git -C "$REPO_ROOT" rev-parse --short=12 HEAD 2>/dev/null || echo HEAD)}"; REPLICAS="${REPLICAS:-2}"
    BATCH="${BATCH:-16}"
    MAX_STEPS="${MAX_STEPS:-50000}"; SAVE_EVERY="${SAVE_EVERY:-5000}"
    command -v aihc >/dev/null || {
      echo "ERROR: aihc CLI 未安装（AK/SK 用 $BOS_CRED_FILE）" >&2; exit 1; }
    [ -n "${AIHC_QUEUE:-}" ] || export AIHC_QUEUE="$AIHC_QUEUE_DEFAULT"
    ZIP_CLOUD="bos"; ZIP_BUCKET="$BOS_ZIP_BUCKET"
    ENV_FILE="$BOS_CRED_FILE"
    PASS+=(--env "RUN_ROOT_DIR=${CFS_CONTAINER}/data/${TRAINING_USER}/ckpts")
    PASS+=(--env "UPLOAD_DIR=${BOS_UPLOAD_PREFIX}/${TRAINING_USER}/ckpts/${RUN_ID}/")
    if [ -n "${DATA_ROOT_DIR:-}" ]; then
      PASS+=(--env "DATA_ROOT_DIR=${DATA_ROOT_DIR}")
    else
      echo "   ⚠️ 未设 DATA_ROOT_DIR — 容器将使用 yaml 里的 data_root_dir；请 export DATA_ROOT_DIR=${CFS_CONTAINER}/data/${TRAINING_USER}/datasets/<批次> 并先 prewarm_job.sh"
    fi
    ;;
  dlc)
    LAUNCHER="$REPO_ROOT/scripts/dlc/launch_train.sh"
    COMMIT="${COMMIT:-latest}"; REPLICAS="${REPLICAS:-2}"
    BATCH="${BATCH:-32}"
    MAX_STEPS="${MAX_STEPS:-50000}"; SAVE_EVERY="${SAVE_EVERY:-5000}"
    [ -d "$OSS_CPFS" ] || echo "WARN: 提交机未见 $OSS_CPFS (CPFS) — dlc launcher 需要它同步 train.sh" >&2
    export DLC_CKPT_PREFIX="${OSS_CKPT_PREFIX}/${TRAINING_USER}/ckpts"
    export DLC_CPFS_USER="${TRAINING_USER}"
    PASS+=(--cloud bos --mount-shared)
    if [ -n "$OSS_DATA_REMAP" ] && [ -f "$OSS_CRED_FILE" ]; then
      PASS+=(--env "DATA_URI_REMAP=${OSS_DATA_REMAP}")
    fi
    ZIP_CLOUD="oss"; ZIP_BUCKET="$OSS_ZIP_BUCKET"
    ENV_FILE="$OSS_CRED_FILE"
    ;;
  *) echo "ERROR: --platform 必须是 aihc 或 dlc" >&2; exit 1;;
esac

[ -f "$LAUNCHER" ] || { echo "ERROR: launcher 不存在: $LAUNCHER (须在 repo root 下运行)" >&2; exit 1; }

# ── 提交前自检: 缺的信息自动检测并提醒 (WARN 不阻塞; 关键项缺失才拦截) ─────────
echo ">> [precheck]"
if [ -z "$COMMIT_INPUT" ] && [ "$PLATFORM" = aihc ]; then
  echo "   提醒: 未传 --commit, 自动用当前 HEAD $COMMIT (须与 yaml/数据匹配; CI zip 需已构建, 下方 check 会验证)"
fi
grep -qE "grip_rel|griprel" "$YAML" 2>/dev/null && \
  echo "   ⚠️ yaml 使用 grip_rel 口径 — 确认这是有意的"
for _rr in "${CFS_HOST}/data/${TRAINING_USER}/ckpts" "${OSS_CPFS}/model_outputs"; do
  [ -d "$_rr/$RUN_ID" ] && echo "   ⚠️ 产物目录已存在: $_rr/$RUN_ID (重跑会并列新时间戳目录; 想换名请改 --run-id)"
done
[ -n "${SWANLAB_API_KEY:-}" ] || [ -f "$SWANLAB_CRED_FILE" ] || \
  echo "   ⚠️ 未找到 SWANLAB_API_KEY (本机 env 与 $SWANLAB_CRED_FILE) — 曲线会落到镜像内置账号"
if [ "$PLATFORM" = aihc ]; then
  echo "   提醒: p1 batch=${BATCH}×${REPLICAS}n 50k 步；对比实验务必两臂 batch×steps 一致"
fi

# ── commit zip 存在性检查 (防 --commit latest 静默拉到别人的代码) ─────────────
if [ "$SKIP_ZIP" = 0 ] && [ -n "$COMMIT" ] && [ "$COMMIT" != "latest" ]; then
  echo ">> [check] commit zip ($ZIP_CLOUD) : $COMMIT"
  set -a; [ -f "$ENV_FILE" ] && . "$ENV_FILE"; set +a
  FOUND=$(uv run --no-project --with boto3 --with oss2 python - "$ZIP_CLOUD" "$ZIP_BUCKET" "$COMMIT" "$ZIP_PREFIX" <<'PYEOF'
import sys, os
cloud, bucket, sha, prefix = sys.argv[1], sys.argv[2], sys.argv[3].lower(), sys.argv[4]
if cloud == "bos":
    import boto3
    s3 = boto3.client("s3", endpoint_url=os.environ.get("BOS_ENDPOINT", "https://s3.bj.bcebos.com"),
        aws_access_key_id=os.environ["BOS_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["BOS_SECRET_ACCESS_KEY"])
    names = [k["Key"] for k in s3.list_objects_v2(Bucket=bucket, Prefix=prefix + "/").get("Contents", [])]
else:
    import oss2
    auth = oss2.Auth(os.environ["OSS_ACCESS_KEY_ID"], os.environ["OSS_ACCESS_KEY_SECRET"])
    b = oss2.Bucket(auth, os.environ.get("OSS_ENDPOINT", "https://oss-cn-beijing.aliyuncs.com"), bucket)
    names = [o.key for o in oss2.ObjectIterator(b, prefix=prefix + "/")]
hits = [n for n in names if n.endswith(".zip") and any(p.startswith(sha[:12]) or sha.startswith(p) for p in (n.rsplit("_",1)[-1][:-4].lower(),))]
print("OK" if hits else "MISS")
PYEOF
) || FOUND=ERR
  if [ "$FOUND" != "OK" ]; then
    echo "ERROR: 云端 $ZIP_PREFIX 找不到 commit $COMMIT 的 zip (CI 没跑完? push 了吗?). 跳过检查请用 --skip-zip-check" >&2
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
