---
name: train-perf-tuning
description: 训练吞吐优化方法论：建立可信基线 → 分诊「算力受限还是等待受限」→ L0–L7 分层归因（含 FlashAttention / CUDA 算子 / 开源加速方案）→ 消变量实验 → 逐项修复与数值把关 → 配置落盘 → 出优化报告和负结果地图。当用户说「训练太慢」「GPU 利用率低」「MFU 上不去」「优化训练速度」「步时抖动」「samples/s 上不去」「显存不够想加 batch」「FlashAttention 没生效」「attention 慢」「算子优化」「开源加速方案」「torch.compile 没效果」「CUDA Graphs」「写优化报告」时使用。
---

# train-perf-tuning：把「训练太慢」拆成可验证的账（归因驱动 · 可复现 · 出报告）

> **前置（先做，不可跳）**：若还没过 `<skills>/train-infra/SKILL.md`（YAML 参数入口与权重加载、bash 启动器、
> 存储合规、训练终报与开环测试），先完成训练 infra 再做吞吐优化；存储规范先走 `<skills>/storage-planning/`。
> 本 skill 讲**方法论与实验设计**：怎么建基线、怎么分诊、怎么设计消变量实验、修完怎么把关、怎么出报告。
> **观测工具与读数判据**（四种利用率、trace 口径、kernel 名解码、三层归因）见
> `<skills>/gpu-profiling/SKILL.md`，两边不重复。
> 配套脚本：`steady_throughput.py`（从日志算稳态毫秒与 samples/s）、`batch_sweep.sh`（扫 batch 短程）。
> 开源方案选型与踩坑速查：`open-source-accelerators.md`（SDPA/FlashAttention/xFormers/FlexAttention、Liger/Unsloth/TE、torch.compile/CUDA Graphs、checkpointing/ZeRO）。
> 下文 `<skills>` 是本集合位置，`<train-cmd>` 是训练启动命令，`<PERF_*>` 是探针/开关环境变量。
> **文中数字来自真实案例，只提供量级感；换硬件 / 换框架栈必须重测。**

## 0. 铁律（违反任一条，后面的活大概率白干）

1. **一次只改一个变量**：每改一项立刻复测**同一组 batch**，只记总账等于放弃归因。
2. **每个「瓶颈」至少两条独立证据**：反例——某轮「通信占 48%」是剖面器 `sync` 造的假象
   （独立带宽基准 2 GB allreduce 10.3 ms / 340 GB/s），差点白调 NCCL。**不要用一个工具的输出给另一个工具的疑问下结论。**
3. **稳态数字用零扰动计时，剖面器只用于解剖**：剖面器本身带来 **~+20%** 开销，窗口内 `sync` 还会打断 overlap、凭空造瓶颈。
4. **低风险优先于高风险**：配置修正 / 缓存 / 消除隐藏同步 / 启用现成快路径（FlashAttention、编译融合） < 改训练语义（batch、采样组数、精度） < 自定义 CUDA/Triton 算子。
5. **每改必测、每测必记账**：单项 probe 一次，叠加后再测一次，报告里两列都写（单项收益 vs 组合收益）。
6. **负结果写成坑地图**：写清「哪一层坑、为什么不行、下次从哪继续」；只写「试过不行」等于没写。

**三件套产出（缺一不算完成）**：

| 产出 | 内容 |
|---|---|
| 优化报告 | 口径、三条独立证据、逐项账、文末最佳配置、负结果（固定模板见 §8 / `<report-template>`）|
| 可复制最终配方 | 配置键 + 启动命令 + 开关清单，**零环境变量即可复现** |
| 负结果地图 | 试过什么、现象、为什么不行、下次从哪开工 |

时间预算（单机/单节点、探针齐备）：分诊 0.5 h → 归因 2~4 h → 修复与验证 4~8 h → 报告 1 h。

## 1. 六个探针（缺哪个就先补，都是几十行的事）

