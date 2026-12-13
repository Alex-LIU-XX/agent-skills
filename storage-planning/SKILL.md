---
name: storage-planning
description: 规范化模型权重 / 数据集 / 仿真环境资产的存储。自动辨识当前开发环境（学校服务器 / 阿里云 / 百度云，hostname + /data 挂载点双判定），维护 /data/LXX 三层存储架构（checkpoints/datasets/assets），并用确定性脚本校验存储是否合规。当用户要求"整理存储 / 检查存储结构 / 校验 data 目录规范"时使用。
---

# 存储规划（三层架构 + 环境辨识 + 确定性校验）

> 覆盖三个开发机：**学校服务器**（主存储机）/ **阿里云** / **百度云**。
> 主存储路径：学校机 = `/data/LXX`。
> 本 skill 目录：`SKILL.md` / `scripts/detect_env.sh`（环境辨识）/ `scripts/check_storage.sh`（结构校验）。

## 0. 快速上手

```bash
SK=docs/agent_skills/storage-planning
# 1) 辨识当前开发机 + 输出 DATA_ROOT
bash $SK/scripts/detect_env.sh
# 2) 校验当前 DATA_ROOT 是否符合三层存储规范
bash $SK/scripts/check_storage.sh            # 自动取 DATA_ROOT
bash $SK/scripts/check_storage.sh /data/LXX  # 或手动指定
```

## 1. 环境辨识（detect_env.sh）

通过 **hostname 关键字 + `/data` 挂载点**双重判定当前开发机，输出环境标识与 `DATA_ROOT`：

| 环境 | hostname 特征关键字 | /data 挂载特征 | DATA_ROOT |
|---|---|---|---|
| 学校服务器（主存储） | `Lxxxx`、`lab/uni/school/uestc/buaa/tp-hkk/dgx...` | /data 挂本地块设备 | `/data/LXX` |
| 阿里云 | `aliyun/alicloud/dsw/ali-` | /data 为 CPFS/OSS 类 | `/data` |
| 百度云 | `baidu/bce/aihc` | /data 为 CFS/EFS 类 | `/data` |

> hostname 无法区分时，回退用 `/data` 挂载设备字符串判断；新增开发机时在 `classify()` 中补关键字即可。

## 2. 三层存储规范

`DATA_ROOT` 顶层**只允许**三大功能目录：

```
/data/LXX
├── checkpoints/   模型权重 —— 每个模型一个子目录，子目录内直接放权重
│   ├── VLA-Adapter/
│   ├── openvla-7b/
│   ├── siglip-so400m-patch14-224/     ← 语义名（非 models--Org--Name）
│   ├── _hf-meta/                      ← HF 模型元数据缓存（无权重，勿删）
│   └── ...
├── datasets/      数据集 —— 每个数据集一个子目录，子目录内直接放数据
│   ├── gsm8k/
│   ├── libero/
│   ├── piper/                      ← 同类数据集分组目录（piper* 系列）
│   │   ├── piper_pick_banana_50/
│   │   └── piper-pick-place-banana/
│   ├── aloha_sim_transfer_cube_human/
│   └── ...
└── assets/        仿真环境资产 / 基座工具 —— 每个资产一个子目录
    ├── CALVIN-ABC-Pro/
    ├── openai-mirror/
    └── ...
```

### 归类规则表

| 内容 | 归入目录 | 判定示例 |
|---|---|---|
| 模型/训练权重 | `checkpoints/` | VLA-Adapter, openvla-7b, qwen2.5-0.5b |
| 基座预训练模型 | `checkpoints/` | prism-qwen25-..., openvla-7b |
| 视觉编码器权重 | `checkpoints/` 或 `assets/` | SigLIP→checkpoints；CLIP(ViT-B-32)→assets |
| 训练/评测数据集 | `datasets/` | libero, aloha_sim, piper_pick_banana |
| 仿真环境场景/评测环境 | `assets/` | CALVIN-ABC-Pro |
| HF 模型元数据缓存 | `checkpoints/_hf-meta/` | 仅 `refs/` 指针，无权重 |

### 命名规则
- **一个子目录一个主体**，目录名用**语义化名字**，不带 HF 前缀：`models--Org--Name` → `Name`，`datasets--Org--Name` → `Name`。
- **同类可分组**：同一机器人/项目的多份数据集可归入分组子目录（如 `datasets/piper/` 下放 `piper*` 系列），组内仍按语义名命名。
- 数据/权重直接放在对应子目录内（`.safetensors/.pt/.ckpt/.pth` 或 `.parquet/.arrow/.h5`，或 HF 的 `blobs/ + snapshots/` 结构）。
- **禁止**：顶层散落文件 / 软链 / 未归类目录；数据集目录（含分组内层级）带 `datasets--` 前缀。

## 3. 确定性校验（check_storage.sh）

校验 5 项，输出 PASS/FAIL 与违规清单，退出码机器可读：

1. **顶层结构**：只允许 `checkpoints/datasets/assets`；散文件、软链、未归类目录均 FAIL。
2. **checkpoints**：每个子项必须是目录（禁止顶层散权重），内部应有权重文件或 snapshots 视图（`_hf-meta` 豁免）。
3. **datasets**：每个子项必须是数据集目录（或分组目录），命名不得带 `datasets--` 前缀（含分组内层级）。
4. **assets**：每个子项必须是资产目录。
5. **snapshot 完整性**：抽查 `checkpoints/*/snapshots/*/` 软链是否破损。

```bash
bash docs/agent_skills/storage-planning/scripts/check_storage.sh
echo "退出码: $?"   # 0 = PASS(结构合规), 1 = FAIL(有违规)
```

## 4. 日常操作惯例

- 训练完新模型 → 产物打进 `checkpoints/<model-name>/`，不散落在临时目录。
- 下载/新增数据集 → `datasets/<dataset-name>/`；同类系列归入分组子目录（如 `datasets/piper/`）。
- 仿真场景/基座工具 → `assets/<asset-name>/`。
- 每次整理后运行 `check_storage.sh` 收尾，确认 PASS。

## 5. 注意事项

- 数据移出 HF 缓存目录后，HF 按 `$HF_HOME/hub/...` 找不到原路径会重新下载；复用需显式设置 `HF_HOME` 或做 snapshots 视图映射。
- `datasets/<name>/` 内只有 `refs/` 时表示仅是 HF 元数据指针，真实数据尚未落地，运行时会按需拉取。
- `checkpoints/le-worldmodel/` 中 44G 的 `pusht_expert_train.h5` 属训练/评测数据，规范上应移入 `datasets/`；迁移前确认无进程引用。
- `checkpoints/_hf-meta` 是 HF 模型元数据缓存（无权重、体积小），勿删。
