---
name: batch-eval
description: 仿真基准的批量评测流程：权重转换 → 单卡冒烟 → 多卡分片正式评测 → 读 summary → 配对判读，附提交参数、分片进度陷阱、误差量级门槛与踩坑表。当用户说「批量评测」「跑评测」「评测报告」「成功率对比」「分片评测」「评测结果怎么读」「两个权重对比」时使用。
---

# batch-eval：批量评测（分片跑 → 汇总读 → 配对判）

> 一句话：批量评测的难点不在"跑起来"，而在**跑对口径、看对分母、判对差异**。
> 一个数字（宏观成功率）背后是"哪个模式、多少 episode、同一作业还是跨跑次"这三件事。
> 本 skill 目录：`eval_progress.py`（实时进度）、`paired_compare.py`（配对判读）。
> 下文 `<skills>` 表示本集合在宿主仓库的位置，文中数字均为**量级参考**。

## 0. 铁律（违反任一条，数字作废）

1. **只报官方口径的宏观指标，并附 episode 数**：`macro_success_rate` + `episodes`。
   其它模式、其它 episode 数的成功率不能和历史数字混着报。
2. **同一作业内比较**：两个权重/两个检查点放进**同一个作业**、同一份种子与统计量。
   跨跑次对比不可比（见 §6）。
3. **部分结果不下结论**：跑到一半的 `progress.json` 只能估 ETA，不能当成功率。
4. **一组权重一个目录**：转换产物不复用；原始与影子（EMA）权重各转一份，命名带后缀。
5. **先算误差量级再谈差异**：整体几千条 episode 的宏观误差就在 ±1 pp 量级，
   1 pp 以内的差不是结论。

## 1. 角色与产物（先认清楚谁产出什么）

| 角色 | 职责 | 失败时的症状 |
|---|---|---|
| 权重转换器 | 把训练检查点转成"策略服务能直接加载"的目录（配置文件 + 权重 + 统计量目录） | 加载报"统计量找不到"；两组数字一模一样 |
| 策略服务 | 每卡一个，喂观测、收动作 | 启动即超时（多分片并发拉资产） |
| 分片 worker | 每卡一个分片，跑本分片的队列条目、写 `progress.json` | 某分片静默退出，最后没有汇总 |
| 汇总器 | 把各分片的完成记录合成 `summary.json` | 有分片日志、没有 `summary.json` |
| summary | 唯一可报数的产物 | 字段缺失 / `episodes` 不对 |

```
<out-root>/
  <tag>-<suite>.shard0.log … <tag>-<suite>.shard<N-1>.log   # 每片完整日志
  <tag>-<suite>/
    shard0/{progress.json, metrics.json, events.jsonl, queue/}
    shard1/…
    summary.json                                            # ← 汇总，只认这个
  <tag2>-<suite>/…
```

## 2. 五步流程（每步都有成功标志）

```bash
# 1) 转换：一个检查点 → 一个可加载目录（一组权重一个目录，别复用）
<convert-cmd> --ckpt <run>/checkpoints/<step>/<weights>.pt \
  --input-norm-stats <stats-file>.json \
  --output-model <model-root>/<tag>/<step> \
  --output-norm-stats <model-root>/<tag>/<step>/<stats-relpath>.json \
  --config-name <policy-config> --dtype bf16
#    成功标志：打印 Converted … N tensors；ls 看到 配置文件+权重文件+统计量目录

# 2) 冒烟：新权重/新镜像必做，1 卡 1 任务 1 episode
<submit> --name smoke-<tag> --mode smoke --gpus 1 --checkpoint <model-root>/<tag>/<step> --wait
#    成功标志：<out-root>/smoke-<tag>/shard0/progress.json 里 successes ≥ 1

# 3) 正式评测：一个作业顺序评多个权重
<submit> --name <job>-<suite> --mode official \
  --gpus 8 --concurrency 16 --replicas 1 --suites <suite> \
  --out-root <out-root>/<job> \
  --checkpoints "raw:<model-root>/<tag>/<step> ema:<model-root>/<tag>-ema/<step>"
#    成功标志：日志 official: <tag> … finished (failed=0)，随后 summary.json 落盘

# 4) 读汇总：先确认 tasks/episodes 与口径一致，再读 macro
cat <out-root>/<job>/<tag>-<suite>/summary.json | head -20
#    成功标志：tasks/episodes 等于官方口径、macro_success_rate 有值、per_task 齐全

# 5) 配对对比
python3 <skills>/batch-eval/paired_compare.py \
  <out-root>/<job>/raw-<suite>/summary.json \
  <out-root>/<job>/ema-<suite>/summary.json
#    成功标志：输出逐任务 Δ 表 + t 值；任务集合不一致会直接报错
```

