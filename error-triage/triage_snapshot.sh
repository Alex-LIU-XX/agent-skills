#!/usr/bin/env bash
# error-triage / triage_snapshot.sh — 只读取证快照
#
# 出事先跑它：把「端口 / 服务 / 进程 / 上游健康 / 日志尾巴 / 显存」一次性抓下来，
# 输出贴给同事。脚本**只读**：不 kill、不 restart、不 systemctl start、不写业务目录，
# 唯一写入的是快照文件本身。缺 ss / systemctl / nvidia-smi / curl 时逐段降级为警告，
# 不影响其余段落；采集项失败仍以 0 退出（快照本身成功）。
#
# 用法：
#   bash <skills>/error-triage/triage_snapshot.sh --help
#   TRIAGE_PORTS="8080 9090" \
#   TRIAGE_SERVICES="svc-a.service svc-b" \
#   TRIAGE_PROC_PATTERNS="server-a|controller-b" \
#   TRIAGE_LOGS="<log-dir>/a/*.log <log-dir>/b.log" \
#   TRIAGE_HTTP_PROBES="http://127.0.0.1:8080/health" \
#   TRIAGE_GPU_PROBE=1 \
#   bash <skills>/error-triage/triage_snapshot.sh --out /tmp/triage.log
#
# 想看到端口属主（pid/进程名）时用 sudo 跑同一个脚本：它仍然只读。
#
# 退出码：0 快照已写出（含部分采集失败）；2 参数错误 / 输出路径不可写。
set -uo pipefail

PROG="${0##*/}"   # 不用 basename：最小环境也可能没有
OUT=""
LOG_LINES="${TRIAGE_LOG_LINES:-20}"
WARN_COUNT=0
WARN_LIST=""

usage() {
  cat <<'EOF'
用法：triage_snapshot.sh [--out FILE] [--help]

只读取证：抓端口 / 服务 / 进程 / 上游健康 / 日志尾巴 / 显存，写成一份快照。
不 kill、不 restart、不写业务目录；唯一写入的是快照文件。

选项：
  --out FILE     快照路径（默认在临时目录下按时间戳命名）
  -h, --help     显示本帮助并以 0 退出

环境变量（全部可选，逗号或空格分隔）：
  TRIAGE_PORTS          要检查的 TCP 端口，如 "8080 9090"
  TRIAGE_SERVICES       systemd unit 名（不带 .service 也认）
  TRIAGE_PROC_PATTERNS  一个 egrep 正则，匹配 `ps -eo args`
  TRIAGE_LOGS           日志文件或 glob（只 tail，不读全量）
  TRIAGE_HTTP_PROBES    health 类 GET 端点（只发 GET）
  TRIAGE_GPU_PROBE=1    采集显存/利用率（需 nvidia-smi）
  TRIAGE_LOG_LINES      每个日志 tail 的行数（默认 20）
  TRIAGE_OUT_DIR        默认输出目录

示例（没有变量也能跑，只有基础信息 + 缺失项警告）：
  TRIAGE_PORTS="8080" TRIAGE_SERVICES="svc-a" TRIAGE_GPU_PROBE=1 \
    bash <skills>/error-triage/triage_snapshot.sh --out /tmp/triage.log

退出码：0 快照已写出（含部分采集失败）；2 参数错误 / 输出路径不可写。
EOF
}

bad_usage() {
  printf '[%s] %s\n' "$PROG" "$*" >&2
  printf '[%s] 用 --help 看用法\n' "$PROG" >&2
  exit 2
}

have() { command -v "$1" >/dev/null 2>&1; }

while [ "$#" -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --out)     [ "$#" -ge 2 ] || bad_usage "--out 需要一个文件路径"
               OUT="$2"; shift 2 ;;
    --out=*)   OUT="${1#*=}"; shift ;;
    --)        shift; break ;;
    *)         bad_usage "未知参数：$1" ;;
  esac
done

case "$LOG_LINES" in
  ''|*[!0-9]*) bad_usage "TRIAGE_LOG_LINES 必须是正整数，当前：$LOG_LINES" ;;
esac

if [ -z "$OUT" ]; then
  OUT="${TRIAGE_OUT_DIR:-${TMPDIR:-/tmp}}/triage_$(date +%Y%m%d-%H%M%S).log"
fi