| 探针 | 作用 | 最小实现要点 |
|---|---|---|
| ① `<PERF_PROFILE>` 剖面器 | 抓 trace：kernel 时间线、分段耗时、可选调用栈 | 挑稳态窗口（如第 20~28 步）；`with_stack`/`record_shapes` 开销大，按需开 |
| ② `<PERF_EVT>` 零扰动区间计时 | 稳态归因主力：`gpu_total/fwd/bwd/opt/cpu_total/submit_gap` | 在 stream 上打 CUDA event 对，**窗口内绝不 sync**，每 10 步统一同步取一次均值 |
| ③ `<PERF_FIXED_BATCH>` 固定 batch | 一步区分「数据病」与「模型病」 | 让 dataloader 反复返回同一批（或同形状随机张量），绕开所有取数 |
| ④ `<PERF_GC_FREEZE>` GC 冻结 | 消除与数据无关的周期性长尾 | warmup 后 `gc.collect(); gc.freeze()`；留 `=0` 开关便于排查 |
| ⑤ `<PERF_COMPILE>` 编译开关 | 消 Python 派发税 | 逐层/逐块 `torch.compile(module, dynamic=False)`，**分模块独立开关，默认关** |
| ⑥ 稳态日志 | 所有结论的最终裁判 | 每步一行结构化的 `data` / `model` 分段耗时（格式见 §10 的 `<log-format>`），解析见 `steady_throughput.py` |

> 优先级：①②④ 便宜且立刻能上；③⑤ 要改一点代码；**⑥ 必须最先有**，否则后面全是猜。

## 2. Step 0 · 建立可信基线（0.5 h，决定后面所有结论的置信度）

| 项 | 规定动作 | 为什么 |
|---|---|---|
| 稳态取法 | 只取 `Step >= 5`（有编译/autotune 的取 `>= 6`）| 前几步含权重加载、autotune、inductor 编译（冷启可达 231 s），会永久污染均值 |
| 吞吐公式 | `samples/s = 有效batch / (timing/model + timing/data)`；梯度累积按「一个优化步多少样本」算 | 进度条的累计 `it/s` 是从第 1 步起的累计平均，短跑偏差可达数倍 |
| 噪声与下限 | 每配置跑 12~20 步，噪声约 **±3%**；**batch=1 的 samples/s 没有参考价值**（固定开销占 95%）| 防止把噪声当收益、用小 batch 得出「优化无效」的错结论 |

```bash
# 稳态毫秒 + samples/s（自动跳过前 K 步，支持梯度累积）
python3 <skills>/train-perf-tuning/steady_throughput.py <run>.log --batch <全局batch> --skip 5
# batch 扫描：后台采显存、OOM 自动停、输出 summary 表
TRAIN_CMD='<train-cmd> --batch {batch} --max-steps {max_steps}' \
  bash <skills>/train-perf-tuning/batch_sweep.sh --batches "8 16 32 48" --max-steps 20
```

**两点法定量固定开销（最先做的一次测量）**：扫两个 batch（避开显存墙），联立 `每步墙钟 = F + c × bs`：

| 场景（量级参考） | c | F | 解读 |
|---|---|---|---|
| 单卡 24 GB 消费卡慢路径 | 12.4 ms/样本 | **612 ms**（bs16 时 75%）| 加样本几乎不要钱，但每步先交 612 ms 税 → 典型 host-bound |
| 8 卡 A100 级修完 fp32 后 | 51.6 ms/样本 | **0.54 s**（bs16 时 39%）| 大头是 eager Python 执行本身 |

> **判据**：`F / 步时 > 30%` → 先摊薄固定开销（融合路径 / 编译 / 累积 / 加 batch）；`c` 占主导 → 才优化算子本身（精度、FlashAttention/融合算子，见 §4.1）。
> **反直觉**：显存贴着上限跑最差。某案例 bs18 只比 bs16 多 2 个样本，步时 811 → 1111 ms（吞吐 **-18%**），
> 因为分配器开始反复整理碎片。**留 2~3 GB 余量比多塞 2 个样本划算。**

## 3. Step 1 · 分诊：算力受限还是等待受限？（1 h）

先回答「GPU 是真在算，还是在等」。三件工具至少用两件交叉：`nvidia-smi`（util + 功率）、`<PERF_EVT>` 计时、
trace 的 kernel 求和/并集（细节口径见 `<skills>/gpu-profiling/SKILL.md`）。

