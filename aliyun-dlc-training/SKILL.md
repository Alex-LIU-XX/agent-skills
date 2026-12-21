---
name: aliyun-dlc-training
description: 阿里云 PAI-DLC 训练挂载与提交：先强制复验 storage-planning、train-infra 两个前置 skill 和 SwanLab API 核对，再把模型/数据/代码/产物挂载、DLC 镜像/配额/命令写进一份 YAML，向使用者展示并取得明确确认；确认后按文件哈希锁定并提交 DLC PyTorchJob。当用户说「挂到阿里云 DLC 训练」「上 DLC 训练」「DLC 挂载训练」「把模型挂载到阿里云训练」「提交阿里云训练」时使用。
---

# aliyun-dlc-training：先过三道门禁，再确认 YAML，最后挂载训练

> 这个 skill 解决的是「代码已能训练，但要安全地挂到阿里云 DLC」这一段：
> **storage-planning 已用 → train-infra 已审核 → SwanLab API 已核对 → 生成 YAML → 使用者确认 → 按确认哈希提交**。
>
> 本目录：`SKILL.md` / `templates/dlc-training-plan.yaml` / `scripts/validate_plan.py` 等。
> 占位符：`<skills>` 是本集合在宿主仓库的位置，`<repo>` 是训练仓库根，`<training-config>` 是训练 YAML，
> `<train-script>` 是训练 bash 启动器，`<logger-file>` 是 SwanLab 调用所在源码/logger，
> `<plan-yaml>` 是本次生成的 DLC 训练计划。所有这些值都从实际仓库读取，**不要在本文里写死项目路径**。

## 0. 铁律 / 核心判据

1. **三道门禁缺一不可，全部通过才允许生成可提交的 plan。**

   | 门禁 | 必须满足 | 证据 |
   |---|---|---|
   | storage-planning | `<repo>/docs/storage.md` 存在；`check_storage.sh` 返回 0；有 WARN 必须向使用者说明 | storage 文档 + 当前校验 |
   | train-infra | 已按 `train-infra` 审核训练入口、YAML 生效值、模型权重加载、启动器、存储合规、最终报告 hook、开环测试；审核记录锁定文件和 commit | `train-infra-review.json` |
   | SwanLab API | 实际调用与训练环境安装的 SwanLab 签名一致；`init(mode=disabled) → log → finish` 运行探针通过 | `swanlab-api-check.json` |

   任何一项缺失、失败或过期，都**停在当前步**，不要用「先提交再说」绕过。
   没有 `docs/storage.md` 就先调用 `storage-planning`；没有 train-infra 审核就先调用 `train-infra`；
   SwanLab 核对不过就先修代码或调用方式。

2. **先展示，后确认，再提交。** 生成 YAML 后必须把**完整 YAML + 关键摘要**展示给使用者，
   并取得明确同意；同意后只能由 `approve_plan.py` 写一份与当前文件哈希绑定的确认记录。
   任何一次修改 plan（包括改一个挂载路径、镜像、命令、门禁证据）都会让旧确认失效，
   必须重新展示、重新确认，不能用旧记录提交。

3. **YAML 是「挂载 + 提交」计划，不是第二份训练超参。** 训练超参的唯一真源仍是
   `<training-config>`；本 skill 用 `config_sha256` / `launcher_sha256` 把它锁住，避免
   确认后偷偷改配置。模型权重必须显式挂载（`role: model`）且覆盖 `training.model_weights_path`；
   数据集、代码、产物根也要落在各自的挂载角色内。

4. **密钥不落 YAML。** 只允许在 `dlc.secret_envs` 写环境变量名（如 `SWANLAB_API_KEY`），
   提交时从宿主环境读取并以 DLC 私有环境变量注入。计划里的 `dlc.env` 只放非敏感值。
   `validate_plan.py` 会拒绝疑似密钥字段。

