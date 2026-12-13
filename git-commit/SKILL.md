---
name: git-commit
description: 干净提交规范：一次提交只做一件事（原子提交）、提交前强制拦截数据集/权重/视频等大文件、提交信息说清动机与验证方式、误提交后的恢复。当用户要求"提交代码/整理后提交/commit/push/拆分提交/清理仓库"，或一个任务即将产生 git 提交时使用。
---

# git-commit：干净提交（原子提交 + 大文件防护）

> `docs/agent_skill/` 下的 skill 之一，集合总览见 [`../README.md`](../README.md)。
> 本目录：`SKILL.md`（本文件）+ `check_staged.sh`（暂存区守卫）。

三件事按顺序做：**先分类改动 → 再分批暂存 → 最后自检提交**。任何一步觉得"顺手一起提交吧"都是事故的开始。

## 0. 三条铁律

1. **一个 commit 一件事。** 判据：这个 commit 能否被单独 `git revert` 而不牵连别的工作。
2. **数据、权重、产物永不入库。** 数据集、checkpoint、视频、渲染帧、缓存 —— 只进 `.gitignore`。
3. **提交信息写"为什么"。** "改了什么"看 diff 就知道，需要写的是动机、取舍、验证方式。

## 1. 提交前自检（必跑）

```bash
# 1) 看清全部改动
git status --short
git diff --stat                      # 未暂存的
git diff --cached --stat             # 已暂存的

# 2) 大文件 / 数据 / 密钥拦截（本 skill 自带，有问题返回 1）
bash docs/agent_skill/git-commit/check_staged.sh

# 3) 确认要提交的确实是代码（不是临时脚本、调试打印）
git diff --cached --name-only
```

`check_staged.sh` 会拦四类东西：

| 检查 | 拦截内容 |
|---|---|
| 扩展名黑名单 | `.npz .npy .parquet .pkl .pt .pth .onnx .safetensors .bin .mp4 .zip ...` |
| 单文件体积 | 默认 > **5 MB**（`SKILL_COMMIT_MAX_MB=2` 可调严） |
| 被 `.gitignore` 命中却仍暂存 | 说明用了 `git add -f`，或规则晚于文件加入 |
| 敏感文件 | `.env`、私钥、`credentials*`、`secrets.*` |

可选：装成硬性钩子，`git commit` 时自动跑（脚本位置按仓库实际情况改）。

```bash
cat > .git/hooks/pre-commit <<'HOOK'
#!/usr/bin/env bash
# 钩子在仓库根执行；skill 放在别处时用绝对路径
bash "$(git rev-parse --show-toplevel)/docs/agent_skill/git-commit/check_staged.sh" || exit 1
HOOK
chmod +x .git/hooks/pre-commit
```

> 钩子装在 `.git/hooks/` 里，不随仓库分发（clone 后需重装）。
> 确实要提交被拦的文件（例如更新仓库里已有的 `media/*.gif`）时，用 `git commit --no-verify` 显式跳过——
> **只在确认过文件体积后这么做**，否则等于关掉保险。

### 1.1 提交前的最小验证

坏的提交比没有提交更糟。**没跑过的代码不要提交**，至少做与改动规模匹配的检查：

```bash
# Python 语法（秒级，先拦低级错误）
python3 -c "import ast,sys; [ast.parse(open(f).read()) for f in sys.argv[1:]]" <files>

# Shell 语法
bash -n <script.sh>

# 冒烟：小规模真跑一遍
python repro/x.py --num_envs 2 --num_steps 20

# 有测试就跑
pytest -q tests/ -k <相关模块>
```

数据或依赖有变更时，**在提交正文里写清怎么验证的**（例如 "4 envs x 60 steps -> 7 episodes, 0 falls"），
这是评审唯一能判断"改了会不会坏"的依据。

### 1.2 别提交不属于你的改动

`git status` 里出现看不懂的文件（别人的实验、IDE 生成物、他人未完成的工作）时：**先问，不要 `git add -A` 顺手带上**。
判断不了就先看内容或挪开：

