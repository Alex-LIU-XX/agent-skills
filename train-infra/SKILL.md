---
name: train-infra
description: 训练基础设施（infra）审计与补齐：在吞吐优化之前，检查模型与训练参数是否通过 YAML 加载且真的生效、模型权重入口加载是否正确；训练 YAML 命名是否自描述且符合规范；训练外壳是否是可复现的 bash 启动器；权重/数据集/资产/冒烟产物落盘是否符合 storage-planning 生成的 docs/storage.md；训练完成是否自动输出固定格式的最终报告（含开环测试、权重位置、数据集与基本训练配置）。当用户说「检查训练代码」「训练入口」「YAML 参数加载」「模型权重加载」「写训练启动脚本」「训练 YAML 命名」「改配置文件名」「训练产物落盘」「存储检查」「训练最终报告」「补齐训练 infra」时使用。
---

# train-infra：训练基础设施审计与补齐（YAML 入口 · Bash 启动器 · 存储合规 · 固定终报）

> **使用顺序（铁律）**：先 `<skills>/storage-planning/` 确定/检查存储规范 →
> 再用本 skill 审计并补齐训练 infra → 最后 `<skills>/train-perf-tuning/` 做训练吞吐优化。
> **infra 没对齐之前不要做性能优化**：入口/落盘/报告没定，优化结果既不可信也不可复现。
>
> 本 skill 目录：`SKILL.md` / `templates/training-final-report-template.md`（固定最终报告模板）/
> `scripts/check_final_report.sh`（最终报告结构校验）。
> 占位符：`<skills>` 是本集合位置，`<repo>` 是宿主仓库根；`<train-script>` 是训练 bash 启动器，
> `<config-yaml>` 是训练 YAML，`<storage-doc>` 是 `docs/storage.md`，`<train-entry>` 是训练入口代码。

## 0. 铁律 / 核心判据

1. **先存储、再 infra、后优化**。先调用 `storage-planning` 确认 `<storage-doc>` 存在且可读；
   没有存储规范就先走 storage-planning 的首次配置向使用者确认，**禁止猜路径/写死路径**。
2. **YAML 是训练参数的唯一真源**。关键参数（模型结构、预训练权重路径、数据根、输出目录、
   batch/梯度累积、精度、优化器/LR、步数、seed、并行/卡数、resume 等）必须能从 YAML 找到；
   代码里不得硬编码或静默 fallback 覆盖。CLI dotlist / 环境变量只做调试期临时覆盖，
   且必须打印/记录生效值与来源。**最终交付要能“只给一份 YAML 清单”复跑**。
3. **配置写了 ≠ 生效了**。必须校验实际加载值与 YAML 逐项一致（打印生效值 / 保存 effective config
   快照 / 启动断言 / 日志对账）；任何“配置文件写了但没进入运行路径”的项按失效处理。
4. **模型权重入口必须验证真正加载**：权重路径来自 YAML 且存在；加载调用确实读取该路径；
   key/shape/dtype/参数总数/冻结项与预期一致；`missing_keys` / `unexpected_keys` 明确处理；
   只 import 成功或只打印一句 listening 不算加载成功。
5. **训练外壳必须是 bash 脚本**：唯一启动入口、可复制、带前置检查、参数可覆盖、可归档、
   支持 `DRY_RUN=1` 与 `SMOKE=1`；不能让使用者手敲一长串环境变量和参数命令。
6. **产物落盘必须服从存储规范**：权重、数据集、资产包、冒烟产物、日志/可视化、最终报告
   都必须落在 `<storage-doc>` 规定的目录角色里；**冒烟/dry-run/canary 产物一律进 smoke 分类目录**，
   不混入正式权重目录；不得散落在仓库根、临时目录或未归类顶层目录。
