---
name: smoke-artifact-cleanup
description: 检查并清理冒烟 / dry-run / canary 测试留下的产物（训练 run 目录、repo 本地调试输出、/tmp 临时日志与配置、名字带 smoke 的权重与数据集），默认只预演不删除，删除前逐条过白名单根 / git 跟踪 / 进程占用等护栏。当用户要求"检查有没有冒烟残留 / 清理冒烟产物 / 冒烟跑完了收拾一下 / 腾点磁盘"时使用。
---

# 冒烟产物检查与清理（扫描 + 护栏 + 可预演清理）

> 背景：冒烟测试（`scripts/dev/qa/smoke.sh`、5~50 步短训、overfit）会留下几类**用完就该扔**的东西：
> run 目录（含 2~6 GB 的 `steps_*.pt` 和 `*_ds/` 优化器态）、repo 本地 `results/debug/`、`/tmp` 里的日志和临时 yaml。
> 单次 5 步 QwenPI 冒烟就能占 **5.5 GB**，几天不收拾盘就满了。
> 本 skill 目录：`SKILL.md` / `scripts/scan_smoke_artifacts.sh`（只扫）/ `scripts/clean_smoke_artifacts.sh`（扫 + 清）。
> 配套：存储规范见 [`../storage-planning/SKILL.md`](../storage-planning/SKILL.md)，测试分层见 [`../../zerith/workflow/testing_layers.md`](../../zerith/workflow/testing_layers.md)。

## 0. 快速上手

```bash
SK=docs/agent_skills/smoke-artifact-cleanup
bash $SK/scripts/scan_smoke_artifacts.sh                 # 只报告（有残留退出码 1）
bash $SK/scripts/clean_smoke_artifacts.sh               # 预演：打印 rm 计划 + 可回收空间
bash $SK/scripts/clean_smoke_artifacts.sh --apply       # 真删
bash $SK/scripts/clean_smoke_artifacts.sh --apply --include-weights   # 连权重/数据集一起
```

清理完顺手跑一次存储校验，确认没把结构搞乱：

```bash
bash docs/agent_skills/storage-planning/scripts/check_storage.sh   # 期望 PASS
```

## 1. 什么算「冒烟产物」

按**能不能默认删**分三类，扫描结果里直接标类别：

| 类 | 内容 | 默认 |
|---|---|---|
| **A** | run 目录（`<run_id>` 名字含 smoke 等特征）、repo 本地 `results/debug/`、`/tmp` 下名字含特征的日志/临时 yaml | ✅ 可清理 |
| **B** | 名字含特征的**权重文件**（`*.pt/.pth/.ckpt/.safetensors/.bin`）与**数据集目录** | ⚠️ 只报告，`--include-weights` 才纳入 |
| **C** | 时间戳目录里没有 `*.pt` 的疑似中断 run、残留 `meta/steps_data_index.lock`、仍在跑的冒烟进程 / tmux 会话 | 🚫 永不删除，只报告 |

名字特征（正则见脚本 `SMOKE_RE`）：`smoke` / `smoketest` / `dryrun` / `sanity` / `canary`，
前后必须是分隔符（`_`、`-`、`.`、路径分隔或结尾），`data_smoke50.log`、`robotwin_qwen35_smoke_5step` 都命中。

## 2. 判定规则（三个条件同时满足才算）

```
名字命中特征  ∩  位于允许扫描的根  ∩  （/tmp 时）年龄超过门槛
```

| 扫描根 | 规则 |
|---|---|
| `$DATA_ROOT/checkpoints`（默认 `/data/LXX/checkpoints`） | 目录名字命中 → A；权重文件命中 → B（opt-in） |
| `$DATA_ROOT/datasets` | 目录名字命中 → B（opt-in）；`meta/steps_data_index.lock` → C |
| `$REPO/results` | `debug/`（`lerobot_datasets.py` 冒烟固定输出）→ A；其它命中名字的目录 → A |
| `$REPO/playground/Checkpoints`、`$REPO/swanlog`、`$REPO/wandb` | 目录名字命中 → A |
| `/tmp`（仅普通文件，`-maxdepth 1`） | 名字命中且 `mtime > --min-age-days`（默认 1 天）→ A |

> 设计取舍：**不做"最近 N 天没访问就删"这类启发式**，只认名字 + 位置。
> 正式实验的 run_id 不会带 smoke 字样，所以不会误伤；反过来，把正式实验命名成 `..._smoke` 就会被点名——这是有意为之。

## 3. 安全护栏（clean 脚本逐条检查，任一条不过就跳过并说明）