| 证据组合 | 结论 | 去哪层 |
|---|---|---|
| 功率低、util 低、`gpu_total == cpu_total`（精确相等）、`submit_gap` 小 | **CPU-bound（步内派发）** | L2 |
| `submit_gap` 大、周期性与 `timing/data` 尖刺对齐 | **数据供给不足** | L3 |
| util 高但 MFU 仍低、kernel 名带 `f32`/`sgemm` | **精度走慢挡** | L1 |
| util 高、功率接近 TDP、kernel 又大又长 | **真计算受限** | 减样本/降序列/换卡，或 L6 |
| 步时方差大、周期性长尾（固定 batch 后仍在） | **GC / 主机抢占 / 锁** | L2 的 GC 项 |
| 通信 kernel 时长与「等待」同形 | 先做独立带宽基准 | L4（多半是假象）|

```bash
# kernel 名分类（fp32 / TensorCore / attention / comm 各占多少）
python3 <skills>/gpu-profiling/kernel_classify.py <trace.json> --top 20
# 把「在等」拆成有药方的三段（窗口墙钟 / 忙时占比 / 求和并集 / gap 分桶）
python3 <skills>/gpu-profiling/trace_span.py <trace.json> --top-gaps 5
```

| gap 时长 | 某案例总量/步 | 对应什么 | 药方 |
|---|---|---|---|
| 0.1–1 ms × 海量 | ~590 ms | python 算子间衔接（一步上万 kernel，派发税）| 融合 / 编译 / CUDA Graphs / 大 batch 摊薄 |
| < 0.1 ms × 更海量 | ~250 ms | kernel launch 死区 | 同上，尤其 CUDA Graphs |
| 步间 140–230 ms 一大段 | ~180 ms | 取数 → CPU tokenize → H2D | 预处理搬 worker / 缓存 |

> **「idle 80%」没有药方；「590 + 250 + 180 ms」有。** 退出条件：能一句话说清「每步 ~Xms = 计算 A + 通信 B + CPU 节奏 C，主瓶颈是 C」，且有两个工具支持。

## 4. Step 2 · 分层归因：从上往下做减法（2~4 h）

**顺序就是优先级**：越靠上越便宜、越可能「删一行就好」、越不冒数值风险。

| 层 | 指纹 | 探针 | 典型修复 |
|---|---|---|---|
| **L0 配置语义** | 配置写了但没生效；fallback 值过大；序列按单视图算；重复采样组数过大 | 读配置处打 log；启动打印生效值 | 修正 key 路径/优先级；默认值改保守；序列长向上取整到 16 的倍数；小数据集采样组数设 1 |
| **L1 精度 dtype** | trace 里 fp32 GEMM 占大头（`*sgemm*`/`*_f32`/`*fmha*f32`）；cast 每步数千次 | kernel 分类（gpu-profiling skill）；`with_stack` 看 CPU 算子 | 内层 autocast 改匹配外层；权重直接 bf16 常驻（fp32 master 权重仍在，更新数学不变）|
| **L2 发射/派发** | 融合路径没启用；`loss.item()` 隐藏同步；逐条 python 循环；固定 batch 后仍抖动 | 启动 warning / 依赖 import / 真跑一次 kernel；event 计时；GC 统计 | 装对依赖版本并验证三件事；全程传 tensor、只在日志步转标量；advanced indexing 替代 slice 循环；`gc.freeze()` |
| **L3 数据供给** | `fwd/bwd` 倒挂；worker 多了抢 CPU；`/dev/shm` 仍停顿；周期性 10~30 s 停顿 | 固定 batch 隔离；积压算术；解码耗时 | 预处理搬 GPU/worker；帧级缓存（decode-once → memmap）；按线程总数算预算；共享缓存 `flock` |
| **L4 通信** | 通信「占比高」；求和 ≈ 并集（零重叠）| 独立带宽基准（多进程 + event）；`nvidia-smi topo -m` | 先证伪再动手；**bucket 调小常是负优化**（143 → 158 ms/步）；拓扑先查 |
| **L5 分布式策略** | 显存不缺却升档；单卡也跑 ZeRO | 通信量解析式（P = 参数量字节）| DDP 2P / ZeRO-1 **3P** / ZeRO-2 **2P**：**ZeRO-1 通信量比 ZeRO-2 大**，只是拿「梯度不分区」换显存 |
| **L6 编译/图** | 编译区之外还有大头；形状逐 batch 变 | 分层开编译、单模块对比 | 逐层 `torch.compile(dynamic=False)`；形状 pad 固定；dynamo guard 挡住就放弃该模块；launch 死区大时上 CUDA Graphs |
| **L7 算子/内核** | attention 走 math/逐样本循环；softmax+bmm 独立 kernel；热点 memory-bound / occupancy 低 | kernel 分类 + trace join；后端生效值；NCU（roofline/occupancy/stall） | 先启用现成快路径（FlashAttention/SDPA/varlen）→ 融合/编译 → 最后才评估 Triton/CUDA 自定义 kernel；见 §4.1 |

