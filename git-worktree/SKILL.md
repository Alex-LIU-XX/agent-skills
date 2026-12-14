---
name: git-worktree
description: 用 git worktree 并行开发：一个仓库多个独立工作树，主工作区固定留在集成分支，每个 feature 分支一个树且各自独立环境（依赖隔离、共享对象库），切分支不再打断当前改动。当用户说「开个 worktree」「并行开发两个分支」「新分支隔离环境」「工作树」「切分支不影响当前改动」时使用。
---

# git-worktree：用工作树并行开发

只有一个工作区时，"切分支"等于打断当前任务：未提交改动要 stash、环境要重装、IDE 要重新索引。
`git worktree` 给同一个仓库挂多个工作目录：**共享对象库，各占一个分支，各自一份环境**。

> 本技能集合下的 skill 之一，总览见 [`../README.md`](../README.md)。本目录：`SKILL.md` + `new_worktree.sh`。
> 下文 `<skills>` = 本集合在宿主仓库里的位置；`<repo-parent>` / `<integration>` 等占位符见第 6 节。

## 0. 四条铁律

| # | 铁律 | 判据 / 反例 |
|---|---|---|
| 1 | **主工作区固定留在集成分支** `<integration>` | 主工作区是所有树的共同基线；在里面开 feature，同步上游时就得先收拾它 |
| 2 | **worktree 建在仓库目录树之外** | 仓内的 `.worktrees/` 会被 `git status` 看见，一次 `git add -A` 就连 `.venv` 一起提交 |
| 3 | **一个分支只能被一个 worktree checkout** | git 会拒绝：`is already checked out at ...`。要并行同一分支 → 建新分支，别复用 |
| 4 | **每个 worktree 独立环境**，但共享对象库 | 依赖/虚拟环境/构建产物各树独立；`fetch` 一次全树可见。缓存必须放大盘 |

### 0.1 什么时候该开树

| 场景 | 开新树？ |
|---|---|
| 一次只做一件事，改完就合 | 不必，直接切分支 |
| 两个分支都要能跑（对比实验、同时 review 两份实现） | **开**，两套依赖互不污染 |
| 手上有未提交改动，但要临时修另一个 bug | **开**（或 `git stash`，但 stash 三天后没人记得） |
| 要跑几小时的长任务（训练/评测/压测） | **开**，别让长任务和改代码抢同一个工作区 |
| 只是想看看上游代码长什么样 | 不必，`git show <ref>:<path>` / 临时树都行 |

### 0.2 为什么不用 stash 或再 clone 一份

| 做法 | 代价 |
|---|---|
| `git stash` 后切分支 | 改动被藏起来容易忘，切回来要 `pop`、冲突了手工解；环境还是只有一套 |
| 再 `git clone` 一份 | 对象库翻倍（几 GB），远端配置重配一遍，pull 两次才同步 |
| `git worktree add` | 共享对象库、不复制历史；一条命令得到干净工作区，`remove` 也只要一条 |

## 1. 目录约定

| 位置 | 用途 |
|---|---|
| `<repo-path>` | **主仓库**，checkout 固定留在 `<integration>` |
| `<repo-parent>/<repo>.worktrees/<branch-with-dashes>` | **worktree**，每个 feature 分支一个 |
| `<cache-dir>` | 包缓存（uv / pip / 构建缓存），放在**大盘**上 |

- 目录名 = 分支名里的 `/` 换成 `-`（目录名不能含 `/`）：`feat/my-topic` → `<repo>.worktrees/feat-my-topic`。
- **与仓库平级**（`../<repo>.worktrees`）的三个好处：
  1. `git status` 看不到它，不会被误提交；
  2. `rm -rf <repo>` 不会顺手删掉所有工作树；
  3. 多个树路径长度一致，脚本/命令好拼。
- 反例：`<repo>/.worktrees/`、`<repo>/build/wt/`、`<repo>/.claude/worktrees/` —— 都在仓内，迟早被提交或被清理脚本扫掉。

## 2. 建一个工作树

### 2.1 用脚本（推荐）

```bash
# 从集成分支拉一个新分支 + 工作树
bash <skills>/git-worktree/new_worktree.sh feat/my-topic --base <integration>

# 顺便把环境装好（命令在新建的树里执行）
bash <skills>/git-worktree/new_worktree.sh feat/my-topic \
  --base <integration> --setup-cmd '<install-cmd>'

# 先看看会做什么，不落地
bash <skills>/git-worktree/new_worktree.sh feat/my-topic --dry-run
```