7. **每次训练完成都必须有固定格式最终报告**：由 bash 启动器在训练结束后自动触发；
   固定模板见 `<skills>/train-infra/templates/training-final-report-template.md`；
   **必须包含：权重位置 + 训练数据集 + 基本训练参数配置 + 开环测试报告**；
   失败/中断也要生成带状态与原因的最终报告，不能静默跳过。
8. **改动必须冒烟验收**：改完训练入口/启动器/报告 hook 后，至少跑一次短冒烟流程
   （打印生效配置 + 短步训练 + 生成最终报告），且冒烟产物落在 smoke 目录并清理或标注。

## 1. 总体流程（按顺序执行，逐步留证据）

```text
Step 0  storage-planning：读 docs/storage.md → 校验/统计；缺失或 FAIL → 先走 storage-planning
Step 1  参数入口审计：YAML 唯一真源检查 + 模型权重加载核验 + 生效值对账（必要时改代码）
Step 2  训练外壳：检查 bash 启动器；不存在或不完整则编写/补齐
Step 3  存储合规：YAML/脚本/报告路径对照 storage-config；含冒烟产物路径
Step 4  最终报告：检查/补齐自动生成 hook + 固定模板 + 开环测试
Step 5  冒烟验收 + 交接给 train-perf-tuning
```

**退出条件**：每一步都有可指出的证据（文档、生效配置快照、启动日志、校验命令结果、报告文件）；
没有证据就停在当前步，不要带着未知继续。

## 2. Step 1 · 参数入口审计：YAML 唯一真源与模型权重加载

### 2.1 先找入口与参数流向（只读审计）

```bash
REPO="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
# 1) 找训练入口 / YAML / 启动脚本
find "$REPO" -maxdepth 4 \( -name '*.yaml' -o -name '*.yml' -o -iname '*train*.sh' -o -iname '*train*.py' \) | head -80

# 2) 找参数来源与加载入口
grep -RInE "argparse|os\.environ|OmegaConf|Hydra|load_state_dict|from_pretrained|yaml\.safe_load|config" \
  <train-entry> <trainer-dir> | head -120

# 3) 关键项是否直接写死在代码/脚本里
grep -RInE "batch_size|lr|learning_rate|max_steps|seed|precision|resume|data_root|output_dir|pretrained" \
  <train-entry> <train-script> | head -120
```

给出一张**参数来源表**：每个关键项（模型、预训练权重、数据根、输出根、batch/accum、精度、
优化器/LR、步数、seed、并行、resume）分别在 YAML / CLI / 环境变量 / 代码默认值中的位置与优先级。
不确定的项不要猜，回到代码读配置读取路径。

### 2.2 校验“真的加载进去了”（必须看生效值）

| 检查项 | 证据 | 不通过的信号 |
|---|---|---|
| YAML 路径被读取 | 读取点日志 / 配置对象打印 / 读取函数源码 | 只存在文件里，运行路径不读它 |
| 嵌套 key 对得上 | `effective_config` 快照含该项且值等于 YAML | 读到了另一段 / fallback 默认值 |
| 优先级正确 | 启动打印来源（YAML/CLI/env/default） | env 或旧硬编码静默顶掉 YAML |
| 预训练权重加载 | 日志显示路径、参数总数、trainable；`missing/unexpected keys` 计数 | 路径写错/被忽略；参数部分加载无告警 |
| 形状/dtype/冻结 | key/shape 检查、`requires_grad` 统计、dtype 日志 | 静默截断、dtype 错档、冻结项与配置不符 |
| 配置快照落盘 | run 目录下保存 effective config + 原始 YAML + commit | 事后无法追溯实际跑了什么 |
| resume 一致性 | checkpoint 配置指纹 / 归一化统计 / 步数核对 | 恢复后参数或配置错位 |

可复制做法：