OUT_DIR="$(dirname "$OUT")"
[ -d "$OUT_DIR" ] || bad_usage "输出目录不存在：$OUT_DIR（先创建，或换 --out）"
: > "$OUT" 2>/dev/null || bad_usage "输出路径不可写：$OUT"

# ---------------------------------------------------------------- 输出助手
emit()     { printf '%s\n' "$*"; printf '%s\n' "$*" >> "$OUT"; }
emit_raw() { tee -a "$OUT"; }
section()  { emit ""; emit "===== $1 ====="; }
warn() {
  WARN_COUNT=$((WARN_COUNT + 1))
  WARN_LIST="${WARN_LIST}  - $1
"
  printf '[%s] 警告：%s\n' "$PROG" "$1" >&2
  printf '!! 采集降级：%s\n' "$1" >> "$OUT"
}

# 逗号/分号/空格混合分隔 → 每行一个
split_words() {
  printf '%s\n' "$1" | tr ',;' '  ' | tr ' \t' '\n\n' | sed '/^$/d'
}

# 监听表（不同工具降级）
listeners() {
  if have ss; then
    ss -tln 2>/dev/null
  elif have netstat; then
    netstat -tln 2>/dev/null
  elif have lsof; then
    lsof -nP -iTCP -sTCP:LISTEN 2>/dev/null
  fi
}

# 展开 glob；无匹配时原样返回，好让下游给出「不可读」警告
expand_glob() {
  local pat="$1"
  case "$pat" in
    # 有意不加引号：让 shell 自己展开 glob
    *[\*\?\[]*) printf '%s\n' $pat ;;
    *)          printf '%s\n' "$pat" ;;
  esac
}

# ---------------------------------------------------------------- 0. 基础
section "0. 基本信息（只读取证）"
emit "时间      : $(date '+%Y-%m-%d %H:%M:%S %z')"
emit "主机      : $(uname -n 2>/dev/null || echo unknown)"
emit "内核/架构 : $(uname -srm 2>/dev/null || echo unknown)"
emit "当前用户  : $(id -un 2>/dev/null || echo unknown)"
if [ "$(id -u 2>/dev/null || echo 1)" = "0" ]; then
  emit "本机权限  : root"
else
  emit "本机权限  : 非 root（端口属主可能看不到）"
fi
emit "说明      : 本快照只读；未执行 kill / restart / 任何写业务目录的操作"

# ---------------------------------------------------------------- 1. 端口
section "1. 端口监听"
LISTEN_DUMP="$(listeners || true)"
if [ -n "$LISTEN_DUMP" ]; then
  emit "全部监听（最多 40 行）："
  printf '%s\n' "$LISTEN_DUMP" | head -40 | emit_raw
else
  warn "ss / netstat / lsof 均不可用：端口信息缺失"
fi

if [ -z "${TRIAGE_PORTS:-}" ]; then
  warn "TRIAGE_PORTS 未设置：跳过逐端口判定"
else
  while IFS= read -r p; do
    case "$p" in
      *[!0-9]*) warn "忽略非数字端口：$p"; continue ;;
    esac
    [ -n "$LISTEN_DUMP" ] || continue
    line="$(printf '%s\n' "$LISTEN_DUMP" | grep -E "[:.]${p}[[:space:]]" | head -1 || true)"
    if [ -n "$line" ]; then
      emit "  :$p 监听中 | $(printf '%s\n' "$line" | tr -s ' ')"
    else
      emit "  :$p 未监听"
    fi
  done < <(split_words "$TRIAGE_PORTS")
fi

# ---------------------------------------------------------------- 2. 服务
section "2. 服务状态"
if [ -z "${TRIAGE_SERVICES:-}" ]; then
  warn "TRIAGE_SERVICES 未设置：跳过服务状态"
elif ! have systemctl; then
  warn "systemctl 不可用（非 systemd 环境）：跳过服务状态"
else
  while IFS= read -r u; do
    case "$u" in
      *.service) ;;
      *) u="${u}.service" ;;
    esac
    st="$(systemctl is-active "$u" 2>/dev/null || true)"
    if [ -z "$st" ]; then
      st="unknown（无返回：D-Bus 不可用或该单元不存在）"
      if [ "${SVC_FAILED:-0}" = "0" ]; then
        warn "systemctl 查询无返回（容器或缺 D-Bus？）：服务状态不可信，以进程段为准"
        SVC_FAILED=1
      fi
    fi
    emit "  $u : $st"
  done < <(split_words "$TRIAGE_SERVICES")
