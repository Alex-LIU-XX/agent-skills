---
name: repo-layout
description: 仓库与多项目布局目录规范：把代码/脚本/配置/文档/产物按角色分类归位——工具类脚本进 tools/、bash 启动命令进 scripts/、手写 yaml 配置进 configs/、文档进 docs/、结果与日志进 results/logs，并把杂乱的复现/实验目录整理成标准结构；同时约束 skills 所在目录（如 agent-skills 同目录）只能是文件夹，禁止散落文件。当用户要求"整理代码/整理仓库/规范目录/代码管理/把脚本分类放置/目录乱/整理工作区/agent-skills 同目录有散落文件/workspace 根有散落文件"时使用。
---

# repo-layout：仓库目录规范（按文件角色分类归位）

> 本技能集合下的 skill 之一，总览见 [`../README.md`](../README.md)。

复现/实验目录最容易乱：入口脚本、一次性工具、绘图脚本、启动命令、配置、文档、结果产物全部堆在根目录。
这个 skill 给一套**按"文件角色"而不是按创建时间/来源**的分类法，并给出可复制的搬迁流程。

## 0. 铁律

1. **按文件"做什么"分类，不按"哪来的/哪天建的"分类。** 判据永远是"这个文件被谁、以什么方式调用"。
2. **动文件前先看 import 图。** 被 `from pkg.x import` 或靠 `sys.path` 就地导入的模块，是"包/库"，不能当普通脚本随便挪。
3. **搬完必做三件事**：修路径引用 → 语法检查 → 至少跑一次冒烟。搬而不验 = 制造一个"看起来更整洁但跑不起来"的仓库。
4. **数据/权重/视频只进产物目录并进 `.gitignore`**，永远不进代码目录、不入库。

## 1. 标准目录结构

```
<project>/
├── README.md          # 入口文档（唯一留在根目录的 .md，是导航不是正文）
├── docs/              # 文档：报告、笔记、设计说明
├── scripts/           # bash 启动/安装命令：run_*.sh、install_*.sh
├── configs/           # 手写的 yaml/json/toml 配置
├── tools/             # 工具类脚本：转换/绘图/对比/检查/导出（一次性、辅助）
├── src/ 或 <pkg>/     # 可复用库/模块（组成包、被 import 的核心代码）
├── <入口>.py          # 主程序：train/eval/collect/rollout/server（留在根，或 run/）
├── logs/              # 运行记录：*.log、*.csv、*.out、checkpoint
├── results/           # 结果产物：图、表、评测 json
├── videos/            # 视频（可视化的另一种，可并入 results/）
└── <data>/            # 数据：npz/parquet/打包数据集
```

原则：**每个目录只放"同一种角色"的文件**；根目录只放 README、包标记（`__init__.py`）和少量主程序。

## 2. 分类判据（一个文件该去哪）

| 文件 | 去哪 | 判据 |
|---|---|---|
| bash 启动/安装命令 `.sh` | `scripts/` | 以 `bash xxx.sh` / `./xxx.sh` 直接跑的 |
| 工具/辅助脚本 `.py` | `tools/` | 转换/绘图/对比/检查/导出，被 `python xxx.py` 一次性调用，**不被别处 import** |
| 主程序/入口 `.py` | 根 或 `run/` | train/eval/collect/rollout/server，是流水线的一环、是"跑起来"的代码 |
| 可复用库 | `src/` 或 `<pkg>/` | 有 `__init__.py` 的包，或被 `from x import` / `sys.path` 依赖 |
| 手写配置 yaml/json | `configs/` | **你亲手编辑**的配置；**生成的每-run 快照不搬**（见 §4） |
| 文档 `.md` | `docs/` | 报告/笔记/设计；README 留根 |
| 结果图/表/评测 json | `results/` | 脚本产出的**结论** |
| 日志/checkpoint | `logs/` | 运行记录 |
| 视频 | `videos/` | 渲染产物 |
| 数据 | 专门目录 | npz/parquet 等 |

**工具 vs 入口**的分界：这个文件是"做完一件事就走"（工具），还是"是实验流程的一环、会被别的脚本/文档反复调用"（入口）。
`plot_*`、`summarize`、`convert`、`compare`、`inspect`、`export`、`make_video` → 工具；`train`、`eval`、`collect`、`rollout`、`server` → 入口。