5. **没有确认记录，不能真实提交。** `submit_dlc.py` 默认是脱敏 dry-run；只有 `--submit`
   且确认记录哈希匹配时才调用 DLC CreateJob。dry-run 不需要确认记录，但会明确提示；
   真实提交必须同时有：使用者已确认、`approve_plan.py` 记录、宿主环境有 secret 变量、
   DLC 凭证可用。

6. **代码必须真的在容器里。** `training.container_code_root` 要么被 `role: code` 的挂载覆盖
   （`code_delivery: mount`），要么明确声明代码已打进镜像（`code_delivery: image`，镜像需含
   `repo_commit` 对应代码）。`training.command` 是容器内命令，不能依赖宿主路径；
   代码未同步/未进镜像就直接提交，DLC 会在启动后立刻失败。

7. **不要把审核记录当形式。** `record_train_infra_review.py` 需要显式传
   `--confirm-train-infra-reviewed`；它不会替你执行 train-infra，也不会凭空证明代码安全。
   审核必须真的按 `train-infra` 做过：YAML 生效值对账、权重加载、启动器、存储、最终报告、开环测试。

8. **验证脚本失败就停下来。** `validate_plan.py` 的 FAIL、SwanLab 核对器的 FAIL、
   `approve_plan.py` 的校验失败、`submit_dlc.py` 的确认/secret/凭证失败，都要原样报告，
   不要用改脚本、删检查、跳过门禁的方式“解决”。

## 1. 标准流程（按顺序，逐步留证据）

### Step 0 · 先使用 storage-planning

```bash
REPO="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
bash <skills>/storage-planning/scripts/check_storage.sh --doc "$REPO/docs/storage.md"
bash <skills>/storage-planning/scripts/storage_stats.sh
```

- 文档不存在 → 按 `storage-planning` 的首次配置流程询问并生成，**不要自己猜路径**。
- 返回 1/2 → 先修存储规范，不能进入下一步。
- 有 `[WARN]`（如数据集/权重错放）→ 列给使用者并确认是否处理；确认前不要静默忽略。
- 记下：`root`、分类目录、模型权重/数据集/冒烟/产物目录；后面的 `model`、`dataset`、`output`
  挂载必须和这些分类职责一致。

### Step 1 · 用 train-infra 审核代码，并记录审核证据

先按 `train-infra` skill 完整审计，至少确认：

- `<training-config>` 是参数唯一真源，关键项实际生效；effective config 已落盘；
- 预训练/模型权重确实通过 YAML 加载，而不是缓存或默认值；
- `<train-script>` 是 bash 启动器，有前置检查、日志、`DRY_RUN`/`SMOKE` 等必要能力；
- 权重/数据集/冒烟/报告路径符合 `docs/storage.md`；
- 训练结束（成功/失败）会自动生成固定最终报告，且包含开环测试。

审核通过后，把审核结果写成 DLC 计划可校验的 JSON。注意这里填的 **是容器内路径**，
不是宿主路径；它们必须和后面挂载及训练 YAML 里的路径一致。

```bash
python3 <skills>/aliyun-dlc-training/scripts/record_train_infra_review.py \
  --repo "$REPO" \
  --config <training-config> \
  --launcher <train-script> \
  --effective-config <effective-config-snapshot> \
  --model-weights-path <container-model-path> \
  --dataset-path <container-dataset-path> \
  --run-root <container-run-root> \
  --final-report-hook <report-hook-path-or-command> \
  --open-loop-command <open-loop-command> \
  --reviewed-by <reviewer-or-agent> \
  --confirm-train-infra-reviewed
```

默认写到 `<repo>/docs/dlc/train-infra-review.json`（可用 `--out` 改）。
脚本会计算 config/launcher/effective-config/storage 文档的 sha256，核对 commit/dirty，
并做 `bash -n <train-script>` 和 storage 复验。**记录和审核不一致时先修 audit，不要手改 JSON。**