```bash
# 生效配置快照（若无现成开关，先按下方 §2.3 补一个 --dump-config / 保存快照）
<train-entry> --config_yaml <config-yaml> --dump-config <tmp>/effective.yaml
# 对比 YAML 关键项与生效值（按项目加载器选择 yq / python -c / OmegaConf）
diff -u <(sed -n '1,120p' <config-yaml>) <(sed -n '1,120p' <tmp>/effective.yaml) | head -80

# 最小权重加载探针（在项目 python 环境执行；按项目模型 API 调整）
python - <<'PY'
# 1) 从 YAML 读出 pretrained/model 路径；2) 调用项目加载函数；
# 3) 打印 path、参数总数、trainable、missing/unexpected keys、dtype；
# 4) 断言：路径存在、missing/unexpected 为空或在白名单内、参数量与 YAML 一致。
PY
```

> 断言优先写在模型加载函数/入口里（fail fast），不要只在报告里写一句“已加载”。

### 2.3 如果参数不是通过 YAML 加载：改成 YAML 驱动

按顺序改，保持训练语义不变：

1. **建 schema**：把模型、数据、训练、输出、并行五类关键项抽进 `<config-yaml>`；
   路径用 `<占位符>` 或在项目约定里定义的相对/根路径，不写个人绝对路径。
2. **接加载器**：在 `<train-entry>` 构造模型/优化器/数据之前读 YAML；支持
   `--config_yaml <config-yaml> --section.key value` 形式的 CLI 覆盖（只做调试/临时覆盖）；
   移除硬编码的同名值；旧 CLI 参数可保留兼容 shim 但必须映射到配置对象。
3. **默认值保守且可审计**：fallback 不得静默使用“大默认值”；启动时打印关键生效值及来源，
   并把 effective config + 原始 YAML + commit 保存到 run 目录。
4. **加载校验**：路径/文件存在性、key 完整性、shape/dtype、参数量/冻结项；
   `missing_keys/unexpected_keys` 非空时要么报错，要么按显式白名单说明并记录。
5. **验证**：跑一次 `--dump-config` 对账 + 最小权重加载探针 + 短步冒烟，确认日志生效值与 YAML 一致。
6. **文档**：把 YAML 字段说明写进项目文档（或 `<skills>/report-spec/` 管理的文档），
   保证“给一份 YAML 清单即可复跑”。

### 2.4 常见失效指纹（全部是静默 bug，优先排查）

| 现象 | 根因 / 证据 | 处理 |
|---|---|---|
| YAML 写了但行为没变化 | 配置写在 A 段、代码从 B 段读；键名拼写/层级不同 | 打读取日志 + 断言生效值；统一 key 路径 |
| 启动日志正常但指标不对 | `.get(key, 默认值)` 的 fallback 过大/过小 | 默认值保守；启动打印 effective value；范围断言 |
| 换了 env/CLI 就“变快/变慢” | 环境变量或硬编码覆盖了 YAML，未记录来源 | 建优先级表；生产零调试 env；快照记录来源 |
| 预训练权重看似加载成功 | 只 `from_pretrained` 没查 missing/unexpected，或路径回退到缓存/默认 | 强制显式路径；校验 keys/shapes；无静默 fallback |
| 冻结/精度与配置不符 | `requires_grad` / autocast / dtype 写在代码里 | 从 YAML 读取并打印 trainable、dtype 统计 |
| 复跑结果不一致 | seed、数据顺序、resume、配置快照缺失 | seed/resume 进 YAML；保存 effective config 与 commit |
| 训练启动脚本和 YAML 两套参数 | 脚本有默认值、YAML 另写一份 | 脚本只做覆盖入口，默认值来自 YAML；打印生效值 |

### 2.5 YAML 文件命名规范（训练配置必须遵守）

训练 YAML 文件名是检索入口与复现线索，必须做到“看名字就知道训什么、和谁对照”。新文件统一按：

```text
<bench>_<model>_<recipe>[_<stage>][_<hardware_or_scale>].yaml
```

示例：

