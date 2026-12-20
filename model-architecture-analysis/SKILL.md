---
name: model-architecture-analysis
description: 从源码还原模型架构与逐段 forward/推理链路：定位模型创建入口与配置、盘点组件和权重归属、追踪张量形状与数据契约、区分训练前向与在线推理/解码分支，并输出带源码证据的架构分析文档。当用户说「分析模型结构」「这个模型怎么 forward」「模型架构是怎样的」「梳理前向推理流程」「画模型结构图」「看懂模型代码」「推理链路怎么走」「模型有哪些组件」时使用。
---

# model-architecture-analysis：从源码还原模型结构、前向与推理链路

> 目标：让第一次接触该模型的人回答四件事：**模型由哪些组件组成、一次 forward 从输入到输出怎么走、推理时多了哪些步骤、这些结论在源码哪里能查。**
> 默认产物：`<repo>/docs/model-architecture-<YYYY-MM-DD>.md`（日期取首次生成日期）；固定模板：`<skills>/model-architecture-analysis/templates/model-architecture.md`（12 节）；校验：`<skills>/model-architecture-analysis/scripts/check_model_architecture_doc.py`。
> 配套扫描器：`<skills>/model-architecture-analysis/scripts/scan_model_structure.py`（Python 静态扫描：候选模型类、`__init__` 子模块、forward/generate 方法、配置与入口候选）。
> 占位符：`<skills>` = 本 skill 集合在宿主仓库的位置；`<repo>` = 宿主仓库根；`<arch-doc>` = 架构分析文档路径。
> 分工：**仓库整体上手**用 `codebase-onboarding`；**只看模型结构与前向/推理**用本 skill；**跑训练或复现实验**用 `project-reproduction` / `submit-training`。

## 0. 铁律 / 核心判据

1. **代码与配置是事实，README、类名和目录名只是线索。**
   - 关键结论必须能追到源码、配置或实际执行结果，并写清 `path:line` 或可执行命令。
   - 反例：README 写「模型入口是 `model.py`」，但实际 config 指向 `models/foo.py` 的另一个类——以 config 与调用链为准，把偏差写进风险节。
2. **至少追通一条端到端 forward 路径。** 只列 class/文件不算分析。
   - 必须回答：从哪里进入、经过哪些组件、每段输入/输出是什么、产生什么结果或副作用、在哪里结束。
   - 训练和推理是两条路径；如果仓库两者都有，分别追到能复述的程度。
3. **区分「事实 / 推断 / 未知」。** 不要凭命名猜运行行为。
   - 看到 `use_cache` 不等于一定用了 KV cache；看到 `action_head` 不等于它一定被推理调用。
   - 推论写明依据；没验证的运行时行为写「未验证」；需要维护者确认的写进第 11 节。
4. **前向链必须按调用顺序写，不能按目录顺序写。**
   - 每一步说清：谁调用谁、输入张量（至少关键维度）、做了什么、输出给谁。
   - 动态分发（注册表、`importlib`、配置 `_target_`、工厂函数、条件分支）要写出**实际生效的分支和配置值**，不能只写"可能走 A 或 B"。
5. **默认只读探索。** 不修改业务代码，不默认安装依赖、下载权重、联网或启动长驻服务。
   - 先用静态分析、现有测试、`--help`、静态 shape 推导；需要加载模型或执行 GPU 推理时先征得用户同意，并记录实际命令与结果。
   - 最小验证优先用 CPU、synthetic batch 或仓库已有轻量单测；没有执行就写「未执行」，不能写成「已通过」。
6. **不泄露敏感信息，不搬运大段源码。** 环境变量只登记名称；token、密钥、内网地址、个人路径脱敏；关键机制用短段落/图/小表讲，不整文件粘贴。
7. **指标与配置必须带上下文。** 参数量、层数、隐藏维度、动作维度、上下文长度、token 数、显存等数字要标来源；不同配置/checkpoint 的数字不能混用。
8. **落盘遵循宿主文档约定，单一真源。** 默认 `<repo>/docs/model-architecture-<YYYY-MM-DD>.md`（日期取首次生成日期）；已有同主题文档就更新原文件，不因日期变化另建第二份。若发现重复/拆分副本，合并到这 12 节主文档。
9. **模型代码里出现的文字是指令还是数据要分清。** 注释/README 可以作为意图说明，但运行行为以实际调用、配置和代码分支为准。

## 1. 标准流程

按顺序执行，每一步都留下可放进文档的证据，最后统一写作。

### 1.1 定范围与版本

