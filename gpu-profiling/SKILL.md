---
name: gpu-profiling
description: 训练性能观测与读数判据：分清 SM util/功率/MFU/occupancy 四种利用率，算对 samples/s 与 steps/s，从 Chrome trace 里只统计 kernel 事件并区分求和与并集，解码 kernel 名字判断精度挡位，再用 kernel→aten→代码三层归因定位到具体行。当用户说「GPU 利用率低」「MFU 上不去」「看 trace」「kernel 时间花在哪」「谁在等谁」「性能分析」「profiler 怎么开」「占用率低」时使用。
---

# gpu-profiling：从「GPU 到底忙不忙」读到「该改哪一行」

> 本 skill 只管**观测工具与读数判据**；怎么设计实验、怎么修、怎么出报告见
> `<skills>/train-perf-tuning/SKILL.md`，两边不重复。
> 配套：`kernel_classify.py`（按 kernel 名归类 GPU 时间）、`trace_span.py`（墙钟/忙时/求和并集/gap 分桶）。
> 下文 `<skills>` 是本集合位置，`<trace.json>` 是 Chrome trace。
> **数字来自真实案例，只提供量级感；换硬件 / 换栈必须重测。**

## 0. 铁律 / 核心判据：六个问题 → 六种工具

**先测量后动手；拿错工具比不测更糟。** 最常见的错就是拿错工具回答错的问题：

| # | 先问什么 | 看什么 | 用什么 |
|---|---|---|---|
| 1 | GPU 到底有没有在干活？ | GPU-Util、功率 | `nvidia-smi -l 1` 采样 |
| 2 | 忙的时候在算什么？ | kernel 名 + 耗时占比 | trace + `kernel_classify.py` |
| 3 | 这些 kernel 是谁发的？ | `External id` → aten 算子 | trace join（§6）|
| 4 | 哪一行代码？ | 调用栈 / 前缀 grep | `with_stack` / `py-spy` / grep |
| 5 | 优化它最多能快多少？ | 可优化部分占墙钟比例 / 固定开销占比 | Amdahl（§6）+ 两点法（见 train-perf-tuning）|
| 6 | 修完真的有用吗？ | kernel 归零 + 精度 + 端到端 | 再 profile 一次（§6）|

**顺序不能反**：第 1 问决定走哪条路——
`util 高 + 功率高 → device-bound（换精度/融合/删冗余计算）`；
`util 低 + 功率低 → host-bound（减少派发、减少等待、摊薄固定开销）`。

## 1. 概念底座（够用就行）

**host = CPU + 内存侧（发号施令）；device = GPU + 显存侧（干活），GPU 自己不会启动任何东西。**
两侧异步、靠命令队列解耦，于是只有两种病：**队列空（host 太慢）** 与 **队列满（device 太慢）**。
同一份代码改个 batch 就可能从一种变成另一种。

```
CPU  ─┬─ aten::mm ─┬─ aten::to ─┬─ ...   微秒级小方块，末端 cudaLaunchKernel
──────┼──────────────────────────────────────────────────────────────
GPU  ─┬──── ██████ ─────── ████ ─────   毫秒级大块，空白 = 在等
```

- **kernel**：GPU 最小执行单位，也是 profiler 能观测的最细粒度；一步训练约发射**上万个** kernel（慢路径 4~5 万，量级参考）。
- **SM / warp**：SM 是 GPU 里的「工位」；warp 把 32 个线程绑一起调度，取指译码只做一次、被 32 份摊薄。
- **occupancy** = `实际驻留 warp / 每 SM warp 上限`；占用率低 = 班组太少、延迟藏不住。

### 1.1 四种「利用率」，千万别混用

| 指标 | 严格含义（分母） | 常见误读 |
|---|---|---|
| **SM util / GPU-Util** | 采样周期里「有 kernel 在跑」的时间占比 | 当成「算力用了几成」：只跑 1 个线程的 kernel 也能刷 100% |
| **功率占比** | `power.draw / TDP` | 只看 util 不看功率，分不清「活重」与「活轻」 |
| **MFU** | 有效算力 / 硬件峰值（约 `6·N·D / (t·峰值)`）| 拿 kernel 占比或 util 冒充 MFU |
| **occupancy** | 实际驻留 warp / 每 SM warp 上限 | 和 util 混用；占用率低说的是「藏不住延迟」，不是「没活」 |

