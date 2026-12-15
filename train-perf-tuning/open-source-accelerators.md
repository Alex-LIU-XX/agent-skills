# 开源训练加速方案速查（`train-perf-tuning` 配套）

> 用途：当 L1/L2/L6/L7 已定位到可加速点，先查成熟开源方案能否用「改配置 / 一行 patch」解决，
> 最后才写自定义 CUDA/Triton kernel。
> **铁律**：下面仓库 blog/README 的收益数字只提供候选，**不是你的结论**；
> 每个方案都要按 `SKILL.md` §0/§6 同口径实测（固定 batch、种子、稳态窗口）+ 数值对拍。
> 版本、支持矩阵与安装方式以落地时各项目官方 README 为准。

## 1. 速查表

| 方案 | 对应层 | 适用场景 | 入口 / 要点 | 主要坑 | 来源 |
|---|---|---|---|---|---|
| **PyTorch SDPA** | L1/L7 | 标准注意力快路径，torch 内置零额外依赖 | `F.scaled_dot_product_attention` + `sdpa_kernel([SDPBackend.FLASH_ATTENTION])` 锁定后端 | 不支持时静默 fallback 到 math；mask/dtype/stride/head_dim 有约束 | [PyTorch SDPA](https://docs.pytorch.org/docs/stable/generated/torch.nn.functional.scaled_dot_product_attention.html) |
| **FlashAttention（FA2/3/4）** | L1/L7 | 长序列、变长、多视角 attention 热点；省显存 | FA2 `pip install flash-attn --no-build-isolation`，变长用 `flash_attn_varlen_func`；FA3（Hopper）、FA4（Hopper/Blackwell）另装，查 README | fp32 不支持；bf16 需 Ampere+；FA2 CUDA `head_dim≤256`；编译耗内存可设 `MAX_JOBS`；版本/GPU 支持矩阵 | [FlashAttention](https://github.com/Dao-AILab/flash-attention) |
| **xFormers** | L2/L7 | attention 备选 + 融合 softmax/linear/norm/dropout/SwiGLU | `xformers.ops.memory_efficient_attention`；`python -m xformers.info` 查可用 kernel | 依赖 mslk / FlashAttention / PyTorch 版本匹配；mask/dtype 覆盖有限 | [xFormers](https://github.com/facebookresearch/xformers) |
| **FlexAttention** | L2/L7 | 非标准 mask（文档、滑动窗口、自定义规则）且不想手写 kernel | `torch.nn.attention.flex_attention`，`score_mod` / `mask_mod` + `torch.compile` + block mask | 需要编译与 block mask；标准 causal 未必快过 Flash；测编译后稳态 | [FlexAttention](https://pytorch.org/blog/flexattention/) |
| **Liger Kernel** | L2/L7 | Transformer/LLM 训练的融合算子：RMSNorm、RoPE、SwiGLU、CrossEntropy、FusedLinearCrossEntropy | `pip install liger-kernel`；HF 模型可用 `apply_liger_kernel_to_llama(...)` 等一行 patch 或组合模块 | monkey-patch 覆盖随模型与 transformers 版本变化；需 torch≥2.1.2 + triton≥2.3.1（README 口径）；对拍 loss/grad | [Liger Kernel](https://github.com/linkedin/Liger-Kernel) |
| **Unsloth** | L2/L3/L7 | 微调 LLM：自定义 RoPE/MLP Triton kernel + padding-free / packing；兼容 FA3/xFormers/SDPA | 默认 auto padding-free；`packing=True` 显式开启 packing | `packing=True` 会改变 loss 且数据集行数变少（官方警告）；偏 LLM 微调；用自己数据实测 | [Unsloth 文档](https://unsloth.ai/docs/blog/3x-faster-training-packing) |
| **Transformer Engine** | L1/L7 | NVIDIA GPU 上 FP8（Hopper/Ada/Blackwell）与 FP16/BF16 融合 Transformer 层 | `transformer_engine.pytorch as te`：`te.Linear`、`te.TransformerLayer`、`te.autocast(recipe=...)`；支持 FA2/FA3（同时存在优先 FA3） | FP8 需 compute capability 8.9+；ABI/安装坑多；数值会变，必须做 loss 收敛 + eval 对照；只覆盖 Transformer 结构 | [Transformer Engine](https://pypi.org/project/transformer-engine/) |
| **torch.compile** | L6 | 融合 elementwise/softmax、减少 kernel 数、Inductor 模板 GEMM 调优、CUDA Graphs | `torch.compile(model, mode=..., dynamic=...)`；`max-autotune` 在 GPU 上默认启用 CUDA Graphs；`reduce-overhead` 针对小 batch | 冷启动/重编译；guard 失败看 `TORCH_LOGS=guards`；默认重编译上限 8 次后退回 eager；形状变化会反复编译 | [torch.compile](https://docs.pytorch.org/docs/stable/generated/torch.compile.html) |
| **CUDA Graphs** | L6 | 小 kernel 风暴、launch 死区、小 batch 发射开销 | `torch.compile(mode="reduce-overhead")`、`triton.cudagraphs`，或手动 `torch.cuda.CUDAGraph` | 要求静态形状/地址，输入需拷入固定缓冲；缓存 workspaces 增显存；CPU 同步/动态控制流会使捕获失败或退化 | [PyTorch CUDA semantics](https://docs.pytorch.org/docs/stable/notes/cuda.html#cuda-graphs) |
| **Activation checkpointing** | L5/显存 | 显存不足、想开更大 batch | `torch.utils.checkpoint.checkpoint(fn, ..., use_reentrant=False)`、`checkpoint_sequential`、选择性 checkpoint | 以重算换显存，可能降吞吐；RNG/确定性行为看文档；`use_reentrant=False` 是推荐值 | [torch.utils.checkpoint](https://docs.pytorch.org/docs/stable/checkpoint.html) |
| **DeepSpeed ZeRO / Offload** | L5 | 显存墙下的大模型多卡训练；ZeRO-1/2/3 分片；CPU optimizer offload | `zero_optimization`: `stage`、`offload_optimizer.device="cpu"`、`overlap_comm`、`contiguous_gradients` | CPU offload 是 GPU+CPU 混合瓶颈；`torchrun` 默认 `OMP_NUM_THREADS=1` 让 CPU Adam 变单线程（文档警告）；显存够时升档常负优化 | [DeepSpeed ZeRO-Offload](https://www.deepspeed.ai/tutorials/zero-offload/) |

## 2. 选型与启用顺序（仍按 L0 → L7）

1. **先零代码修改**：配置/开关、dtype、padding 与 packing、CPU 同步/派发、数据供给（见 `SKILL.md` L0–L3）。
2. **确认现成 attention 后端真生效**：SDPA/FlashAttention；变长上 varlen/packed；特殊 mask 再考虑 FlexAttention / xFormers。
3. **再看一行 patch 的融合算子库**：Liger Kernel / Unsloth / Transformer Engine —— 先查支持矩阵，小跑对拍。
4. **编译与图**：`torch.compile` → CUDA Graphs（形状静态后）→ 仍不够才自定义 Triton/CUDA。
5. **四步验收每个方案**：依赖兼容（torch/CUDA/GPU 架构）→ 支持矩阵（dtype/shape/mask/模型）→ 单变量实测稳态吞吐 → 数值/长跑验收与回滚开关。
6. **记账必写**：库名 + 版本/commit + 启用开关 + 实测数字 + 数值差异 + 回滚方式；不要只写「开了 xx 变快」。

## 3. Attention 方案专项

- **选择顺序**：默认 `SDPA`（内置、自动选后端）→ 需要显式控制或变长显存优化用 `FlashAttention`（`varlen`、MQA/GQA、sliding window、deterministic backward 都有对应参数）→ 特殊 mask 用 `FlexAttention` → 环境已被验证用 `xFormers`。
- **算力代际**：FA3 面向 Hopper（H100/H800，CUDA≥12.3，fp16/bf16 前反向 + fp8 前向）；FA4 面向 Hopper/Blackwell（CuTeDSL）；ROCm 走 CK/Triton 后端。硬件/驱动不匹配就别装，直接查 README 支持矩阵。
- **先证伪「已经开了」**：
  ```python
  import torch
  print(torch.__version__, torch.backends.cuda.flash_sdp_enabled(),
        torch.backends.cuda.mem_efficient_sdp_enabled(), torch.backends.cuda.math_sdp_enabled())
  from torch.nn.attention import SDPBackend, sdpa_kernel  # with sdpa_kernel([...]): 锁后端做 A/B
  ```
- **trace 验证**：`kernel_classify.py` 中应出现 `flash_fwd` / `fmha` / `flash_attn` 等融合 kernel；只剩 `softmax` + `bmm`/`gemm` 或 `*_math` 就是没走快路径。
- **安装/接口坑**：FA2 官方声明 CUDA 版本、Ampere/Ada/Hopper、fp16/bf16、head_dim 上限等要求；`ninja`/`MAX_JOBS` 影响安装；FA 与 PyTorch SDPA、TE 可共存但版本互相约束，装完必须真跑一次 kernel。
- **数值**：FlashAttention 是 IO-aware 的 exact attention（非近似），但融合累加相对 math 路径有 bf16 级微差；按 §6 做对拍与 eval 噪声内验收。

## 4. 融合算子与低精度专项

- **Liger Kernel**：Triton 实现、声明 exact；仓库自带 benchmark 条件（LLaMA 3-8B、bs8、bf16、AdamW、gradient checkpointing、FSDP1、8×A100）下给出「吞吐 +20%、显存 -60%」量级，但**只作为候选**。验证方式：确认 patch 后相关层确实替换（trace kernel 名 / 模块类型），对比 loss、grad_norm 与 eval。
- **Unsloth**：padding-free 默认开启；`packing=True` 会改变 loss 与数据集行数，若要求 loss 完全一致用 `packing=False` 的 auto padding-free。适合 LLM 微调，通用 VLA 需自行评估接口/模型覆盖。
- **Transformer Engine / FP8**：FP8 只支持 Hopper/Ada/Blackwell（compute capability 8.9+）；需要 `recipe` 与 autocast 上下文；仓库声称多模型 FP8 与 BF16 loss 无显著差异，但你的模型（尤其回归/动作头）必须做收敛与 eval 对照。对策略头/小维回归层保持高精度或先消融。
- **精度优先级**：先修正错误的 fp32 慢路径（L1），再考虑 bf16 → FP8；任何低精度改动都属于「数值会变」，按 `SKILL.md` §6 附精度对照 + 训练语义确认。

## 5. 编译与图专项

- `torch.compile` modes（官方文档）：
  - `default`：性能与开销平衡；
  - `reduce-overhead`：用 CUDA Graphs 降 Python/发射开销，适合小 batch，缓存 workspace 会增加显存；
  - `max-autotune`：启用 Triton/模板矩阵乘（及 GPU 上卷积），**GPU 默认带 CUDA Graphs**；
  - `max-autotune-no-cudagraphs`：同上但不带 CUDA Graphs。
- 常用选项：`dynamic=False`（固定形状，减少重编译）、`fullgraph=True`（暴露 graph break）、`options={"shape_padding": True, "epilogue_fusion": True, "triton.cudagraphs": True}`（按需，注意 `epilogue_fusion` 需 `max_autotune`）。
- 排错：`TORCH_LOGS=guards` 看 guard 失败/重编译；默认同一代码对象最多 8 次重编译后退回 eager；冷启动含编译/autotune，只统计稳态窗口。
- CUDA Graphs：仅适合静态形状/地址；先把输入拷进固定缓冲，capture 前 warmup；有 CPU 同步、动态 shape、数据依赖控制流时不要强行上。

## 6. 显存与分布式专项

- **Activation checkpointing**：`use_reentrant=False`；用重算换显存，换来的 batch/序列长度能否提升吞吐要实测（固定数据量对比）；不要把「显存降了」当作「吞吐升了」。
- **ZeRO / FSDP / TP / PP**：只在显存受限或通信/计算可重叠时升档；显存不缺时单卡也跑 ZeRO-3 = 纯通信税。通信量判据见 `SKILL.md` L4/L5。
- **DeepSpeed ZeRO-Offload**：把 optimizer 状态与计算挪到 CPU；混合 GPU+CPU 负载，用 `overlap_comm`/`contiguous_gradients`，`torchrun` 下注意 `OMP_NUM_THREADS`（默认 1 会让 `DeepSpeedCPUAdam` 单线程，官方文档有警告）。
- **Sequence packing / padding-free**：变长样本拼接 + varlen mask；收益取决于短样本占比（padding 浪费越多收益越大）；必须验证没有跨样本 attention 泄漏、loss 语义与数据集行数变化。

## 7. 环境探针（先确认装了什么）

```bash
python - <<'PY'
import importlib.metadata as md
for p in ["torch", "triton", "flash-attn", "flash-attn-3", "flash-attn-4",
          "xformers", "liger-kernel", "transformer-engine", "deepspeed", "unsloth"]:
    try:
        print(f"{p:20s} {md.version(p)}")
    except md.PackageNotFoundError:
        print(f"{p:20s} -")
PY
python -m xformers.info 2>/dev/null | head -30   # 装了 xformers 时看可用 kernel
nvidia-smi --query-gpu=name,compute_cap,memory.total --format=csv
```

> 判据：版本/GPU 架构与支持矩阵不匹配时，先别装，别用 `--force` 硬凑；装完必须真跑一次 kernel 看 trace 名字。
