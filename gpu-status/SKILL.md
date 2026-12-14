---
name: gpu-status
description: 查询 GPU 显卡使用情况：每卡利用率/显存/温度/功耗、谁在用卡（进程→用户）、跑的什么训练脚本/入口/配置文件、按用户汇总占用、空闲卡清单，以及从训练日志估算剩余训练时间(ETA)；结果按固定模板输出（结论四问 + 摘要 + 7 段明细）。当用户说"看显卡/查 GPU/谁在用卡/显卡使用情况/谁在训练/训练的脚本/训练剩余时间/显存占用/GPU 利用率/找空闲卡"时使用。
---

# gpu-status：一屏看 GPU 使用情况（固定模板输出）

> 训练集群上多个人抢卡，出问题（OOM、占卡不跑、卡被谁占了、这版还要跑多久）时最常要的一屏信息。
> 本 skill 目录：`gpu_status.py`（采集 + 渲染固定模板）、`estimate_eta.py`（单任务 ETA）、`trainlog.py`（两者共用的日志解析）。
> 下文 `<skills>` 表示本集合在宿主仓库的位置。

**一句话流程**：跑 `gpu_status.py` → 按固定 9 段模板读 → **「结论」四行直接回答用户** → 需要细节点到对应段。

## 0. 铁律 / 核心判据

1. **先分清「本机」还是「云集群」**：本机有 nvidia-smi 直接跑 `gpu_status.py`；远程集群走平台 CLI（见 §5），本 skill 的脚本默认只查本机。
2. **输出必须按 §2 的固定模板**：9 段、段名、段序都不改；某段没数据就保留段并写 `(无: 原因)`，**不允许整段消失或另造格式**。
3. **「结论」四行是回答骨架**：谁在占卡 / 跑的什么 / 卡况 / 还剩多久。agent 直接引用这四行，再按需补细节；不要另写一套摘要。
4. **缺判据不编数**：ETA 依赖「当前步 / 总步 / 每步耗时」，缺一个就写「无法估算」，并给出补数据的命令。
5. **占卡进程的「身份」看 `/proc/<pid>`，不只看进程名**：`nvidia-smi` 只给 `python` 这种进程名，判断"谁在训练、跑的什么"必须拿到用户名 + 完整命令行（脚本入口 + 配置文件）。
6. **判断"占卡不跑"**：显存占用高但 `util` 长期 ~0，通常是训练挂死/卡在数据加载，不是真在算（模板 §7 会报 `STUCK`）。
7. **一台机器没 GPU 驱动时脚本要报错退出，不要假装成功**：`nvidia-smi` 报 "couldn't communicate" 说明本机无卡，换到有卡的节点再查。
8. **模板由脚本定义，人手不改**：改模板必须同时改 `SECTION_ORDER`、`selftest` 和本文件 §2；`--selftest` 不过就不要交付。

## 1. 标准流程（可直接复制的命令）

```bash
SK=<skills>/gpu-status

# 1) 完整一屏：采集 + 固定模板（默认采样 3 次 × 1s）
python3 $SK/gpu_status.py

# 2) 只想看模板长什么样（不碰硬件）/ 用样例自测模板与告警
python3 $SK/gpu_status.py --template
python3 $SK/gpu_status.py --demo

# 3) 过滤与降级
python3 $SK/gpu_status.py --user <用户名>      # 只看某人的进程/任务
python3 $SK/gpu_status.py --no-procs          # 跳过 /proc 命令行采集（快，只留进程名）
python3 $SK/gpu_status.py --no-eta            # 跳过日志发现与 ETA（最快）

# 4) 持续监控 / 结构化输出 / 复用旧快照
python3 $SK/gpu_status.py --watch 5
python3 $SK/gpu_status.py --json
python3 $SK/gpu_status.py --render <snapshot.json>

# 5) 改完脚本先自检（模板段序 / 空数据 / JSON 往返）
python3 $SK/gpu_status.py --selftest
```

常见查询组合：

| 想问的 | 命令 / 看哪段 |
|---|---|
| 现在卡被谁占着 | `gpu_status.py` → 「结论·谁在占卡」+ 第 3 段 |
| 我的训练脚本/配置对不对 | `--user <我>` → 第 2 段 `入口 (配置)` |
| 哪张卡是空的 | 第 4 段「空闲卡」 |
| 谁的显存吃得最狠 | 第 3 段「按用户汇总」 |
| 这版还要跑多久 | 「结论·还剩多久」+ 第 5 段 |
| 有哪张卡占着不跑 | 第 7 段 `[error] STUCK` |

