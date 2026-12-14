#!/usr/bin/env bash
# ============================================================================
# monitor_job.sh — 训练任务状态监控 (v1, 通用)
# ----------------------------------------------------------------------------
# 用法:
#   bash monitor_job.sh <job_id> [job_id2 ...] [--interval 秒] [--log 文件]
#
# 行为: 每 5 分钟 (可调) 轮询 job 状态, 状态变化时打日志; 全部进入终态
# (Succeeded/Failed/ManualTermination/...) 后退出, 末行输出 FINAL: ...
# 日志默认 /tmp/job_monitor_<时间戳>.log
# ============================================================================
set -uo pipefail
export PATH=/usr/local/bin:$PATH

# ── 项目约定配置（真实取值见 SKILL.md §6）────────────────────────────────────
MONITOR_CMD="${MONITOR_CMD:-aihc}"               # 平台 CLI 名
AIHC_POOL="${AIHC_POOL:-<pool>}"
AIHC_QUEUE="${AIHC_QUEUE:-<queue>}"

JOBS=(); INTERVAL=300; LOG=""
while [ $# -gt 0 ]; do
  case "$1" in
    --interval) INTERVAL="$2"; shift 2;;
    --log) LOG="$2"; shift 2;;
    *) JOBS+=("$1"); shift;;
  esac
done
[ ${#JOBS[@]} -gt 0 ] || { grep -E "^# 用法|^#   bash" "$0"; exit 1; }

POOL="${AIHC_POOL}"
QUEUE="${AIHC_QUEUE}"
LOG="${LOG:-/tmp/job_monitor_$(date +%m%d_%H%M%S).log}"
TERMINAL="Succeeded|Failed|ManualTermination|Terminated|Stopped|Abnormal|Completed"

log() { echo "[$(date '+%m-%d %H:%M:%S')] $*" >> "$LOG"; }

get_status() {
  timeout 90 "$MONITOR_CMD" job list -p "$POOL" -q "$QUEUE" 2>/dev/null \
    | grep "$1" | head -1 \
    | awk '{for(i=1;i<NF;i++) if($i=="pytorch"){print $(i+1); exit}}'
}

log "=== 监控启动: ${JOBS[*]} (log=$LOG) ==="
declare -A PREV
while :; do
  line=""; all_terminal=1
  for j in "${JOBS[@]}"; do
    s=$(get_status "$j"); s="${s:-${PREV[$j]:-UNKNOWN}}"
    line="$line ${j:0:20}=${s}"
    echo "$s" | grep -qE "^($TERMINAL)$" || all_terminal=0
    [ "${PREV[$j]:-}" != "$s" ] && log "状态变化: $j -> $s"
    PREV[$j]="$s"
  done
  log "轮询:$line"
  [ "$all_terminal" = 1 ] && { log "=== 全部终态, 监控退出 ==="; echo "FINAL:$line"; exit 0; }
  sleep "$INTERVAL"
done