> 如果审核发现某一步没做（例如没有 effective config 或模型权重加载未验证），回到
> `train-infra` 补齐；不要在这里用假路径/假哈希凑记录。
>
> `docs/dlc/` 下的审核记录、API 证据、plan 和 approval 是技能产物，默认不参与
> `repo_dirty` 判定；但代码/config/launcher 的真实改动仍会被检测。若把这些证据文件
> 提交成新的 commit，HEAD 会变化，需要重新记录审核/重新生成计划。

### Step 2 · 确认 SwanLab 是正确 API

用**训练环境实际使用的 Python**（不是随便的系统 python）检查调用源码：

```bash
python3 <skills>/aliyun-dlc-training/scripts/check_swanlab_api.py \
  --repo "$REPO" \
  --python <training-python> \
  --file <logger-file> \
  --out <repo>/docs/dlc/swanlab-api-check.json
```

该脚本做两件事：

1. 静态解析 `swanlab.init/log/finish/login` 等调用，和安装版本的函数签名逐项比对；
   会识别 `import swanlab as ...`、`from swanlab import init`、`self._swanlab = swanlab`
   这类常见封装，以及 `dict(...)` + `**kwargs` 的参数构造。
2. 在同一个 Python 里跑无网络的 `swanlab.init(mode="disabled") → swanlab.log(...) →
   swanlab.finish()` 探针，证明当前版本这些 API 真实可用。

核对通过的判据：`status=passed`、runtime probe `passed`、至少覆盖 `swanlab.init` 和
`swanlab.log`；`finish` 缺失会给警告；动态 `**kwargs` 或未显式传 `project` 也会警告，
应逐条确认而不是忽略。

本 skill 已用 **SwanLab 0.9.2** 实测过下列形态（以安装版本签名为准）：

```python
import swanlab

swanlab.login(api_key=os.environ["SWANLAB_API_KEY"], save=True)
swanlab.init(
    project="<project>",
    name="<run-name>",
    log_dir="<run-log-dir>",
    mode="online",
    workspace="<org-username>",   # 可选；是组织 username，不是昵称
)
swanlab.log({"train/loss": loss}, step=step)
swanlab.finish()
```

- `log_dir` 不是 `logdir`；`workspace` 只填组织 username（不填即个人空间）。
- DLC 容器是非交互环境；online 模式必须在提交时注入 `SWANLAB_API_KEY`，不能依赖
  首次交互式 `swanlab login`。
- 如果 `check_swanlab_api.py` 报错，修真实调用；不要改 evidence JSON 绕过。

### Step 3 · 生成 DLC 计划草稿

```bash
python3 <skills>/aliyun-dlc-training/scripts/new_plan.py \
  --repo "$REPO" \
  --run-id <run-id> \
  --training-config <training-config> \
  --launcher <train-script> \
  --logger-file <logger-file> \
  --swanlab-project <project> \
  --swanlab-mode online \
  [--swanlab-workspace <org-username>] \
  --out <plan-yaml>
```

脚本会复验三个门禁、读取审核记录、算好所有哈希并生成 `<repo>/docs/dlc/plans/...` 草稿。
**草稿里的 DLC 自身参数（镜像、资源配额、VPC、挂载 URI、容器路径、启动命令）仍是 `<...>` 占位符**，
需要从项目现有 DLC 启动器/平台事实填入；不要凭记忆编资源 ID 或镜像。

填写时遵守：

- `training.config` / `training.launcher` 必须是 train-infra 审核过的宿主文件；脚本会锁哈希。
- `training.container_code_root`、`training.container_config`、`training.command` 必须是**容器视角**；
  `command` 里不要出现宿主 `$PWD` 或宿主绝对路径。
- `training.model_weights_path` 必须落在 `role: model` 的挂载路径下；`training.dataset_path` 落在
  `role: dataset`；`training.run_root` 落在 `role: output` 且权限 `rw`。