fi

# ---------------------------------------------------------------- 3. 进程
section "3. 相关进程"
if [ -z "${TRIAGE_PROC_PATTERNS:-}" ]; then
  warn "TRIAGE_PROC_PATTERNS 未设置：跳过进程采集"
elif ! have ps; then
  warn "ps 不可用：跳过进程采集"
else
  emit "匹配正则：${TRIAGE_PROC_PATTERNS}"
  procs="$(ps -eo pid,args 2>/dev/null \
            | grep -E "$TRIAGE_PROC_PATTERNS" \
            | grep -vE '(^| )grep( |$)|triage_snapshot\.sh' || true)"
  if [ -n "$procs" ]; then
    printf '%s\n' "$procs" | emit_raw
    emit "进程数：$(printf '%s\n' "$procs" | wc -l | tr -d ' ')"
  else
    emit "（无匹配进程）"
  fi
fi

# ---------------------------------------------------------------- 4. 上游健康
section "4. 上游健康探针（仅 GET）"
if [ -z "${TRIAGE_HTTP_PROBES:-}" ]; then
  warn "TRIAGE_HTTP_PROBES 未设置：跳过 HTTP 探针"
elif ! have curl; then
  warn "curl 不可用：跳过 HTTP 探针"
else
  while IFS= read -r url; do
    emit "--- GET $url"
    if body="$(curl -sS --max-time 2 "$url" 2>&1)"; then
      printf '%s\n' "$body" | head -c 600 | emit_raw
    else
      warn "探针失败：$url（$(printf '%s' "$body" | head -c 120)）"
    fi
  done < <(split_words "$TRIAGE_HTTP_PROBES")
fi

# ---------------------------------------------------------------- 5. 日志
section "5. 日志尾巴（每个 ${LOG_LINES} 行）"
if [ -z "${TRIAGE_LOGS:-}" ]; then
  warn "TRIAGE_LOGS 未设置：跳过日志采集"
else
  while IFS= read -r pat; do
    while IFS= read -r lf; do
      if [ "$lf" = "$OUT" ] || [ "$lf" -ef "$OUT" ]; then
        emit "（跳过本次快照自身：$lf；把快照写进日志 glob 会自我递归）"
        continue
      fi
      if [ -f "$lf" ] && [ -r "$lf" ]; then
        emit "--- tail -n ${LOG_LINES} ${lf}"
        tail -n "$LOG_LINES" "$lf" 2>&1 | emit_raw
      else
        warn "日志不可读或不存在：$lf"
      fi
    done < <(expand_glob "$pat")
  done < <(split_words "$TRIAGE_LOGS")
fi

# ---------------------------------------------------------------- 6. 显存
section "6. 加速卡显存"
if [ "${TRIAGE_GPU_PROBE:-0}" != "1" ]; then
  emit "TRIAGE_GPU_PROBE 未开启（设为 1 采集显存/利用率）"
elif ! have nvidia-smi; then
  warn "TRIAGE_GPU_PROBE=1 但 nvidia-smi 不可用"
else
  if gout="$(nvidia-smi --query-gpu=index,memory.used,memory.total,utilization.gpu \
              --format=csv,noheader 2>&1)"; then
    [ -n "$gout" ] && printf '%s\n' "$gout" | emit_raw
  else
    warn "nvidia-smi 执行失败（驱动或容器限制）"
  fi
fi

# ---------------------------------------------------------------- 7. 缺失项
section "7. 采集完成情况"
if [ "$WARN_COUNT" -gt 0 ]; then
  emit "有 ${WARN_COUNT} 项降级/缺失（贴报告时一起贴，这是别人判断的关键）："
  printf '%s' "$WARN_LIST" | emit_raw
else
  emit "全部采集项成功"
fi

emit ""
emit "快照文件：$OUT"
printf '\n[%s] 快照已写入：%s（%s 行）\n' "$PROG" "$OUT" "$(wc -l < "$OUT" | tr -d ' ')"
printf '[%s] 下一步：把整个文件贴出去；然后按 SKILL.md §1 定层，不要先重启。\n' "$PROG"
exit 0