退出码：`0` 正常；`1` 无可用 GPU 后端；`2` 参数错误；`3` 驱动在但设备不可见（容器/沙箱未透传）。

## 2. 输出模板（固定契约）

### 2.1 骨架

```text
GPU 状态报告 · gpu-status v3 · 模板 v1

=== 结论 ===
谁在占卡: <user> <N>卡/<M>G, ...
跑的什么: <user>: <script> (<config>)
卡况: <忙>/<总> 卡被占, 空闲卡: <GPU 列表或 无> | 显存合计 <M>G | 最高温度 <%>C
还剩多久: <任务> <HH:MM:SS> (预计结束 <HH:MM:SS>)

=== 摘要 ===
主机: ... | 显卡: N × <型号> (<M>G/卡) | 驱动: ... | 采样: 3 次 × 1.0s | <ISO 时间>
忙闲: ... | 用户: N 个 | 训练任务: N 个 | 告警: N 条 (error N)

=== 1) 显卡 ===      ← 表格：idx / 型号 / util / 显存(已用/总) / 占比 / 余量 / 温度 / 功耗 / pstate / 进程
=== 2) 进程与脚本 === ← 表格：GPU / PID / USER / 显存 / 运行 / rank / 入口 (配置)
=== 3) 按用户汇总 === ← 表格：USER / 卡数 / 显存合计 / 进程 / 最长运行
=== 4) 空闲卡 ===     ← GPU 编号清单 + 共几张
=== 5) 训练任务与 ETA === ← 表格：任务 / 当前/总步 / 进度 / 步时 / 已运行 / 剩余 / loss / val_loss / 预计结束
                          ← 每个任务下方一行：cfg / log / 总步数来源 / ETA 来源
=== 6) 磁盘 ===       ← 表格：挂载点/目录 / 总量 / 已用 / 占比 / 剩余
=== 7) 告警 ===       ← [level] CODE [GPU?] message
```

### 2.2 段与字段

| 段 | 必含信息 | 回答什么 | 没数据时 |
|---|---|---|---|
| 0 结论 | 四行固定标签：`谁在占卡:` `跑的什么:` `卡况:` `还剩多久:` | 一屏四问 | `(无: 原因)` |
| 摘要 | 主机 / 卡型×卡数 / 单卡显存 / 驱动 / 采样次数×间隔 / 采集时间；忙闲计数 / 用户数 / 任务数 / 告警数 | 数据何时、哪台、采样多久（可信度） | 主机的未知值写 `?` |
| 1 显卡 | idx、型号、util 均值(最低/最高)、显存已用/总、占比、余量、温度、功耗、pstate、进程数 | 每张卡忙不忙、显存够不够 | `(无: 未发现 GPU 设备)` |
| 2 进程与脚本 | GPU、PID、USER、显存、运行时长、rank、**入口脚本 (配置)** | 谁在跑、跑的哪个入口+配置 | `(无: 没有进程占卡)` |
| 3 按用户汇总 | USER、卡数、显存合计、进程数、最长运行 | 每人占多少 | `(无: 没有可汇总的占卡用户)` |
| 4 空闲卡 | GPU 编号清单、可用张数 | 能不能立刻用卡 | `(无: N/N 卡全忙)` |
| 5 训练任务与 ETA | 任务、当前/总步、进度、步时、已运行、剩余、loss、val_loss、预计结束；来源行 | 这版还要跑多久、数据哪来的 | `(无: 进程里没有脚本入口/配置…)` |
| 6 磁盘 | 目录、总量、已用、占比、剩余 | 还能不能存 checkpoint | `(无: 没有可统计的日志目录…)` |
| 7 告警 | `[level] CODE [GPU] message` | 需要立刻处理的事 | `(无: 未触发任何告警)` |

字段口径（写回答时别改）：