- `role: code` 挂载要覆盖 `container_code_root`；训练 YAML 要在挂载目录，或 image 模式下的代码根中。
- 模型/数据集建议 `ro`；产物根必须 `rw`。如果模型权重目录被设成 `rw`，校验器会给警告。
- CPFS/NAS 挂载通常需要同时填 `vpc_id` / `switch_id` / `security_group_id`；缺一个都会 FAIL。
- 镜像必须能拉到；`code_delivery=image` 时镜像里必须真的包含 `repo_commit` 对应代码，
  否则改用 `code_delivery=mount` 并同步代码到共享存储。
- SwanLab key 只写变量名到 `dlc.secret_envs`；`tracking.swanlab.api_key_env` 要和它一致。
- `metadata.repo_dirty=true` 时必须在 `metadata.dirty_reason` 写出为什么这份未提交代码仍可复现；
  否则不要提交，先 commit。

### Step 4 · 校验并展示

```bash
python3 <skills>/aliyun-dlc-training/scripts/validate_plan.py <plan-yaml>
```

必须看到 `RESULT: PASS`。随后向使用者展示：

1. plan 文件路径；
2. `validate_plan.py` 输出的摘要（镜像、资源、挂载、容器路径、三门禁状态）；
3. **完整 YAML 全文**（用 read 工具读出来，原样贴出，不要只给文件名或摘要）。

然后用 `ask_user_question` 问一次，问题要明确：

> `这份 DLC 训练计划是否确认？确认后将按该 YAML 挂载模型/数据/代码，并提交阿里云 DLC 训练。`

选项至少包含：

- `确认并继续提交（推荐）` —— 只有这一项才进入 Step 5；
- `先修改计划` —— 结束本轮，不要写确认记录；改完重新校验、重新展示、重新确认。

展示阶段建议先跑一次脱敏 dry-run（不需要确认记录，不会提交），把渲染出的 DLC 请求给使用者
参考；如果展示阶段改了 YAML，必须重新校验再展示。

```bash
python3 <skills>/aliyun-dlc-training/scripts/submit_dlc.py <plan-yaml> --dry-run
```

### Step 5 · 锁确认记录（只在使用者明确同意后）

```bash
python3 <skills>/aliyun-dlc-training/scripts/approve_plan.py <plan-yaml> \
  --approved-by <user-or-agent> \
  --user-confirmed
```

`--user-confirmed` 不是形式参数：它代表你已经在对话里拿到了使用者的明确确认。
脚本会再跑一次完整校验，并写 `<plan-yaml>.approval.json`，记录当前 plan 的 sha256。
如果使用者说的是“先看看/先别提交/我要改”，**不要运行这个命令**。

### Step 6 · 真实提交

提交前在宿主环境提供 secret（不要把值贴到对话、YAML 或命令行历史里）：

```bash
# 例：从已存在的凭据文件安全加载，或由使用者/平台注入环境变量
set -a
. <swanlab-env-file>       # 文件里应有 export SWANLAB_API_KEY=...
set +a
```

DLC 凭证按以下顺序读取：`ALIBABA_CLOUD_ACCESS_KEY_ID/SECRET`（或 `ALIYUN_ACCESS_KEY_ID/SECRET`）
→ DSW 内置凭证服务 `DLC_CREDENTIALS_URI`（默认 `http://localhost:7002/api/v1/credentials/0`）。
凭证需要 `CreateJob` 权限；只有读权限会报 Forbidden。

提交脚本使用阿里云 PAI-DLC Python SDK（`alibabacloud_pai_dlc20201203`）；当前 Python 没装时
会自动用 `uv run --with` 临时拉取（需要网络与 `uv`）。不用 `uv` 的机器请先安装该 SDK。

```bash
python3 <skills>/aliyun-dlc-training/scripts/submit_dlc.py <plan-yaml> --submit
```

成功后记录输出的 `JOB_ID` 和 `CONSOLE`。首次提交建议保留 `--json-out <file>` 的脱敏请求，
方便核对镜像/挂载/命令；`--json-out` 写出的永远是脱敏版本，不包含 secret 值。

