---
name: git-upstream-sync
description: 维护 fork 的上游同步规范：上游远端当只读镜像（只 fetch），用 merge 把上游并进长期集成分支、绝不 rebase 共享历史，改上游文件必须补丁登记 + 收敛在标记区块，每次同步后更新"已核对的上游 SHA"并跑测试。当用户说「同步上游」「拉上游最新」「上游冲突」「维护 fork」「补丁登记」「上游改了怎么办」「rebase 到最新」时使用。
---

# git-upstream-sync：上游同步与补丁治理

维护 fork 的成本几乎全花在「下次同步要解多少冲突」上。**能新增文件就别改上游文件**——同步就从「逐个人工 merge」退化成 `fetch` + `merge` + 跑测试。

> 本技能集合下的 skill 之一，总览见 [`../README.md`](../README.md)。本目录：`SKILL.md` + `list_unregistered_patches.sh`。
> 下文 `<skills>` = 本集合在宿主仓库里的位置；`<upstream>` / `<integration>` / `<patch-registry>` 等占位符含义见第 9 节。

## 0. 六条铁律

| # | 铁律 | 判据 / 反例 |
|---|---|---|
| 1 | **上游远端只读**：只 `git fetch`，永不在上游 ref 上 commit / push / rebase | 上游 ref 上出现你的提交，下次拉取必炸。要改就在自己的分支上改 |
| 2 | **集成分支用 merge 同步上游**，不用 rebase | rebase 共享集成分支会改写所有人依赖的历史；merge 保留双历史，冲突边界清晰 |
| 3 | **新能力优先「新增文件」**，不改上游文件 | 新增文件上游永不触碰 → 零冲突；改上游文件 = 每次同步付一次人工 merge 的税 |
| 4 | **改上游文件必须登记** `<patch-registry>`，并收敛在标记区块内 | 没登记 = 下次同步的冲突来源不可解释；区块外散落的改动 review 时抓不到 |
| 5 | **每次同步后更新「最近核对的上游 SHA」并跑测试** | SHA 不更新，没人知道当前到底跟到上游哪一版，回滚都无从下手 |
| 6 | **同步提交只做同步**，不夹带功能改动 | 一个 commit 既能被单独 revert 又能说明「同步到哪一版」，才算干净 |

## 1. 分支模型：三个角色

| 角色 | 例子 | 谁能动 |
|---|---|---|
| 上游只读远端 | `<upstream>/<upstream-branch>` | 无人。只 `fetch` |
| 长期集成分支 | `<integration>` | 全员，经 MR/PR |
| feature 分支 | `feat/<topic>`、`dev/<name>` | 个人，在 worktree 里开发 |

```
<upstream>/<upstream-branch>   ← 上游只读远端：只 fetch，从不提交
        │
        │  merge（月级；保留双历史，绝不 rebase）
        ▼
  <integration>  =  上游 + 全部补丁        ◄── feature 分支合并到这里
        ▲
        │  merge / squash（feature 先 rebase 到 <integration>）
   feat/<topic>  ──► 在 worktree 里开发（见 git-worktree skill）
```

三条边界：

- 上游 → `<integration>`：**只有 merge**，方向不可逆。
- `<integration>` → feature：要吸收最新集成分支时，**只 rebase feature**（第 7 节）。
- 任何分支都**不要**直接 commit 到上游远端本地 ref（`<upstream>/<branch>` 是 remote-tracking ref，`git checkout` 会 detached，改了就丢）。

## 2. 同步流程（可直接复制）

```bash
# 1) 先确认远端配置：上游只读、内部远端可写
git remote -v

# 2) 拉上游（只下载，不动工作区）
git fetch <upstream>

# 3) 集成分支跟上内部远端
git switch <integration>
git pull --ff-only                     # 本地的集成分支不应有未推送提交；失败就先查
```

```bash
# 4) 合并上游：--no-ff 保证留下一个可审计的同步点
git merge --no-ff <upstream>/<upstream-branch>
```