- 训练结束**不会**自动转换、也不会自动评测，第 1、3 步必须手动跑；
- 转换产物 6.7 GB 量级（bf16 全量），磁盘先看一眼；
- 冒烟只证明"能加载能渲染"，不证明多分片并发没问题（§7 坑 1、坑 9）。

## 3. 模式表（只有 official 能报数）

| 模式 | 规模 | 用途 | 耗时量级 | 能报数 |
|---|---|---|---|---|
| `smoke` | 1 卡、1 任务 1 episode | 换新权重/新镜像后确认能加载、能渲染 | ~3 min | ❌ |
| `scale` | 1 卡 × K=16/24/32，限定量 episode | 单卡并发甜点扫描，不是评测 | 20–30 min | ❌ |
| `official` | 卡数 × K，自动分片 + 汇总 | **正式评测唯一入口** | 90–95 min/权重 | ✅ |
| `pair` | 同卡不同 K 对照 | 吞吐/延迟对照实验 | — | ❌ |
| `collect` | 卡数 × K，记录轨迹 | 给离线训练造数据 | — | ❌ |
| `full` | 旧的全量跑法（无自动汇总） | 历史遗留，优先用 official | — | ❌ |

判据：**换模式 = 换口径**。同一权重在 `scale` 和 `official` 下的成功率不能放同一张表里。
（模式名按你的评测器实际取值改；判据只有一条：能不能对齐官方 episode 数与分片汇总方式。）

## 4. 提交参数（一张表看完）

| 参数 | 取值 | 说明 |
|---|---|---|
| `--gpus` | 8 | **同时是分片数**，每卡一个策略服务 + 一个分片 |
| `--concurrency` | 16 | 每卡仿真 worker 数，K=16 是官方口径默认值 |
| `--replicas` | **1** | 每卡一个策略服务；调大不提升吞吐，只增显存 |
| `--cpu` | 0（自动） | 自动取 `min(上限, 23×卡数)`，8 卡正好到上限；显式写只是自解释 |
| `--out-root` | `<out-root>/<job>` | 共享盘路径，分片与 summary 都落这里 |
| `--checkpoints` | `tag:path` 空格分隔 | 一个作业顺序评多个权重，tag 进输出目录名 |
| `--resource-id` | `<queue>` | 8 卡节点配额；节前先确认没被训练占着 |
| `--priority` | 1 | 提高可减少排队 |
| `--wait` | **不加** | 默认超时约 600 min，评多个权重会超；阻塞进程还可能被会话中断带走 |

提交后拿 job id 自己轮询，或挂一个后台 watcher（凭证会过期，见 §7）。
**排队时间不定**：节点被训练占着时要等，等过十几分钟到几十分钟都正常，别当失败处理。

## 5. 结果判读

### 5.1 `summary.json` 字段

