---
name: training-status
description: 临时记录并查询对话中启动的模型训练状态：把训练名称、启动时间、执行命令、GPU 卡数、计划时长、训练规划、排队/并行情况写入固定模板 Markdown，发布到 docs 子目录与公共目录供他人查看；训练结束后自动清理临时文档并保留最近一次摘要。当用户说“启动训练/开始训练/提交训练/记录这次训练/现在在训练什么/最近一次训练/训练状态/还要训练多久/用了几张卡/有没有训练排队”时使用。
---

# training-status：临时训练状态看板（记录 + 查询 + 自动清理）

> 为什么需要：对话里启动了训练，别人想知道「现在在训练什么、还要多久、用了几张卡、下一步规划、有没有排队」，但正式报告太重、也太慢。
> 本 skill 把启动信息及时写成**固定模板的临时 Markdown**，同时发布到一个公共目录；训练完成即自动清理。
> 本 skill 目录：`training_status.py`（记录/更新/结束/查询/清理）、`templates/training-status.md`（单任务固定模板）、`templates/training-board.md`（公共看板模板）。
> 下文 `<skills>` 表示本 skill 集合在宿主仓库的位置。

**一句话流程**：从对话/命令提取启动信息 → `training_status.py record` 落成文档并发布 → 进度变化用 `update` → 结束时 `finish`（自动清理）→ 用户问状态时 `show` 并按「结论」回答。

## 0. 铁律 / 核心判据

1. **信息只从对话/命令/用户确认里取，不编造**。训练名、启动时间、执行命令、GPU 数量、计划时长、训练规划、排队情况，缺哪项就写 `(未填写)` 或向用户确认；不要猜 GPU 数或 ETA。
2. **两个核心功能分开**：
   - **记录最近一次/当前训练**：`record`（或同名进行中任务用 `update`）；
   - **查看当前训练在训什么**：`show`，按固定看板的「结论」六行回答。
3. **文档固定模板，不允许另造格式**：单任务文档必须由 `templates/training-status.md` 渲染，公共看板必须由 `templates/training-board.md` 渲染；模板由脚本管理，改模板要同步 `--selftest`。
4. **文档命名固定**：`<训练名称>_<YYYY-MM-DD_HHMMSS>.md`（训练名称 + 启动时间），放在本地 `docs/local/training-status/`（docs 子目录），并同步一份到公共目录。
5. **训练完成自动删除临时文档**：`finish` 把结束时间、训练时长写入最近一次摘要/看板，默认立即删除本地与公共的单任务临时文档；需要保留时用 `--keep` 或 `--retention-hours N`。**不要手工 rm 或手改 md**。
6. **多个任务排队/并行靠多条记录表达**：每个任务一条 `record`，状态用 `running` / `queued`；`show` 和每份文档的「排队与并发」会自动汇总，不要在一个任务里塞进别的任务命令。
7. **公共目录写不进去不阻断记录**：脚本会 WARN 并保留本地文档；不得因此丢弃本地记录，也不得把密钥/token 写进命令或备注（用 `<REDACTED>`）。
8. **只做临时状态，不替代正式报告**：训练结束后的评测、结论、复现细节走 `report-spec`；本 skill 的临时文档会按设计消失。
9. **长训练必须挂载在 tmux 并在记录中留痕**：所有长训练（长跑训练/微调）必须用 `tmux new-session -d -s <训练名称或run_id>` 启动并保持会话存活（禁止只靠 `nohup ... &`/裸 `setsid`）；`record`/`update` 的 `--command` 写实际 tmux 启动命令，`--notes` 必须写明 `tmux_session=<会话名>`；启动后先用 `tmux has-session -t <会话名>` 核对再记录。会话名建议与训练名称一致，方便 `tmux attach -t <训练名称>`。

## 1. 标准流程（可直接复制的命令）

```bash
SK=<skills>/training-status

# 1) 记录：从对话/命令提取字段后写入固定模板（默认写本地 docs 子目录 + 自动发布公共目录）
python3 $SK/training_status.py record \
  --name <训练名称/RUN_ID> \
  --start "$(date '+%F %T')" \
  --command '<完整执行命令>' \
  --gpus <卡数> --gpu-type <H800/L20X/...> \
  --planned-duration <3h/2h30m/180m> \
  --objective '<这次训练要验证/得到什么>' \
  --plan '<分步规划，可多行>' \
  --platform <aihc/dlc/本机> --progress '<初始进度，可省>' \
  --log-path '<日志或产物路径，可省>' --notes 'tmux_session=<tmux会话名>; <其他备注>'

# 2) 排队/并行任务：再 record 一条，状态写 queued
python3 $SK/training_status.py record --name <排队任务名> --status queued \
  --command '<提交命令>' --gpus <卡数> --planned-duration <2h> \
  --objective '<目标>' --plan '<等前一个训练结束接力>' --queue-note '<队列名/位置>'

# 3) 进度/状态变化：更新同一条记录（同名进行中任务 record 也会更新，不会重复建）
python3 $SK/training_status.py update --name <训练名称> \
  --progress '<5000/10000 steps>' --notes '<loss 正常>' \
  --plan '<更新后的规划>' --queue-note '<队列变化>'

# 4) 结束：写入结束时间与时长，默认自动清理临时 md
python3 $SK/training_status.py finish --name <训练名称> --status completed
#   失败/停止： --status failed / stopped；需要保留文档： --keep 或 --retention-hours 24

# 5) 查询（用户问“现在在训练什么/还要多久/几张卡/有没有排队/最近一次”）
python3 $SK/training_status.py show
python3 $SK/training_status.py show --name <训练名称>
python3 $SK/training_status.py show --json     # 给程序读，不是给人看的固定模板

# 6) 其他
python3 $SK/training_status.py prune --force   # 手动清终态（含 --keep 记录）
python3 $SK/training_status.py --template      # 查看固定模板
python3 $SK/training_status.py --demo          # 查看填好数据的示例
python3 $SK/training_status.py --selftest      # 改脚本/模板后必跑
```