冲突只应出现在登记表里的文件；处理：

```bash
git status                             # 冲突清单
git diff --name-only --diff-filter=U   # 只看尚未解决的
# 逐个文件：保留上游新增 + 保留 <PREFIX> PATCH 区块
# 同一区域双方都改 → 按语义手工合并，不要整块选 ours/theirs
grep -n '<<<<<<<\|=======\|>>>>>>>' <file> || echo '无冲突标记'
git add <file>
git merge --continue                   # 不想继续：git merge --abort
```

```bash
# 5) 同步后三件事，缺一不可
git rev-parse --short <upstream>/<upstream-branch>     # 本轮上游 HEAD
#    ①把它写进 <patch-registry> 顶部「最近核对的上游 SHA」
#    ②跑测试（至少：导入/构建 → 单测 → 一次小规模冒烟训练或推理）
#    ③自检漏登记：
bash <skills>/git-upstream-sync/list_unregistered_patches.sh <patch-registry> \
  --base <upstream>/<upstream-branch>
git push <origin> <integration>
```

冲突量大（上游重构、大版本升级）时，先开临时分支练手，验证通过再合回：

```bash
git switch -c chore/sync-upstream-$(date +%Y%m%d) <integration>
git merge --no-ff <upstream>/<upstream-branch>
# 解冲突 + 跑测试；稳定后再合回
git switch <integration> && git merge --no-ff chore/sync-upstream-$(date +%Y%m%d)
```

好处：集成分支始终可发布，练手失败直接 `git branch -D`。

## 3. M vs A：决定同步成本的概念

| | **M**（Modified） | **A**（Added） |
|---|---|---|
| 定义 | 修改了上游已有文件 | 只新建文件（上游从不知道它） |
| 同步时 | 每次都要人工 merge，冲突概率随上游活跃度上升 | 零冲突 |
| 必须做 | 登记到 `<patch-registry>` + 标记区块 | 不必登记（可列「仅备查」清单） |
| 代价 | 长期维护税，越晚还越贵 | 几乎为零 |

判据只有一句：**这个改动能不能落在一个上游不知道的新文件里？**
能 → A；不能 → 先想注册表 / 子类 / 包装，最后才选 M。

### 3.1 四类扩展点（增量优先）

| 需求 | 增量做法（首选） | 不要做（污染上游） |
|---|---|---|
| 新框架 / 新策略 | 在 `<framework-dir>/` 下**新建文件**，用注册表装饰器挂上去 | 改上游既有框架核心文件 |
| 新数据集 | 注册到数据集注册目录 `<data-registry>/` | 改共享 dataloader 接口 |
| 新 transform / 预处理 | 新建独立文件，再在包里加**一行**导出 | 往既有 transform 文件里塞十几个函数 |
| 新 benchmark / 新机器人 | 新建独立目录 `<bench-dir>/` | 在既有 benchmark 目录里加 `if` 分支 |

反例：把十几个新方法塞进上游既有类（M，删除行也多）→ 该拆成独立文件 + 注册（A）。
好范例：新能力全以新文件落地，只在注册处留一行 import。

## 4. 补丁登记表（`<patch-registry>`）

固定结构：

```markdown
# 上游补丁登记表

**最近核对的上游 SHA**：`<sha>`（= 当前 <integration> 所含的上游点，<日期> 核对）

| Patch ID | 文件 | 原因 | 类型 | 规模 | 负责人 |
|---|---|---|---|---|---|
| P001 | `<upstream-file>` | 为什么必须动上游文件（一句话说清语义） | 增强 | ~N | <name> |
| P002 | `<upstream-file>` | ... | 接入 | ~N | <name> |
```

- **类型只有三值**：`增强`（在原能力上扩展）/ `接入`（为新功能加挂载点）/ `配置`（参数、依赖）。
- **一行一个文件**；同一文件多处独立改动可拆 `P004` / `P004b`，但要和标记区块编号对得上。
- **冲突只会出现在这张表里的文件**。冲突里冒出表外文件 → 有漏登记，先补一行再继续解。
- 表顶部的 SHA 是这张表的「有效期」：SHA 不更新，表就过期了。

