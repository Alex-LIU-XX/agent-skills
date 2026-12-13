---
name: integrate-starvla-dataset
description: 把自有机器人数据集（LeRobot 格式）接入 starVLA、落成一个新 benchmark —— 铺 meta/modality.json、写 data_registry/data_config.py、配训练 yaml 与启动脚本、跑冒烟训练、再接 model2bench 评测桥。目录内提供 5 个可复制改占位符的模板。当用户要求"接入新数据集 / 加个 benchmark / 用我自己的数据训练 / 写 model2bench interface"时使用。
---

# 数据集接入（自有数据 → 新 benchmark）

> 本 skill 只放模板、不放自动化脚本：把 `templates/` 里对应文件复制到目标 benchmark，替换 `<<TODO_*>>` 占位符即可。
> 本 skill 目录：`SKILL.md` / `templates/`（5 个模板）。
> 下文用 `$BENCH` 指代你的 benchmark 名；benchmark 必须落在 `examples/**/train_files/data_registry/` 下，内置 registry 才会自动发现。

## 0. 模板清单（复制到哪）

| 模板 | 复制到 | 作用 |
|---|---|---|
| `templates/modality.json` | 每个 LeRobot 数据集的 `meta/modality.json` | 声明 video / state / action / language 键，以及原始列名的切片区间 |
| `templates/data_config.py` | `examples/$BENCH/train_files/data_registry/data_config.py` | DataConfig（键名 + transform 链）+ 三个注册 dict |
| `templates/training_config.yaml` | `examples/$BENCH/train_files/starvla_<FRAMEWORK>_$BENCH.yaml` | 训练超参、数据路径、mixture |
| `templates/run_train.sh` | `examples/$BENCH/train_files/run_$BENCH_train.sh` | accelerate 启动脚本，默认冒烟档 |
| `templates/model2bench_interface.py` | `examples/$BENCH/eval_files/model2$BENCH_interface.py` | 训练产物 ↔ 评测环境之间的 policy 桥 |

## 1. 阶段流程

| 阶段 | 产出 | 通过条件 |
|---|---|---|
| P1 数据就绪 | LeRobot 数据集目录（`meta/info.json` 等） | 列名与 `modality.json` 的计划一致 |
| P2 modality.json | 每个数据集一份 | `annotation.human.task_description.original_key` 必须是 `task_index` |
| P3 data_config.py | 三个注册 dict | import 无报错，registry 合并后能查到 robot_type 与 mixture |
| P4 yaml + 启动脚本 | 两个文件 | `framework.action_model` 的 dim / horizon 与 data_config 对得上 |
| P5 冒烟训练 | 100 步 ckpt | loss 有值不 NaN，`dataset_statistics.json` 落盘 |
| P6 评测桥 | `model2*_interface.py` | `policy.run_policy(obs, prompt)` 返回 `(n_action_steps, action_dim)` |
| P7 三步验证 | 自测 / mock / 真环境 | 见 §4 |

> 阶段编号与模板内注释一致：yaml 注释里的 "Phase 5 gate"、interface 注释里的 "Skill Phase 7" 都指上表。

## 2. 必须对齐的五条约束（错一条就跑不通或静默错）

1. `action_horizon` == `len(action_indices)`：`list(range(8))` 对应 horizon 8。
2. `action_dim` == 各 `action_keys` 切片宽度之和；`state_dim` 同理。
3. `modality.json` 的 `original_key` 与 LeRobot 原始列名严格一致：`observation.state` / `action` / `observation.images.<cam>`。
4. mixture 里的 `dataset_subdir` 是相对 `datasets.vla_data.data_root_dir` 的路径，不是绝对路径。
5. 同一个 `robot_type` 字符串在 data_config、yaml、interface 三处必须逐字相同。

## 3. 自检

```bash
# 占位符必须替换干净（应无输出）
grep -rn '<<TODO_' examples/$BENCH/

# registry 是否真的发现并合并了你的配置
python -c "
from starVLA.dataloader.gr00t_lerobot.registry import DATASET_NAMED_MIXTURES, ROBOT_TYPE_CONFIG_MAP
print('robots   :', [k for k in ROBOT_TYPE_CONFIG_MAP if not k.startswith('<<')])
print('mixtures :', list(DATASET_NAMED_MIXTURES))
"
```

## 4. 评测桥（model2bench）注意点

- 建模型用 `build_framework(cfg)`，**只吃 cfg**：先读 run 目录里的 `config.full.yaml`，再 `build_framework(cfg)`；权重加载走框架自己的 `load_pretrained_checkpoint(ckpt)`（PI 系框架已提供），其它框架参照各自 eval 脚本。
- `dataset_statistics.json` 在 run 目录（`<run_root>/<run_id>/dataset_statistics.json`），与 `checkpoints/` 同级，推理时用来反归一化。
- 三段验证依次做：`local_self_test.py`（假 obs，不接环境）→ 录制片段或 mock server 闭环 → 真环境闭环。
- 可抄的参考实现：`examples/simBenchmarks/Robocasa_365/eval_files/model2robocasa365_interface.py`（进程内仿真）、`examples/realRobots/RoboChallenge_table30v2/eval_files/model2robochallenge_interface.py`（HTTP server）。

## 5. 常见坑

- `data_config.py` 放进 `train_files/` 而不是 `train_files/data_registry/` → registry 扫不到，只能手改核心代码。
- yaml 的 `action_horizon` 与 `len(action_indices)` 不一致 → 训练能跑，推理切片错位。
- `original_key` 写成 `task_description` 而不是 `task_index` → 语言条件静默失效。
- 冒烟档没跑通就先调 `per_device_batch_size` 或 `gradient_accumulation_steps`，别直接上长训。
