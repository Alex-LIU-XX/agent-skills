---
name: submit-training
description: starVLA 跨云训练任务统一提交（百度百舸 AIHC / 阿里 PAI-DLC）：提交前自动自检与预热（数据校验/norm stats 预计算）、统一入口脚本、排队期数据预下载、任务监控、训后产物补救。当用户要求"提交训练任务/跑一版训练/上 H 卡/L20X 训练/补评测报告"时使用。
---

# 统一训练任务提交 (百度百舸 AIHC / 阿里 PAI-DLC)

> 2026-11-23/24 store001 双清单 2n 实跑验证。踩坑全录见
> `docs/zerith_docs/guides/baidu_training_assets.md` §14。
> 本 skill 目录: `submit_train.sh` (统一入口+自检) / `prewarm_job.sh` (本地预热) /
> `monitor_job.sh` / `predownload_data.sh` / `salvage_run.sh`。

## 提交前标准流程 (全脚本化, 按序)

```bash
SK=docs/agent_skills/submit-training
# 1) 预热: 数据完整性校验 + norm stats 预计算 + venv oss2/boto3 预装
#    (容器内省 ~40min: 段2 冷装 18min + 段3.5 stats 首算 22min)
bash $SK/prewarm_job.sh <任务 yaml> --repo-sha <训练 commit 前缀>
# 2) 提交 (内置自检: 自动用 HEAD commit + zip 存在性拦截 + 口径/碰撞/key 提醒)
bash $SK/submit_train.sh --platform aihc --run-id <ID> --yaml <yaml> \
  --replicas 2 --max-steps 50000 --save-every 5000
# 3) 监控
bash $SK/monitor_job.sh <job_id>
```

### 自检会自动提醒的事 (submit_train.sh precheck)

- `--commit` 未传 → **自动取当前 repo HEAD** 并验证云端 zip（不存在直接拦截——
  push + CI 构建完成后再提交；不再回退到历史 commit 静默跑旧代码）
- yaml 含 `grip_rel` → 提醒"默认口径已切绝对夹爪"
- 产物目录与既有 RUN_ID 碰撞 → 提醒
- SwanLab key 缺失 → 提醒（防曲线落错账号）
- H800 步数/样本预算与 L20X 差一倍 → 提醒对比实验对齐（§14.6）

## 0. 个人路径统一约定（2026-11-24 定稿，三处一个用户名贯穿）

`TRAINING_USER` 缺省取 `git config user.name` 小写。所有个人目录/上传只有一个路径：

| 位置 | 个人根 |
|---|---|
| CFS（容器视角） | `/mnt/cfs/data/<user>/`：`ckpts/`（产物）、`datasets/`（任务数据）、`jobs/`（如需临时渲染 yaml） |
| CFS（开发机） | `/mnt/cfs2/data/<user>/`（同一块 CFS） |
| OSS | `oss://algo-public0/orion/<user>/ckpts/<RUN_ID>/` |
| BOS | `bos://algo-public1/orion/<user>/ckpts/<RUN_ID>/`（两云结构对称，等效桶） |

- **数据根注入**：yaml 是 repo 内唯一真源（随 CI 打包，**不要**再拷贝改写到 CFS 中转——
  1123 的 `orion_jobs` 做法已废弃）；部署差异用 `DATA_ROOT_DIR` env 覆盖
  （`download_data.py`/`warm_norm_stats.py` 直读，train.sh 自动转 launcher 参数）。
- **公用不动**：`/mnt/cfs/code`（基础设施）、`pretrain_models`、`tag_umi`、
  lakehouse 原始桶、`starvla_res`（CI zip）、`oss://algo-public0/orion/datasets/`
  （BOS→OSS 数据镜像，阿里 DLC 专用，orion 维护，1124 结论：不挪个人）。
- **umi-gripper 退役计划（第二阶段）**：个人产物已禁止写入；桶上仅剩两个公用源待迁移——
  `starvla_res/`（CI zip，需改 CI 配置）和 `Orion/pretrained/`（train.sh 段4 源，16GB×2）。
  迁移完成前 train.sh/自检仍从 umi-gripper 读这两处。
- 存量：`bos://umi-gripper/alex/` 下 1123 的两个 run 不迁移（已交付验证），仅作历史。