**每层最痛的一课（全部真实发生过；数字均为量级参考，换栈必须重测）**：

- **L0 静默 fallback**：配置写在 A 段、代码从 B 段读 → 读不到 → **静默用默认值 16**，等效 batch 翻 16 倍、全 fp32 白算，
  不报错、不警告。防身：读配置打 log、改配置看指标变没变、默认值保守。
- **L1 内层 autocast 覆盖外层**：外层 bf16 里套一层 `autocast(float32)`，整块退回慢挡；只删一行就是最大收益。
- **L2 隐藏同步**：`loss.item()` + `float(grad_norm)` 实测 ~30 ms + 12.5 ms/步，改法只在日志步转标量。
- **L2 逐条循环**：128 次 slice 赋值 50 ms → advanced indexing 0.05 ms；逐图 attention 循环（144 图/步占主线程 11.4%）
  改 varlen 内核后 **-40% 整体步时**；顺手查有没有硬编码 `attn_implementation` 把配置顶掉。
- **L2 GC**：`gc.collect(); gc.freeze()` 让 bs32 均值 1130 → 864 ms（**-24%**），波动带收紧；不禁用 GC、无泄漏风险。
- **L2 加 batch vs 累积**：能加 batch 就先加（固定开销大部分不随 batch 增长）；累积只在优化器固定开销占比高时有效
  （某案例优化器 122 ms/步，`accum=2` 只 **+5%**），两者叠加不会额外变快。
- **L4 小桶**：`reduce_bucket_size` 5e8 → 5e7，comm 143 → **158 ms/步**（小桶 = 更多次集合通信），回滚。
- **L6 编译三坑**：dynamo guard 逐 batch 检查形状 → 变长序列下整体墙钟反而 0.44 → 1.4 s；
  对语言模型子树做任何 compile 都会让多层 hidden_states 契约塌缩（需逐层 compile + forward hook 捕获输出）；
  AOT autograd 反向报 `Only Tensors of floating point ... can require gradients`，`suppress_errors=True` **兜不住**。
  某案例 backbone 编译只 -9%，但步时标准差 18 → 9 ms、离群尖刺消失——这是派发税被消掉的指纹，长训比短跑值。

### 4.1 L7 算子/内核优化（含 FlashAttention）：先吃现成，再写自己的

**准入门槛**：只在 host 不是大头（两点法的 `F` 小）、探针确认 device-bound（util 高 / 功率接近 TDP）、
且热点算子占墙钟 **≥ 15%~20%** 时才做（Amdahl 见 `gpu-profiling` §6）；host-bound 换 kernel 没用。
决策顺序：**启用现成融合/快路径（FlashAttention、编译融合）→ CUDA Graphs 消 launch 死区 → 才轮到自定义 kernel。**

**先查开源现成方案（按启用成本从低到高；详细入口/限制见 `open-source-accelerators.md`）**：
`SDPA`（torch 内置，锁后端）→ `FlashAttention`（FA2/3/4，变长 varlen）→ `xFormers` / `FlexAttention`（备选/特殊 mask）→
融合算子库（`Liger Kernel`、`Unsloth`）→ `Transformer Engine`（FP8/低精度融合层）→ `torch.compile` / CUDA Graphs（L6）。
**原则**：能用现成库或一行 patch 解决的，不自己写 CUDA；上游 benchmark 收益只当候选，必须按 §0/§6 同口径实测 + 对拍。

**FlashAttention / SDPA 清单**（先证伪「已经开了」，配置写了不等于真走）：

1. **确认生效后端而不是看配置**：`scaled_dot_product_attention` 会自动在 flash/mem_efficient/math 间选，
   不支持时**静默 fallback**。打印 torch 版本 + 后端开关；HF 模型打印最终 `attn_implementation` 生效值；
   A/B 时用 `sdpa_kernel([SDPBackend.FLASH_ATTENTION])` 锁死再测，并检查硬编码 `attn_implementation` 有没有顶掉配置。
