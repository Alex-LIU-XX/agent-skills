#!/usr/bin/env bash
# 扫 batch 跑短程，输出「batch → 每步毫秒 / samples/s / 峰值显存」summary 表。
#
# 为什么要有它：单点测吞吐只能告诉你"现在多快"，扫一排 batch 才能回答
# 「固定开销占多少、还能不能靠加 batch 摊薄、显存墙在哪」。
#
# 用法（TRAIN_CMD 是唯一必需项，其余都有默认值）:
#   TRAIN_CMD='<train-cmd> --batch {batch} --max-steps {max_steps}' \
#     bash batch_sweep.sh --batches "8 16 32 48" --max-steps 20
#
#   bash batch_sweep.sh --help
#   bash batch_sweep.sh --batches "8 16" --dry-run       # 只打印将要执行的命令
#
# TRAIN_CMD 里的占位符（都可省略，省略时按后面的默认行为处理）:
#   {batch}      当前这一档的 batch
#   {max_steps}  --max-steps 的值
#   {log}        本次运行日志路径（省略则 stdout/stderr 仍会被重定向到 <outdir>/bs<N>.log）
#   {outdir}     输出目录
#
# 行为:
#   * 后台每 --mem-interval 秒采一次显存，取全程峰值（贴边反而更慢，留 2~3 GB 余量）。
#   * 检测到 OOM 立即停止后续 batch（并记入 summary）。
#   * summary 表同时落到 <outdir>/summary.tsv；日志与逐档 json 也留在 <outdir>。
#
# 退出码: 0 至少一档成功；1 全部失败 / 中途出错；2 参数或环境错误。

set -u

HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
BATCHES="8 16 32"
BATCHES_SET=0
MAX_STEPS=20
SKIP=5
ACCUM=1
GPUS=1
OUTDIR=""
TRAIN_CMD="${TRAIN_CMD:-}"
MEM_INTERVAL=1
DRY_RUN=0
KEEP_GOING=0
SUMMARY_ONLY=0

usage() {
  cat <<'EOF'
扫 batch 跑短程，输出「batch → 每步毫秒 / samples/s / 峰值显存」summary 表。

用法:
  TRAIN_CMD='<train-cmd> --batch {batch} --max-steps {max_steps}' \
    bash batch_sweep.sh --batches "8 16 32 48" --max-steps 20

TRAIN_CMD 占位符: {batch} {max_steps} {log} {outdir}（日志总是会重定向到 <outdir>/bs<N>.log）

选项:
  --batches "8 16 32"   要扫的 batch 列表（也可重复 --batch 8）
  --max-steps N         每档跑多少步（默认 20；要大于 --skip 才解析得出稳态）
  --skip N              跳过前 N 步冷启（默认 5，转给 steady_throughput.py）
  --accum N             梯度累积步数（默认 1，全局 batch = bs×gpus×accum）
  --gpus N              卡数（默认 1）
  --outdir DIR          输出目录（默认 ./sweep-<时间戳>）
  --train-cmd CMD       训练命令（同环境变量 TRAIN_CMD）
  --mem-interval SEC    显存采样间隔秒（默认 1）
  --keep-going          某档失败后继续（默认停）
  --dry-run             只打印将要执行的命令
  -h, --help            显示本帮助

行为: 后台采显存取峰值；OOM 自动停；summary 落 <outdir>/summary.tsv。
退出码: 0 至少一档成功；1 全部失败；2 参数/环境错误。
EOF
}

die() { echo "[!] $*" >&2; exit 2; }
say() { echo "==> $*"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --batches)      BATCHES="${2:-}"; BATCHES_SET=1; shift 2 || die "缺 --batches 的值" ;;
    --batch)        if [ "$BATCHES_SET" -eq 0 ]; then BATCHES=""; BATCHES_SET=1; fi
                    BATCHES="${BATCHES:+$BATCHES }${2:-}"; shift 2 || die "缺 --batch 的值" ;;
    --max-steps)    MAX_STEPS="${2:-}"; shift 2 || die "缺 --max-steps 的值" ;;
    --skip)         SKIP="${2:-}"; shift 2 || die "缺 --skip 的值" ;;
    --accum)        ACCUM="${2:-}"; shift 2 || die "缺 --accum 的值" ;;
    --gpus)         GPUS="${2:-}"; shift 2 || die "缺 --gpus 的值" ;;
    --outdir)       OUTDIR="${2:-}"; shift 2 || die "缺 --outdir 的值" ;;
    --train-cmd)    TRAIN_CMD="${2:-}"; shift 2 || die "缺 --train-cmd 的值" ;;
    --mem-interval) MEM_INTERVAL="${2:-}"; shift 2 || die "缺 --mem-interval 的值" ;;
    --keep-going)   KEEP_GOING=1; shift ;;
    --dry-run)      DRY_RUN=1; shift ;;
    -h|--help)      usage; exit 0 ;;
    *)              die "不认识的参数: $1（--help 看用法）" ;;
  esac
done

[ -n "$TRAIN_CMD" ] || die "必须给训练命令：--train-cmd '...' 或环境变量 TRAIN_CMD"
[ -n "$BATCHES" ] || die "--batches 不能为空"
for n in $BATCHES; do
  case "$n" in ''|*[!0-9]*) die "batch 必须是正整数: '$n'" ;; esac
done
for v in "$MAX_STEPS" "$SKIP" "$ACCUM" "$GPUS"; do
  case "$v" in ''|*[!0-9]*) die "数值参数必须是整数: '$v'" ;; esac
done
[ "$ACCUM" -ge 1 ] && [ "$GPUS" -ge 1 ] || die "--accum/--gpus 必须 >= 1"