## 0.5 提交前必答的三个决策（缺一不提交）

1. **平台与全局 batch × 步数**——两平台的卡和显存不同,样本预算差一倍:

   | | 百度百舸 AIHC | 阿里 PAI-DLC |
   |---|---|---|
   | 卡型 | H800 **80G** (队列「训练-H卡」) | L20X **140G** (灵骏配额) |
   | 单卡 batch 定稿 | **16** (b32 OOM; Luke 1122 实跑) | **32** (0926 sweep 甜点) |
   | 50k 步全局样本 | 12.8M (≈256 全局 batch) | 25.6M (≈512) |
   | 提交机挂载 | CFS `/mnt/cfs2` (容器 `/mnt/cfs`) | CPFS `/mnt/data` |
   | 凭证 | aihc CLI + `/root/.bosenv` AK/SK | DSW 凭证服务 :7002 / OSS AK |

   做对比/复现实验时**两臂全局 batch × 步数必须一致**; H800 上要对齐 epoch 用
   100k 步或 grad-accum 2 (详见 baidu_training_assets.md §14.6)。
2. **robot_type 口径**：默认**绝对夹爪** `umi_2gripper_relative_6d_binocular`
   （2026-11-24 起；grip_rel 相对夹爪口径存疑，暂不作为默认）。位姿恒 SE(3) 相对。
3. **commit zip 是否已在云端**：统一入口默认强制检查（`--skip-zip-check` 跳过）；
   `--commit` 不传时 aihc 回退 3c768d9 / dlc 回退 latest——latest 会**静默**拉到别人的代码。

## 1. 统一提交（submit_train.sh）

```bash
bash docs/agent_skills/submit-training/submit_train.sh \
  --platform aihc \                # 或 dlc
  --run-id <RUN_ID> \
  --yaml <训练 yaml 路径> \
  --commit <sha> \
  --replicas 2 --max-steps 50000 --save-every 5000
```

自动处理：平台默认 batch、aihc 队列 (`aihcq-bvc0ttg63ytk`)、cpu/mem 160/2700、
BOS/OSS 凭证注入、DLC 的 `--cloud bos --mount-shared` + DATA_URI_REMAP。
`--` 之后的参数原样透传给平台 launcher（`--env K=V` 等）。
首次在机器上用 aihc：装 CLI（官方 BOS 直链）+ `aihc config --ak --sk --region cn-bj`。

## 2. 排队期：预下载数据（predownload_data.sh, prewarm 已含校验）

任务 rank0 会从 bos:// 直链拉数据；提前落到 CFS 让它启动时幂等跳过（store001 400 zip
≈25GB，预下 ~10 分钟，任务内省 10 分钟+）：

```bash
bash docs/agent_skills/submit-training/predownload_data.sh <任务 yaml>
```

⚠️ 本开发机 `/mnt/cfs` 是本地 overlay 不是 CFS；脚本自动改写到 `/mnt/cfs2`。

## 3. 监控（monitor_job.sh）

```bash
bash docs/agent_skills/submit-training/monitor_job.sh <job_id> [job_id2 ...]
# 5 分钟轮询, 状态变化记日志 (/tmp/aihc_monitor_*.log), 全部终态后退出并打 FINAL: 行
```

训练进度也可以直接看 CFS：`<run_root>/<RUN_ID>/<ts>/summary.jsonl` + `checkpoints/`。
Elastic 队列排队与队内任务数无关（资源在平台账号下），Created 数小时属正常
（Luke 1122 实测 11.7h；任务真正卡住的判断依据见 §4 症状）。

norm 启动自检（1124 起）：训练开始前会核对「已绑定 == 合并 norm == 落盘」，启动日志应出现
`[norm] ✓ 已绑定 == 合并 norm == 落盘`。看到 `[norm] 启动校验失败` 是代码主动终止训练，不是平台问题，
按报错里列出的键和子集排查（见 `baidu_training_assets.md` §7 第 5 条）。

## 4. 训后卡死补救（salvage_run.sh）

症状：CFS 已有 `final_model/` 但 job 一直 Running、master 无日志、无 `open_eval/`/
`report/`/BOS 产物 → 训后段挂死（1123 union 实锤，挂了 11h）。流程：