### Step 7 · 提交后

- 用平台 CLI/控制台查看任务状态与日志；训练指标按 `tracking.swanlab` 的 project/workspace
  核对是否落到正确账号或组织。
- 本次训练若需要纳入对话内训练台账，按 `training-status` skill 记录。
- 训练完成后的固定最终报告、权重位置、数据集、开环结果按 `train-infra` 的要求验收；
  DLC 只负责把训练挂起来，不替代训后验收。

## 2. 计划 YAML 字段说明

完整模板见 `templates/dlc-training-plan.yaml`。核心字段：

| 字段 | 含义 / 判据 |
|---|---|
| `training.config` / `config_sha256` | 训练 YAML 真源；train-infra 审核过，哈希锁定 |
| `training.launcher` / `launcher_sha256` | 训练 bash 启动器；参数入口，哈希锁定 |
| `training.container_code_root` | 容器内代码根；mount 模式需被 `role: code` 覆盖，image 模式需在镜像里 |
| `training.container_config` | 容器内训练 YAML 路径；不能填宿主路径 |
| `training.command` | DLC `UserCommand`，容器内实际启动命令 |
| `training.model_weights_path` | 容器内模型权重路径；必须落在 `role: model` 的挂载下 |
| `training.dataset_path` | 容器内数据路径；必须落在 `role: dataset` 的挂载下 |
| `training.run_root` | 容器内产物根；必须落在 `role: output` 且 `rw` 的挂载下 |
| `gates.*` | 三个门禁及其证据文件、哈希；任一 `status` 不是 `passed` 都拒绝 |
| `dlc.region` / `endpoint` | 阿里云区域与 PAI-DLC endpoint |
| `dlc.resource_id` / `image` | 灵骏/资源配额与训练镜像；不要编造 |
| `dlc.replicas` / `gpus` / `cpu` / `memory` / `shared_memory` | 任务规模与单节点规格 |
| `dlc.vpc_id` / `switch_id` / `security_group_id` | VPC 三件套；CPFS/NAS 挂载通常必需 |
| `dlc.mounts[]` | `name/role/uri/mount_path/access`；角色 `model/dataset/code/output/...` |
| `dlc.env` | 非敏感环境变量；疑似 secret 的 key 会被拒绝 |
| `dlc.secret_envs` | 提交时从宿主环境注入的变量名列表，不写值 |
| `tracking.swanlab` | project/run_name/mode/workspace/api_key_env/logger_file；用于确认归属与 API 证据 |
| `metadata.repo_commit` / `repo_dirty` / `dirty_reason` | 代码版本与干净度；必须是真实值 |

校验器会检查：占位符、疑似密钥、gate 状态与哈希、证据文件当前哈希、当前 commit/dirty、
config/launcher/effective-config 哈希、DLC 参数范围、VPC 完整性、挂载路径唯一性与覆盖关系、
模型/数据/产物的角色与读写权限、代码交付方式、SwanLab API 证据与 logger 文件覆盖等。

## 3. 常见踩坑

