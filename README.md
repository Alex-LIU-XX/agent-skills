# Agent Skills

本目录是**给 AI coding agent 用的技能集合**，每个子目录是一个独立、可复用的 skill：
一个 `SKILL.md`（说明 + 流程 + 踩坑），加可选的配套脚本。

独立 git 仓库（不随任何上游项目分发），便于跨项目复用与单独演进。

---

## 1. Skill 清单

| Skill | 目录 | 解决什么问题 | 触发场景 | 附带脚本 |
|---|---|---|---|---|
| **git-commit** | [`git-commit/`](git-commit/) | 原子提交、大文件/数据集拦截、提交信息规范、误提交恢复 | "提交代码"、"整理后提交"、"拆提交"、"清理仓库" | `check_staged.sh`（暂存区守卫，可装 pre-commit hook） |
| **repo-layout** | [`repo-layout/`](repo-layout/) | 按文件角色分类归位（tools/scripts/configs/docs/results/logs），把杂乱目录整理成标准结构 | "整理代码"、"整理仓库"、"规范目录"、"代码管理"、"目录乱" | 无（纯规范 + 流程） |
| **report-spec** | [`report-spec/`](report-spec/) | 仓库 `docs/` 下报告与文档的统一归档规范（分类目录/日期命名/front matter/必备章节/索引维护/自检清单） | "写报告"、"整理文档"、"归档报告"、"补复现报告"、"测试报告"、"优化报告"、"冒烟报告"、"知识笔记" | `templates/report-template.md`（可复制模板） |
| **dataset-integration** | [`dataset-integration/`](dataset-integration/) | 把自有机器人数据集接入训练框架、落成新 benchmark（modality/数据配置/训练 yaml/评测桥模板） | "接入新数据集"、"加个 benchmark"、"用我自己的数据训练"、"写 model2bench interface" | `templates/`（5 个可复制模板） |
| **smoke-artifact-cleanup** | [`smoke-artifact-cleanup/`](smoke-artifact-cleanup/) | 扫描 + 清理冒烟/dry-run/canary 产物，多道安全护栏 + 默认预演 | "检查冒烟残留"、"清理冒烟产物"、"腾点磁盘" | `scan_smoke_artifacts.sh` / `clean_smoke_artifacts.sh` |
| **storage-planning** | [`storage-planning/`](storage-planning/) | 规范化权重/数据集/资产的存储（三层架构 + 环境辨识 + 确定性校验） | "整理存储"、"检查存储结构"、"校验 data 目录规范" | `detect_env.sh` / `check_storage.sh` |
| **submit-training** | [`submit-training/`](submit-training/) | 跨云训练任务统一提交（预热/自检/监控/训后补救） | "提交训练任务"、"跑一版训练"、"上 GPU 集群训练"、"补评测报告" | `submit_train.sh` 等 5 个脚本 |

> 新增 skill 后**务必更新此表**（第 4 节有检查清单）。

## 2. 目录约定

> 约定符号：下文 `<skills>` 表示**本集合在你宿主仓库里的位置**（本仓库原名 `agent_skill`，clone 进别的项目后目录名自定，命令里用它代入即可）。

```
<skills>/                        # ← 本集合根
├── README.md                    # 总览（本文件）
├── SKILL_SPEC.md                # 新增 skill 的规范（必读）
├── git-commit/                  # 一个 skill = 一个目录，目录名 = frontmatter 的 name
│   ├── SKILL.md                 # 唯一必需的入口文件
│   └── check_staged.sh          # 可选：配套脚本，与 SKILL.md 同目录
└── <next-skill>/
    ├── SKILL.md
    └── ...
```

规则：

- **目录名必须等于 `SKILL.md` 的 `name`**，全小写、连字符分词（`git-commit`、`dataset-audit`）。
- 按**功能域**命名，不按项目命名：`git-commit` ✅、`<某项目>-commit` ❌。
  项目特有的约定写进 SKILL.md 正文里「项目约定」一节，不要进名字。
- 同一家族用统一前缀便于检索：`git-commit` / `git-branch` / `git-release`。
- 配套脚本放**同目录**，路径引用一律写成 `<skills>/<skill>/<script>`（`<skills>` 换成实际目录，从仓库根即可复制执行）。

## 3. 新增一个 Skill