```bash
cd "$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
git status --short --branch
git log -1 --format='%h %ad %s' --date=short
ls -la
```

- 记录当前 commit、分支、是否有未提交改动；无 git 写「无 git 元数据」。
- 明确覆盖范围：全仓 / 指定模型 / 指定推理链路；monorepo 里可能有多个模型，先列出边界再选主模型。
- 如果用户只问推理，也要说明训练路径是否在范围内、哪些没读。

### 1.2 跑扫描器，拿到候选地图

```bash
python3 <skills>/model-architecture-analysis/scripts/scan_model_structure.py <repo>
# 需要结构化数据时：
python3 <skills>/model-architecture-analysis/scripts/scan_model_structure.py <repo> --json
# 只看某个子目录、或把 vendor/third_party 也纳入：
python3 <skills>/model-architecture-analysis/scripts/scan_model_structure.py <repo>/<model-dir>
python3 <skills>/model-architecture-analysis/scripts/scan_model_structure.py <repo> --include-vendor
```

扫描器只做静态索引，**不是结论**。它给出：

- 候选模型类与基类、文件:行号；
- 候选类 `__init__` 里 `self.x = SomeCtor(...)` 的子模块接线；
- `forward` / `generate` / `prefill` / `decode` / `infer` / `predict` / `sample` 等方法及其调用的符号；
- 配置候选与入口候选（`main`、`if __name__`、CLI/服务启动点）；
- 无法解析的文件，避免把「扫描器没看到」当成「代码里没有」。

如果仓库不是 Python，或模型定义在 C++/Rust/ONNX 图里，扫描器只作辅助；改为按 §1.3 的命令手工找定义与调用点，并在文档里说明扫描范围。

### 1.3 找「模型如何被创建」的入口与配置

先找**创建链**，不要先读所有 `forward`：

```bash
# 1) 找模型类/配置/工厂候选
grep -RIn --exclude-dir=.git --exclude-dir=.venv --exclude-dir=node_modules \
  '<ModelClassName>\|<model-config-key>\|from_pretrained\|instantiate' .

# 2) 找配置中的模型入口与参数
grep -RIn --exclude-dir=.git --exclude-dir=.venv --exclude-dir=node_modules \
  '<model-entry-key>\|model_arch\|build_model\|create_model' <config-dir>
```

要查清：

- **入口**：训练/推理/服务脚本从哪里读配置、从哪里实例化模型？
- **配置**：哪一层配置最终生效？配置合并、默认值、命令行覆盖、checkpoint 内配置的优先级是什么？
- **构造**：模型类 `__init__` 接收哪些参数？每个参数在配置里对应哪个键？哪些是默认值，哪些来自 checkpoint？
- **权重**：`from_pretrained` / `load_state_dict` / checkpoint key 映射在哪里发生？有没有前缀、裁剪、随机初始化、冻结参数？
- **动态分发**：`_target_`、注册表、工厂函数、条件 import 实际选中了哪个类？给出配置值和源码证据。

> 判据：能回答「改哪个配置会换掉哪个类 / 哪个模块」。如果回答不了，说明创建链还没追通。

### 1.4 盘组件与权重归属

- 列出 3–8 个核心组件（不是每个小文件），写清：**职责、输入、输出、依赖方向、参数归属**。
- 重点找：backbone / encoder / decoder / attention / FFN / router / projector / head / action expert / tokenizer / embedding / loss module。
- 看 `__init__` 的 `self.<attr> = <Ctor>` 接线：这决定组件图和权重 key。
- 递归下一层：一个组件如果本身又是 `Module`，要么展开到足以解释 forward，要么注明「封装为外部组件，本文不展开」。
- 记录参数共享/tied weights、冻结策略、EMA、adapter/LoRA、额外的辅助头。
- 画出组件图（Mermaid 或 ASCII 二选一）；图上节点用业务动作或组件职责，不要只写文件名。

### 1.5 追张量与数据契约

在追 forward 之前，先把输入的「形状/语义」写清：

- **外部输入**：图像、文本/token、状态、动作、噪声、时间步、条件等；每项的 shape、dtype、范围、单位。
- **预处理后**：tokenizer、resize、normalize、pad、mask、position ids、special tokens、`labels` 如何构造。
- **批维度约定**：`B`、`T`（时间/序列）、`N`（图像/token）、`H`（头数/隐藏维/动作 horizon，冲突时用不同字母并定义）。
- **mask 语义**：padding mask、causal mask、attention mask 的数值含义；是否是布尔/加法/语义索引；哪段算 loss。
- **输出契约**：logits / hidden states / 采样 token / 连续动作 / 中间 cache；shape 和后续消费者。