### 1.1 对话里启动训练时怎么提取字段

| 字段 | 从哪里取 | 缺省/注意 |
| --- | --- | --- |
| 训练名称 | `--run-id` / yaml 名 / 用户叫法 | 用稳定可读名，勿带空格与 `/` |
| 启动/提交时间 | 当前时间或命令提交时刻 | 默认 `now`；排队任务仍记提交时间 |
| 执行命令 | 对话里实际执行的完整命令 | 必须保留关键参数（平台、yaml、replicas、steps） |
| GPU 数量/型号 | `--replicas × --gpus`、`NUM_GPUS`、本机 `nvidia-smi`、用户说明 | **算清楚再填**；不确定就问，不要写错 |
| 计划时长 | 用户估计 / `步数 ÷ 步速` / 参考同类 run | 写“约 Xh”，ETA 由脚本按启动时间+计划时长算 |
| 训练规划 | 用户说的目标、阶段、后续动作 | 可多行；不要只写“跑训练” |
| 排队/并行 | 是否还有 `queued`/`running` 任务 | 每个任务单独一条记录，脚本自动列队 |
| tmux 会话 | 长训练必须挂在 tmux；记录 `tmux_session=<会话名>`（建议 = 训练名称/run_id） | 禁止只 nohup/setsid 裸后台；`tmux has-session -t <name>` 核对后再写记录 |
| 日志/产物 | 共享盘/日志目录 | 没有就省略，不要编路径 |

### 1.2 查询时 agent 怎么转述（固定看板）

`show` 输出的就是固定看板模板，直接引用「结论」六行，再按需补「进行中 / 排队中」表格：

```text
- 正在训练：<训练名（状态）；... 或 (无: ...)>
- 训练内容：<目标>
- 计划与时长：<规划>
- 使用 GPU：<合计 N 张（任务 A 8 张 H800；任务 B 4 张 H800）>
- 排队情况：<并行运行 N 个，排队 M 个（任务名）>
- 最近一次：<训练名 | 状态 | 启动 → 结束 | 时长 | GPU>
```

要求：数字带单位（张 / h / m）；`(无: …)` 照实说“没有”，不要改写成“暂无数据”或删行；不要把 `(未填写)` 猜成具体值。

## 2. 固定模板（单任务文档）

模板文件：`<skills>/training-status/templates/training-status.md`；由脚本渲染，**不要手抄或手改**。
固定五节：`1. 基本信息` → `2. 执行命令` → `3. 训练规划` → `4. 排队与并发` → `5. 关联信息`。

必含字段（少一项就不合格）：

| 模板字段 | 回答的问题 |
| --- | --- |
| 训练名称 / 当前状态 | 在训什么、排队还是完成 |
| 启动 / 提交时间、结束时间 | 什么时候开始/结束 |
| 已运行 / 总时长、计划时长、预计剩余 / 预计结束 | 已跑多久、大概还要多久 |
| 使用 GPU（数量 + 型号） | 用了几张什么卡 |
| 执行命令（代码块） | 怎么复跑/核对配置 |
| 训练目标、训练规划 | 这次要做什么、下一步计划 |
| 排队与并发表 + 排队结论 + 队列备注 | 是否挂了多个训练、几个在排队 |
| 日志 / 产物、备注、最后更新 | 去哪看进度、谁更新 |

Front matter 由脚本写入（`record_type: training-status`），供 `update`/`finish`/`show` 机器读取；不要把 front matter 当成正式报告元信息。

## 3. 自动清理与公共发布规则

### 3.1 自动清理

- `finish`（或 `update --status completed/failed/stopped`）会：写结束时间与训练时长 → 更新 `.last_completed.json` 与看板「最近一次训练」→ 按保留策略清理单任务临时文档。
- 默认 `retention_hours = 0`：**完成后立即删除本地与公共目录的该任务 md**；看板仍保留最近一次摘要（含结束时间、时长、GPU）。
- `--keep`：保留该终态文档，直到 `prune --force`；`--retention-hours N`：保留 N 小时（后续命令自动清理，`retention_until` 会写入 front matter）。
- `record` / `show` 每次都会先自动清理过期终态文档；不建议手工删除，手工删公共副本会与本地不同步。

