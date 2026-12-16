---
name: dataset-integration
description: 把自有机器人数据集（LeRobot 格式）接入训练框架、落成一个新 benchmark —— 声明 modality 键位、写数据配置与注册表、配训练 yaml 与启动脚本、跑冒烟训练、再接 policy 评测桥。目录内提供可复制改占位符的模板。当用户要求"接入新数据集/加个 benchmark/用我自己的数据训练/写 model2bench interface/接评测桥"时使用。
---

# 数据集接入（自有数据 → 新 benchmark）

> 把一份自有机器人数据接进训练框架，让它变成框架能自动发现、可训练、可评测的 benchmark。
> 本 skill 只放模板、不放自动化脚本：把 `templates/` 里对应文件复制到目标 benchmark，替换 `<<TODO_*>>` 占位符即可。
> 本 skill 目录：`SKILL.md` / `templates/`（5 个模板）。

## 0. 铁律 / 核心判据

1. **键位三处一致**：`modality` 声明的原始列名 ↔ 数据文件真实列名 ↔ 数据配置里的 key 列表，任何一处对不上都是静默错。
2. **维度可加性**：`action_horizon == len(action_indices)`；`action_dim == 各 action 切片宽度之和`；`state_dim` 同理。
3. **robot_type 字符串全链路逐字相同**：数据配置、训练 yaml、评测桥三处引用同一个字符串。
4. **先冒烟后长训**：100 步短训跑通（loss 有值不 NaN、统计文件落盘）之前，不调大 batch / 步数。
5. **路径只写相对**：数据路径相对数据根，不写绝对路径（换机器即失效）。

## 1. 标准流程（可直接复制的步骤）

| 阶段 | 产出 | 通过条件 |
|---|---|---|
| P1 数据就绪 | 数据集目录（`meta/info.json` 等） | 列名与 modality 计划一致 |
| P2 modality | 每个数据集一份 schema | 语言条件的 `original_key` 指向语言索引列 |
| P3 数据配置 + 注册 | 数据配置 + 注册表条目 | import 无报错，注册表合并后能查到 robot_type 与 mixture |
| P4 yaml + 启动脚本 | 两个文件 | 动作模型的 dim / horizon 与数据配置对得上 |
| P5 冒烟训练 | 100 步 ckpt | loss 有值不 NaN，`dataset_statistics.json` 落盘 |
| P6 评测桥 | policy 接口文件 | `policy.run_policy(obs, prompt)` 返回 `(n_action_steps, action_dim)` |
| P7 三步验证 | 自测 / mock / 真环境 | 见 §4 |

> 阶段编号与模板内注释一致：yaml 注释里的 "Phase 5 gate"、interface 注释里的 "Skill Phase 7" 都指上表。

### 1.1 占位符替换干净（自检第一步）

```bash
grep -rn '<<TODO_' <benchmark>/   # 应无输出
```

### 1.2 验证注册表真的发现了你的配置

```bash
python -c "
from <registry-module> import <REGISTRY_MAP>
print('robots   :', [k for k in <REGISTRY_MAP> if not k.startswith('<<')])
"
```

## 2. 常见踩坑（现象 | 原因与处理）

| 现象 | 原因与处理 |
|---|---|
| 数据配置放错目录 → 注册表扫不到 | 放进框架约定的**扫描目录**（如 `<train_files>/data_registry/`），别放上一级 |
| 训练能跑但推理切片错位 | `action_horizon` 与 `len(action_indices)` 不一致；改完 yaml 与数据配置两边对齐 |
| 语言条件静默失效 | modality 里语言列的 `original_key` 写错；核对真实列名 |
| 冒烟都跑不通就去调长训参数 | 先调 `per_device_batch_size` 或 `gradient_accumulation_steps`，冒烟档 pass 再放量 |
| 换机器路径全断 | mixture 里的 `dataset_subdir` 写成绝对路径；一律相对数据根 |

## 3. 评测桥（policy 桥）注意点

- 建模型**只吃 cfg**：先读 run 目录里的 `config.full.yaml` 快照，再调框架的 `build_framework(cfg)`。
- 权重加载走框架自己的加载入口（如 `load_pretrained_checkpoint(ckpt)`），不要另造轮子。
- `dataset_statistics.json` 与 `checkpoints/` 同级，推理时用它反归一化。
- 三段验证依次做：`local_self_test.py`（假 obs，不接环境）→ 录制片段或 mock server 闭环 → 真环境闭环。

## 4. 项目约定（面向 starVLA，用 <占位符> 填）

> 通用流程在 §0–§3，这里只写 starVLA 特有的落地位置与命名。换框架时只改本节 + 模板里的 import。

| 项 | 本仓库取值 |
|---|---|
| 注册表模块 | `<registry-module>` = `starVLA.dataloader.gr00t_lerobot.registry`；导出 `<REGISTRY_MAP>` = `ROBOT_TYPE_CONFIG_MAP` |
| benchmark 扫描目录 | `examples/**/train_files/data_registry/`（内置 registry 自动发现） |
| 框架名占位符 | `<FRAMEWORK>` ∈ `QwenOFT / QwenFAST / QwenPI / QwenPI_v3 / QwenGR00T` |
| 训练 YAML 命名 | 新增/重命名训练配置时遵循 `train-infra` §2.5：`<bench>_<model>_<recipe>[_<stage>][_<hardware_or_scale>].yaml`，避免 `cfg`/`full`/`new` 等模糊词，并全仓同步引用 |
| 5 个模板 | `templates/modality.json`、`data_config.py`、`training_config.yaml`、`run_train.sh`、`model2bench_interface.py`（复制到 `examples/<BENCH>/` 对应子目录后替换 `<<TODO_*>>`） |
| 可抄的参考实现 | `examples/simBenchmarks/<sim>/eval_files/model2*_interface.py`（进程内仿真）、`examples/realRobots/<robot>/eval_files/model2*_interface.py`（HTTP server） |

填完删掉本模板说明，把 `<...>` 换成真实取值。