```bash
git diff <path>
git stash push -- <path>     # 保留但移出工作区
```

## 2. 怎么拆：一个 feature 一件事

**按"层/关注点"拆，不按文件数量拆。** 典型切分（本仓库实测过的顺序）：

```
1. feat(collect): 数据采集脚本 + 共用模块
2. feat(dataset): npz -> LeRobot 转换
3. feat(train): 训练与离线评估脚本
4. feat(rollout): 闭环推理服务端 + 客户端
5. feat(plot): 曲线与视频渲染工具
6. docs(report): 结果报告
7. chore(gitignore): 忽略数据集与产物
```

四个信号说明该拆：

- commit message 里出现 **"and"**（"add collector *and* fix the camera pose"）→ 拆
- 两个改动**回滚其中一个**会破坏另一个 → 拆
- 一个是**行为变更**、另一个是**格式化/重命名** → 拆
- 一次提交 **> 500 行且跨 3 个以上子系统** → 大概率该拆

反过来，不必拆的：一个函数的实现 + 它的单元测试 + 调用点更新（同一件事的三个面）。

### 拆分已混杂的工作区

```bash
# A. 按文件拆（最常用）
git add repro/collect_vla_data.py repro/vla_common.py
git commit -m "feat(collect): rollout collector with dual RGB cameras"

# B. 同一文件里按 hunk 拆
git add -p repro/rollout_vla.py     # y/n/s/e 逐块挑，s 拆更小块

# C. 暂存区挪错了
git restore --staged <path>         # 只取消暂存，不动工作区
git restore --staged .              # 清空暂存区重来

# D. 想把已提交的内容拆开
git reset --soft HEAD~1             # 保留改动到暂存区，重新分组提交
```

## 3. 大文件与数据集的防护

### 3.1 `.gitignore` 分层

仓库根放通用规则，数据密集的子目录放局部规则（谁产生产物谁负责）：

```gitignore
# 根 .gitignore —— 通用
*.pt
*.onnx
*.mp4
__pycache__/

# 数据/训练目录（本项目实测写法）
repro/vla_data/     # 原始 npz + LeRobot 数据集（GB 级）
repro/vla_logs/     # checkpoint、全量训练状态（单份 5–20 GB）
repro/videos/       # 渲染产物
```

### 3.2 关键陷阱：规则对**已跟踪**文件无效

文件一旦被 git 记录过，`gitignore` 不会让它变回未跟踪。必须显式移出索引：

```bash
git rm -r --cached repro/vla_data        # 保留磁盘文件，只从索引移除
git commit -m "chore: stop tracking collected datasets"
```

发现"忽略规则没生效"时，先查这个：

```bash
git ls-files repro/vla_data | head        # 有输出 = 已跟踪，ignore 无效
git check-ignore -v <path>                # 有输出 = 被哪条规则命中
```

### 3.3 误提交之后（按严重程度递进）

```bash
# 还没 commit —— 最简单
git restore --staged big.npz

# 已 commit 但没 push —— 重写这一个提交
git reset --soft HEAD~1
git restore --staged big.npz
git commit -m "..."

# 已 push —— 不要 rebase 公共历史；用反转提交移出文件
git rm --cached big.npz && git commit -m "chore: drop accidental data file"

# 大文件已进历史且必须清除（会改写历史，团队要同步）
pip install git-filter-repo                    # 不在 git 本体里，需单独装
git filter-repo --path big.npz --invert-paths    # 或用 BFG Repo-Cleaner
```

## 4. 提交信息

格式：`<type>(<scope>): <一句话结论>`，正文写动机、取舍、验证。

```
feat(collect): rollout collector with dual RGB cameras

- 201-d policy obs / 70-d proprio / foot contacts+forces at 50 Hz
- one instruction per episode rendered from velocity command and terrain
Verified: 4 envs x 60 steps -> 7 episodes, 0 falls, frames inspected.
```