| 参数 | 作用 |
|---|---|
| `<branch>` | 新分支名，或**已存在**的分支名（已存在就只 checkout） |
| `--base <ref>` | 新建分支的起点，默认 `HEAD` |
| `--root <dir>` | worktree 根，默认仓库同级 `<repo>.worktrees` |
| `--setup-cmd <cmd>` | 创建后在树内执行（装依赖）；失败返回非 0，树保留 |
| `--dry-run` | 只打印命令 |

退出码：`0` 成功 / `1` 目标已存在或命令失败 / `2` 参数或环境错误。
脚本会**拒绝覆盖**已存在的目录，也会提前拦下「分支已被别的树占用」——比 git 原生报错更好读。

### 2.2 手工等价命令

不想用脚本时照这个来，注意别踩相对路径的坑：

```bash
# 1) 算目录名（分支名里的 / → -），放在仓库同级
BRANCH=feat/my-topic
PARENT="$(dirname "$(git rev-parse --show-toplevel)")"
REPO="$(basename "$(git rev-parse --show-toplevel)")"
WT="$PARENT/${REPO}.worktrees/${BRANCH//\//-}"

# 2) 建分支 + 工作树（分支已存在就去掉 -b 及其后参数）
git worktree add -b "$BRANCH" "$WT" <integration>

# 3) 装独立环境
cd "$WT" && <install-cmd>
```

- `git worktree add` 的路径若用相对路径，是相对**当前目录**而非仓库根 —— 先 `cd` 到仓库根再用固定相对路径。
- 创建后 `git worktree list` 应能在主仓库里看到新树。看不到 = 建到别处去了。
- 想从**已有**分支（比如别人 push 的 `feat/other`）开工：`git fetch <origin>` 后用脚本 `new_worktree.sh feat/other`，它会直接 checkout。

### 2.3 典型场景：并行开发两条分支

```bash
# 主工作区停在 <integration>，不动。
# 树 A：改代码
bash <skills>/git-worktree/new_worktree.sh feat/parser  --base <integration>
# 树 B：另一条线，同时能跑
bash <skills>/git-worktree/new_worktree.sh feat/trainer --base <integration>

# 两个终端各进一个树，谁都不打断谁
cd <repo-parent>/<repo>.worktrees/feat-parser  && <install-cmd>
cd <repo-parent>/<repo>.worktrees/feat-trainer && <install-cmd>
```

- 两条分支各自提交、各自 push，最后各开一个 MR/PR。
- 主工作区一直干净 → 随时能同步上游（见 git-upstream-sync skill），随时能 review 别人的分支。
- 想验证「两条分支合起来会不会冲突」：别往主工作区手动 merge，开第三棵临时树试合，验完删掉。

## 3. 环境策略：一树一环境，缓存放大盘

- **每个 worktree 一份独立虚拟环境**（`.venv`）。好处：不同分支可装不同依赖版本，A 树升级 torch 不会把 B 树搞崩。
- **包缓存共享**：uv/pip 都已下载的包用硬链接复用，所以第二棵树装环境通常是秒级，不会重下大包。
- **缓存目录必须放大盘**，默认位置（家目录）在多树场景下会把系统盘撑爆：

```bash
# 放进 shell 配置或项目约定，别每次手打
export UV_CACHE_DIR=<cache-dir>/uv
export PIP_CACHE_DIR=<cache-dir>/pip
```

- 重建单个环境（只动这一棵树，别动别的树和主仓库）：

```bash
cd <worktree> && rm -rf .venv && <install-cmd>
```

- 确认自己在哪套环境里：

```bash
which python && python -c 'import sys; print(sys.prefix)'
```

- **开发环境与训练/集群侧环境互不影响**：集群按 **commit** 重建环境（镜像或远程安装），不吃你本地任何一棵树的 `.venv`。
  所以"在我树上跑得通"不等于"集群能跑"——交付前以 commit 为单位在干净环境复现一次。
- 多树并存时，缓存只会更大，不会更快消失：定期看 `du -sh <cache-dir>/* | sort -h | tail`，旧树删掉后缓存可整体清。

## 4. 常用操作

