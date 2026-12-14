---
name: storage-planning
description: 规范化模型权重/数据集/仿真环境资产的存储：用一个可配置的 DATA_ROOT 维护三层架构（checkpoints/datasets/assets），自动辨识当前开发环境（hostname + /data 挂载点双判定），并用确定性脚本校验存储是否合规。当用户要求"整理存储/检查存储结构/校验 data 目录规范"时使用。
---

# 存储规划（三层架构 + 环境辨识 + 确定性校验）

> 把一个 `DATA_ROOT`（大存储目录）整理成**三个功能目录**，并用脚本做确定性校验，避免权重/数据/资产乱堆。
> 本 skill 目录：`SKILL.md` / `scripts/detect_env.sh`（环境辨识）/ `scripts/check_storage.sh`（结构校验）。
> 下文 `<skills>` 表示本集合在宿主仓库的位置；`$DATA_ROOT` 用 `--data-root` 或 `DATA_ROOT` env 指定。

## 0. 铁律 / 核心判据

1. **顶层只允许三个目录**：`checkpoints/`（权重）、`datasets/`（数据）、`assets/`（仿真资产/基座工具），散文件/软链/未归类目录一律 FAIL。
2. **一个子目录一个主体，用语义名**：`models--Org--Name` → `Name`、`datasets--Org--Name` → `Name`（不带 HF 前缀）。
3. **数据/权重直接放对应子目录内**，不在顶层散落。
4. **每次整理后跑 `check_storage.sh` 收尾**，确认 PASS 才算完成。

## 1. 标准流程（可直接复制的命令）

```bash
SK=<skills>/storage-planning
# 1) 辨识当前开发机 + 输出 DATA_ROOT
bash $SK/scripts/detect_env.sh
# 2) 校验当前 DATA_ROOT 是否符合三层存储规范
bash $SK/scripts/check_storage.sh            # 自动取 detect_env.sh 的输出
bash $SK/scripts/check_storage.sh "$DATA_ROOT"   # 或手动指定
```

## 2. 三层存储规范

`DATA_ROOT` 顶层**只允许**三大功能目录：

```
<DATA_ROOT>/
├── checkpoints/   模型权重 —— 每个模型一个子目录，子目录内直接放权重
│   ├── <model-a>/
│   ├── <model-b>/
│   ├── _hf-meta/            ← HF 模型元数据缓存（无权重，勿删）
│   └── ...
├── datasets/      数据集 —— 每个数据集一个子目录，子目录内直接放数据
│   ├── <dataset-a>/
│   ├── <family>/           ← 同类数据集分组目录
│   │   └── <dataset-b1>/
│   └── ...
└── assets/        仿真环境资产 / 基座工具 —— 每个资产一个子目录
    ├── <asset-a>/
    └── ...
```

### 归类规则表

| 内容 | 归入目录 |
|---|---|
| 模型/训练权重、基座预训练模型、视觉编码器权重 | `checkpoints/` |
| 训练/评测数据集 | `datasets/` |
| 仿真环境场景/评测环境 | `assets/` |
| HF 模型元数据缓存（仅 `refs/` 指针，无权重） | `checkpoints/_hf-meta/` |

### 命名规则

- **一个子目录一个主体**，目录名用**语义化名字**，不带 HF 前缀：`models--Org--Name` → `Name`，`datasets--Org--Name` → `Name`。
- **同类可分组**：同一机器人/项目的多份数据集可归入分组子目录（如 `datasets/<family>/`），组内仍按语义名命名。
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
bash <skills>/storage-planning/scripts/check_storage.sh "$DATA_ROOT"
echo "退出码: $?"   # 0 = PASS(结构合规), 1 = FAIL(有违规)
```

## 4. 常见踩坑（现象 | 原因与处理）

| 现象 | 原因与处理 |
|---|---|
| 数据移出 HF 缓存后又被重新下载 | HF 按 `$HF_HOME/hub/...` 找不到原路径会重新下载；复用需显式设 `HF_HOME` 或做 snapshots 视图映射 |
| 目录内只有 `refs/` | 仅 HF 元数据指针，真实数据未落地，运行时会按需拉取 |
| 权重目录里混了数据集 | 训练/评测数据应移入 `datasets/`；迁移前确认无进程引用 |
| `_hf-meta` 被当垃圾删了 | 它是 HF 模型元数据缓存（无权重、体积小），勿删 |

## 5. 项目约定（用 <占位符> 填）

> 通用规则在 §0–§4，这里只写本仓库的环境与路径取值。换环境时只改本节 + `detect_env.sh` 的 `classify()` 关键字。

| 项 | 本仓库取值 |
|---|---|
| 大存储目录 `$DATA_ROOT` | `<data-root>`（用 `--data-root` / `DATA_ROOT` env / `detect_env.sh` 决定，脚本不写死） |
| 开发机 | 学校服务器（主存储）/ 阿里云 / 百度云 —— hostname + `/data` 挂载点双判定，见 `detect_env.sh` |
| 学校机 DATA_ROOT | `/data/<user>`（可用 `SCHOOL_DATA_ROOT` 覆盖） |
| 相关文档 | 存储规范 `docs/.../storage`、冒烟清理 `../smoke-artifact-cleanup/SKILL.md` |

填完删掉本模板说明，把 `<...>` 换成真实取值。