| 字段 | 含义 |
|---|---|
| `tasks` / `episodes` | 任务数 / 总 episode 数（应等于 任务数 × 每任务条数） |
| `macro_success_rate` | **要报的那个数**：各任务成功率的算术平均 |
| `episode_success_rate` | 微观平均（成功数/总数）；每任务条数相同时与 macro 相等 |
| `per_task.<task>.success_rate` | 单任务成功率，配对比较用 |
| `per_task.<task>.mean_steps` | 平均步数，判断是否跑满 `step_lim` |
| `steps` / `worker_elapsed_s` / `steps_per_s_per_worker` | 吞吐，写报告用 |

报数模板：`<权重> 在 <suite> 上 macro XX.X%（episodes=N，每任务 M 条）`——缺 episode 数的数不报。

### 5.2 `progress.json` 的分母陷阱（必看）

- `episodes` = **已结束**的 episode 数（= `successes + failures`）→ **分母用它**
- `completed_items` = 已做完的**队列条目**数（一个条目可能含多个 episode）→ 别当分母
- 实时成功率 = `sum(successes) / sum(episodes)`；用 `completed_items` 当分母会算出 **>100%**

即时的数只能估 ETA：分片按任务切，先跑完的任务有偏，且 in-flight 计数不同步。

## 6. 判读纪律

1. **误差量级先摆出来**：每任务 100 条量级 → 单任务 ±10 pp；整批 5000 条量级 →
   宏观 ±0.7–1.0 pp（配对后约 0.7 pp）。**1 pp 以内的差不要当结论。**
2. **配对比较**：同一批任务/种子下，把 N 个任务的成功率差当成配对样本：

   ```
   Δ  = mean(Δ_i)                 # 宏观均值差（pp）
   SE = stdev(Δ_i) / sqrt(N)
   t  = Δ / SE                    # |t| < 2 就当没差别
   同号比例 = sign(Δ_i) == sign(Δ) 的任务占比
   ```

   量级参考：`+1.0 pp / SE 0.75 / t≈1.3` → 噪声；`+5.9 pp / SE 0.96 / t≈6.2` → 真效应；
   `+0.06 pp / t≈0.1` → 同一张能力画像。
3. **跨跑次不可比**：同一 recipe 的两个跑次，10k→20k 一个 +5.9 pp、一个 −1.1 pp，
   **符号相反**。要比两个训练阶段，必须在**同一个作业**里评，不要拿历史数字对齐。
4. **只测一个 suite 不构成正式结论**：正式口径通常要求多个 suite（如常态 + 随机化）一起报。
5. **权重对比只换权重**：种子、统计量、suite、并发全保持一致，否则测的是数据差异。
6. **成功率低会让耗时变长**：失败的 episode 要跑满 `step_lim`，别误报性能回归。

## 7. 已知的坑（现象 | 原因与处理）

| # | 现象 | 原因与处理 |
|---|---|---|
| 1 | 多分片里大部分启动即死，日志末尾加载超时 | 每个策略服务都去拉模型资产/分词器，N 路并发把加载握手拖过超时 → 提交前把缓存 `cp -an` 预热到本地缓存目录，日志出现"缓存已就绪"标记即生效 |
| 2 | `Normalization stats not found` | `model_path` 指到了单文件，同一路径又被当资产根 → 转成标准目录，或显式给统计量路径 |
| 3 | 两组数字几乎完全一样，逐任务全同 | 没转换那份权重（默认加载器只认原始文件名，影子权重被忽略）→ 每组一份目录，提交前 `ls` 确认权重文件是新转的 |
| 4 | 作业一直 `Queuing` | 配额被训练占着 → 等训练结束或换资源队列；同配额通常能并行两个 pod |
| 5 | 实时成功率 >100% | 分母用了 `completed_items` → 换 `episodes` |
| 6 | 跑完没有 `summary.json` | 某分片非零退出，汇总没跑或没数据 → 看 `*.shard*.log` 尾部；数据齐时手动跑汇总器 |
| 7 | 长跑 watcher 半夜挂，报凭证过期 | 令牌有效期有限 → 每次轮询前重取凭证 + `try/except` 重试 |
| 8 | 评测比历史慢很多 | 成功率低 → 失败 episode 跑满 `step_lim`；正常现象，写报告时说明 |
| 9 | 本地冒烟成功，多分片失败 | 冒烟只起 1 个策略服务，掩盖并发拉资产超时（坑 1）；也不验证分片汇总 |
| 10 | 单卡显存不足 | 每卡要放权重 + K 个仿真进程；峰值可达 85 GB / 140 GB 量级 → 降 K，别塞 `--replicas>1` |