| 操作 | 命令 |
|---|---|
| 建树 | `bash <skills>/git-worktree/new_worktree.sh <branch> --base <integration>` |
| 列出全部树 | `git worktree list`（脚本用 `--porcelain`） |
| 进树 | `cd <repo-parent>/<repo>.worktrees/<branch-with-dashes>` |
| 移除（工作区干净） | `git worktree remove <path>` |
| 移除（树内有改动、确认不要了） | `git worktree remove --force <path>` |
| 清理失效记录 | `git worktree prune` |
| 挪位置 | `git worktree move <old-path> <new-path>` |
| 删已合并分支 | `git branch -d <branch>` |
| 锁住不想被 prune 的树 | `git worktree lock <path>` |

- 删树前先确认两件事：`git -C <path> status --short` 是空的；分支已 push 或已合并（`git branch --merged <integration>`）。
- 顺序：先 `git worktree remove`，再 `git branch -d`。反过来 git 会拦你（分支还被某个树 checkout 着）。
- 磁盘不够时排查：`du -sh <repo-parent>/<repo>.worktrees/*`，按大小从旧树删起。

## 5. 常见踩坑

| 现象 | 原因与处理 |
|---|---|
| 工作树整个被提交进仓库 | 建在仓内，`git add -A` 顺手带上。挪出去：`git worktree move`；已提交：`git rm -r --cached <path>` + 把 `<repo>.worktrees/` 写进 `.gitignore`（放在仓库外更好） |
| `fatal: '<branch>' is already checked out at '<path>'` | 同一分支被两个树 checkout。删旧树，或新树换分支名（铁律 3） |
| 删了目录，`git worktree list` 里还挂着 | git 只记路径，目录删了记录仍在。`git worktree prune` 清掉 |
| `git worktree prune` 清不掉 | 目录还**存在**（只是内容被弄乱），prune 只处理已消失的路径。用 `git worktree remove --force` |
| 系统盘突然满 | 每树独立 `.venv` + 缓存默认在家目录。把 `UV_CACHE_DIR`/`PIP_CACHE_DIR` 指到大盘，删旧树，再清缓存 |
| 在错误的树里改了半天 | 没有位置提示。提示符里显示 `pwd`；动代码前先 `git worktree list` 确认当前树 |
| 切分支时忘记自己在哪个树 | 树多了路径长得像。命名统一 `feat-xxx`，并且**只在该树的终端里**做该分支的事；不确定就 `git rev-parse --show-toplevel` |
| 主仓库被切到 feature 分支 | 铁律 1 被破坏。`git switch <integration>` 切回去；若该分支正被某树占用，先删那棵树 |
| 两边依赖版本打架 | 以为共享环境。每树独立 `.venv`，用 `sys.prefix` 确认；别把 `<repo>/.venv` 套给所有树 |
| `git worktree add` 建到了奇怪的地方 | 用了相对路径，被按"当前目录"解析。先 `cd` 到仓库根再用绝对路径 |
| 树里的新文件在主仓库 `git status` 看不到 | 正常：每个树有自己的工作区与索引。提交也要在该树里做 |
| 删树时提示有未跟踪文件 | `remove` 要求干净。确认不要了加 `--force`；要保留就先提交或 `git stash` 到该树分支 |

## 6. 项目约定（按你的仓库填写，填完删掉本模板说明）

| 项 | 填什么 |
|---|---|
| 主仓库路径 | `<repo-path>` |
| 内部远端名 | `<origin>`（可推；从已有分支开工前先 `git fetch <origin>`） |
| worktree 根 | `<repo-parent>/<repo>.worktrees`（必须在仓库外） |
| 基线分支 | `<integration>`（主工作区固定停在这里） |
| 建树命令 | `bash <skills>/git-worktree/new_worktree.sh <branch> --base <integration>` |
| 环境安装命令 | `<install-cmd>`（如 `<pkg-manager> sync --python <ver>`） |
| 激活环境 | `source <worktree>/.venv/bin/activate` |
| 缓存目录 | `<cache-dir>/uv`、`<cache-dir>/pip`（大盘，不放系统盘） |
| 训练/集群侧环境 | `<cluster-env>` 怎么来的（镜像 / 按 commit 装），以及与本地树的差异 |
| 清理习惯 | 合并后多久删树（如"MR 合并即删"），谁来删 |
