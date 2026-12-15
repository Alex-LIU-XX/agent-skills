---
name: smoke-artifact-cleanup
description: 检查并清理冒烟 / dry-run / canary 测试留下的产物（专用 smoke 产物目录、训练 run 目录、仓库本地调试输出、/tmp 临时日志与配置、名字带 smoke 的权重与数据集），默认只预演不删除，删除前逐条过白名单根 / git 跟踪 / 进程占用等护栏。当用户要求"检查有没有冒烟残留/清理冒烟产物/冒烟跑完了收拾一下/腾点磁盘"时使用。
---

# 冒烟产物检查与清理（扫描 + 护栏 + 可预演清理）

> 背景：冒烟测试（`<smoke-script>`、5~50 步短训、overfit）会留下几类**用完就该扔**的东西：
> run 目录（含 GB 级 `steps_*.pt` 与 `*_ds/` 优化器态）、仓库本地 `<results>/debug/`、`/tmp` 里的日志与临时 yaml。
> 本 skill 目录：`SKILL.md` / `scripts/scan_smoke_artifacts.sh`（只扫）/ `scripts/clean_smoke_artifacts.sh`（扫 + 清）。
> 下文 `<skills>` 表示本集合在宿主仓库的位置；`$DATA_ROOT` 表示大存储目录（用 `--data-root` 或 `DATA_ROOT` env 指定）。

## 0. 铁律 / 核心判据

1. **默认只预演（dry-run），`--apply` 才真删**；删完自动复扫并给出退出码。
2. **只认「名字特征 ∩ 白名单根 ∩ 年龄门槛（/tmp）」，不删启发式**：正式实验的 run_id 不会带 smoke 字样，不会误伤。
3. **护栏任一条不过就跳过并说明原因**，绝不静默放弃。
4. **git 已跟踪的一律拒绝**；软链一律不删；有进程 cwd 在路径内的一律跳过（疑似仍在写）。

## 1. 标准流程（可直接复制的命令）

```bash
SK=<skills>/smoke-artifact-cleanup
bash $SK/scripts/scan_smoke_artifacts.sh --data-root "$DATA_ROOT"     # 只报告（有残留退出码 1）
bash $SK/scripts/clean_smoke_artifacts.sh --data-root "$DATA_ROOT"   # 预演：打印 rm 计划 + 可回收空间
bash $SK/scripts/clean_smoke_artifacts.sh --data-root "$DATA_ROOT" --apply               # 真删
bash $SK/scripts/clean_smoke_artifacts.sh --data-root "$DATA_ROOT" --apply --include-weights
```

## 2. 什么算「冒烟产物」（按能不能默认删分三类）

| 类 | 内容 | 默认 |
|---|---|---|
| **A** | run 目录（`<run_id>` 名字含特征）、专用冒烟产物目录 `$DATA_ROOT/smoke/` 下的条目、仓库本地 `<results>/debug/`、`/tmp` 下名字含特征的日志/临时 yaml | ✅ 可清理 |
| **B** | 名字含特征的**权重文件**（`*.pt/.pth/.ckpt/.safetensors/.bin`）与**数据集目录** | ⚠️ 只报告，`--include-weights` 才纳入 |
| **C** | 时间戳目录里没有权重的疑似中断 run、残留 lock、仍在跑的冒烟进程 / tmux 会话 | 🚫 永不删除，只报告 |

名字特征（正则见脚本 `SMOKE_RE`）：`smoke / smoketest / dryrun / sanity / canary`，前后必须是分隔符（`_`、`-`、`.`、路径分隔或结尾）。

## 3. 判定规则（三个条件同时满足才算）

```
名字命中特征  ∩  位于允许扫描的根  ∩  （/tmp 时）年龄超过门槛
```

| 扫描根（均可 `--data-root` / `--repo` 覆盖） | 规则 |
|---|---|
| `$DATA_ROOT/checkpoints` | 目录名字命中 → A；权重文件命中 → B（opt-in） |
| `$DATA_ROOT/datasets` | 目录名字命中 → B（opt-in）；`meta/steps_data_index.lock` → C |
| `$DATA_ROOT/smoke` | 目录下顶层条目全部视为 A（专用冒烟产物目录，不要求名字命中） |
| `$REPO/results` | `debug/`（冒烟脚本固定输出）→ A；其它命中名字的目录 → A |
| `$REPO/playground/Checkpoints`、`$REPO/swanlog`、`$REPO/wandb` | 目录名字命中 → A |
| `/tmp`（仅普通文件，`-maxdepth 1`） | 名字命中且 `mtime > --min-age-days`（默认 1 天）→ A |