配套脚本（差集判定，不联网、只依赖 bash + git）：

```bash
# 默认基线 = merge-base(HEAD, 当前分支的上游)
bash <skills>/git-upstream-sync/list_unregistered_patches.sh <patch-registry>

# 显式指定基线 / 上游 ref
bash <skills>/git-upstream-sync/list_unregistered_patches.sh <patch-registry> \
  --base <base-ref> --upstream-ref <upstream>/<upstream-branch>
```

| 退出码 | 含义 | 动作 |
|---|---|---|
| 0 | 改到的上游文件全部已登记 | 继续 |
| 1 | 有未登记的上游文件（脚本会列出来） | 补登记，或改写成新增文件 |
| 2 | 参数 / 仓库 / 登记表错误 | 看 stderr |

两种用法都要：**改完代码立刻跑**（拦住新增的 M），**同步完再跑**（此时 diff 里应只剩补丁文件）。

## 5. 标记区块（marker）

对上游文件的每处改动，尽量收敛在可见标记内：

```python
# --- <PREFIX> PATCH P003: 本地扩展点（见 <patch-registry>） ---
...本地代码...
# --- END <PREFIX> PATCH P003 ---
```

- `<PREFIX>` 全大写、全仓库唯一（一套 fork 用一个前缀就够），便于 `grep -c` 统计补丁数量。
- 编号回指登记表的 Patch ID：review 时按编号跳转，merge 时按编号定位冲突区域。
- **新改动先写标记再提交**；历史改动没标记的不强制回填，但下次碰这个文件、或解它的冲突时顺手补上。
- 标记区块要**可整块删除**：删掉就回到上游行为。做不到整块删，说明这块改动本该外置成新文件（第 6 节）。
- 语言不同语法不同：`#`（Python/YAML/shell）、`//`（C++/JS）、`<!-- -->`（Markdown/XML），保持每处等宽对齐。

## 6. 补丁瘦身（M → A）

M 文件越少，每次同步的冲突面越小。先处理「本来就不必改上游」的那批：

| 信号 | 典型形态 | 处理 |
|---|---|---|
| 死示例 / 死配置 | 全仓库无引用（示例类、注释掉的分支、没人调的工具函数） | 回退上游；需要时另存为 opt-in 新文件（import 即注册） |
| 无消费者 | 导出了但没人从包里 import（都用子模块直导） | 回退导出，调用点改成直接子模块导入 |
| 依赖冗余 | 上游已在别处声明（包管理文件/锁文件里重复） | 回退，避免版本口径打架 |
| 指向不存在的文件 | 改了一半的配置路径 | 回退；自己的配置放 `<cfg-dir>/` 独立文件 |

外移手段：把**可变行为**变成独立配置 / 新文件 / 子类 / 包装函数 / 注册项，上游文件回到原生态，行为靠自己的默认值保持。

```bash
# 一个补丁一次提交：回退上游文件 + 新增替代文件放同一提交，review 才看得出等价性
git switch -c refactor/reduce-patch-P0xx
# ...回退 + 外移...
<test-cmd>                        # 必跑：行为不变才叫瘦身
git commit -m "refactor(upstream): make P0xx additive"
```

- 改完更新登记表：删掉该行，在「仅备查（A）」区补上替代文件名。
- **不要一次重构多个补丁**：回归了分不清是谁的锅；一次一个、每次跑回归。
- 先挑 `删-` 少的（纯追加、微改），收益/风险比最高；`删-` 多、深内联在既有函数里的放最后。

## 7. 个人分支 → 集成分支

```bash
git fetch <origin> && git fetch <upstream>
git switch <integration> && git pull --ff-only
git switch <my-branch>
git rebase <integration>                       # 只 rebase 个人分支
git push --force-with-lease <origin> <my-branch>
```