- `libero_pi05_abs_joint_10k.yaml`
- `libero_pi05_abs_joint_dlc_8xh800_bs32.yaml`（同配方不同硬件：主体前缀与上一行完全一致）
- `libero_qwenpi_v3_pick_dual_bottles_sft_20k.yaml`（任务/数据 + 阶段 + 步数）
- `libero_qwenpi_v3_recap_policy_rollout.yaml`（方法/阶段）

规则：

1. **必含三段**：`<bench>`（数据集/场景）、`<model>`（模型/框架家族，全小写，如 `pi05`、
   `qwenpi_v3`）、`<recipe>`（数据 mix/方法/配方，如 `abs_joint`、`recap_clean50_allpos`）。
2. **同配方变体只加后缀，主体不动**：`_<stage>` 表阶段/用途（`sft` / `deploy` /
   `policy_rollout`），`_<hardware_or_scale>` 表硬件/规模（`4090_single` / `school_8x4090` /
   `dlc_8xh800_bs32`）。同一配方多硬件/多阶段并排时，主体前缀必须完全一致，便于 diff 与对照实验检索。
3. **禁用模糊词**：`cfg` / `conf` / `config` / `full` / `base` / `new` / `final` / `test` /
   `tmp` / `v1`（无自解释信息）；`school`、`20k_bs32` 这类只有单维信息的词不能单独出现
   （要么补上硬件/规模，要么补上用途）。
4. **文件名全局唯一**：同一仓库 `grep -r <filename>` 能唯一定位；不同模型/框架用不同前缀，
   不同目录也不复用容易混淆的名字。
5. **一个文件 = 一个参数组合**：不要用同一文件名代表多个硬件/阶段配置；同族配置复制后
   只保留差异，并在文件头注释写清“与同组哪个配置的差异是什么”。
6. **改名必须全仓同步**：脚本默认 `CONFIG_YAML`、README 索引、`docs/`、`openspec/`、测试、
   YAML 内部互引用一次改完；验收 = 旧名 `grep` 零残留 + 全部 YAML 解析通过 +
   启动器 `DRY_RUN=1` 通过。禁止只改文件不改引用。
7. **存量豁免**：已有文件不强制回改，改名或新增时必须按本规则；项目若在 §8 约定了固定
   家族前缀/目录，以 §8 为准并优先对齐已有前缀。

## 3. Step 2 · 训练外壳：bash 启动器

### 3.1 先查是否已有

```bash
find <repo> -maxdepth 4 -iname '*run*train*.sh' -o -iname '*train*.sh'
grep -RInE "accelerate|torchrun|deepspeed|train[^[:space:]]*\.py|train\.py" <repo>/scripts <repo>/examples | head -80
```

- 有：逐项审计下表；缺项就补齐。
- 无 / 只有手敲命令：按项目标准启动方式写一个 `<train-script>`。

### 3.2 启动器必备项

| 项 | 判据 |
|---|---|
| 健壮性 | `#!/usr/bin/env bash`、`set -euo pipefail`、`REPO_ROOT="$(cd ... && pwd)"` 后 `cd` |
| 参数入口 | `<config-yaml>` 是参数真源；`CONFIG_YAML` 等可用环境变量覆盖；禁止在脚本里另写一套训练超参 |
| 前置检查 | YAML/入口/依赖/权重路径存在；GPU 数量足够（必要时显存空闲预检）；缺一就快速失败 |
| 设备选择 | 支持 `GPU_IDS`/`CUDA_VISIBLE_DEVICES`；多卡机不要让启动器默默占用所有卡 |
| 启动方式 | 调项目统一启动器（如 `accelerate launch`/`torchrun`），参数全部加引号；支持 `DRY_RUN=1` 打印最终命令 |
| 归档留痕 | 把启动脚本、YAML、commit、关键环境/命令记录/写入 run 目录（不覆盖已有 run） |
| 日志与持久化 | 命令行输出可 `tee` 到 run 日志；**长训必须挂载在 tmux 会话中**（会话名 = run_id，使用 `tmux new-session -d -s <run_id> ...`，训练进程常驻 tmux pane；禁止只靠 `nohup ... &` 或裸 `setsid` 后台）。启动后用 `tmux has-session -t <run_id>` 核对，并在 training-status 记录中写明 `tmux_session=<run_id>` |
| 退出与 hook | 不要用 `exec` 吞掉训后步骤；保留训练退出码，失败也要能触发终报（见 §5） |
| 冒烟模式 | `SMOKE=1` 走短步训练 + smoke 输出目录 + 独立 run_id，不写正式权重 |
| 审计友好 | 打印 effective config、run_id、输出绝对路径、GPU 列表、日志路径 |