2. **用 trace 验证 kernel 名**：`kernel_classify.py` 分类里 attention 应出现 `flash_fwd` / `fmha` / `flash_attn` 等融合 kernel；
   若只剩 `softmax` + `bmm`/`gemm` 或 `*_math`，就是没走 Flash（再按 `gpu-profiling` §6 做 aten→代码行 join）。
3. **静默 fallback 的常见原因**（逐条对，细节以当前版本官方支持矩阵为准）：dtype 是 fp32（至少需 fp16/bf16，fp8 仅部分版本/硬件）→ 先修 L1；
   `head_dim` / GPU 架构 / 库版本不支持或未安装编译；`attn_mask` 类型或 causal+bias 组合不支持；
   非连续内存 / stride 异常；变长序列逐样本循环而不是 varlen packed；dropout 参数在训练路径异常。运行时 warning 不要忽略。
4. **变长 / 多视角**：逐图循环改 batched varlen（`cu_seqlens`/packed）或按长度分桶，顺带消 padding 浪费与 O(N²) mask 构造；
   参考 §4 L2 案例（144 图/步逐图 attention → varlen 后整体 -40%）。
5. **数值验收**：FlashAttention 是 IO-aware 的 exact attention（非近似），但在线 softmax/融合累加有 bf16 级微差；
   要求无 NaN、loss 轨迹同形、eval 在噪声内，**不要求 bitwise 一致**。
6. **命令模板**：

   ```python
   import torch
   print(torch.__version__, torch.backends.cuda.flash_sdp_enabled(),
         torch.backends.cuda.mem_efficient_sdp_enabled(), torch.backends.cuda.math_sdp_enabled())
   from torch.nn.attention import SDPBackend, sdpa_kernel
   # with sdpa_kernel([SDPBackend.FLASH_ATTENTION]): ...  # 锁后端做 A/B
   ```

   ```bash
   ncu --set full -k <kernel-regex> --launch-count 1 <python-train-cmd>  # 算子级 roofline/occupancy/stall
   ```

   `nsys`/`ncu` 需要权限时先跑 `nvidia-smi` 与 trace 归因，别卡在工具上。

**自定义 CUDA/Triton kernel（最后手段）**：

- **先判 roofline**：热点算子 memory-bound（计算强度低于硬件拐点）优先融合 / 减少中间张量 / 向量化访存；
  compute-bound 才考虑 tile 优化、Tensor Core、更低精度。NCU 看 occupancy、内存吞吐、stall 原因。
- **高层工具优先**：`torch.compile(mode="max-autotune")`、Triton、CUTLASS / `torch.utils.cpp_extension`；
  能用 PyTorch 原语组合就不手写 CUDA。只有「热点占比大 + 现成库无解」才值得扛长期维护成本。
- **验收走 §6**：新旧路径逐张量/逐层对拍（max diff + 误差分布）、端到端 samples/s、峰值显存、长跑稳定；
  每个 kernel 留回退开关，并进负结果地图。

## 5. Step 3 · 消变量实验设计（和 Step 2 并行做）

| 设计 | 做法 | 用途 |
|---|---|---|
| **固定 batch 隔离器** | `<PERF_FIXED_BATCH>=1` 跑一遍：数据停顿消失 → 数据病；model 段仍抖 → 模型病 | 一步分清谁背锅 |
| **证伪实验（半小时买确定性）** | 先写「如果是 X，那么做 Y 后应看到 Z」，做完只看 Z | 某案例把数据搬 `/dev/shm` 只省 25%，当场证伪 I/O 假设 |
| **积压算术** | `初始积压 ≈ prefetch × workers × 样本/批 × 单样本预处理耗时`，与「第几步开始停顿」对账 | 周期停顿 5 分钟定性：`8×8×160×60ms ≈ 77 s`，实测第 40 步欠 17–21 s → 对得上 |
| **对拍保险丝** | 新快路径与旧慢路径逐 token / 逐层输出比对，不一致自动永久回退 | 让「性能改动不改变数值」自证 |
| **canary 探针** | 先跑 5 步验证挂载/驱动/依赖/权限，再上正式任务 | 把链路问题和业务问题解耦 |