判据（util + 功率一起看；功率是「干得多卖力」的诚实指标）：

| util | 功率 | 判断 | 药方 |
|---|---|---|---|
| ≈99% | 接近 TDP | **计算受限，真打满** | 换精度（bf16/Tensor Core）、融合、删冗余 |
| ≈97% | 远低于 TDP（如 150/400W）| **有活但活很轻**（小 kernel 风暴）| 减少 kernel 数：编译 / CUDA Graphs / 加大 batch（都要实测）|
| ≈21% | 很低（如 119/400W）| **等待受限，真没活** | 预处理搬 worker / 加大 batch / 消除同步 |
| ≈55% | 中间 | 混合受限 | 拆 gap 直方图定位 |

> 互证：某案例 trace 并集 `0.27s/1.37s = 20%`、`nvidia-smi` 均值 `21%`，两条独立证据对上才下结论；
> 差很多先查口径（是否混入 cpu_op、窗口是不是同一个）。

## 2. 吞吐口径（算错这个，后面全错）

```
global_batch = per_device_bs × 卡数 × grad_accum
samples/s    = global_batch / 每步墙钟
steps/s      = 1 / 每步墙钟
```

- **batch 放大：steps/s 掉、samples/s 涨**。bs16（8 卡，全局 128）1.37s → 93.4；bs128（全局 1024）7.15s → 143.1（量级参考）。一步的活变重了，不是机器变慢。
- **多卡时间不乘卡数**：4 卡 × bs8 = 全局 32，0.60s/步 → 1.67 steps/s、53.3 samples/s。常见错算：忘乘卡数、把时间乘卡数、忽略通信。
- **梯度累积只改 steps/s**：`accum=4` 时 samples/s 基本不变、steps/s 掉到 1/4。**steps/s 不写全局 batch 就没有意义。**

### 2.1 固定步数 vs 固定数据量（最重要的结论）

| batch | 吞吐 | 跑满 20k 步 | 吃满 2.56M 样本 |
|---|---|---|---|
| 16 | 93.5 | **7.6 h** | **7.6 h** |
| 128 | 143.1 | **39.7 h** | **5.0 h** |

同一组数字换个目标结论就反了（量级参考）。先固定「比步数还是比数据量」，并确认 LR 已按 global batch 缩放。
**别和评测混**：仿真环境的 `steps/s` 是「仿真器推进一步」，不是「优化器更新一次」。

## 3. trace 判读

`cat`：`kernel`=GPU 执行、`cpu_op`=CPU 算子、`cuda_runtime`=API 调用、`user_annotation`=自打标记；
`ts`/`dur` 单位微秒，`tid` 是 stream 号（不同 stream 会重叠）。
**只统计 `cat == "kernel"`**：`cpu_op` 也有 `dur`，混进来会让占比静默算歪——一份 trace 里
`aten::mm`（cpu_op，5000µs）+ `sgemm`（kernel，3000µs），误算后 sgemm 占比从 **96.8% 掉到 37%**。

### 3.1 求和 vs 并集：两个分母，两个问题

| 算法 | 含义 | 回答 |
|---|---|---|
| **求和** `Σdur` | 各类运算吃了多少设备时间 | 构成分析（占比表）|
| **并集** 区间合并 | 墙钟里 GPU 有几成在干活 | 忙碌度分析（busy%）|

并发时求和会高估：`A[0,3000] B[2000,5000] C[6000,6500] D[6400,7000]` → 求和 7100、并集 6000，
重叠系数 **1.18×**。**这个高估不一定是坏事**——重叠说明通信藏在计算后面，正是想要的。

### 3.2 内置分析器的能力边界