| 现象 | 原因与处理 |
|---|---|
| 还没 `docs/storage.md` 就生成 plan | 先走 `storage-planning` 首次配置；不要猜路径 |
| train-infra 只是口头说“看过了” | 必须有 `train-infra-review.json` 且哈希对得上；先回 `train-infra` 做真实审核 |
| `check_swanlab_api.py` 报 `logdir` / `project_name` | 用了旧/错参数；改成当前签名里的 `log_dir` / `project`，重新跑 evidence |
| evidence 里记录了旧 commit 或旧源码 | 重跑 `check_swanlab_api.py`；plan 校验会比较 evidence 的 repo_commit 和文件哈希 |
| 把 `SWANLAB_API_KEY` 写进 `dlc.env` | 校验器拒绝；只写变量名到 `dlc.secret_envs`，提交时由宿主环境注入 |
| 模型路径不在任何挂载下 | `training.model_weights_path` 必须落在 `role: model` 的 `mount_path` 下；检查挂载 URI/路径 |
| 产物根挂成 `ro` / 挂到 model 目录 | 用独立 `role: output` + `access: rw`；模型/数据尽量 `ro`，避免误写 |
| 容器里命令找不到训练 YAML | `container_config` 要填容器内实际路径，并确认 config 已被挂载或打进镜像 |
| 代码没同步到共享盘 | `code_delivery=mount` 时先同步；否则容器里只有旧代码/没有代码 |
| 镜像不含新代码 | `code_delivery=image` 时必须重新构建并核实 commit；不确定就改用 mount |
| 仓库 dirty 但 plan 说 clean | 校验器比较当前 git 状态会 FAIL；提交前 commit，或如实填 dirty_reason 并让使用者确认 |
| plan 确认后被改了一个字 | `.approval.json` 的哈希失效；必须重新展示、重新确认、重新 approve |
| 提交时 secret 环境变量缺失 | 先在宿主环境中加载正确凭据文件；不要写进 YAML 或聊天记录 |
| DLC 返回 Forbidden | 当前凭证没有 `CreateJob` 权限；DSW 凭证服务只有读权限时改用有权限的静态 AK |
| 使用 `workspace` 后曲线仍未进组织 | 填的是组织 **username** 不是昵称；检查 `SWANLAB_WORKSPACE`/`tracking.swanlab.workspace` 与 key 所属账号 |
| dry-run 里出现 `<redacted:...>` | 正常：dry-run 永远脱敏；只有 `--submit` 才读取 secret 值 |
| 想绕过确认直接传 `--submit` | 没有 `.approval.json` 或哈希不匹配会拒绝；先完成展示与确认 |
| 训练启动命令用宿主 `$PWD` | 容器里没有宿主路径；改成容器内绝对路径/cd 后的命令 |

## 4. 项目约定（用 `<占位符>` 填，填完删掉模板说明）

> 通用方法在 §0–§3；这里只记录本仓库/本团队的 DLC 平台事实和固定位置。
> 不要把这些值写回 §0–§3，也不要把真实密钥写进本文件。

| 项 | 本仓库取值 |
|---|---|
| 训练 YAML | `<training-config>`（train-infra 审核的唯一真参源） |
| 训练启动器 | `<train-script>`（train-infra 审核过的 bash 启动器） |
| effective config 快照 | `<effective-config-snapshot>` |
| SwanLab logger/API 文件 | `<logger-file>`（`check_swanlab_api.py --file`） |
| SwanLab project / workspace | `<project>` / `<org-username-or-empty>` |
| DLC region / endpoint | `<region>` / `<endpoint>` |
| DLC resource_id / image | `<resource-id>` / `<image>` |
| DLC VPC 三件套 | `<vpc-id>` / `<switch-id>` / `<security-group-id>` |
| 模型权重挂载 | `<model-uri>` → `<model-mount-path>`（`ro`） |
| 数据集挂载 | `<dataset-uri>` → `<dataset-mount-path>`（`ro`） |
| 代码挂载或镜像交付 | `<code-uri>` → `<code-mount-path>`，或 `<image>` 已含 commit |
| 产物挂载 | `<runs-uri>` → `<runs-mount-path>`（`rw`） |
| 容器内代码根 / 训练 YAML | `<container-code-root>` / `<container-config>` |
| SwanLab 凭据文件（仅宿主，不入库） | `<swanlab-env-file>`（提供 `SWANLAB_API_KEY`） |
| DLC 启动器参考（只读事实，不复制密钥） | `<project-dlc-launcher>`（用于核对镜像/资源/挂载） |

---

自测：`python3 <skills>/aliyun-dlc-training/tests/selftest.py`（使用临时仓库与假 SwanLab 包；
开发时另用真实 SwanLab 0.9.2 训练环境验证过 `check_swanlab_api.py`）。