**单变量叠加记账**：每项单独 probe 一次、叠加后再测一次；报告里「单项收益」「累计效果」两列都写。

## 6. Step 4/5 · 修复纪律 + 数值把关

1. **一次只改一层**（L0 → L7），改完立刻回 Step 0 复测同一组 batch，数字填进记录表。
2. 每项修复必须能**独立验证**：能对拍的对拍、能自校准的自校准。
3. 失败立刻回滚 + 留档：commit 写清「改了什么、测出什么、为什么不行、下次从哪继续」。
4. 别忘删旧的错误覆盖：硬编码的 `attn_implementation` 之类会静默顶掉配置。

| 层级 | 检查 | 通过标准 |
|---|---|---|
| 快跑 | 12~30 步冒烟 | 无 NaN，loss 下降轨迹与基线同形 |
| 精度 | 在线 `eval/mse` 与修复前对比 | 差异在噪声级（某案例 0.0115 vs 0.0121，属噪声）|
| 等价性 | token 级 / 逐层 hidden_states 对拍 | 完全一致，或差异可解释为 bf16 融合级微差 |
| 数据 | 固定 batch 稳态 + `grad_norm` 分布 | 无异常尖刺、无占位垃圾样本 |
| 长跑 | 前 1~2k 步曲线 | 吞吐稳定、无周期性停顿、ckpt 正常落盘 |

**分级原则**：`数值不变`的改动（缓存、消除 sync、编译）只需等价性对拍；
FlashAttention 等融合算子属「语义等价、bf16 级微差」，走等价性对拍 + eval 噪声内；
`数值会变`的改动（精度、batch、采样组数）必须附精度对照 **+ 训练语义确认**：全局 batch 变化是否被接受、
LR 是否按 global batch 线性缩放、每步覆盖比例是否安全（案例：全局 1024 / 14 万帧 = 0.7%/步）。
**提速把模型训废 = 没有优化**；bf16 的数更低不代表更好，单点比不可靠，要看曲线。

## 7. Step 6 · 配置落盘（让优化自动生效）

- **正式参数全部进配置真源**：`per_device_batch_size`、`pad_seq_len`、`compile`、`gc_freeze`、`cache`、`attn_implementation`……
- **环境变量只做调试期强制开关**（优先级高于配置，便于 A/B 与回滚）：`<PERF_PROFILE>` / `<PERF_EVT>` /
  `<PERF_FIXED_BATCH>` / `<PERF_COMPILE>` / `<PERF_GC_FREEZE>` / `<PERF_CACHE>`。
- **目标：生产任务零环境变量即吃到全部调优**；需要 export 一串 env 才复现的优化，等于没落地。
- 快路径（FlashAttention / SDPA 等）启动时打印**实际生效后端**并 warn fallback，别只打印配置字符串。
- 缓存类开关要**可观测**：日志打 `hit_rate`，否则无法判断「没生效」还是「没命中」。
- 缓存值必须来自真实管线，不要离线重建（归一化链任何不一致都是静默错误）。

## 8. Step 7 · 优化报告（1 h）

报告的唯一目的：**别人能用你的数字复现结论，并且不重踩你的坑**。固定模板见 `<report-template>`：
强制按「1 摘要 → 2 元信息 → 3 背景与目标 → 4 方法与过程 → 5 结果 → 6 结论 → 7 问题、风险与未覆盖项 →
8 后续工作 → 9 附录 → **10 最佳配置（Best Configuration）**」组织，**最佳配置必须在文末**；
详细归档规范（目录/命名/front matter/索引）见 `<skills>/report-spec/`。

**模板硬要求**：
- 第 10 节「最佳配置」必须给出：配置键表（值 + 位置 + 理由 + 回退值）、可复制启动命令、开关/环境变量清单、
  稳态吞吐/每步耗时/峰值显存、数值验收结论、依赖/硬件要求、回退触发条件与复现验证清单。
- 只写已实测验证的配置；未验证或已回滚的方案放进 §7.1 负结果，不得写进「最佳配置」。
- 不适用的小节保留标题并写「不适用：原因」，不要删标题。

**质量三条自检**：① 任一数字能否指到来源 run，指不到就删；② 任一「优化有效」是否有独立证据 + 一次单独 probe；
③ 负结果是否写到「下次从哪继续」这一层。