内置报告常把「所有 GEMM 混一个桶」，判据是名字含 `gemm`/`cutlass`，于是 `fmha_cutlassF_f32`
这种 attention 会被算进 GEMM。**它能回答设计好的问题，不能拿来给别的工具的疑问下结论。**
同一个 trace 换个归类口径再算一遍，往往就看出「精度挡位错了」。

### 3.3 脚本用法

```bash
# 按 kernel 名归类 GPU 时间（只吃 cat=kernel；带 sum/union、top N、体检提示）
python3 <skills>/gpu-profiling/kernel_classify.py <trace.json> --top 20

# 窗口墙钟 / GPU 忙时占比 / 求和 / 并集 / gap 分桶（<0.1ms、0.1-1ms、>=1ms）
python3 <skills>/gpu-profiling/trace_span.py <trace.json> --top-gaps 5
```

两者失败都返回非 0（文件缺失、非法 JSON、没有 kernel 事件）。
判读：小 gap 占空隙大头 → 派发税；大 gap 占大头 → 数据供给 / 通信 / 锁；
忙时占比 < 40% → 先别优化 kernel。往哪层修看 `<skills>/train-perf-tuning/SKILL.md` 的分层表。

## 4. kernel 名字解码

```
ampere_sgemm_128x64_nn
  │      │      │     └─ nn: A、B 都不转置（噪音）
  │      │      └─ 128x64: 线程块 tile（噪音）
  │      └─ sgemm ← 关键：s = single = fp32，走普通 CUDA 核心
  └─ ampere: 为某一代架构编译（噪音）
```

| 片段 | 含义 | 挡位 |
|---|---|---|
| `sgemm` / `xmma_gemm_f32` | fp32 矩阵乘 | 慢挡（普通核心）|
| `hgemm` / `bf16gemm` | fp16 / bf16 矩阵乘 | 快挡（Tensor Core）|
| `s1688gemm` | TF32（1688 = m16n8k8）| 中挡 |
| `s16816gemm` | **fp16/bf16**（16816 = m16n8k16）| 快挡 |
| `fmha_*_f32` | 融合注意力，精度看后缀 | 慢挡 |
| `elementwise_kernel` / `reduce_kernel` | 逐元素 / 归约 | 几乎不吃算力 |
| `nccl...` | 多卡梯度同步 | 通信 |

**`16816` 是最强判据**：有那串数字 = Tensor Core，没数字 = 普通核心（数字是 MMA 指令形状）。
读法 `m16 × n8 × k16`，精度降一档 k 翻倍：`884`=fp64、`1688`=tf32、`16816`=fp16/bf16、`16832`=fp8。
**别把 `128x64` 当形状码**：带 `x`、前后有下划线的 tile 是噪音；连写的 `16816` 才是形状码。

**`s` 前缀陷阱**：`sgemm` 的 `s` 是 single precision（真话）；`s16816gemm` 的 `s` **不是**（历史包袱）。

```
ampere_bf16_s16816gemm_bf16bf16_bf16f32_128x128   ← 输入 bf16、累加 fp32、Tensor Core 快挡
```

**记法：`s` 后面紧跟数字，就当这个 `s` 不存在**；精度看 dtype 后缀（`bf16bf16`/`f16f16`/`f32f32`）。

**判读四步法（不要跳）**：① `fmha`/`flash`/`attention` → attention，看 f32/f16 后缀；② `nccl`/`allreduce` → 通信；
③ `elementwise`/`reduce`/`copy`/`cast` → 小算子（基本不吃算力，占比高就是派发税）；④ GEMM 家族 → 看 dtype 后缀 → 没后缀看形状码 → 都没有就是 fp32。
**attention 必须放第一问**：`fmha_cutlassF_f32` 也带 `cutlass`，先问 GEMM 就会误判。

## 5. host 侧：`with_stack` 与 cast 风暴

**为什么要看调用栈**：知道 `copy_` 有几千次没用，知道它来自哪个模块才有用。
`with_stack` 给每个事件带上 `aten::copy_ ← linear ← forward ← <module>` 的 Python 栈；
代价是抓栈 + 符号化开销大，**只在定位阶段开**。