- 用 `--force-with-lease` 而非 `--force`：远端有别人新推送时会被拒绝，避免覆盖他人工作。
- 提 MR/PR 到 `<integration>`：`<mr-cli> mr create --source-branch <my-branch> --target-branch <integration>`；没有 CLI 就走网页。
- **绝不 rebase `<integration>` 或 `<upstream>`**：共享集成分支只接受 merge。
- 冲突原则：两边语义都保留（上游新增的段 + 你的改动），删净 `<<<<<<<`/`=======`/`>>>>>>>` 三行，**重新跑测试**再 `git add`。
- `git rebase --continue` 卡在编辑器时用 `GIT_EDITOR=true git rebase --continue`；中途放弃 `git rebase --abort`，回到开始前状态。
- rebase 后本地与远端显示「分叉」属正常。**不要用 `git pull` 去"修"**——会引入 merge commit 抹掉线性历史，直接强推即可。

## 8. 常见踩坑

| 现象 | 原因与处理 |
|---|---|
| 上游 force-push / 把历史 squash 成一条，同步点全丢 | 上游重写历史。别跟着 rebase 集成分支；用 `git merge` 吸收新历史，需要对比时用旧上游 SHA：`git diff <old-sha> <new-sha>` |
| 冲突文件不在登记表里 | 漏登记。先补一行再解冲突，否则下次同步同样漏，还会漏得更隐蔽 |
| 忘了更新「最近核对的上游 SHA」 | 没人知道当前跟到哪一版，回滚无参照。把「更新 SHA」固定写进同步清单，别靠记忆 |
| 把只读上游当 `origin` 推了代码 | 远端名混乱。`git remote -v` 核对；给上游远端设 `git remote set-url --push <upstream> no_push`，误推会直接报错 |
| rebase 了集成分支 | 共享历史被改写，所有人必须重新拉。立即停手：让集成分支回到原提交（`git reflog`）后强推恢复，禁止让大家跟着 rebase |
| 同步提交里混进功能改动 | 一次 merge 里顺手改代码 → 冲突和回滚都分不清是谁的。同步只做同步（独立 merge commit 或 `chore/sync-upstream-*` 分支），功能另开分支 |
| 本地全绿，集群一跑就崩 | 只在开发环境验证过。同步后至少跑三层：导入/构建 → 单测 → 一次小规模冒烟；环境差异写进第 9 节 |
| 上游删掉了我们改过的函数 | 上游重构。按标记区块找调用点，改到新 API，并在登记表该行备注迁移原因 |
| 集成分支上 `git pull` 冒出莫名 merge commit | 默认 pull = fetch + merge。集成分支一律 `git pull --ff-only`，失败说明本地有分叉，先查再动 |
| 文件被改过但 diff 看起来没变 | merge 时整块选了 ours，上游改动被覆盖。用 `git diff <upstream>/<upstream-branch> -- <file>` 复核 |
| 同步后测试通过但行为变了 | 上游改了默认值/枚举，我们的补丁仍按旧假设。补丁区块里加显式参数，别依赖上游默认 |

## 9. 项目约定（按你的仓库填写，填完删掉本模板说明）

| 项 | 填什么 |
|---|---|
| 上游远端名 | `<upstream>`（如 `upstream`，只读） |
| 上游分支 | `<upstream-branch>`（如 `main`） |
| 内部远端名 | `<origin>`（可推） |
| 集成分支 | `<integration>`（如 `integration/main`） |
| 补丁登记表 | `<patch-registry>`（如 `<docs-dir>/patch-registry.md`） |
| 标记前缀 | `<PREFIX>`（如 `ACME`） |
| 漏登记检查 | `bash <skills>/git-upstream-sync/list_unregistered_patches.sh <patch-registry>` |
| 测试入口 | `<test-cmd>`（如 `<pkg-manager> run pytest <tests-dir>`） |
| 冒烟入口 | `<smoke-cmd>`（小规模训练/推理，1–2 分钟级） |
| 环境差异 | `<dev-env>` vs `<cluster-env>` 的差异与注意事项 |