## 3. 搬迁流程（可直接复制）

```bash
cd <repo-root>

# 1) 盘点：把所有文件按 §2 分类，列出"搬前 -> 搬后"清单
git ls-files <dir>            # 已跟踪的（要 git mv 保历史）
ls -la <dir>                  # 未跟踪的（普通 mv）

# 2) 看 import 图：标出不能乱搬的
grep -rn "from <mod> import\|import <mod>\|sys.path" <dir>

# 3) 已跟踪的用 git mv（保留 rename 历史），未跟踪的用 mv
git mv <old> <new>            # 例：git mv <dir>/plots.py tools/plots.py

# 4) 修路径引用：脚本层级变了，__file__ 推导要重算（§4 有表）
# 5) 全库扫旧路径，逐个改
grep -rn "<旧路径>" . --include='*.py' --include='*.sh' --include='*.md'

# 6) 验证
python3 -c "import ast,sys; [ast.parse(open(f).read()) for f in sys.argv[1:]]" <moved>/*.py
bash -n <moved>/*.sh
# 小规模冒烟跑一遍（不真跑完整实验）
```

## 4. 常见踩坑

| 现象 | 原因与处理 |
|---|---|
| 搬了模块后 import 报错 | 它在 `from pkg.x import` 依赖链上。**包结构整体搬或不动**，不要拆包 |
| 脚本搬到子目录后路径错乱 | `os.path.dirname(os.path.abspath(__file__))` 的层数要 +1（见下表） |
| 把生成的 config.yaml 搬进 configs/ | 每-run 快照属于 logs/（记录那次用了什么），不属于手写配置 |
| bash 脚本里 `cd "$(dirname "$0")/.."` 指向变了 | 搬深一层后 `..` 的落点要重算，用 `readlink -f` 验证 |
| 搬完 README/报告里的命令还是旧路径 | 搬完 `grep -rn "旧路径"` 全库扫，文档里的命令一样要改 |
| `__pycache__`/缓存混进代码目录 | 删掉，靠根 `.gitignore` 兜底，别搬进 tools/ |
| 只想改位置却改了行为 | 搬迁是**纯移动 + 路径修正**，不顺手改逻辑；要改功能另开提交 |

**`__file__` 层数对照**（脚本里常写 `ROOT = dirname(...)` 推导仓库根）：

| 脚本位置 | 到仓库根需要几次 `os.path.dirname` |
|---|---|
| `<repo>/<proj>/x.py`（根下一层） | 2 次 |
| `<repo>/<proj>/tools/x.py`（根下两层） | 3 次 |
| `<repo>/<proj>/tools/sub/x.py` | 4 次 |

搬深一层就多包一次 `os.path.dirname`。改完打印 `ROOT` 用 `os.path.isdir(os.path.join(ROOT, "<proj>"))` 验证。

## 5. skills 同目录：只能是文件夹

适用：`<skills>/`（如 `agent-skills/`）与各项目文件夹同级，二者共同位于同一个父目录 `<skills-parent>/`：

```text
<skills-parent>/
├── <skills>/          # 本技能集合（如 agent-skills/）
├── <project-a>/       # 项目代码
└── <project-b>/
```

判据不取决于这个父目录叫不叫 workspace 根：**只要它是 `<skills>` 所在目录，它下面就只能有文件夹。** 当前 cwd 常在 `<skills>/` 里，最典型的事故是脚本用相对路径输出，文件落到 `<skills-parent>/`：`<skills-parent>/<out>.py`、`<skills-parent>/<out>.json`。VSCode 可以把 `<skills-parent>/` 作为工作区打开；这只影响浏览，不代表可以在里面保存/生成文件。

### 5.1 铁律