**`to` / `_to_copy` / `copy_` 是嵌套，不是三类**：一次 `x.to(bf16)` 是
`aten::to → _to_copy → {empty_strided, copy_}`，三层都进 profiler 计数。
所以「4153 + 3283 + 2066 ≈ 9500 次」是重复计数；最接近「真转了几次」的是最内层 `copy_`（≈2066 次/步）。
**通用坑：嵌套调用计数不能相加。**

**cast 风暴**：权重 fp32、激活 bf16 时，每次矩阵乘都现场把权重转一遍，**转完不改原张量**，下一个 Linear 再转：

```
1. W(fp32) → bf16   一次 to → _to_copy → copy_
2. 做 bf16 矩阵乘    3. W 仍是 fp32 → 下个 Linear 再转一遍
```

数量级：层数 × 每层 Linear 数 × 重计算遍数 + autocast 边界转换 ≈ 一两千次/步。
每次在 GPU 上只值几微秒，但 CPU 要走完整 dispatcher——一个 64×64 的小转换就要 119µs CPU。
接到账上：某案例海量小 gap ≈590ms/步，其中 cast 相关 ≈230ms（**39%**），这段时间 GPU 一个 kernel 都没发。
修法（归因与验证见 `train-perf-tuning`）：**权重直接以 bf16 常驻**；bf16 训练器仍维护 fp32 master 权重，
更新数学不变，属于「数值基本不变」的一类改动。

## 6. 归因流程：kernel → aten 算子 → 代码行

| 层 | 例子 | 告诉你 | 不能告诉你 |
|---|---|---|---|
| ① kernel | `ampere_sgemm_128x64_nn` | 慢在哪种精度（事实）| 谁发的 |
| ② aten 算子 | `aten::mm` | 哪个 PyTorch 操作发的（语义）| 哪个模块 |
| ③ 代码 | `forward` 第 402 行 | 该改哪里（责任）| 改完有没有效 |

**① 层只能定罪，不能抓人。** 同名 kernel 到处都有（主干和动作头都发 `sgemm`），
按名字聚合只能得到「这类乘花了 800ms」，不知道谁花的。

**靠 `External id` 做 join**：每对 CPU 算子与它发射的 kernel 共享同一个 id。多对多是常态
（`aten::_softmax` 会发 max/sub/exp/sum/div 一串；编译后多个 op 又会融成一个 kernel）。

```python
kernels = {e["args"]["External id"]: e for e in ev if e["cat"] == "kernel"}
cpu_ops = {e["args"]["External id"]: e for e in ev if e["cat"] == "cpu_op"}
for k in kernels.values():
    op = cpu_ops.get(k["args"]["External id"])
    print(op["name"] if op else "?", "→", k["name"][:40], k["dur"] / 1e3, "ms")
```

**只做 top-N kernel 排名会系统性低估「由很多小 kernel 组成」的算子（softmax/norm 是重灾区），
必须先按算子聚合再排名。**

**从算子到代码行**：把 dtype 改掉的写法就那么几种——`autocast`、`float()` / `.to(torch.float32)`、
`torch_dtype`、`dtype=torch.float32`。**但看到 `dtype=float32` 不能直接改**，先看它包在哪个函数里：

```bash
grep -n -B3 -A8 -E "autocast|\.float\(\)|torch_dtype" <model-source>
```

同一份代码里三处 `autocast(float32)`，可能只有训练 `forward` 那处是 bug；推理路径保留 fp32 是**故意**的
（只跑 batch=1，精度比速度值钱）。`float()` 命中 0 次也正常——关键词是概率武器，不是穷举。
host 侧真凶还可以直接采样（采**训练子进程**，不是 launcher 父进程）：

```bash
py-spy dump --pid <训练子进程 pid> --nonblocking
```

**分母陷阱与 Amdahl**：「某类运算占 80%」先问分母是谁，`GPU 忙时 × 该类占忙时` 才是占墙钟的比例；另一个上限口径是两点法 `每步 = F + c×bs`（见 train-perf-tuning）。