**禁用/警惕**：`exec <train-cmd>` 之后还会执行的“训后报告/清理”永远不会跑；
`set -u` 下直接引用未定义环境变量会中途退出；无 tty 时交互式 `read` 会挂；
把 `output_dir` 写死成仓库内相对路径；在共享机上不做显存预检直接起训；
**长训只用 `nohup ... &`/裸 `setsid` 起在 tmux 外**（本轮 P0 曾因此被用户纠正：后续所有长训必须先挂 tmux 并记录会话名）。

长训在 tmux 里的标准启动方式（运行配置/命令与前台一致，日志由启动器自身 tee 到 run 目录）：

```bash
RUN_ID=<run-id>
tmux new-session -d -s "$RUN_ID" -c "$REPO_ROOT" \
  "CONFIG_YAML=$CONFIG_YAML bash <train-script> > /tmp/${RUN_ID}_launcher.log 2>&1; echo TRAIN_RC=\$?; exec bash"
tmux has-session -t "$RUN_ID"
# 查看：tmux attach -t "$RUN_ID"   或   tmux capture-pane -pt "$RUN_ID" -S -80
```

### 3.3 最小启动器骨架（把 `<...>` 换成项目实际值）

```bash
#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

CONFIG_YAML="${CONFIG_YAML:-<config-yaml>}"
[ -f "$CONFIG_YAML" ] || { echo "[error] missing YAML: $CONFIG_YAML" >&2; exit 1; }
RUN_ID="${RUN_ID:-<run-name>_$(date +%Y%m%d_%H%M%S)}"
OUT_ROOT="${OUT_ROOT:-<run-root>}"
SMOKE="${SMOKE:-0}"
if [ "$SMOKE" = "1" ]; then OUT_ROOT="<smoke-dir>"; fi
mkdir -p "$OUT_ROOT/$RUN_ID"

DRY_RUN="${DRY_RUN:-0}"
if [ "$DRY_RUN" = "1" ]; then echo "DRY_RUN: <train-cmd> --config $CONFIG_YAML"; exit 0; fi

TRAIN_RC=0
<train-cmd> --config_yaml "$CONFIG_YAML" --run_id "$RUN_ID" --run_root_dir "$OUT_ROOT" || TRAIN_RC=$?
# 训练结束后必须生成最终报告（成功/失败都写状态；不要用 exec 跳过这里）
<report-cmd> --run-id "$RUN_ID" --run-dir "$OUT_ROOT/$RUN_ID" --config "$CONFIG_YAML" \
  --status "$([ "$TRAIN_RC" -eq 0 ] && echo success || echo failed)" || true
exit "$TRAIN_RC"
```

### 3.4 启动器验收

```bash
bash -n <train-script>
DRY_RUN=1 bash <train-script>
# 可选：SMOKE=1 跑最小闭环，确认产物只落 smoke 目录、报告生成且权重路径正确
SMOKE=1 bash <train-script>
```

## 4. Step 3 · 存储合规审计（先读 `<storage-doc>`）

### 4.1 读取规范并校验当前存储

```bash
# 唯一真源：storage-planning 生成的 docs/storage.md
sed -n '/```storage-config/,/```/p' <storage-doc>
bash <skills>/storage-planning/scripts/check_storage.sh
bash <skills>/storage-planning/scripts/storage_stats.sh
```