```bash
aihc job stop <job> -p aihc-serverless -q aihcq-bvc0ttg63ytk      # 先停, 释放卡
bash docs/agent_skills/submit-training/salvage_run.sh <instance_dir>
# 自动: 路径软链抹平 → 本机 A100 补开环评测 → 生成报告 → 上传 BOS (幂等)
```

若 loss 曲线缺失（train_stdout.log 未归档），从 AIHC 日志 API 按时间窗分段捞回
`Step N | action_dit_loss=... grad_norm=...` 行（单次 ≤1000 行，90 分钟窗约 700 行），
matplotlib 重画补进报告 §3。

## 5. 飞书报告发布

`bash scripts/feishu_publish.sh <instance_dir>`；lark-cli 用户身份（设备码登录，7 天）
或企业应用凭据（需 docx scope + 知识库协作者）。典型错误：10014（secret 旧）、
99991672（bot 缺 docx scope）。

## 6. 已知平台坑速查（详见 §14 十二条）

| 坑 | 一句话 |
|---|---|
| gang 永远 Pending | cpu/mem 申请超节点规格（已内建 160/2700）；队列空闲但任务不动 → 查控制台可调度实例分析 |
| 本机 /mnt/cfs ≠ CFS | 开发机上容器路径写不得，预下载/落盘一律 /mnt/cfs2 |
| hang 检测误杀/拖杀 | 下载期宽 (1440)、常规 8；真挂死最多拖 24h，看到 §4 症状直接 stop 补救 |
| 两臂数据目录隔离 | 共用 data_root_dir 会有并发下载竞争 |
| uv 拉 mirror 挂死 | 提交前 `bash scripts/dev/prebuild_venv.sh` 预建 venv |
| DLC 容器无 /mnt/shared | 加 `--mount-shared`（统一入口已带） |
| `[norm] 启动校验失败` | 训练被代码主动终止，不是平台问题；按报错排查（`baidu_training_assets.md` §7 第 5 条） |

## 7. venv 跨视角污染与修复 (1124 冒烟实锤, 必读)

- **容器 venv 不要在开发机上修**：开发机 `uv sync` 会把入口脚本 shebang / editable
  finder / activate 全部重写成开发机路径 (`/mnt/cfs2/...`), 容器内 `accelerate` 直接
  exit 127。误修后抢救：`.venv/bin` + `__editable___*.py` 全量
  `sed 's|/mnt/cfs2|/mnt/cfs|g'`。
- train.sh 段2 已内建防线 (1124)：复用前 **torch 审计** (残缺 venv 原地 sync 修复,
  不盲目复用)；sync 失败自动重试 (UV_HTTP_TIMEOUT 900)。
- `prebuild_venv.sh` 目录命名 (repo_<sha>_<zipid8>) 与 AIHC 容器云端 zip 口径
  (repo_<sha>) 不一致 → 预建 venv 不会被容器复用 (DLC 本地 zip 口径才一致)。
  prewarm 用 repo checkout 时以**容器建好的** repo_<sha> 为准。

## 8. 阿里 DSW 提交机适配 (1124 实测, dsw-571028 / RTX 4090)

- **网络**: `mirrors.aliyuncs.com`(内网端点)不可达,**`mirrors.aliyun.com` 公网域名可达**
  ——uv/pip 一律用后者; pypi.org 直连不稳, 大包会超时。
- **DLC 提交三件全通**: CPFS `/mnt/data` 已挂 + 凭证服务 `localhost:7002`(STS)+
  `scripts/dlc/launch_train.sh` 提交 canary → Succeeded。
- **存量坑已修** (d27e0a4): launcher 在无 `~/.ossenv` 的机器上
  `[ -f ] && grep` 命令替换非零 → pipefail+set -e 静默杀脚本 (`--dry-run` 都过不去)。
- **venv**: `UV_DEFAULT_INDEX=https://mirrors.aliyun.com/pypi/simple uv sync --python 3.10`;
  系统级 CPU 测试 (pytest / registry 扫描 / yaml 解析) 全过; 单卡 4090 24G 未做全训练冒烟
  (CPFS 无 pi05 权重 + 无 .ossenv, 需补权重或凭证后另行验证)。