[ -n "$OUTDIR" ] || OUTDIR="./sweep-$(date +%Y%m%d-%H%M%S)"
if [ "$DRY_RUN" -eq 0 ]; then
  mkdir -p "$OUTDIR" || die "建不了输出目录: $OUTDIR"
fi

if command -v nvidia-smi >/dev/null 2>&1; then
  HAVE_SMI=1
else
  HAVE_SMI=0
  echo "[warn] 没有 nvidia-smi，跳过显存采样" >&2
fi

# 把 TRAIN_CMD 的占位符换成实际值（用 awk 做字面替换，避免 sed 转义与命令里的特殊字符）
render_cmd() {
  _bs=$1 _ms=$2 _log=$3 _od=$4
  printf '%s' "$TRAIN_CMD" | awk -v bs="$_bs" -v ms="$_ms" -v lg="$_log" -v od="$_od" '
    { gsub(/\{batch\}/, bs); gsub(/\{max_steps\}/, ms);
      gsub(/\{log\}/, lg); gsub(/\{outdir\}/, od); print }'
}

MEM_PID=""
cleanup() {
  if [ -n "$MEM_PID" ]; then
    kill "$MEM_PID" 2>/dev/null
    wait "$MEM_PID" 2>/dev/null
    MEM_PID=""
  fi
}
trap 'cleanup' EXIT INT TERM

SUMMARY="$OUTDIR/summary.tsv"
if [ "$DRY_RUN" -eq 0 ]; then
  printf 'batch\tglobal_batch\trc\tstep_ms\tsamples_per_s\tpeak_mem_mb\tnote\n' > "$SUMMARY"
fi

say "输出目录: $OUTDIR"
say "批次: $BATCHES | max-steps: $MAX_STEPS | 全局 batch: bs×${GPUS}×${ACCUM}"

ANY_OK=0
N=0
for BS in $BATCHES; do
  N=$((N + 1))
  LOG="$OUTDIR/bs${BS}.log"
  MEMF="$OUTDIR/bs${BS}.mem"
  JSON="$OUTDIR/bs${BS}.json"
  GLOBAL=$((BS * GPUS * ACCUM))
  CMD=$(render_cmd "$BS" "$MAX_STEPS" "$LOG" "$OUTDIR")
  NOTE=""

  say "[$N] batch=$BS（全局 $GLOBAL）"
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "    $CMD"
    continue
  fi

  : > "$MEMF"
  if [ "$HAVE_SMI" -eq 1 ]; then
    (
      while :; do
        nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits 2>/dev/null
        sleep "$MEM_INTERVAL"
      done > "$MEMF"
    ) &
    MEM_PID=$!
  fi

  START=$(date +%s)
  # shellcheck disable=SC2086
  eval "$CMD" > "$LOG" 2>&1
  RC=$?
  ELAPSED=$(( $(date +%s) - START ))
  cleanup

  STEP_MS="-"; SPS="-"
  if [ -f "$HERE/steady_throughput.py" ] && [ "$RC" -eq 0 ]; then
    python3 "$HERE/steady_throughput.py" "$LOG" --batch "$GLOBAL" --skip "$SKIP" \
      --micro-per-step "$ACCUM" --json "$JSON" >/dev/null 2>&1
    if [ $? -eq 0 ] && [ -f "$JSON" ]; then
      PARSED=$(python3 -c 'import json,sys
d=json.load(open(sys.argv[1]))
print("%.1f %.1f" % (d["step_ms_mean"], d["samples_per_s"] or 0))' "$JSON" 2>/dev/null)
      if [ -n "$PARSED" ]; then
        STEP_MS=${PARSED%% *}
        SPS=${PARSED##* }
      fi
    fi
  fi

  OOM=0
  if grep -qiE 'out of memory|OutOfMemoryError|CUDA error: out of memory' "$LOG" 2>/dev/null; then
    OOM=1; NOTE="OOM"
  elif [ "$RC" -ne 0 ]; then
    NOTE="rc=$RC，见 $(basename "$LOG")"
  elif [ "$STEP_MS" = "-" ]; then
    NOTE="日志没解析出稳态，检查 --skip/--accum 或日志格式"
  fi

  PEAK="-"
  if [ -s "$MEMF" ]; then
    P=$(grep -o '[0-9]\+' "$MEMF" | sort -n | tail -1)
    [ -n "$P" ] && PEAK=$((P / 1024))
  fi

  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$BS" "$GLOBAL" "$RC" "$STEP_MS" "$SPS" "$PEAK" "$NOTE" >> "$SUMMARY"
  say "    rc=$RC  耗时 ${ELAPSED}s  每步 ${STEP_MS}ms  ${SPS} samples/s  峰值显存 ${PEAK}MB  ${NOTE}"

  if [ "$RC" -eq 0 ]; then
    ANY_OK=1
  fi
  if [ "$OOM" -eq 1 ]; then
    say "batch=$BS OOM，停止后续档位（显存墙已到，退回上一档并留 2~3 GB 余量）"
    break
  elif [ "$RC" -ne 0 ] && [ "$KEEP_GOING" -eq 0 ]; then
    say "batch=$BS 失败且未加 --keep-going，停止"
    break
  fi
done

if [ "$DRY_RUN" -eq 1 ]; then
  echo
  say "dry-run 结束，没有执行任何训练命令"
  exit 0
fi

echo
echo "================ summary ================"
if command -v column >/dev/null 2>&1; then
  column -t -s "$(printf '\t')" "$SUMMARY"
else
  cat "$SUMMARY"
fi
echo "========================================="
echo "明细日志: $OUTDIR"

[ "$ANY_OK" -eq 1 ] || exit 1
exit 0