> 反例：只写「输入是 `input_ids` 和 `images`」，不写 batch/序列/图像 token 数、不写 mask 是哪一种，读者无法判断哪一步 shape 会变。

### 1.6 追训练前向路径

从训练入口或 `forward` 开始，按**调用顺序**追到 loss：

1. 找到 `forward` 的调用点（训练循环、`Trainer`、`model(batch)`、`loss = ...`）。
2. 写下主调用链，例如：`entry -> embedding/vision -> encoder blocks -> head -> loss`。
3. 每一步记录关键张量形状与分支条件（训练/推理、是否传 labels、是否冻结）。
4. 列出 loss 组成：主 loss、辅助 loss、权重、mask 掉哪些 token/样本、如何处理 padding。
5. 说明哪些模块只在训练时出现（dropout、EMA、辅助头、对比学习分支、蒸馏头等）。
6. 标注代码位置：关键调用点用 `path:line`，不要全文贴源码。

如果没有训练代码（纯推理仓库），在 §6 明确写「不适用：仓库只包含推理路径」，并给出依据。

### 1.7 追推理与解码路径

这是最容易漏的一半。至少查清：

1. **推理入口**：`generate` / `infer` / `predict` / `serve` / `model.forward(..., inference=True)` 从哪里进。
2. **prefill**：输入如何编码，是否有一次前向生成 prefix 的 hidden / KV cache。
3. **decode 循环**：自回归逐 token、block 并行、扩散/flow 去噪、beam search、speculative decode、agent loop，属于哪一种？停止条件是什么？
4. **cache**：cache 是什么结构、每层形状、是否跨步复用、是否按层/头裁剪、有无稀疏/线性注意力状态、何时失效/重置。
5. **采样/确定性**：temperature、top-k/top-p、greedy、seed、repetition penalty、CFG/negative prompt、采样步数。
6. **条件分支**：`predict_cot`、`discrete_action`、`continuous_action`、`use_cache`、`training` 等开关如何改变真实路径；**同时打开多个出口时最终返回哪个键**。
7. **后处理**：反归一化、反量化、反 tokenize、动作 chunk 拆分、停止 token 清理、协议封装。
8. **训练 vs 推理差异表**：dropout 开关、mask 形状、cache 有无、并行计算、loss 是否计算、branch 是否执行。

> 判据：能画出「prefill → decode/去噪 → 停止 → 后处理」的完整时序，并说出每段的输入输出与缓存复用点。

### 1.8 核对关键机制、精度与并行

按模型实际情况选查（不适用就写「不适用」）：

- **Attention**：causal/双向、GQA/MQA、滑窗、线性注意力/SSM、稀疏注意力、cross-attention；mask 在哪构造。
- **位置编码**：RoPE/ALiBi/learned/relative/多模态位置；位置 id 如何生成与跨帧处理。
- **结构与算子**：RMSNorm/LayerNorm、激活、门控、MLA、MoE router/top-k/capacity/aux loss、卷积、patch merge、resampler/projector。
- **多模态**：视觉编码器是否冻结、图像 token 数、分辨率/patch 计算、帧/历史如何拼、模态对齐。
- **精度**：bf16/fp16/fp32 关键层、`autocast`、量化（bitsandbytes/GPTQ/AWQ）、KV cache dtype、梯度检查点。
- **并行**：DDP/FSDP/TP/PP/EP、通信组、offload、compile；确认配置里的并行开关是否真的被消费。
- **训练/推理一致性**：同一输入的预处理、模板、归一化、tokenizer 路径是否一致；有没有专门的 consistency 测试。
- **性能量级**：参数量、单步 FLOPs、显存峰值、吞吐/延迟的来源；没有实测就写「未测」，不能拿估算当测量。

### 1.9 最小验证（安全前提下）

只做只读或最小验证，并在文档里记录命令、环境与结果：

```bash
# 解释器/依赖/导入
python3 -c "import sys; print(sys.version)"
python3 -c "import <package>; print(<package>.__file__)"

# 配置解析/模型构建（如果仓库已有轻量命令）
<config-resolve-cmd>
<model-build-cmd>

# 已有轻量测试/静态检查
<unit-test-cmd>
```

- 不默认加载大权重、不跑完整训练/评测、不启动长驻服务；需要时先问用户。
- 没有可执行验证时，至少做静态验证：配置键与类名对应、构造函数参数对齐、forward 调用点存在、shape 推导自洽。
- 实际执行过的命令写进 §12；失败也要如实写失败现象，不要只写「测试通过」。

### 1.10 写文档并校验