1. **`<skills-parent>/` 下只能有文件夹**（项目目录、`<skills>` 本身等）；任何普通文件（`.py/.sh/.md/.json/.xml/.log/.png`，包括隐藏文件）一律不允许。**没有“临时文件/说明文件”例外。**
2. **产出必须写进归属项目。** 不能因为 cwd 在 `<skills>/` 或 `<skills-parent>/`，就用相对路径把文件写到外面。
3. **归属不明确先问，不要猜。** 给 2–3 个候选项目及依据；不要默认放 `<skills-parent>/`，也不要塞进 `<skills>/`。
4. **先定位、再落盘。** 归属项目 ≠ 当前 cwd。用实验名/模型名/文件名在候选项目里检索，或看哪个项目的 `git status` 有相关改动；确认后 `cd` 过去再执行。

### 5.2 落点表

| 产出 | 落点 |
|---|---|
| 最终报告 / 文档 | `<project>/docs/...`（按 `report-spec`） |
| 可复用脚本 | `<project>/tools/` 或 `<project>/scripts/`（按 §2） |
| 一次性生成脚本、中间 JSON/XML、文档/飞书快照 | `<project>/tmp/<task>-<YYYYMMDD>/`（已 gitignore） |
| 日志 / 结果 / 图 | `<project>/logs/`、`<project>/results/`（或 `storage-planning` 约定的位置） |
| 跨项目对比报告 | 放主项目（实验/代码归属方）的 `docs/`，其他项目只做链接，不在 `<skills-parent>/` 新建文件或目录 |

### 5.3 标准做法（可直接复制）

```bash
# <skills> 换成本技能集合的实际位置
SKILLS_PARENT="$(dirname "$(git -C <skills> rev-parse --show-toplevel)")"

# 1) 找归属：用实验名/文件名在候选项目里搜
grep -RIn --exclude-dir=.git "<实验名或文件名关键词>" \
  "$SKILLS_PARENT"/*/docs "$SKILLS_PARENT"/*/scripts 2>/dev/null | head

# 2) 进入归属项目；后续所有命令与输出都留在这个项目内
cd "$SKILLS_PARENT/<project>"
git status --short

# 3) 临时产物放项目内，按任务 + 日期分组
mkdir -p "tmp/<task>-$(date +%Y%m%d)"

# 4) 收尾审计 skills 同目录（返回 0 才算干净）
bash <skills>/repo-layout/check_skills_siblings.sh "$SKILLS_PARENT"
```

- **脚本里的输出路径不能用相对 cwd 的写法。** 用项目根或脚本自身位置推导：
  `Path(__file__).resolve().parent / "out.json"` 或 `os.path.join(REPO, "tmp", ...)`；不要写 `open("out.json", "w")` 后在 `<skills>/` 里执行。
- **不要硬编码 `<skills-parent>` 的绝对路径。** 以脚本参数 / 环境变量 / `git rev-parse --show-toplevel` 推导。
- **临时文件也要有归属。** 「反正是临时文件」不是落 `<skills-parent>/` 的理由；放 `<project>/tmp/...`，用完一并清理。
- **从父目录开始就先 `cd` 到归属项目。** 不要把 `<skills-parent>/` 或 `<skills>/` 当成默认工作目录；`pwd` 不对时先停下定位，不要直接跑生成脚本。

### 5.4 收尾检查

- `check_skills_siblings.sh` 返回 0；或手动 `find <skills-parent> -mindepth 1 -maxdepth 1 ! -type d` 为空。
- 新文件落在某个项目内，且 `git status` 能看到（若应入库）或明确被 gitignore（临时产物）。
- 在归属项目里重跑一次生成命令，确认输出不再出现在 `<skills-parent>/` 或 `<skills>/`。

## 6. 项目约定（按你的仓库填写）

通用分类法在 §1–§2，这里只记录**本仓库和通用法不一样的选择**（扁平/合并、特殊目录、不搬的东西）。模板：

| 项 | 本仓库的处理 |
|---|---|
| 代码归属 | 归到 `<pkg>/`（说明是否扁平，例如工具并入 `scripts/` 不再单设 `tools/`） |
| 文档 | `docs/` |
| 产物 | `<artifacts>/`（logs/results/videos/导出模型/数据，已 gitignore） |
| 手写配置 | 有/无 `configs/`（生成型每-run 快照不搬，随日志走） |
| 特殊项 | 被 `sys.path` 就地导入的模块、要保持的子包结构等 |

填完删掉模板说明。项目特有约定只写在这里，不要塞进 §1 的通用结构里，否则换个仓库就失效。