- 显存统一 **G（GiB）**，`nvidia-smi` 给 MiB 时脚本已换算；别把 MiB 和 G 直接对比。
- util 是**采样均值**，括号里是 `最低/最高`；单次采样在 step 边界掉到 30% 属正常。
- 时长表格用短格式 `11h37m`，结论/ETA 用 `HH:MM:SS`；「预计结束」是本地时钟。
- `loss` / `val_loss` 保留脚本给的位数或科学计数，不四舍五入成 0。
- `(无: …)` 是**空值占位**，不要改写成「暂无数据」「N/A」，也不要删掉这一段。

### 2.3 agent 怎么转述（硬性）

1. 回答用户时**先抄「结论」四行**（可把 `<user>` 换成人名，数字保持）；用户只问一个点（如"还有多久"）时，引用对应那一行即可。
2. 需要展开时，**按段引用**，保持段名（如「第 5 段 训练任务与 ETA」）；不要自创「用户占用表」这类段名。
3. 长表格可只贴相关行（用 `…` 表示省略），但**表头与段标题要保留**。
4. 结论里每个数字都要带单位（卡 / G / % / C / 时长）；不要写"卡挺满的"这种无量化表述。
5. 数据为 `(无: …)` 时照实说"没有"，并给出补数据命令（如 `--log`、`--max-steps`），不要猜。
6. `--user` 只筛「进程 / 用户汇总 / 任务 / 结论」，**显卡、磁盘、告警仍是全局**；摘要里的「筛选」行说明了这一点，转述时别漏。

### 2.4 JSON 契约（`--json`）

- `schema_version=3`、`template_version=1`；以 `--json` 输出为准，字段只增不改。
- 顶层必需键：`schema_version` `template_version` `tool` `collected_at` `host` `gpus` `procs` `users` `idle_gpus` `jobs` `disks` `alerts` `filters`。
- 任务（`jobs[]`）带来源字段：`max_steps_source` / `step_time_source` / `eta_source`，用于解释 ETA 可信度。
- `--json` 存盘后可用 `--render <file>` 离线重渲染；旧版本快照会打 `WARN`，缺字段按空值渲染（段不会少）。
- 需要脚本二次消费时用 JSON；需要给人/给 agent 看时用模板，不要自己拼半套。

### 2.5 模板自检

```bash
python3 $SK/gpu_status.py --selftest    # 解析 + 段名/段序 + 空数据 + --user + JSON 往返
python3 $SK/gpu_status.py --template    # 空骨架，段必须与 §2.1 一致
python3 $SK/gpu_status.py --demo        # 有数据的样子（含 STUCK 告警）
```

段名/段序只在脚本的 `SECTION_ORDER` 里定义；**新增/改名段落 = 破坏契约**，必须同步改 `selftest` 与本文件。

## 3. 估算剩余训练时间（estimate_eta.py）

```bash
SK=<skills>/gpu-status

# 直接给日志文件（自动识别当前步 / 步时 / 总步数）
python3 $SK/estimate_eta.py <日志路径> --max-steps 50000

# 自动找日志：给目录或进程 pid（取最新训练日志；summary.jsonl 用来补 val_loss）
python3 $SK/estimate_eta.py --auto <训练实例目录> --max-steps 50000
python3 $SK/estimate_eta.py --auto <训练进程 pid> --max-steps 50000

# 日志里没有总步数/步时信息时手动补；模板骨架；自检
python3 $SK/estimate_eta.py <日志> --max-steps 50000 --step-time 4.1
python3 $SK/estimate_eta.py --template
python3 $SK/estimate_eta.py --selftest
```

固定 3 段模板：

```text
训练进度与 ETA · estimate_eta · 模板 v1

=== 结论 ===
任务: <run_id> | 进度: <当前>/<总> (<%>) | 剩余: <HH:MM:SS> | 预计结束: <HH:MM:SS>

=== 1) 进度 ===
日志 / 当前步 / 总步数 / 每步耗时 / 速度 / 进度 / 剩余时间 / 预计结束

=== 2) 数据来源 ===
总步数来源 / 步时来源 / ETA 来源 / 日志更新 / summary(val_loss)
```

判据（跨框架，与 `gpu_status.py` 共用 `trainlog.py`）：