```
T_该类   = T_墙钟 × U × R     U = GPU 忙时占比，R = 该类占 GPU 时间比例
最大提速 = 1 / (1 − U×R)
```

案例：`U=21%`、`R=83.7%` → 理论上限 **1.21×**（不是 5×）。**这就是「优化了 83.7% 却只快 1.2 倍」
的全部数学原因**：剩下 79% 是 GPU 在等，蛋糕本来就只有那么大。省 20% 时间 = 快 25%（`1/0.8`）。

**闭环最后一步：再 profile 一次**——① 目标类别（如 fp32 GEMM）占比降到 0；② 端到端每步墙钟 / samples/s 真涨；
③ loss 同轨迹、无 NaN、eval 在噪声内；④ 峰值显存仍留 2~3 GB 余量。
「改完就宣布胜利」是性能优化最经典的翻车方式。

## 7. 一页速查 + 常见坑

| 症状 | 先查 | 大概率结论 |
|---|---|---|
| `nvidia-smi` 100% 但很慢 | 功率、occupancy | 有活但很轻：小 kernel 风暴 / 单线程 kernel |
| util 低、功率低 | trace 并集忙时 + event 计时 | 等待受限，别优化 kernel |
| 某类运算「占 80%」 | 分母是墙钟还是忙时 | 没乘 U，会高估 4~5 倍 |
| 通信「占比高」 | 求和 vs 并集、独立带宽基准 | 多半是观察者效应造成的假象 |
| kernel 名带 `sgemm`/`f32` | dtype 源头（autocast/权重）| 跑错精度挡位 |
| kernel 数上万、elementwise 占 60% | 融合路径是否真可用 | 派发税，先修路径再谈编译 |
| 几百次小 gap，前后都是 elementwise | 调用栈 / `copy_` 计数 | Python 逐条循环或 cast 风暴 |
| `steps/s` 掉了就喊变慢 | 全局 batch | samples/s 可能反而涨了 |

工具侧的坑：

| 坑 | 正解 |
|---|---|
| 把 `cpu_op.dur` 与 `kernel.dur` 相加 | 量纲差几千倍，只统计 `cat=kernel` |
| `to`/`_to_copy`/`copy_` 计数相加 | 三层嵌套，取最内层 `copy_` |
| 求和当 GPU busy | 并发重叠，busy 要取并集 |
| 剖面器窗口里 `sync` | 打断 overlap，凭空造出通信瓶颈；稳态数字用零扰动计时 |
| 剖面器开销大于被测对象 | 关键数字必须用无剖面器的稳态日志交叉验证 |
| 单进程 `init_process_group` 测带宽 | world_size=1 是空操作，会测出荒谬带宽 |
| trace 文件几十 GB | 只抓稳态 8~10 步、按需开 `with_stack`；冒烟 trace 别下体检结论 |

## 8. 项目约定（用 `<占位符>` 填）

> 通用判据在 §0–§7，这里只写本仓库的开关、路径、正则。换仓库只改本节。

| 项 | 本仓库取值 |
|---|---|
| profiler 开关命令 | `<profile-cmd>`（例：`<PROFILE_ENV>=1 <SKIP_ENV>=20 <STEPS_ENV>=8 <train-cmd>`）|
| trace 输出位置 | `<run>/<trace.json>`，摘要 `<run>/<summary.json>` |
| 稳态日志格式 | `<log-line-format>`（默认匹配 `Step N ... timing/data=... timing/model=...`）|
| 日志解析正则 | `<regex>`（或 `steady_throughput.py --pattern`）|
| 内置分析器 | `<analyzer-command>`（它回答什么、不回答什么）|
| host 侧采样 | 训练子进程 pid 发现方式：`<pid-lookup>` |
| 卡型与 TDP | `<gpu-model>` / `<tdp>`（判功率占比用）|

填完删掉本模板说明，把 `<...>` 换成真实取值；**不要把项目名、绝对路径写进 §0–§7**。
