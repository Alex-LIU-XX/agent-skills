#!/bin/sh
# verify_ckpt.sh — 校验一份「从对象存储拉到本地」的 checkpoint 目录是否落位完整、可加载。
#
# 用法:
#   sh verify_ckpt.sh <ckpt-dir> [--expect-size BYTES] [--require <file>]... [--json]
#   sh verify_ckpt.sh --help
#
# 检查项:
#   1 目录存在
#   2 sidecar·配置（config.yaml / config.yml / *.yaml，取第一个命中的）
#   3 sidecar·统计量（dataset_statistics.json / statistics.json / norm_stats.json）
#   4 权重文件（final_model/*.pt[.safetensors] 或 checkpoints/steps_*_pytorch_model.pt）
#   5 --require 指定的文件逐个存在（相对 <ckpt-dir> 或绝对路径）
#   6 --expect-size 与主权重文件字节数精确比对
#   7 无 *.part / *.temp 残留（提示）
#   8 无 *_ds/ 训练状态大目录（提示）
#
# 输出:
#   检查清单 + 文件树（相对路径 + 字节数）+ 总大小；--json 时只输出 JSON。
#   主权重 = 有 final_model 用它，否则取步数最大的 steps_<N>。
#
# 退出码:
#   0  必需项全过（提示项不算失败）
#   1  有必需项未过（缺文件 / 大小不符 / 目录不存在）
#   2  用法错误
#
# 只读；不联网；不改任何文件；只用 POSIX shell 内置 + 常见基础命令。

set -u

MAXDEPTH=3
PROG=verify_ckpt.sh

usage() {
    cat <<'EOF'
verify_ckpt.sh — 校验 checkpoint 目录的落位结构与文件大小

用法:
  sh verify_ckpt.sh <ckpt-dir> [--expect-size BYTES] [--require <file>]... [--json]

参数:
  <ckpt-dir>             本地权重目录，通常是 <权重根>/<RUN>_<TS>/
  --expect-size BYTES    云端对象的精确字节数；与"主权重文件"比对（有 final 用 final，
                         否则用步数最大的 steps_<N>）
  --require <file>       必须存在的文件，可重复；相对 <ckpt-dir> 或绝对路径
  --json                 只输出 JSON（机器可读）
  -h, --help             显示本帮助

退出码: 0 通过 / 1 必需项未过 / 2 用法错误
EOF
}

say() { REPORT="$REPORT$1
"; }

# 人读的字节数
hr_size() {
    awk -v b="${1:-0}" 'BEGIN{
        split("B KiB MiB GiB TiB", u, " ");
        i = 1;
        while (b >= 1024 && i < 5) { b /= 1024; i++ }
        if (i == 1) printf "%d %s", b, u[i]; else printf "%.1f %s", b, u[i];
    }'
}

json_escape() {
    printf '%s' "${1:-}" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'
}

jb() { if [ "${1:-0}" = 1 ]; then printf true; else printf false; fi; }

# ---- 计数器与累积量 ----
DIR=""
EXPECT=""
REQS=""
AS_JSON=0
TOTAL_CHK=0
FAILED=0
WARNED=0
CHECK_JSON=""
FILE_JSON=""
TOTAL_BYTES=0
PRIMARY=""
PRIMARY_SIZE=0

# chk <名称> <必需1|提示0> <通过1|失败0> <详情> [提示]
chk() {
    _c_name=$1; _c_req=$2; _c_ok=$3; _c_detail=$4; _c_hint=${5:-}
    TOTAL_CHK=$((TOTAL_CHK + 1))
    if [ "$_c_ok" = 1 ]; then
        _c_tag="[ OK ]"
    elif [ "$_c_req" = 1 ]; then
        _c_tag="[FAIL]"; FAILED=$((FAILED + 1))
    else
        _c_tag="[WARN]"; WARNED=$((WARNED + 1))
    fi
    say "$(printf '[%d] %s %s — %s' "$TOTAL_CHK" "$_c_tag" "$_c_name" "$_c_detail")"
    if [ "$_c_ok" != 1 ] && [ -n "$_c_hint" ]; then
        say "      ↳ $_c_hint"
    fi
    if [ -n "$CHECK_JSON" ]; then CHECK_JSON="$CHECK_JSON,"; fi
    CHECK_JSON="$CHECK_JSON{\"name\":\"$(json_escape "$_c_name")\",\"required\":$(jb "$_c_req"),\"ok\":$(jb "$_c_ok"),\"detail\":\"$(json_escape "$_c_detail")\"}"
}

