# SKILL_SPEC：新增 Skill 规范

本文件是**新增 / 修改 skill 的唯一权威规范**。提交任何 skill 前，逐条对照本文的检查清单。

## 0. 定位

一个 skill = 一个**可跨仓库复用**的「怎么做」单元：给 agent 一段可复制的流程 + 判据 + 踩坑。
它解决「某类任务该怎么做」，**不含**任何具体项目的文件路径、目录名、分支名、人名。

- 通用规则写在正文，是 skill 的主体，必须在任何仓库都成立。
- 项目特有约定只能写在 `SKILL.md` 末尾的「项目约定」一节，且用 `<占位符>` 写、让别人填。
- 违反通用性的路径 / 名称一律视为缺陷，按 §4 整改后再提交。

## 1. 目录与命名

```
<skills>/<skill-name>/
├── SKILL.md            # 必需：入口（frontmatter + 正文）
└── <script>...         # 可选：配套脚本，与 SKILL.md 同目录
```

| 规则 | 说明 |
|---|---|
| 目录名 == `SKILL.md` 的 `name` | 严格相等，全小写、连字符分词（`git-commit`） |
| 按功能域命名，不按项目命名 | `git-commit` ✅、`<某项目>-commit` ❌ |
| 家族前缀 | 同类用统一前缀：`git-commit` / `git-branch` / `git-release` |
| 一个 skill 一件事 | 承担两件不相干的事 → 拆成两个目录 |

## 2. SKILL.md 格式

### 2.1 frontmatter

```markdown
---
name: <skill-name>
description: <一句话说清「做什么 + 什么时候用」。当用户说「<触发词1>/<触发词2>」时使用。>
---
```

| 项 | 要求 |
|---|---|
| `name` | 与目录同名 |
| `description` | **必须含触发条件**；写用户会说的话（「提交代码」而非「vcs operation」）；触发词要具体、可枚举 |

### 2.2 正文骨架

```markdown
# <skill-name>：<一句话主题>

<为什么需要这个 skill，一句话。>

## 0. 铁律 / 核心判据
## 1. 标准流程（可直接复制的命令）
## 2. 常见踩坑（表格：现象 | 原因与处理）
## 3. 项目约定（如果有，用 <占位符> 写，见 §3）
```

要求：优先写**可执行的命令与判据**，少写空泛原则；每条规则最好配一个反例。

## 3. 通用性铁律（最重要）

skill 会被 clone 进任意仓库，因此：

1. **禁止写死绝对路径**：`/root/...`、`/home/...`、`/Users/...` 一律禁止。
2. **禁止写死具体项目路径 / 文件名**：`app/scripts/x.py`、`experiments/`、具体数据目录、具体分支名等，一律用 `<占位符>` 或通用词（`<entry>`、`<data>/`、`src/`）。
3. **禁止写死项目名**：目录名、`description`、正文、示例里都不出现 `<某项目>-...`；项目名只能作为「这一节留给用户填」的说明出现。
4. **自带脚本的位置用 `<skills>` 占位**：`<skills>` = 本集合在宿主仓库的位置（如 `agent_skill/`）。引用写成
   `bash <skills>/<skill>/<script>`，或挂钩子时用 `bash "$(git rev-parse --show-toplevel)/<skills>/<skill>/<script>"`。
5. **项目特有约定单独成节**（放末尾），全部用 `<占位符>` + 表格写，并注明「填完删掉模板说明」。
6. **命令要能在干净环境直接复制**：可运行、无未定义变量、依赖只限 POSIX shell / `git` / Python 标准库（见 §5）。

> 判据：把 skill 复制到另一个不相干的仓库，不改一个字也能直接照做 —— 只有末尾「项目约定」一节允许让用户填。

## 4. 自检（提交前必跑）

```bash
cd <skills>
# 1) 通用性：不得出现绝对路径、本仓库特有路径、项目名（下面第二行换成你已知的「不该出现」词）
grep -RInE '/home/|/root/|/Users/' <skill>/
grep -RIn '<你的项目名或特有目录>' <skill>/     # 应无输出

# 2) 脚本语法
bash -n <skill>/*.sh
python3 -c "import ast,sys; [ast.parse(open(f).read()) for f in sys.argv[1:]]" <skill>/*.py 2>/dev/null

# 3) frontmatter 与目录名一致
[ "$(grep -m1 '^name:' <skill>/SKILL.md | sed 's/name: *//')" = "<skill>" ] && echo OK

# 4) 脚本真跑一遍（空输入 / 正常输入各一次），确认失败返回非 0

# 5) 更新 README 第 1 节清单表；本文件规则有变时同步更新
```

## 5. 配套脚本规范

- 只依赖 POSIX shell 与 `git`；Python 脚本用标准库，不引入第三方依赖。
- 必须有 `--help` 或顶部注释说明用法；失败返回非 0。
- 守卫 / 检查类脚本要能**独立运行**（不依赖别的 skill）。
- 路径从 `$(dirname "$0")` / `git rev-parse --show-toplevel` 推导，不写死。

## 6. 长度与拆分

- **长度不限**：篇幅由内容决定，只要把适用范围、触发条件、流程、可执行命令、判据和踩坑说清楚即可；不以行数作为硬约束。
- 不要为了压行数省略关键判据或反例，也不要为了凑长度写空泛原则；篇幅长本身不是拆分理由。
- **拆分只看职责**：一个 skill 承担两件不相干的事 → 拆成两个 skill；只差几个参数 / 同一件事的不同场景 → 合并。
- 若一个 skill 内容确实很多，可按主题把细节放到配套文件（如 `templates/`、`scripts/` 或参考文档），但入口 `SKILL.md` 必须保留完整主流程，并明确指向配套文件。

## 7. 提交规范

- 一个 skill 一个提交：`feat(<skill-name>): ...`，`scope` 用 skill 名。
- 多个 skill 的改动拆成多个提交；`README.md` / 本文件的改动单独 `docs:`。
- 提交前用 `git-commit` skill 的大文件守卫拦一遍（`bash <skills>/git-commit/check_staged.sh`）。