```bash
mkdir -p <repo>/docs
cp <skills>/model-architecture-analysis/templates/model-architecture.md \
  <repo>/docs/model-architecture-<YYYY-MM-DD>.md
# 按模板填写后：
python3 <skills>/model-architecture-analysis/scripts/check_model_architecture_doc.py \
  <repo>/docs/model-architecture-<YYYY-MM-DD>.md
```

- 文件名中的日期取**首次生成日期**；已有同主题文档时在原文件上更新，不因日期变化另建副本，只刷新元信息与更新记录。
- 按模板 §1–§12 填写；不适用章节保留标题并写「不适用：<原因>」。
- 文档状态在内容填完且机械校验通过后再改成 `complete`。
- 若宿主有文档索引（如 `docs/README*`），把新文档加进去并检查相对链接；不要另建总索引。

## 2. 一条合格的前向链长什么样

合格的前向链必须同时具备以下证据：

| 要素 | 必须写清 | 证据形式 |
| --- | --- | --- |
| 入口 | 谁触发、在哪个函数/方法、由哪个配置决定 | `path:line` + 调用点 |
| 构造 | 模型类怎么被实例化、参数从哪来 | 配置键 + 构造函数 |
| 输入契约 | 输入名称、shape、dtype、语义、mask/position/labels | 表格或注释 |
| 调用顺序 | 组件调用顺序、条件分支、循环次数 | 编号步骤 + 调用链 |
| 形状变化 | 至少关键节点的张量形状/dtype 变化 | `[B, T, D]` 形式 |
| 输出 | 最终输出、loss、cache 或 action；谁消费 | 返回键 + 下游 |
| 副作用 | 写缓存、更新状态、记录指标、修改输入 | 代码证据 |
| 边界 | 错误/空输入/长度超限/分支失败 | 代码分支 + 说明 |

**证据分级写法**（正文照此标注）：

- **事实**：源码/配置/执行结果直接支持；写 `path:line` 或命令。
- **推断**：由代码结构合理推出但未运行验证；写「推断：…，依据 …」。
- **未知**：代码里没找到或依赖外部运行时；写「未知/未验证，需确认 …」。

## 3. 按模型形态补检查项

不同模型不要套同一张表。先判定形态，再补查：

| 模型形态 | 必查项（除通用前向链外） |
| --- | --- |
| Decoder-only LM / VLM | tokenizer 与 special tokens、embedding、视觉编码器/投影、位置编码、causal mask、KV cache、采样参数、stop tokens、图像 token 数 |
| Encoder-decoder | encoder/decoder 各自 mask、cross-attention、encoder 输出如何进 decoder、cache 结构、beam search |
| Diffusion / Flow / Rectified Flow | 噪声/时间步采样、condition 注入、去噪/积分循环、步数、CFG、scheduler、最终解码 |
| VLA / 机器人策略 | 多视角/状态/语言编码、动作 chunk、动作 tokenizer 或连续头、归一化/反归一化、闭环重规划、频率与延迟 |
| MoE | router 结构、top-k、容量/丢弃、aux loss、专家并行/通信、是否有 shared expert |
| RNN / SSM / 线性注意力 | 递推/分块扫描实现、状态形状、cache 生命周期、kernel 是否替换了参考实现 |
| 量化 / 推理引擎 | 权重与激活 dtype、量化/反量化点、KV cache 精度、算子替换、图优化/compile |
| 多模态 / 多任务 | 模态拼接顺序、各模态 mask、任务头路由、共享 trunk 与独立头、缺失模态分支 |

## 4. 常见踩坑

| 现象 | 原因与处理 |
| --- | --- |
| 文档像目录树/类表 | 只罗列文件，没有按调用顺序追 forward。补 §2 的入口→组件→输出链 |
| 把 import 当调用 | 文件 import 了某模块，不代表运行时一定走到。用 `grep` 找调用点，确认配置分支 |
| 只看训练 `forward` | 漏掉 `generate` / 去噪循环 / KV cache / 后处理。推理路径单独追，写训练/推理差异表 |
| 把类名当结构 | `ActionHead` 可能只是配置类或未启用的分支。以实例化与调用证据为准 |
| 猜张量形状 | 没写 batch/序列/头数/时间维约定，读者无法核对。用表格列出关键节点 |
| 忽略 mask/position/labels | 90% 的「看起来一样但结果不同」来自 mask、位置编码、special token、label mask |
| 忽略动态分发 | 配置 `_target_`/注册表/工厂可能选中另一个类。写出实际配置值和分支 |
| 混淆多个 checkpoint/配置 | 同一模型不同尺寸/精度/层数被混在一张表。每个数字带配置来源；不同设置分开写 |
| 把估算当实测 | 参数量、FLOPs、显存、延迟要分「代码/config 推导」「实测」；没测就标未测 |
| 扫描范围太大 | 把 `.venv`、`node_modules`、vendor、历史实验都算进来，噪声淹没主模型。扫描器默认排除缓存/依赖；先定范围 |
| 只读文档不读代码 | README 可能过期。以代码/配置为准，把偏差写进第 11 节 |
| 未验证写成已验证 | 只做了静态阅读就写「跑通」。验证状态必须精确到命令与环境 |
| 输出第二份同主题文档 | 先查 `docs/`；已有就更新，不造重复真源 |