# walk <目录> <深度>
walk() {
    _w_dir=$1; _w_depth=$2
    for _w_f in "$_w_dir"/*; do
        [ -e "$_w_f" ] || [ -L "$_w_f" ] || continue
        _w_rel=${_w_f#"$DIR"/}
        if [ -d "$_w_f" ]; then
            say "  ${_w_rel}/"
            if [ "$_w_depth" -lt "$MAXDEPTH" ]; then
                walk "$_w_f" $((_w_depth + 1))
            fi
        else
            _w_sz=$(wc -c < "$_w_f" 2>/dev/null | tr -d ' ')
            [ -n "$_w_sz" ] || _w_sz=0
            TOTAL_BYTES=$((TOTAL_BYTES + _w_sz))
            say "$(printf '  %12s  %s' "$_w_sz" "$_w_rel")"
            if [ -n "$FILE_JSON" ]; then FILE_JSON="$FILE_JSON,"; fi
            FILE_JSON="$FILE_JSON{\"path\":\"$(json_escape "$_w_rel")\",\"size\":$_w_sz}"
        fi
    done
}

# ---- 参数解析 ----
while [ $# -gt 0 ]; do
    case "$1" in
        -h|--help) usage; exit 0 ;;
        --expect-size)
            [ $# -ge 2 ] || { echo "错误: --expect-size 需要字节数" >&2; exit 2; }
            EXPECT=$2; shift 2 ;;
        --require)
            [ $# -ge 2 ] || { echo "错误: --require 需要文件路径" >&2; exit 2; }
            REQS="$REQS$2
"; shift 2 ;;
        --json) AS_JSON=1; shift ;;
        -*)
            echo "错误: 未知选项 $1" >&2; usage >&2; exit 2 ;;
        *)
            if [ -z "$DIR" ]; then DIR=$1; shift
            else echo "错误: 多余的参数 $1" >&2; exit 2; fi ;;
    esac
done

[ -n "$DIR" ] || { echo "错误: 必须给一个 checkpoint 目录" >&2; usage >&2; exit 2; }
if [ -n "$EXPECT" ]; then
    case "$EXPECT" in
        ''|*[!0-9]*) echo "错误: --expect-size 必须是非负整数，收到 '$EXPECT'" >&2; exit 2 ;;
    esac
fi

REPORT=""

# ---- 1 目录 ----
if [ -d "$DIR" ]; then
    chk "目录存在" 1 1 "$DIR"
else
    chk "目录存在" 1 0 "不存在：$DIR" "先按远端 <RUN>/<TS>/ 推出本地目录，别手拼"
    if [ "$AS_JSON" = 1 ]; then
        printf '{"ok":false,"dir":"%s","summary":{"total":%d,"failed":%d,"warned":%d},' \
            "$(json_escape "$DIR")" "$TOTAL_CHK" "$FAILED" "$WARNED"
        printf '"primary_weight":"","primary_size":0,"expect_size":%s,"total_bytes":0,"checks":[%s],"files":[]}\n' \
            "$([ -n "$EXPECT" ] && echo "$EXPECT" || echo null)" "$CHECK_JSON"
    else
        printf '%s' "$REPORT"
        echo "[$PROG] 结论：目录不对，后续检查全部跳过"
    fi
    exit 1
fi

# ---- 2/3 sidecar ----
CFG=""
for _f in config.yaml config.yml config.full.yaml; do
    [ -f "$DIR/$_f" ] && { CFG=$_f; break; }
done
if [ -z "$CFG" ]; then
    for _f in "$DIR"/*.yaml; do
        [ -f "$_f" ] && { CFG=$(basename "$_f"); break; }
    done
fi
if [ -n "$CFG" ]; then
    chk "sidecar·配置" 1 1 "$CFG（$(hr_size "$(wc -c < "$DIR/$CFG" | tr -d ' ')")）"
else
    chk "sidecar·配置" 1 0 "没找到 config.yaml / *.yaml" \
        "配置决定 action_dim / horizon / image_keys，必须与权重同档一起拉"
fi

STATS=""
for _f in dataset_statistics.json statistics.json norm_stats.json; do
    [ -f "$DIR/$_f" ] && { STATS=$_f; break; }
done
if [ -n "$STATS" ]; then
    chk "sidecar·统计量" 1 1 "$STATS（$(hr_size "$(wc -c < "$DIR/$STATS" | tr -d ' ')")）"
else
    chk "sidecar·统计量" 1 0 "没找到 dataset_statistics.json / statistics.json / norm_stats.json" \
        "反归一化靠它；拿别的 run 的统计量会让动作静默错"
fi

# ---- 4 权重文件（并选出主权重）----
N_WEIGHTS=0
N_STEPS=0
FINAL_PT=""
for _f in "$DIR"/final_model/*.pt "$DIR"/final_model/*.safetensors; do
    [ -f "$_f" ] || continue
    N_WEIGHTS=$((N_WEIGHTS + 1))
    [ -n "$FINAL_PT" ] || FINAL_PT=$_f
done

PRIMARY_STEP=-1
for _f in "$DIR"/checkpoints/steps_*_pytorch_model.pt; do
    [ -f "$_f" ] || continue
    N_STEPS=$((N_STEPS + 1))
    _n=$(basename "$_f" | sed -n 's/^steps_\([0-9][0-9]*\)_.*/\1/p' | sed 's/^0*//')
    [ -n "$_n" ] || _n=0
    if [ "$_n" -gt "$PRIMARY_STEP" ] 2>/dev/null; then
        PRIMARY_STEP=$_n
        if [ -z "$FINAL_PT" ]; then PRIMARY=$_f; fi
    fi
done

if [ -n "$FINAL_PT" ]; then
    PRIMARY=$FINAL_PT
elif [ -n "$PRIMARY" ]; then
    :
fi

if [ -n "$PRIMARY" ]; then
    PRIMARY_SIZE=$(wc -c < "$PRIMARY" | tr -d ' ')
    if [ -n "$FINAL_PT" ]; then
        chk "权重文件" 1 1 "final_model/ 命中（$N_WEIGHTS 个 final 候选，另有 $N_STEPS 个 steps 档）"
    else
        chk "权重文件" 1 1 "steps_${PRIMARY_STEP}_pytorch_model.pt（无 final，共 $N_STEPS 档）"
    fi
    say "  主权重: ${PRIMARY#"$DIR"/} ($(hr_size "$PRIMARY_SIZE"))"
else
    chk "权重文件" 1 0 "final_model/ 与 checkpoints/steps_*_pytorch_model.pt 都没有" \
        "无 final 时必须先问人要哪一档，别自己挑最大的 step"
fi

# ---- 5 --require ----
if [ -n "$REQS" ]; then
    while IFS= read -r _req; do
        [ -n "$_req" ] || continue
        case "$_req" in
            /*) _p=$_req ;;
            *)  _p="$DIR/$_req" ;;
        esac
        if [ -f "$_p" ]; then
            chk "必需文件 $_req" 1 1 "$(hr_size "$(wc -c < "$_p" | tr -d ' ')")"
        else
            chk "必需文件 $_req" 1 0 "缺失：$_p" "补拉这一个文件即可，别整包重下"
        fi
    done <<EOF
$REQS
EOF
fi

# ---- 6 大小比对 ----
if [ -n "$EXPECT" ]; then
    if [ -z "$PRIMARY" ]; then
        chk "大小精确比对" 1 0 "没有主权重可比（先解决上面的权重缺失）"
    elif [ "$PRIMARY_SIZE" = "$EXPECT" ]; then
        chk "大小精确比对" 1 1 "一致：$PRIMARY_SIZE 字节"
    else
        _delta=$((PRIMARY_SIZE - EXPECT))
        chk "大小精确比对" 1 0 "不符：本地 $PRIMARY_SIZE / 期望 $EXPECT（差 $_delta）" \
            "截断就删掉重拉；带 .part 是没下完，别当成品"
    fi
fi

# ---- 7 残留 ----
N_PART=0
for _f in "$DIR"/*.part "$DIR"/*.temp "$DIR"/final_model/*.part "$DIR"/final_model/*.temp \
          "$DIR"/checkpoints/*.part "$DIR"/checkpoints/*.temp; do
    [ -f "$_f" ] || continue
    N_PART=$((N_PART + 1))
done
if [ "$N_PART" -eq 0 ]; then
    chk "无未完成临时文件" 0 1 "没有 *.part / *.temp"
else
    chk "无未完成临时文件" 0 0 "发现 $N_PART 个 *.part / *.temp" \
        "保留 .part 原样重跑即续传；只有确认证伪才删"
fi

# ---- 8 训练状态目录 ----
N_DS=0
for _d in "$DIR"/*_ds; do
    [ -d "$_d" ] && N_DS=$((N_DS + 1))
done
if [ "$N_DS" -eq 0 ]; then
    chk "无训练状态大目录" 0 1 "没有 *_ds/（部署不需要）"
else
    chk "无训练状态大目录" 0 0 "发现 $N_DS 个 *_ds/ 目录" \
        "训练状态单个可达数十 GB，部署用不到，别算进部署体积"
fi

# ---- 文件树 + 总量 ----
say ""
say "文件树（相对 <ckpt-dir>，单位字节）："
say "  ${DIR}/"
walk "$DIR" 1
say ""
say "$(printf '总大小: %s (%d 字节) | 主权重: %s' \
    "$(hr_size "$TOTAL_BYTES")" "$TOTAL_BYTES" \
    "$([ -n "$PRIMARY" ] && echo "${PRIMARY#"$DIR"/}")")"

OK=1
[ "$FAILED" -eq 0 ] || OK=0

if [ "$AS_JSON" = 1 ]; then
    printf '{"ok":%s,"dir":"%s","summary":{"total":%d,"failed":%d,"warned":%d},' \
        "$(jb "$OK")" "$(json_escape "$DIR")" "$TOTAL_CHK" "$FAILED" "$WARNED"
    printf '"primary_weight":"%s","primary_size":%d,"expect_size":%s,"total_bytes":%d,' \
        "$(json_escape "${PRIMARY#"$DIR"/}")" "$PRIMARY_SIZE" \
        "$([ -n "$EXPECT" ] && echo "$EXPECT" || echo null)" "$TOTAL_BYTES"
    printf '"checks":[%s],"files":[%s]}\n' "$CHECK_JSON" "$FILE_JSON"
else
    printf '%s' "$REPORT"
    if [ "$OK" = 1 ]; then
        echo "[$PROG] 结论：结构完整，可以做加载验证（health 探针里核对权重路径）"
    else
        echo "[$PROG] 结论：$FAILED 项必需项未过——补齐再起服务，别拿半套权重试加载"
    fi
fi

[ "$OK" = 1 ] && exit 0 || exit 1