### 3.2 目录与发布（脚本解析顺序）

| 项 | 默认 / 解析顺序 |
| --- | --- |
| 本地文档目录 | `<repo>/docs/local/training-status/`（`docs/` 的子目录，已被 gitignore，不入库） |
| 单任务文件名 | `<训练名称>_<YYYY-MM-DD_HHMMSS>.md` |
| 公共目录 | `--public-dir` → `TRAINING_STATUS_PUBLIC_DIR` → `docs/local/training-status/config.env` 里的 `TRAINING_STATUS_PUBLIC_DIR=` → `docs/storage.md` 的 `storage-config` `root=` 下的 `training-status/`；都没有则只写本地 |
| 只写本地 | `--no-public` |
| 看板文件 | 两处目录的 `README.md`（固定看板模板，列出进行中/排队/最近一次） |
| 最近一次状态 | 两处目录的 `.last_completed.json`（供看板与 `show --name` 读取） |

公共目录由 `docs/storage.md` 驱动，脚本里不写死个人路径；换机器时只改本地 `docs/storage.md` 或传 `--public-dir`。

## 4. 常见踩坑（现象 | 原因与处理）

| 现象 | 原因与处理 |
| --- | --- |
| 文档都在本地，公共目录没文件 | 公共目录未配置或不可写（脚本会在 stderr WARN）；检查 `docs/storage.md` 的 `root` / `--public-dir` / 目录权限 |
| 用户说 `/data/Lxx` 但实际找不到 | 路径大小写敏感；以 `docs/storage.md` 或 `--public-dir` 的真实路径为准（本机实际目录名见 §5），不要擅自造路径 |
| 同名训练再次 record 没新建文件 | 设计如此：同名进行中任务默认更新；确实要并行/重跑同名任务加 `--new` |
| 训练结束了文档还在 | 没有调用 `finish` / 之前用了 `--keep` 或 `--retention-hours > 0`；运行 `prune --force` 或 `update` 到终态 |
| `finish` 后文档全没了，只有看板 | 正常：默认完成即自动清理；结束时间/时长在看板「最近一次训练」和 `.last_completed.json`，需要留档用 `--keep` |
| 估计剩余时间不准/显示未填写 | 缺 `--planned-duration` 或启动时间；ETA 只按“启动 + 计划时长”粗估，不替代日志里的真实步速 |
| GPU 数写成 1 但其实是 8 卡 | 没乘 `replicas` 或没看 `NUM_GPUS`；提交前按 §1.1 重新计算并 `update --gpus 8` |
| 两个排队任务只在一条记录里 | 排队/并行每个任务单独一条记录；`record --status queued`，不要合并 |
| 正式报告被当成临时状态清理 | 本 skill 只做临时看板；报告用 `report-spec` 写到正式 docs 桶，不依赖本 skill |
| `show` 的结论和文档不一致 | 看板/文档都由 `sync_all` 从同一批记录生成；若手改了什么，删掉手改内容或重新 `update` 触发重渲染 |
| 公共目录出现旧文件 | 公共目录只应同步当前记录；被删除任务的副本由 `finish/prune` 清理，残留文件可删除后重新 `show` |

## 5. 项目约定（按宿主仓库填写，换项目只改本节）

> 通用流程在 §0–§4；这里只写本仓库 / 本机的具体位置。**填完删掉本模板说明**。

| 项 | 本仓库取值 |
| --- | --- |
| 本地临时目录 | `<repo>/docs/local/training-status/`（`docs/local` 不入库，临时状态不污染正式文档索引） |
| 公共目录来源 | 读 `<repo>/docs/storage.md` 的 `storage-config root`，默认落 `<root>/training-status/` |
| 本机实际公共目录 | `/data/LXX/training-status/`（**目录名是大写 `LXX`**；`/data/Lxx` 不存在，大小写敏感） |
| 公共目录登记 | `docs/storage.md` 的 `extras` 已包含 `training-status`，避免 storage 校验报未归类目录 |
| 文档语言 | 中文；状态标签用脚本内置翻译（训练中/排队中/已完成/失败/已停止） |
| 与正式文档的关系 | 临时文档不写 `docs/README.md` 索引、不要求 front matter 报告字段；训练结束后需正式总结时另行按 `report-spec` 新建报告 |
| 公共目录写权限 | 当前机器 `/data/LXX` 属于存储根，若权限不足脚本只 WARN 并保留本地记录；可让有权限的人创建 `training-status/` 或改用 `--public-dir` |

## 6. 自检

```bash
SK=<skills>/training-status
python3 -m py_compile $SK/training_status.py
python3 $SK/training_status.py --selftest      # 覆盖 record/update/show/finish/自动清理/keep/json/template/demo
python3 $SK/training_status.py --template      # 模板占位符必须与脚本 mapping 对齐
bash <skills>/git-commit/check_staged.sh       # 提交前确认没有误提交临时产物
```

改模板时：同时更新 `templates/*.md`、`build_record_doc` / `build_board` 的 mapping、`--selftest` 断言和本文件 §2；`--selftest` 不过不交付。