- `<storage-doc>` 缺失 → 停下，调用 `storage-planning` 首次配置（问使用者，不猜）。
- `check_storage.sh` 有 FAIL/WARN → 先按 storage-planning 规则告警并询问使用者，确认前不迁移/删除。

### 4.2 训练代码/YAML 路径审计清单

把 YAML、启动器、报告生成脚本里的所有路径设置列出来，逐条对照 storage-config：

| 内容 | 必须落位 | 检查点 |
|---|---|---|
| 最终/中间权重、checkpoint、优化器态、sidecar | weights 分类目录 | YAML 的 `output/run_root/save_dir` 或脚本 `OUT_ROOT`；run 下不得散写仓库根 |
| 训练/评测数据集 | datasets 分类目录 | YAML `data_root_dir` 来自规范；脚本不得硬编码个人目录；数据集只读 |
| 基座权重/编码器/资产包/仿真环境 | weights 或 assets 分类目录 | YAML 路径可追溯；不得混进数据集目录 |
| 冒烟 / dry-run / canary 产物 | smoke 分类目录 | `SMOKE=1` 必须切到 smoke 目录与独立 run_id；不写正式 weights |
| 训练日志、trace、临时缓存 | run 目录或规范允许的目录 | 长训日志落 run 目录；`/tmp` 仅短命临时且需清理说明 |
| 最终报告、开环测试产物 | 报告目录（按 `report-spec`）或规范指定目录 | 报告路径来自规范；可视化/视频放对应分类目录 |

```bash
# 扫描路径相关配置（按项目实际 key 名补充）
grep -RInE "output|run_root|save_dir|ckpt|checkpoint|data_root|dataset|smoke|log|report|visual|video" \
  <config-yaml> <train-script> <train-entry> | head -160
```

### 4.3 不符合时怎么改

1. 先改 `<config-yaml>` 里的路径/默认输出根（YAML 是参数真源），再改 `<train-script>` 的默认值/校验；
2. 冒烟路径单独配置/环境开关，确保与正式输出目录不同，建议使用 storage-config 的 smoke tier；
3. 不擅自移动/删除已有磁盘数据；需要迁移按 storage-planning 流程先征得使用者确认；
4. 改完重跑 `check_storage.sh`，并在最小冒烟后确认没有在仓库根/随机目录留下产物；
   需要清理冒烟残留时使用 `<skills>/smoke-artifact-cleanup/`。

## 5. Step 4 · 训练最终报告（固定模板 + 开环测试）

### 5.1 检查现有 hook 是否齐全

```bash
grep -RInE "report|post.?train|final.?report|summary|trap .*EXIT|open.?loop|openloop" \
  <train-script> <trainer-dir> <scripts-dir> | head -120
```

**已有** → 检查是否在训练成功/失败都执行、是否覆盖所有必填章节、是否真的生成文件。
**没有** → 在启动器中补上（或用项目已有报告生成脚本），按下列要求补齐。

### 5.2 固定最终报告要求（缺一不算完成）

模板：`<skills>/train-infra/templates/training-final-report-template.md`（复制后只填占位符，
**不删/不改章节标题**；不适用的小节写「不适用：原因」）。

1. **触发时机**：训练命令结束（成功/失败/中断）后自动生成；不可被 `exec` 跳过；
   生成失败要打印明确错误并以失败状态提示，不能静默吞掉。
2. **文件与幂等**：写到 `<report-dir>`（若仓库使用 `report-spec`，按其命名/front matter/索引归档）；
   用 run_id/timestamp 命名避免覆盖历史；写临时文件后原子 rename；重复执行同一 run 幂等。