| type | 用途 |
|---|---|
| `feat` | 新能力 |
| `fix` | 修 bug（正文写复现条件与根因） |
| `refactor` | 不改行为的重组 |
| `perf` | 性能 |
| `docs` | 文档、报告 |
| `test` | 测试 |
| `chore` | 构建、依赖、`.gitignore`、清理 |

避免：`update`、`fix bug`、`wip`、`final`、`111`。**不要一次提交里混 feat + chore**——把 `.gitignore` 改动单独成一个 `chore:` 提交，评审时最容易漏的就是它。

## 5. 标准工作流

```bash
cd <repo>
git status --short                       # 1) 有什么改动
bash docs/agent_skill/git-commit/check_staged.sh    # 2) 空暂存区跑一次（确认规则生效）
# 3) 第一批：最小可工作单元
git add <files-of-feature-1>
bash docs/agent_skill/git-commit/check_staged.sh    # 4) 暂存后必跑
git diff --cached                        # 5) 逐行看一遍（最难被抓的 bug 在这里）
git commit -F - <<'EOF'
feat(scope): one-line conclusion

why + how it was verified
EOF
# 6) 重复 3-5 直到 status 干净
git log --oneline -3                     # 7) 回头看这批提交是否"一事一件"
git push origin <branch>
```

`git commit -F - <<'EOF'` 比 `-m` 更适合多行正文，且不会因引号转义出错。

## 6. 常见踩坑

| 现象 | 原因与处理 |
|---|---|
| 提交里混进一堆不相关文件 | 用了 `git add .` / `-A`。改用**显式路径**；暂存后先 `git diff --cached --name-only` 核一遍 |
| 数据集删了但仓库还是很大 | `git rm --cached` 只影响新提交，旧 blob 仍在历史里。需要 `filter-repo` 或重新克隆 |
| 忽略规则写了无效 | 文件已被跟踪 → `git rm --cached` |
| 想提交被忽略的单个文件 | `git add -f` 会绕过规则；确实需要时用**文件级** `!` 例外，而不是 `-f` |
| `check_staged.sh` 报警但文件很小 | 可能是扩展名黑名单命中（如小的 `.bin` 配置）。改扩展名（`.bin` → `.txt`）或调整黑名单 |
| `--amend` 后同事的 rebase 全乱 | 只对**未推送**的提交用 `--amend`；已推送就补一个新提交 |
| 渲染图/QA 图要不要提交 | 小图（< 1 MB）作为**结果证据**提交（放 `results/`）；整段视频、逐帧序列不提交 |
| 提交里混入 IDE/系统文件 | `.vscode/`、`.idea/`、`*.swp`、`.DS_Store` 放进根 `.gitignore`；已提交过的用 `git rm --cached` |
| 仓库很大但工作区看着很小 | 大文件在**历史**里。`git count-objects -vH` 看 `size-pack`，用 `git rev-list --objects --all | git cat-file --batch-check` 找元凶 |
| 提交后发现漏了一个文件 | 未推送：`git commit --amend --no-edit`；已推送：单独补一个 `fix:` 提交 |

## 7. 本仓库（terrain-grounded-imagination）的约定

| 目录 | 处理 |
|---|---|
| `repro/vla_data/` | **忽略** —— 原始 npz（2.6 GB）+ LeRobot 数据集（2.0 GB） |
| `repro/vla_logs/` | **忽略** —— checkpoint 单份 5–7 GB，全量训练状态单份 20 GB |
| `repro/videos/` | **忽略** —— 渲染出的 mp4 |
| `repro/results/` | **提交** —— 结论图（PNG，几十~几百 KB）与评估 JSON |
| `media/`、`fpm/demo/*.pt` | 上游仓库自带的展示素材，已跟踪，不要误删或覆盖 |

提交前的经验数字：`repro/vla_logs` 与 `repro/vla_data` 合计 ~16 GB，**任何一次提交让仓库增长超过 5 MB 都该停下来看看**，因为这意味着有产物混进来了。
