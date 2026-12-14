#!/usr/bin/env bash
###############################################################################
# detect_env.sh — 存储规划 Skill：辨识当前开发环境
#
# 用途：在三个开发机（学校服务器 / 阿里云 / 百度云）上运行，通过
#   hostname + /data 挂载点 双重特征判定当前身处哪台机器，并输出该机器的
#   DATA_ROOT（大存储目录）与是否为主存储机。
#
# 用法：
#   bash <skills>/storage-planning/scripts/detect_env.sh
#
# 退出码：
#   0  —— 成功辨识并输出
#   1  —— 未能辨识（未知开发机）
###############################################################################

set -u

# ---------------------------------------------------------------------------
# 1. 采集硬件/环境特征
# ---------------------------------------------------------------------------
HOSTNAME="$(hostname -s 2>/dev/null || hostname 2>/dev/null)"
MACHINE_INFO="$(uname -a 2>/dev/null)"
# GPU 信息（存在 nvidia-smi 时）
GPU_INFO="$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -1 || true)"

# /data 挂载点信息
DATA_MOUNTED="no"
DATA_SRC=""
if df /data >/dev/null 2>&1; then
  DATA_MOUNTED="yes"
  DATA_SRC="$(df -h /data --output=source 2>/dev/null | tail -1)"
fi

# ---------------------------------------------------------------------------
# 2. 特征判定规则（按置信度从高到低匹配）
#
#   学校服务器：hostname 形如 L6xxx（如 L61010）或含 lab/uni/school/uestc/
#                 buaa/tp-hkk/dlpc/dgx/store/local 等；且 /data 直接挂本地块
#                 设备（/dev/nvme*, /dev/sd*）→ 主存储机，DATA_ROOT=/data/<user>
#   阿里云：     hostname 含 aliyun/alicloud/dsw/ali-，或 /data 挂 CPFS/pas-live
#   百度云：     hostname 含 baidu/bce/aihc，或 /data 挂 CFS/EFS
#
#   ※ 三机 hostname 不可区分时，回退用 /data 挂载设备字符串判断。
# ---------------------------------------------------------------------------

classify() {
  local hn="$1" dm="$2" dfs="$3"

  # ---- 学校服务器（本 skill 的主存储机） ----
  if echo "$hn" | grep -qiE '^L[0-9]{4,}|lab|uni|school|uestc|buaa|tp-hkk|dlpc|dgx|store|local'; then
    if [ "$dm" = "yes" ]; then
      echo "school"
      return 0
    fi
    echo "school(no-data)"   # hostname 命中但无 /data
    return 0
  fi

  # ---- 阿里云 ----
  if echo "$hn" | grep -qiE 'aliyun|alicloud|dsw|ali-|cn-hangzhou|hz'; then
    echo "aliyun"
    return 0
  fi

  # ---- 百度云 ----
  if echo "$hn" | grep -qiE 'baidu|bce|aihc|bjs|cn-beijing|bj'; then
    echo "baidu"
    return 0
  fi

  # ---- 回退：/data 挂载设备特征 ----
  if [ "$dm" = "yes" ]; then
    case "$dfs" in
      *cpfs*|*pas-live*|*oss*|\*/data/*network*) echo "aliyun" ; return 0 ;;
      *cfs*|*efs*)                               echo "baidu"  ; return 0 ;;
      /dev/nvme*|/dev/sd*|/dev/mapper/*|/dev/md*) echo "school" ; return 0 ;;  # 本地块设备挂 /data → 学校主存储
    esac
  fi

  echo "unknown"
  return 1
}

ENV_KIND="$(classify "$HOSTNAME" "$DATA_MOUNTED" "$DATA_SRC")"

# ---------------------------------------------------------------------------
# 3. 输出
# ---------------------------------------------------------------------------
# 学校主存储机的 DATA_ROOT：默认 /data/<user>，可用 SCHOOL_DATA_ROOT 覆盖
SCHOOL_DATA_ROOT="${SCHOOL_DATA_ROOT:-/data/$(id -un 2>/dev/null || echo user)}"

case "$ENV_KIND" in
  school*) DATA_ROOT="$SCHOOL_DATA_ROOT" ; pfx="学校服务器（主存储机）" ;;
  aliyun)  DATA_ROOT="/data"; pfx="阿里云" ;;
  baidu)   DATA_ROOT="/data"; pfx="百度云" ;;
  *)       DATA_ROOT=""; pfx="未知" ;;
esac
if [ "$ENV_KIND" = "unknown" ] && [ "$DATA_MOUNTED" = "yes" ]; then
  u="$(whoami 2>/dev/null || echo user)"
  DATA_ROOT="/data/${u}"
fi

echo "=========================================="
echo " 存储环境辨识结果  (detect_env.sh)"
echo "=========================================="
echo "  hostname      : $HOSTNAME"
echo "  machine       : $MACHINE_INFO"
echo "  gpu           : ${GPU_INFO:-(无 nvidia-smi)}"
echo "------------------------------------------"
echo "  环境标识      : $pfx"
echo "  /data 已挂载  : $DATA_MOUNTED"
echo "  /data 设备    : $DATA_SRC"
echo "  DATA_ROOT     : $DATA_ROOT"
echo "=========================================="
echo
if [[ "$ENV_KIND" == unknown* ]]; then
  echo "[WARN] 未能可靠辨识当前开发机，请人工核对 hostname 与挂载点后，"
  echo "       在 detect_env.sh 的 classify() 中补充特征关键字。"
  exit 1
fi
exit 0