## 9. 一页速查 + 常见反模式

| 症状 | 先查 | 大概率修法 |
|---|---|---|
| SM util < 40%、功率低 | `<PERF_EVT>` 看 `gpu_total == cpu_total` | L2：融合路径 / 消除 sync / 编译 / 大 batch |
| fwd 比 bwd 还慢（倒挂）| 前向括号里混了什么 CPU 活 | 预处理搬出主进程 |
| 周期性 10~30 s 停顿 | 积压算术 + 固定 batch | worker 配比 / 帧级缓存 / flock |
| 步时抖但数据相同 | GC 统计、主机抢占 | `gc.collect() + gc.freeze()` |
| kernel 名带 `sgemm`/`f32` | dtype 源头 | L1 精度修复 |
| attention 慢、trace 只有 `softmax`+`bmm` | 实际生效后端 / 是否静默 fallback | L7：启用 FlashAttention / SDPA / varlen（§4.1） |
| 想找现成加速方案、不想手写 kernel | 当前瓶颈层 + 支持矩阵 | 查 `open-source-accelerators.md`：先一行 patch/开关，再考虑自研 |
| 热点算子重但 MFU 低 | roofline / NCU 看 memory-bound 还是 occupancy 低 | L7：融合、减少中间张量，或自定义 kernel |
| 每步上万 kernel、elementwise 占 60% | 融合路径是否真可用 | 装对依赖版本，验证三件事 |
| 通信「占比高」 | 独立带宽基准 | 多半是剖面器假象 |
| 显存贴边、加 batch 反而更慢 | 分配器碎片 | 退 2~3 GB，别贪 2 个样本 |
| 编译后整体更慢 | dynamo guard / 形状变化 | 固定形状，或放弃该模块编译 |
| 改了配置没效果 | 读取路径 / 硬编码覆盖 | 打 log 确认生效值 |

| 反模式 | 后果 | 正确姿势 |
|---|---|---|
| 看进度条累计 `it/s` 下结论 | 累计平均掩盖稳态，短跑偏差数倍 | 用稳态分段计时自己算 |
| 开剖面器测吞吐 | 步时 +20%，sync 还制造假瓶颈 | 吞吐用无剖面器的 run |
| 一次性全开优化 | 归因失效，不知哪刀有用 | 单变量叠加，单项+组合都记 |
| 照搬别人机器的结论 | 换个栈直接崩 | 换机器/换 torch 必须重测 |
| 依赖「能 import」就算完 | 首次前向才炸（triton 编译）| 真跑一次 kernel |
| 配置写了 `flash_attention_2` 就当已开 | 不支持时静默 fallback，白测一轮 | trace 里确认出现 `flash_fwd`/`fmha` 等融合 kernel |
| 显存塞满换吞吐 | 分配器碎片，吞吐反降 18% | 留 2~3 GB |
| 优化不留回滚开关 | 出问题只能 revert | 所有优化配开关 |
| 只看吞吐不看 loss | 提速把模型训废 | 每项改动附精度对照 |

## 10. 项目约定（用 `<占位符>` 填）

> 通用方法在 §0–§9，这里只写本仓库的命令、日志、变量名、目录。换仓库只改本节。

| 项 | 本仓库取值 |
|---|---|
| 训练启动命令 | `<train-cmd>`（例：`bash <repo>/scripts/train.sh <config> <commit>`）|
| 日志行格式 | `<log-format>`（默认匹配 `Step N ... timing/data=... timing/model=...`）|
| 探针环境变量 | `<PERF_PROFILE>` / `<PERF_EVT>` / `<PERF_FIXED_BATCH>` / `<PERF_GC_FREEZE>` / `<PERF_COMPILE>` |
| 配置真源 | `<config-file>`（哪些键进配置、哪些只做调试开关）|
| 报告落盘 | `<report-dir>`（命名与索引见 `report-spec`）|
| 报告模板 | `<report-template>`（本仓库：`docs/perf/training-optimization-report-template_2026-12-15.md`）|
| 卡型 / 数据根 | `<gpu-model>` / `<data-root>`（记忆化与缓存路径）|

填完删掉本模板说明，把 `<...>` 换成真实取值；**不要把项目名、绝对路径写进 §0–§9**。