- **当前步**：日志里最后一个 `Step N` / `step N` / `iter N`（含 jsonl 的 `"step": N`）。
- **每步耗时**：依次找 `timing/model=` → `step_time=` → `Ns/step` → `Nms/step`；都没有则用相邻 step 行的时间戳差反推。
- **总步数**：命令 `--max-steps` > 日志 `max_steps=`/`MAX_STEPS=`/`--max-steps N` > 日志头 `steps=NNN` > 训练配置 `max_train_steps` > 文件名 `Nstep`/`Nk`。
- **tqdm 兜底**：日志有进度条 `[已用<剩余]` 时，缺步时也能给剩余时间，来源会标 `tqdm 进度条兜底`。

> 只有「当前步 / 总步 / 步时」三者齐了 ETA 才可信；缺一个时模板会写「无法估算」并提示补数据，**不要编数**。

## 4. 常见踩坑（现象 | 原因与处理）

| 现象 | 原因与处理 |
|---|---|
| `nvidia-smi` 报 "couldn't communicate with the NVIDIA driver" | 本机没装驱动/无卡；换有卡节点，或走 §5 远程 CLI 查集群（退出码 3 表示驱动在但设备不可见） |
| 进程名全是 `python`，看不出跑的是啥 | 正常；看第 2 段 `入口 (配置)`，或 `--full` 看完整命令行 |
| 某卡显存占满但 util 一直是 0 | 训练挂死/卡数据加载；看第 7 段 `STUCK`，结合日志判断，必要时 stop 释放卡 |
| 显存单位混用 | `nvidia-smi` 给 MiB，模板统一 G；对比时别拿 MiB 和 G 直接比 |
| ETA 估出来差很多 | 冷启动/编译/数据预热期步时被拉高；脚本默认读日志尾部 400KB，取最近一段更准；看第 5 段「总步数来源」确认总步数没串 |
| `estimate_eta.py` 说"找不到 Step 计数" | 日志格式不含 `Step N`；用 `--auto <训练目录>` 重新发现，或直接给含步数的那份日志 |
| 一个用户同时多个 PID 占卡 | 训练 + 数据加载 + eval 都算他头上；第 3 段是合计，看单进程用第 2 段 |
| 输出少了某一段 / 段名变了 | 模板被手改或脚本回退；跑 `--selftest`（段名段序）+ `--template`（空骨架）定位，正常输出必须 9 段 |
| `--render` 旧快照出现 `WARN` | `schema_version` 与当前不符；缺字段按空值渲染，建议重新 `--json` 采集 |
| `--user` 之后卡况还是全局 | 设计如此：只筛进程/任务/用户汇总；显卡、磁盘、告警是整机视角 |

## 5. 项目约定（远程云集群，用 <占位符> 填）

> 通用逻辑在 §0–§4；这里只写「远程查 GPU」的平台命令。本机脚本 `gpu_status.py` 只查本机，不查集群。

### 5.1 远程集群查「谁在训练」

| 平台 | 查任务列表 | 查单任务状态 |
|---|---|---|
| 平台 A（<p1>，如百度百舸） | `<cli> job list -p <pool> -q <queue>` | `<cli> job get <job_id> -p <pool> -q <queue>` |
| 平台 B（<p2>，如阿里 DLC） | `<cli> list` | `<cli> get <job_id>` |

任务名里通常带 `run-id` 与提交人信息；从任务列表能看出「谁提交了哪个 run-id、跑在哪些节点」。

### 5.2 远程节点本机查卡（进到训练容器/节点后）

```bash
# 进入目标节点（平台 CLI 有 exec / logs 等入口），然后照 §1 跑：
python3 <skills>/gpu-status/gpu_status.py
```

### 5.3 本项目日志格式（ETA 用的真实字段）

| 项 | 值 |
|---|---|
| Step 行格式 | `Step <N> \| action_dit_loss=<x> grad_norm=<y> timing/data=<d> timing/model=<m>` |
| 每步耗时字段 | `timing/model=<秒>`（`estimate_eta.py` 会自动抓这个字段） |
| 总步数来源 | 日志头 `steps=` / 提交参数 `<max-steps>` / 配置 `max_train_steps`（模板第 5 段会标来源） |
| summary 文件 | `<run_root>/<RUN_ID>/<ts>/summary.jsonl`（`val_loss` 从这里取） |

填完删掉本模板说明，把 `<...>` 换成真实取值。远程集群的命令与 `<pool>`/`<queue>`/`<cli>` 以 `<training-guide>` 文档为准。