## 8. 成本与时间线（量级参考）

- 每权重成本 ≈ 卡数 × 每权重小时：8 卡 × 1.5 h ≈ **12 GPU·时**；一个作业评两个权重约 3 h。
- 时间线（T 以 pod 开始运行为零点，**排队不计入**）：

| 时刻 | 事件 |
|---|---|
| T+0 | 提交，`Queuing` → `EnvPreparing`；排队时间不定 |
| T+2 min | pod 启动，解包运行时环境 |
| T+4.5 min | 预热缓存完成，写策略配置，起 N 个分片 |
| T+7 min | 各分片完成策略加载（~140 s 量级），开始出 episode |
| T+95 min | 第一个权重跑完，汇总器写 `summary.json` |
| T+96 min | 自动开始下一个权重（同 pod，不重新解包） |
| T+190 min | 两个权重都完成，作业 `Succeeded` |

稳态吞吐量级：4.7–4.8 步/s/worker × (卡数×K) worker ≈ 600–620 步/s ≈ 0.88 episode/s。

## 9. 配套脚本

```bash
# 实时进度（只看 ETA，不当结论）
python3 <skills>/batch-eval/eval_progress.py <out-root>/<job> --suite-pattern '*-<suite>'
# 每分片 episodes/成功/成功率/速率 + 总计 + 粗略 ETA；缺目录/无 progress.json → 退出码 2
# 需要留档就加 --json（机器可读，重定向到文件即可）

# 配对判读（两份 summary）
python3 <skills>/batch-eval/paired_compare.py <base>/summary.json <cand>/summary.json
# 逐任务 Δ 表（按提升排序）+ 宏观均值 Δ + SE + t + 同号比例 + 一句结论
# 缺键/任务集合不一致 → 退出码 2；--min-effect 1.0（pp）--t-threshold 2
```

实测片段（自测数据）：

```
总计: 3420/3780 episodes, 2445 successes, 实时成功率 71.49%, 速率 0.86 ep/s, 粗略 ETA 7.0min
配对汇总: n=8 任务  Δ 均值 +3.25 pp  sd 4.65 pp  SE 1.64 pp  t +1.98
同号比例: 71%（7 个非零任务；变好 5 / 变差 2 / 持平 1）
结论: Δ = +3.25 pp，|t| = 1.98 < 2.0，方向一致但未过显著性，单独报不算证据
```

## 10. 项目约定（用真实值填，填完删掉本模板说明）

| 项 | 占位 | 说明 |
|---|---|---|
| 提交入口 | `<repo>/<submit-script>` | 唯一入口，`--dry-run` 先看请求体 |
| 转换命令 | `<convert-cmd>` | 检查点 → 可加载目录 |
| 缓存预热目录 | `<cache-dir>` | 模型资产/分词器，多分片并发前预热 |
| 输出根 | `<out-root>/<job>` | 分片数据与 summary |
| 权重产物目录 | `<model-root>/<tag>/<step>` | 一组权重一个目录 |
| 资源队列标识 | `<queue>` | 8 卡节点配额 |
| suite 名 | `<suite>` | 正式口径要求的 suite 列表 |
| 官方口径 | 任务数 × 每任务条数 = `<episodes>` | 报数时附上 |
| 分片数 / 每卡并发 | `--gpus 8` / `--concurrency 16` | 改了就换口径 |
| 统计量文件 | `<stats-file>.json` | 转换与加载共用同一份 |