3. **必填内容**：
   - **权重位置**：最终权重（以及关键中间权重/sidecar/配置）的路径、大小、sha256/摘要、能否加载；
   - **训练数据集**：名称、版本、路径、样本量/帧数/episode、极性与归一化统计口径；
   - **基本训练参数**：YAML 路径 + effective config 快照路径 + 关键参数表（模型/预训练、
     precision、batch/accum/global batch、seq、优化器/LR/scheduler、steps、save_interval、
     seed、并行/卡数、compile、resume）；
   - **训练结果**：loss 轨迹/收敛、耗时/吞吐、峰值显存、异常/恢复记录；
   - **开环测试报告**（固定小节，见 §5.3）；
   - **问题/风险/未覆盖项** + **复现命令** + 附件/日志路径。
4. **证据一致性**：报告里的权重路径必须指向实际最终产物（不是空目录/旧 run）；
   数据集路径、参数值必须与 effective config 快照一致；数字带单位/条件/样本量。
5. **报告落盘位置**：同时把报告路径打印到终端/训练日志，便于自动化发现；
   若仓库有 docs 索引（`report-spec`），同步更新索引并运行文档校验。

### 5.3 开环测试报告（固定必含）

- **测试命令**：训练完成后对最终 checkpoint 运行开环推理/评测，命令可复制；固定随机种子、
  固定样本/帧数，不依赖未保存的临时状态。
- **侧车一致性**：加载与训练同一档位的 config、归一化统计/统计量文件、数据集版本与视图配置；
  缺 sidecar 或拿错 run 的统计量 = 静默错误，报告必须写出实际加载的路径/版本。
- **至少记录**：权重加载结果（成功/失败、参数数）、输入形状/动作维度/序列长度、样本数、
  开环误差指标（如 MAE/MSE 或项目指标，带单位与样本量）、耗时、异常样本数；
  若项目已有可视化/eval 协议，附上产物路径。
- **没有现成开环脚本时**：在训练入口/脚本目录补一个最小开环脚本（加载最终权重 → 取固定若干
  样本 → 前向/推理 → 计算动作误差与形状检查 → 输出 JSON/日志），并在启动器终报 hook 中调用；
  不能因为“没有脚本”就跳过该小节。确实无法运行时要写「未执行 + 原因 + 补测命令」，
  但交付状态不能标为完整通过。
- **模板对应**：开环结果必须填入终报的独立章节；摘要里给出通过/失败判定，不要只在日志里留数字。

### 5.4 终报生成验收

```bash
# 用一个最小 run（或 SMOKE=1）验证
# 1) 固定章节/占位符/权重位置/数据集/开环章节硬校验（退出码 0 才算过）
bash <skills>/train-infra/scripts/check_final_report.sh <report-file>
# 2) 报告中的权重/数据集/配置路径必须真实存在
test -e "<weights-path>" && test -f "<config-snapshot>"
# 3) 若仓库使用 report-spec
python3 <skills>/report-spec/check_docs.py docs
```

## 6. Step 5 · 验收清单与交接

逐条打勾，缺项不得进入 `train-perf-tuning`：

- [ ] `<storage-doc>` 存在且 `check_storage.sh` 通过；路径/命名/冒烟目录已确认
- [ ] 训练参数以 `<config-yaml>` 为唯一真源；CLI/env 只做覆盖且有来源记录
- [ ] 训练 YAML 命名符合 §2.5：`<bench>_<model>_<recipe>[_<stage>][_<hardware_or_scale>].yaml`，
      无 `cfg`/`full`/`new` 等模糊词；改名已全仓同步且旧名零残留
- [ ] effective config 已落盘并与 YAML 对账；关键默认值不再藏在代码里
- [ ] 预训练/模型权重通过 YAML 路径加载并验证：路径存在、keys/shapes/参数量/冻结符合预期、
      missing/unexpected 已处理（日志/探针可查）
- [ ] `<train-script>` 存在且 `bash -n` / `DRY_RUN=1` 通过；包含前置检查、设备选择、
      运行归档、日志、冒烟模式
- [ ] 训练与冒烟产物、日志、报告路径符合存储规范，冒烟产物只进 smoke 目录
- [ ] 终报 hook 已接入启动器；固定模板包含权重位置/数据集/基本参数/开环测试报告；
      用最小 run 验证报告已生成且路径真实