## 4. 安全护栏（clean 脚本逐条检查，任一条不过就跳过并说明）

1. **存在性**：路径必须存在，软链一律不删（防顺着链接删到别处）。
2. **白名单根**：`realpath` 之后必须落在 `$DATA_ROOT/{checkpoints,assets,datasets,smoke}`、`$REPO/{results,playground,swanlog,wandb}`、`/tmp` 之内。
3. **不能是根本身**：防止 `rm -rf /tmp` 这类事故。
4. **git 跟踪检查**：在仓库内但已被 `git ls-files` 跟踪的路径 → 拒绝。
5. **属主检查**：不是当前用户的文件 → 跳过并提示。
6. **进程占用检查**：有进程的 cwd 在该路径内（整机 `/proc/*/cwd` 一次性快照）→ 视为仍在写，跳过；`--force` 可越过。
7. **C 类不删**：中断 run、lock、在跑进程只提示，由人判断。

## 5. 命令与退出码

```bash
# 扫描
bash $SK/scripts/scan_smoke_artifacts.sh --data-root "$DATA_ROOT"
bash $SK/scripts/scan_smoke_artifacts.sh --data-root "$DATA_ROOT" --include-weights
bash $SK/scripts/scan_smoke_artifacts.sh --data-root "$DATA_ROOT" --min-age-days 0
bash $SK/scripts/scan_smoke_artifacts.sh --data-root "$DATA_ROOT" --no-tmp
bash $SK/scripts/scan_smoke_artifacts.sh --data-root "$DATA_ROOT" --paths-only   # TSV: class \t rule \t bytes \t path

# 清理（参数同扫描，另加 --apply / --force）
bash $SK/scripts/clean_smoke_artifacts.sh --data-root "$DATA_ROOT"
bash $SK/scripts/clean_smoke_artifacts.sh --data-root "$DATA_ROOT" --apply
```

| 脚本 | 退出码 |
|---|---|
| `scan_smoke_artifacts.sh` | `0` 干净；`1` 有 A（`--include-weights` 时含 B）类残留；`2` 参数/环境错误 |
| `clean_smoke_artifacts.sh` | `0` 预演成功或清理后已干净；`1` 仍有残留（被护栏拦下）；`2` 参数错误 |

## 6. 常见踩坑（现象 | 原因与处理）

| 现象 | 原因与处理 |
|---|---|
| 别在冒烟还在跑的时候清 | C 类会把在跑进程/会话列出来；`--apply` 遇到 cwd 被占用的路径自动跳过 |
| `/tmp` 当天日志不想清 | `/tmp` 默认 1 天门槛；要立刻清用 `--min-age-days 0` |
| 删除被拒「git 已跟踪」 | 冒烟产物应是 untracked/ignored；已跟踪的说明它不该由本 skill 清 |
| 文档引用了冒烟产物 | 先改文档（把数字/结论摘出来），再删产物 |
| 杀进程自杀坑 | 不要 `pkill -f <含脚本名的模式>`（命令自身也会匹配）；杀会话用 `tmux kill-session`，杀进程用具体 PID |

## 7. 项目约定（starVLA 特有，用 <占位符> 填）

> 通用规则在 §0–§6，这里只写本仓库与通用法的差异。

| 项 | 本仓库取值 |
|---|---|
| 大存储目录 `$DATA_ROOT` | `<data-root>`（脚本不写死，用 `--data-root` 或 `DATA_ROOT` env 传入） |
| 冒烟脚本 `<smoke-script>` | `scripts/dev/qa/smoke.sh` |
| 冒烟固定输出目录 | `results/debug/`（`<results>/debug` 的 starVLA 取值） |
| 存储校验收尾 | `bash <skills>/storage-planning/scripts/check_storage.sh` |
| 长训产物落点 | `$DATA_ROOT/checkpoints/<run_id>/`，**不要**用带 smoke 的名字，否则下次扫会被点名 |

填完删掉本模板说明，把 `<...>` 换成真实取值。