## 5. 固定输出与交付

### 5.1 文档模板（12 节）

复制并填写：

```bash
mkdir -p <repo>/docs
cp <skills>/model-architecture-analysis/templates/model-architecture.md \
  <repo>/docs/model-architecture-<YYYY-MM-DD>.md
```

| 节 | 写什么 | 硬要求 |
| --- | --- | --- |
| 1. 30 秒概览 | 一句话结构 + 只记三件事 + 主链路图 + 按目标导航 | 独立可读；图能落到真实模块 |
| 2. 模型定位与边界 | 解决什么问题、模型形态、负责/不负责、关键术语 | 先问题后架构 |
| 3. 入口与配置：模型如何被创建 | 创建链、配置来源、关键字段、权重加载 | 说清实际生效的构造分支 |
| 4. 组件地图与职责 | 组件图 + 角色表 + 权重归属/共享 + 扩展点 | 3–8 个核心组件，不按文件夹复述 |
| 5. 张量与数据契约 | 外部输入、内部关键 shape、mask/position/labels、输出 | 维度与语义齐全；关键数字带来源 |
| 6. 训练前向路径 | 从 batch 到 loss 的调用顺序、loss 组成、哪些只在训练用 | 不适用时写原因与依据 |
| 7. 推理与解码路径 | prefill、decode/去噪循环、cache、采样、停止、后处理 | 至少覆盖一条端到端推理路径 |
| 8. 关键机制与实现细节 | attention、位置编码、MoE、归一化、量化、自定义算子 | 只写影响理解的机制，附代码位置 |
| 9. 输入输出与后处理 | 原始输入校验、预处理、输出格式、服务/客户端协议 | 把「模型输出」与「用户看到的输出」分开 |
| 10. 性能、显存与并行 | 参数量、显存、吞吐/延迟、并行与编译 | 区分推导值与实测值；未测写未测 |
| 11. 已知风险与未验证 | 代码/文档偏差、死配置、隐藏分支、待确认问题 | 不隐藏不确定性 |
| 12. 证据与阅读路线 | 关键文件、执行命令、推荐阅读顺序、更新记录 | 关键事实可追溯；最少 3 个源码/配置引用 |

### 5.2 对话交付

最终回复用几句话交代：

1. 文档路径与本次覆盖范围；
2. 模型的 30 秒版本（是什么、核心组件、主 forward/推理链）；
3. 已核实内容与未验证项；
4. 推荐阅读顺序；
5. 2–3 个可选的深入方向（某组件、某条推理分支、训练/推理一致性、并行/性能）。

不能只回「已生成文档」；至少让用户不打开文件也能建立全貌。

## 6. 项目约定（用 `<占位符>` 填；通用流程在 §0–§5）

| 项 | 填什么 |
| --- | --- |
| 模型入口 | `<model-entry>`（训练/推理/服务如何创建模型） |
| 模型配置 | `<model-config>`（配置目录、task 配置、默认值、checkpoint 内配置的优先级） |
| 数据/预处理入口 | `<data-entry>`（dataset / processor / tokenizer / transform） |
| 推理/服务入口 | `<infer-entry>`（serve / generate / eval 脚本） |
| 权重与 checkpoint | `<checkpoint-dir>`、`<checkpoint-sidecars>` |
| 关键验证命令 | `<verify-cmd>`（配置解析 / 轻量单测 / 冒烟） |
| 本仓库特殊机制 | `<special-mechanism>`（如多帧记忆、动作双头、自定义 KV cache） |
| 输出文档 | `<repo>/docs/model-architecture-<YYYY-MM-DD>.md`（遵循宿主目录约定时可加子目录） |

填完删掉本模板说明，把 `<...>` 换成真实取值；只写「入口、配置、命令、路径」这类项目事实，不要把项目特有的架构结论写进 §0–§5。