1. **存在性**：路径必须存在，软链一律不删（防顺着链接删到别处）。
2. **白名单根**：`realpath` 之后必须落在
   `$DATA_ROOT/{checkpoints,assets,datasets}`、`$REPO/{results,playground,swanlog,wandb}`、`/tmp` 之内。
3. **不能是根本身**：防止 `rm -rf /tmp` 这类事故。
4. **git 跟踪检查**：在仓库内但已被 `git ls-files` 跟踪的路径 → 拒绝（冒烟产物都应是 untracked/ignored）。
5. **属主检查**：不是当前用户的文件 → 跳过并提示（`/tmp` 有 sticky 位，别人的文件 `rm` 只会 EPERM）。
6. **进程占用检查**：有进程的 cwd 在该路径内（整机 `/proc/*/cwd` 一次性快照）→ 视为仍在写，跳过；`--force` 可越过。
7. **C 类不删**：中断 run、lock、在跑进程只提示，由人判断。

被跳过的每条都会打印原因（`git 已跟踪` / `属主是 lh` / `有进程 cwd 在路径内` …），不会静默放弃。

此外：**默认 dry-run**，只打印 `rm` 计划与可回收空间，`--apply` 才动手；删完自动复扫一遍并给出退出码。

## 4. 命令与退出码

```bash
# 扫描（默认 /tmp 只看 1 天前）
bash $SK/scripts/scan_smoke_artifacts.sh
bash $SK/scripts/scan_smoke_artifacts.sh --include-weights     # 连带 B 类
bash $SK/scripts/scan_smoke_artifacts.sh --min-age-days 0      # /tmp 不限年龄
bash $SK/scripts/scan_smoke_artifacts.sh --no-tmp              # 不碰 /tmp
bash $SK/scripts/scan_smoke_artifacts.sh --paths-only          # TSV: class \t rule \t bytes \t path

# 清理（参数同扫描，另加 --apply / --force）
bash $SK/scripts/clean_smoke_artifacts.sh
bash $SK/scripts/clean_smoke_artifacts.sh --apply
```

| 脚本 | 退出码 |
|---|---|
| `scan_smoke_artifacts.sh` | `0` 干净；`1` 有 A（`--include-weights` 时含 B）类残留；`2` 参数/环境错误 |
| `clean_smoke_artifacts.sh` | `0` 预演成功或清理后已干净；`1` 仍有残留（被护栏拦下）；`2` 参数错误 |

两个脚本都支持 `--data-root` / `--repo` 覆盖（换机器、换盘时用；默认学校机 `/data/LXX` + 本仓库）。

## 5. 典型工作流

```bash
# 1) 冒烟/短训跑完，先看有没有残留
bash $SK/scripts/scan_smoke_artifacts.sh
# 2) 想连老权重一起看（只报告，不删）
bash $SK/scripts/scan_smoke_artifacts.sh --include-weights
# 3) 预演清理计划，确认没有想留的东西
bash $SK/scripts/clean_smoke_artifacts.sh
# 4) 真删 + 复扫
bash $SK/scripts/clean_smoke_artifacts.sh --apply
# 5) 结构收尾
bash docs/agent_skills/storage-planning/scripts/check_storage.sh
```

真删前自问三句：**这次冒烟的结论有没有写进文档？这 5 GB 权重还要不要用来复现？** 如果哪条需要，
先把产物挪到 `/data/LXX/checkpoints/<正式名>/` 或把证据抄进 `docs/zerith/`，再来清。

## 6. 注意事项

- **别在冒烟还在跑的时候清**：C 类会把在跑的进程/会话列出来；`--apply` 遇到 cwd 被占用的路径会自动跳过。
- **`/tmp` 默认 1 天门槛**：当天刚产生的日志不删，避免把正在排查的东西清掉；要立刻清用 `--min-age-days 0`。
- **`results/` 是 gitignore 的临时区**：`lerobot_datasets.py` 冒烟固定写 `results/debug/`，属于随时可删。
- **文档引用了冒烟产物时**：先改文档（把数字/结论摘出来），再删产物；`docs/zerith/projects/pi06/robotwin-qwenpi/robotwin_qwenpi_school_server_smoke.md` 就是这么处理的。
- **不要用 `pkill -f <含脚本名的模式>`**：命令自身也会匹配（仓库 `agent.md` §12 记过这个自杀坑），杀会话用 `tmux kill-session`，杀进程用具体 PID。
- 长跑/正式实验的产物应直接落 `$DATA_ROOT/checkpoints/<run_id>/`，**不要**用带 smoke 的名字，否则下次扫就会被点名。