- [ ] 已交接给 `train-perf-tuning` 的清单：`<storage-doc>`、`<config-yaml>`、`<train-script>`、
      effective config 快照、冒烟产物、终报模板+hook、开环测试命令

## 7. 常见踩坑

| 现象 | 原因与处理 |
|---|---|
| 只改了 YAML 就说完成 | 没验证生效值；打印 effective config 并核对运行日志/快照，必要时加断言 |
| 模型“加载成功”但没权重 | 路径回退到缓存/默认或只 import；强制显式路径，校验 keys/shape/参数量 |
| `missing_keys`/`unexpected_keys` 被忽略 | 记录时必须报错或走白名单，禁止静默部分加载 |
| 启动器用 `exec` 启动训练 | 后续报告/清理 hook 不执行；改为普通命令 + 退出码捕获/trap |
| 训练失败时没有终报 | hook 只在成功分支；用 `trap EXIT` 或统一退出路径，报告写失败状态 |
| 报告每次格式都不一样 | 复制固定模板，不删章节；不适用写原因；生成器只填占位符 |
| 开环测试只在日志里、报告没有 | 报告模板设独立章节，hook 里执行脚本并把结果写进章节 |
| 冒烟产物写进正式权重目录 | `SMOKE=1` 切 smoke tier/独立 run_id；不覆盖正式 checkpoint |
| 产物落在仓库根或 `/tmp` | 从 `<storage-doc>` 读 tier，YAML/脚本输出根都来自规范；临时产物写清清理 |
| 无 tty 时显存预检卡住 | 交互式 `read` 只在 tty 下启用；非交互直接失败并提示如何等待/跳过 |
| 报告覆盖旧 run | 报告文件名带 run_id/timestamp；原子写；旧报告保留或按规范归档 |
| 报告里有权重路径但不是实际产物 | 从 effective config/run_dir 推导路径并校验存在；不要手写示例路径 |
| 权重统计量/数据集版本与训练不一致 | 报告写实际加载路径/版本；开环测试加载同档位 sidecar |
| 路径写死在代码里 / 只给 YAML 清单复跑不了 | 硬编码进 YAML，移除个人绝对路径；给出“仅提供 YAML 即可复跑”的验证 |

## 8. 项目约定（用 `<占位符>` 填）

> 通用方法在 §0–§7，这里只写本仓库的训练入口、脚本、存储与报告路径。别把本仓库真名/绝对路径写进 §0–§7。

| 项 | 本仓库取值 |
|---|---|
| 存储规范文档 | `<storage-doc>`（由 `storage-planning` 生成；存储校验/统计命令见 storage-planning） |
| 训练入口代码 | `<train-entry>`（读 YAML、构造模型/优化器/数据的位置） |
| 训练 YAML | `<config-yaml>`（参数真源；含模型/数据/优化器/输出/并行） |
| 训练 bash 启动器 | `<train-script>`（唯一推荐启动入口） |
| effective config 快照 | `<config-snapshot>`（run 目录内，随每次训练生成） |
| run 根目录 / 冒烟目录 | `<run-root>` / `<smoke-dir>`（均来自 `<storage-doc>` 的 tier） |
| 最终报告模板 | `<skills>/train-infra/templates/training-final-report-template.md` |
| 最终报告生成脚本 / hook | `<report-gen-cmd>`（在 `<train-script>` 训练结束后调用） |
| 最终报告落盘目录 | `<final-report-dir>`（若使用 `report-spec`，命名/索引按其规范） |
| 开环测试命令 | `<openloop-cmd>`（加载最终权重 + 同档 sidecar；固定样本与 seed） |
| 冒烟/清残留工具 | `<skills>/smoke-artifact-cleanup/` |

填完删掉本模板说明，把 `<...>` 换成真实取值；**不要把项目名、绝对路径写进 §0–§7**。
