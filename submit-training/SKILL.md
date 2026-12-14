---
name: submit-training
description: 跨云训练任务统一提交：提交前自动自检与预热（数据校验/norm stats 预计算）、统一入口脚本、排队期数据预下载、任务监控、训后产物补救。把「预提交自检 → 提交 → 监控 → 训后补救」做成一条可复制流程。当用户要求"提交训练任务/跑一版训练/上 GPU 集群训练/提交 job/补评测报告"时使用。
---

# 统一训练任务提交（提交前自检 + 提交 + 监控 + 训后补救）

> 把训练任务的提交做成一条**全脚本化、幂等、可补救**的流水线，避免「提交后才发现数据没下 / 代码没打包 / 训后挂死」。
> 本 skill 目录：`submit_train.sh`（统一入口 + 自检）、`prewarm_job.sh`（本地预热）、`monitor_job.sh`（监控）、
> `predownload_data.sh`（排队期预下载）、`salvage_run.sh`（训后补救）。
> 下文 `<skills>` 表示本集合在宿主仓库的位置。

## 0. 铁律 / 核心判据

1. **提交前必做三件事**：数据就绪（校验）、norm stats 预计算、源码 commit 已在云端打包 —— 任一件没做就提交 = 排队期白等。
2. **`--commit` 不传时自动取当前 HEAD**，绝不静默回退到历史 commit 跑旧代码。
3. **产物路径一个用户名贯穿**，两平台对称；数据根以 yaml 为唯一真源，环境差异用 env 覆盖。
4. **监控只看终态**：状态变化记日志，全部终态后退出并打 `FINAL:` 行。
5. **训后挂死有标准补救**：先停任务释放卡，再离线补「开环评测 → 报告 → 上传」三件套。

## 1. 标准流程（全脚本化，按序）

```bash
SK=<skills>/submit-training
# 1) 预热：数据完整性校验 + norm stats 预计算 + 依赖预装（省容器内冷装时间）
bash $SK/prewarm_job.sh <任务 yaml> --repo-sha <训练 commit 前缀>
# 2) 提交（内置自检：自动取 HEAD commit + 云端 zip 存在性拦截 + 口径/碰撞/key 提醒）
bash $SK/submit_train.sh --platform <p1|p2> --run-id <ID> --yaml <yaml> \
  --replicas 2 --max-steps 50000 --save-every 5000
# 3) 监控
bash $SK/monitor_job.sh <job_id>
```

### 1.1 提交前必答的三个决策（缺一不提交）

1. **平台与全局 batch × 步数**：不同平台的卡与显存不同，样本预算要对称（对比实验两臂 `batch × steps` 一致）。
2. **口径**：动作/夹爪口径等业务语义，默认值要显式确认。
3. **commit 是否已在云端打包**：统一入口默认强制检查（`--skip-zip-check` 跳过），防止 `latest` 静默拉到别人的代码。

### 1.2 提交前自检会自动提醒的事

- `--commit` 未传 → 自动取当前 HEAD 并验证云端 zip（不存在直接拦截）。
- yaml 含存疑口径 → 提醒确认。
- 产物目录与既有 RUN_ID 碰撞 → 提醒。
- 监控 key 缺失 → 提醒（防曲线落错账号）。
- 两平台样本预算差一倍 → 提醒对比实验对齐。

## 2. 排队期预下载（可选，幂等）

任务 rank0 会从对象存储直链拉数据；提前落到共享盘让它启动时幂等跳过：

```bash
bash <skills>/submit-training/predownload_data.sh <任务 yaml>
```

## 3. 监控（monitor_job.sh）

```bash
bash <skills>/submit-training/monitor_job.sh <job_id> [job_id2 ...]
# 轮询，状态变化记日志，全部终态后退出并打 FINAL: 行
```

训练进度也可直接看共享盘：`<run_root>/<RUN_ID>/<ts>/summary.jsonl` + `checkpoints/`。
排队时长看平台资源，属正常；真正卡住的判断依据见 §4 症状。

## 4. 训后卡死补救（salvage_run.sh）

症状：共享盘已有 `final_model/` 但 job 一直 Running、master 无日志、无评测/报告/上传产物 → 训后段挂死。流程：

```bash
<平台> job stop <job> ...       # 先停，释放卡
bash <skills>/submit-training/salvage_run.sh <instance_dir>
# 自动：路径软链抹平 → 本机补开环评测 → 生成报告 → 上传对象存储（幂等）
```

## 5. 常见踩坑（现象 | 原因与处理）

| 现象 | 原因与处理 |
|---|---|
| gang 永远 Pending | 资源申请超节点规格；队列空闲但任务不动 → 查控制台可调度实例 |
| 开发机容器路径写不得 | 预下载/落盘一律走共享盘的正确视角路径 |
| hang 检测误杀/拖杀 | 下载期宽、常规窄；真挂死直接 stop 走补救 |
| 两臂数据目录竞争 | 共用 data_root_dir 会有并发下载竞争 → 隔离 |
| 依赖拉 mirror 挂死 | 提交前预建 venv |
| 容器缺挂载 | 加对应挂载参数（统一入口已带） |
| 校验失败 | 训练被代码主动终止，不是平台问题，按报错排查 |
| 容器 venv 在开发机上误修 | 开发机 `sync` 会把 shebang/editable 重写成开发机路径 → 容器内直接 exit 127 |

## 6. 项目约定（starVLA × 百度百舸 / 阿里 DLC，用 <占位符> 填）

> 通用流程在 §0–§5，这里只写本仓库的平台、路径、口径。换平台/仓库时只改本节 + 脚本顶部常量。

### 6.1 平台

| | 平台 A（<p1>） | 平台 B（<p2>） |
|---|---|---|
| 卡型 | H800 **80G** | L20X **140G** |
| 单卡 batch 定稿 | **16** | **32** |
| 提交机挂载 | CFS `<cfs>` | CPFS `<cpfs>` |
| 凭证 | `<cli>` + `<cred-env>` | 凭证服务 / `<cred-env>` |

### 6.2 个人路径统一约定（三处一个用户名贯穿）

| 位置 | 个人根 |
|---|---|
| CFS（容器视角） | `<cfs>/data/<user>/`：`ckpts/`、`datasets/`、`jobs/` |
| CFS（开发机） | `<cfs2>/data/<user>/`（同一块 CFS） |
| 对象存储 A | `<oss>://<bucket>/<user>/ckpts/<RUN_ID>/` |
| 对象存储 B | `<bos>://<bucket>/<user>/ckpts/<RUN_ID>/`（两云结构对称） |

- **数据根注入**：yaml 是唯一真源；部署差异用 `DATA_ROOT_DIR` env 覆盖。
- **公用不动**：基础设施、预训练权重、原始桶、CI 产物镜像不挪个人目录。

### 6.3 项目专属常量（脚本顶部）

| 项 | 值 |
|---|---|
| 队列 | `<queue>`（开放队列） |
| 源码 commit 回退（已废弃） | 不传 `--commit` 时取当前 HEAD，不再回退历史 commit |
| 训练用户 | 缺省取 `git config user.name` 小写 |

填完删掉本模板说明，把 `<...>` 换成真实取值。平台差异细节（batch 决策、口径、踩坑十二条）见仓库内的 `<training-guide>` 文档。