> 完整规范（命名、frontmatter、通用性铁律、自检清单、提交规范）见 [`SKILL_SPEC.md`](SKILL_SPEC.md)，本节是快速上手。

### 3.1 脚手架

```bash
cd <skills>
mkdir -p <skill-name>
$EDITOR <skill-name>/SKILL.md
```

`SKILL.md` 最小骨架：

```markdown
---
name: <skill-name>
description: <一句话说清"做什么 + 什么时候用">。当用户要求"<触发词1>/<触发词2>"时使用。
---

# <skill-name>：<一句话主题>

<为什么需要这个 skill，一句话。>

## 0. 铁律 / 核心判据
## 1. 标准流程（可直接复制的命令）
## 2. 常见踩坑（表格：现象 | 原因与处理）
## 3. 项目/环境特定约定（如果有）
```

### 3.2 编写要求

| 项 | 要求 |
|---|---|
| `name` | 与目录同名，全小写连字符 |
| `description` | **必须包含触发条件**——agent 靠它决定是否加载；写用户会说的话（"提交代码"而不是"vcs operation"） |
| 正文 | 优先写**可执行的命令与判据**，少写原则；每条规则最好有反例 |
| 长度 | 150–300 行为宜；超过 300 行说明该拆成两个 skill |
| 脚本 | 必须能独立运行、有 `--help`/注释、失败返回非 0、在 skill 内自验证过 |
| 绝对路径 | 禁止写死个人路径；用 `git rev-parse --show-toplevel` / `$(dirname "$0")` 推导 |

### 3.3 自检（提交前）

```bash
# 1) 语法
python3 -c "import ast,sys; [ast.parse(open(f).read()) for f in sys.argv[1:]]" <skill>/*.py 2>/dev/null
bash -n <skill>/*.sh 2>/dev/null

# 2) frontmatter 与目录名一致
grep -m1 '^name:' <skill>/SKILL.md

# 3) 脚本真跑一遍（至少在空输入/正常输入下各一次）

# 4) 大文件守卫（本仓库自带）
bash <skills>/git-commit/check_staged.sh
```

## 4. 更新清单（改动本仓库时逐条对）

- [ ] 新增/改名的 skill 已同步到第 1 节的清单表
- [ ] 目录名 == `SKILL.md` 的 `name`
- [ ] `description` 里写清了触发词
- [ ] 脚本自测通过，且没有写死个人路径
- [ ] 没有把数据、权重、视频提交进来（用 `git-commit` skill 的守卫）
- [ ] 提交粒度：**一个 skill 一个提交**，不要和别的 skill 混在一起

## 5. 提交约定

本仓库自己也在用 [`git-commit`](git-commit/) 这套规则，dogfooding：

```bash
cd <skills>
bash git-commit/check_staged.sh          # 提交前自检
git add <skill-name>/                    # 只加这次涉及的 skill 目录
git commit -F - <<'MSG'
feat(git-commit): <新能力/修复的一句话>

为什么改 + 怎么验证的
MSG
```

提交信息里的 `scope` 用 skill 名：`feat(dataset-audit): ...`、`fix(git-commit): ...`、`docs(readme): ...`。
`README.md` 的改动单独用 `docs(readme):`，别塞进功能提交里。

## 6. 如何被 agent 发现

不同 agent 运行时扫描的技能目录不同，常见做法是把 skill 目录**链接**到运行时约定的位置
（`~/.claude/skills/`、`<repo>/.agents/skills/` 等）：

```bash
# 例：把本仓库所有 skill 挂到一个运行时技能目录下
RUNTIME_SKILLS=~/.claude/skills        # 按你的运行时改
mkdir -p "$RUNTIME_SKILLS"
for d in <skills>/*/; do
  [ -f "$d/SKILL.md" ] || continue
  ln -sfn "$(cd "$d" && pwd)" "$RUNTIME_SKILLS/$(basename "$d")"
done
```

直接复制也可以用，但**链接更省事**——改本仓库即刻生效，不必同步。

## 7. 维护

- 一个 skill 变得太长（> 300 行）或承担两件事时，拆成两个目录。
- 废弃 skill：先在清单表标 `(deprecated, 见 <替代>)`，保留一个提交周期后再删目录。
- 本仓库不引入构建/依赖管理；脚本只依赖 POSIX shell 与 `git`，Python 脚本用标准库。
