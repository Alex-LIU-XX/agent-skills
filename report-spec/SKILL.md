---
name: report-spec
description: 仓库 docs/ 下所有报告与文档的统一归档规范（复现、测试、优化、冒烟、知识、发布、复盘，以及上手/手册/基础设施/流程/性能/数据分析/模型专题，含但不限于这些类型）。当用户要写报告、整理/归档文档、按模型/仿真/真机归类、补复现报告、测试报告、优化报告、冒烟报告、知识笔记，或要新增/重命名/移动 docs 下的 Markdown 时，先加载本 skill，按其目录分类、命名、front matter、必备章节、索引维护与自检清单执行。
---

# 报告文档规范（Report Spec）

> skill 名：`report-spec`　｜　目录：`<skills>/report-spec/`
>
> 占位符：`<repo>` = 宿主仓库根（`git rev-parse --show-toplevel`）；`<skills>` = 本技能集合在宿主仓库里的位置（如 `agent_skills/`）。
> 目标：让 `<repo>/docs/` 下每一份文档都能 **按领域/模型找到、按类型读懂、按命令复跑、按索引追溯**。

**一句话流程**：查重 → 定桶/模型/环境 → 定日期 → 建目录 → 复制模板 → 填 front matter → 按章节矩阵写正文
→ 证据放 `assets/` → 更新 `docs/README.md`（及项目 README）索引 → 跑 `check_docs.py` 自检 → 需要时 `git add`。

## 触发场景

- 「写个复现报告」「出个测试报告」「优化报告」「冒烟跑一下顺便记一下」「整理知识笔记」
- 「把这份文档归档到 docs」「重命名这份报告」「docs 目录太乱了」
- 「按模型整理文档」「把某篇放到 pi05/qwenpi/pi06 的仿真/真机目录」
- 任何在 `<repo>/docs` 下**新增、移动、重命名** Markdown 的请求
- 不确定属于哪类时，看 [§2 分类目录](#2-分类目录)，仍不确定就问用户（给 2–3 个候选，附一句话说明）

本规范默认覆盖通用文档桶 + 模型专题（`pi05` / `qwenpi` / `pi06`）；新类型/新模型按 [§2.3](#23-扩展新分类) 扩展，**不要自创命名或章节规则**。

---

## 1. 文档分层

| 层 | 位置 | 职责 |
| --- | --- | --- |
| 上游根级层 | `docs/` 根级固定文件 | 随上游 `starVLA_dev` 同步的文档，**禁止移动/改名**（见 §2.1） |
| 索引层 | `docs/README.md`、`docs/projects/README.md`、`docs/projects/<model>/README.md` | 唯一总入口 + 模型导航，列出全部文档/入口 |
| 规范层 | `<skills>/report-spec/` | 本规范 + 模板 + 校验脚本 |
| 通用文档层 | `docs/<bucket>/...` | 跨模型的上手/手册/基础设施/流程/性能/数据/阶段性报告 |
| 模型专题层 | `docs/projects/<model>/<environment>/...` | 模型原理、仿真实验、真机实验与部署 |
| 资产层 | `docs/<...>/assets/<slug>_<date>/` | 图片、截图、日志片段、导出数据（存量图片可就近放 `figures/`） |

硬性规则：

1. **总索引只有一份**，即 `docs/README.md`；禁止在分类目录里再建第二套总列表。
2. `docs/projects/<model>/README.md` 是**模型导航页**（可列本模型全部文档与一句话结论），必须能从总索引到达；
   其他子目录 `README.md` 只解释本目录或作为**本目录子索引**（如训练报告/推理标准 README），不重复维护全仓总表。
3. 报告正文里的资产用**相对路径**引用（`assets/<slug>_<date>/xxx.png`），保证目录可整体搬迁。
4. 上游根级文档不动；内部文档禁止再出现 `docs/zerith/` 命名空间（历史迁移对照只允许出现在 `docs/README.md` 等迁移说明页）。

---

## 2. 分类目录

### 2.1 目录树与固定分类

```text
docs/
├── README.md                 # 唯一总索引（含旧路径迁移对照）
├── faq.md / model_zoo.md / WM4A.md / starVLA_guideline.md /
│   branching_strategy.md / PR_readme.md / CONTRIBUTING.md   # 上游文档，禁止移动
├── onboarding/               # 新人上手：路线图 / Bash / VSCode / VPN / 项目总结
├── guides/                   # 跨模型操作手册：训练快速上手 / 资源台账 / 排错 / 代码地图 / 冒烟
├── infra/                    # 基础设施：train.sh 流水线 / AIHC / BOS / 代理 / 环境参考 / 安装脚本
├── workflow/                 # 开发流程：上游同步 / 补丁登记 / worktree / 测试分层 / 合并 / CI
├── perf/                     # 跨模型性能：GPU 分析 / 训练调优 / QwenPI_v3 系列 / DeltaNet
├── data-analysis/            # 数据集分析手册 + 报告样例 + viewer 脚本
├── reports/                  # 阶段性训练战役报告（跨模型时间线）
├── survey/                   # 论文调研/技术综述（可复现导向，配合 research-survey skill）
└── projects/                 # 模型专题（新增项目文档都放这里）
    ├── README.md             # 模型 × 环境矩阵
    ├── pi05/
    │   ├── README.md
    │   ├── knowledge/        # 模型原理：forward / RoPE / attention
    │   ├── simulation/       # 仿真：robodojo/、robotwin/
    │   └── real-robot/       # 真机：umi/、tianji/
    ├── qwenpi/
    │   ├── README.md
    │   ├── simulation/       # RoboTwin 评测/冒烟/吞吐
    │   └── real-robot/       # UMI 训练计划/代码改动
    └── pi06/
        ├── README.md
        ├── knowledge/        # π*0.6 / RECAP / STEAM 原理与图
        ├── simulation/       # robotwin/（含 recap实验、recap_steam）、libero/
        └── real-robot/       # umi/、deployment/
```

| 目录 | 中文 | 收什么 | 典型触发 |
| --- | --- | --- | --- |
| `onboarding/` | 上手 | 新人路线、环境/工具入门、项目总结 | 「新人怎么上手」 |
| `guides/` | 手册 | 跨模型可复用操作手册、排错、资源台账 | 「怎么跑训练」「怎么排错」 |
| `infra/` | 基础设施 | 流水线、队列、对象存储、代理、环境参数、安装脚本 | 「集群怎么提交」「BOS 怎么传」 |
| `workflow/` | 开发流程 | 上游同步、补丁登记、worktree、测试分层、合并、CI | 「怎么改上游代码」 |
| `perf/` | 性能 | 跨模型性能分析手册、调优案例、性能报告 | 「优化吞吐」「查 MFU」 |
| `data-analysis/` | 数据分析 | 数据集下载/分析手册、样例报告、viewer 工具 | 「分析这份数据集」 |
| `reports/` | 阶段报告 | 训练战役/阶段性日志（跨模型） | 「这周训练战役总结」 |
| `survey/` | 调研 | 论文调研/技术综述（可复现导向，需官方代码） | 「调研这个方向」「写文献综述」「找有代码的论文」 |
| `projects/<model>/knowledge/` | 模型原理 | 该模型结构、机制、论文讲解 | 「搞懂 π0.5 前向」 |
| `projects/<model>/simulation/` | 仿真环境 | 该模型在仿真 benchmark 上的训练/评测/冒烟 | 「RoboTwin 上跑评测」 |
| `projects/<model>/real-robot/` | 真机实验 | 该模型在真机平台上的训练/部署/回放/采集 | 「UMI 真机部署」 |

模型当前取值：`pi05`、`qwenpi`、`pi06`（π\*0.6）。
环境当前取值：`knowledge`、`simulation`、`real-robot`；一级 benchmark/平台用 ASCII kebab-case（如 `robodojo`、`robotwin`、`libero`、`umi`、`tianji`、`deployment`）。
存量中文文件名与 pi06 内层中文子目录（如 `recap实验/`、`训练报告/`、`推理标准/`）作为 legacy 保留原名，不强制追溯改名。

### 2.2 归属规则

- **一份文档只落在一个桶/目录**；跨类内容放在主目录里，用链接指向另一份报告，不复制粘贴。
- **先判是否模型专属**：描述某个模型/方法（pi05 / qwenpi / pi06）的机制、实验、部署 → `projects/<model>/...`；
  与模型无关或跨模型的通用内容 → 通用桶（如性能方法论放 `perf/`）。
- **再判环境**：原理机制 → `knowledge/`；只在仿真环境跑 → `simulation/<benchmark>/`；
  真机训练/部署/回放/采集 → `real-robot/<平台>/`。跨模型平台（UMI、天机部署）按**实际使用的模型**归入对应模型的 `real-robot/`，
  若确为混合模型共用，文档放主模型目录并在另一模型 README 里加链接说明。
- **报告类型由 front matter `doc_type` 区分**，不替代目录分类；例如 pi05 的冒烟报告放 `projects/pi05/...` 且 `doc_type: smoke`。
- **论文调研报告** → `docs/survey/`，`doc_type: survey`；按 `<skills>/research-survey/SKILL.md` 的检索、代码核验与模板流程执行，无官方代码的论文不入正文。
- 冒烟 vs 测试：只验证「能不能跑通」→ `doc_type: smoke`；有断言、通过率、用例矩阵 → `doc_type: testing`。
- 复现 vs 冒烟：对齐官方声称指标 → `doc_type: reproduction`；只验证链路能跑 → `doc_type: smoke`。
- 优化 vs 测试：有 before/after 对比表 → `doc_type: optimization`；只有是否通过 → `doc_type: testing`。
- 目录名一律 kebab-case、小写 ASCII（新增）；存量中文目录/文件名不改名。

### 2.3 扩展新分类

出现现有分类装不下的文档时，按顺序做 4 件事：

1. 在 [§2.1](#21-目录树与固定分类) 的目录树与表格里加一行（目录 / 中文 / 收什么 / 典型触发）；
2. 新建目录（`mkdir -p docs/<new-bucket>` 或 `docs/projects/<new-model>/<new-env>`），更新 `agent_skills/report-spec/check_docs.py` 的合法桶/模型/环境常量；
3. 在 `docs/README.md` 索引里加分组标题，项目类同步更新 `docs/projects/README.md` 矩阵；
4. 在 [§6](#6-分类增补要求) 写清该类/该模型的增补要求。

**不得**改动命名规则、front matter 字段、§5 的通用章节骨架 —— 这三者是所有分类的公共契约。

---

## 3. 命名规范

### 3.1 新文档命名

```
<slug>_<YYYY-MM-DD>.md
```

| 部分 | 规则 |
| --- | --- |
| 顺序 | **slug 在前、日期在后**；日期永远是最后一个 `_` 之后的部分 |
| slug | 小写 kebab-case，ASCII，2–6 个词，描述主题 |
| 日期 | ISO 8601；取**实验/结论产生**的日期（不是写文档的日期） |
| 分隔 | slug 与日期之间用**下划线** `_`，避免和日期自身的连字符混淆 |
| 同日同分类同主题 | 序号追加在日期之后：`<slug>_<YYYY-MM-DD>-02.md` |
| 同一主题的后续版本 | **不覆盖旧文件**，用 front matter 的 `supersedes` 关联 |

新目录名：小写 ASCII kebab-case（如 `my-model/`、`real-robot/`）。存量中文文件名/目录名保留原名（legacy，见 §12），不强制追溯改名。

正例：

```
docs/projects/pi05/simulation/robotwin/tal-vs-base-closedloop_2026-12-11.md
docs/projects/qwenpi/simulation/robotwin/robotwin-eval_2026-12-15.md
docs/projects/pi06/knowledge/recap-explained_2026-12-20.md
docs/perf/serving-latency-torch-compile_2026-12-15.md
```

反例（禁止）：中文名（存量除外）、空格、大写、`report.md` / `文档.md` / `temp.md` / `new.md` / `最终版.md`；
以及**日期前缀**的旧写法 `2026-12-11_xxx.md`。

> slug 描述的是**主题**，不需要重复 "report/报告"，因为目录和 `doc_type` 已经说明它的类型。

### 3.2 为什么日期放后缀

- **按主题聚合**：同一主题的多份报告（`supersedes` 链）在目录里相邻，比按日期聚合更有用；
- **改名不动 slug**：补规范命名时只动后缀，`git mv` 的 diff 更小、更可读；
- **代价**：目录按文件名排序时**不再按时间**。因此 **`docs/README.md`（及模型 README）的索引是唯一的时间/导航视图**，
  必须严格按日期倒序维护（见 [§8](#8-索引维护docsreadmemd)）。

### 3.3 改名 / 迁移流程

规范变更、或存量文档补规范命名时，按 5 步走：

```bash
cd "$(git rev-parse --show-toplevel)"

# 1) 改名/移动（有资产目录则一并改，保持同名对应）
git mv docs/<old>/<旧名>.md   docs/<new>/<slug>_<YYYY-MM-DD>.md
git mv docs/<old>/assets/<旧名> docs/<new>/assets/<slug>_<YYYY-MM-DD>

# 2) 找出所有引用（索引、模型 README、其他文档、脚本/配置中的路径）
grep -rn "<旧名>" docs/ agent.md scripts/ examples/ openspec/ agent_skills/

# 3) 逐个更新为相对路径下的新名；文档间互链重算相对路径（层级变化后所有相对链接都要重算）

# 4) 更新 docs/README.md 及对应项目 README；如跨模型迁移，补模型导航链接

# 5) 跑校验脚本，确认目录/命名/日期/front matter/断链/索引全部通过
python3 agent_skills/report-spec/check_docs.py docs
```

---

## 4. Front matter（新文档必填）

每份**新**报告文件开头必须是 YAML front matter（存量 legacy 文档见 §12）：

```yaml
---
title: "示例项目 单卡复现报告"     # 必填，与正文一级标题一致
category: projects                # 必填，顶层桶名：projects | guides | perf | ...
doc_type: reproduction            # 必填：reproduction|testing|optimization|smoke|knowledge|release|incident|guide|index|survey
model: pi05                       # projects 下必填：pi05 | qwenpi | pi06 | cross；通用桶省略或 null
environment: simulation           # projects 下必填：knowledge | simulation | real-robot | cross；通用桶省略或 null
date: 2026-12-11                  # 必填，ISO 8601，与文件名后缀一致
status: draft                     # 必填：draft | review | final | superseded
author: alex                      # 必填
tags: [示例项目, 4090, 单卡]       # 建议，3–6 个
related:                          # 建议
  commits: [<commit-hash>]        # 相关提交
  paths: [<scripts>/serve.py]     # 相关代码路径
supersedes: null                  # 可选，被本报告取代的旧报告文件名
superseded_by: null               # 可选
conventions_exempt: null          # 仅有例外时填写原因（如 legacy 保留原名）
---
```

字段约束：

- `category` 必须等于**文档相对 `docs/` 的第一段目录名**（如 `projects`、`guides`、`perf`）；
- `projects/` 下的文档 `model` / `environment` 必须与路径中的 `projects/<model>/<environment>/` 一致；
- `doc_type` 为 `guide` / `index` 的说明/导航文档可简化正文（见 §5），但字段仍要填；
- **日期三处必须一致**：文件名后缀、front matter `date`、正文 §2 元信息表里的「日期」行（仅 report 类型）。

---

## 5. 必备章节（通用骨架）

### 5.1 报告类型（`doc_type` ∈ reproduction/testing/optimization/smoke/knowledge/release/incident/survey）

固定 9 节，编号与标题保持一致，便于跨报告对比：

| 编号 | 章节 | 写什么 | 不合格的样子 |
| --- | --- | --- | --- |
| S1 | 摘要 | 3–5 条 bullet，每条是**可独立引用**的结论，带数字 | 「本次实验取得良好效果」 |
| S2 | 元信息 | 表格：代码版本、环境版本、硬件、数据、日期、耗时 | 只写「在本机测试」 |
| S3 | 背景与目标 | 要回答的问题（1–3 条）+ 可判定的验收标准 | 没有验收标准 |
| S4 | 方法与过程 | 可复制执行的命令、参数表、前置条件、工作目录 | 只写「按 README 操作」 |
| S5 | 结果 | 数据表（数值/单位/样本量/测量条件）；图带 caption | 只有截图没有数字 |
| S6 | 结论 | 逐条回答 S3，明确成功 / 部分成功 / 失败 | 结论与 S3 不对应 |
| S7 | 问题、风险与未覆盖项 | 已知问题、未验证项、风险 | 把未跑的说成已通 |
| S8 | 后续工作 | 表格：优先级 / 事项 / 验证方式 | 「以后再说」 |
| S9 | 附录 | 证据文件清单（相对路径）、原始日志路径、外链 | 引用文件不存在 |

### 5.2 说明/导航文档（`doc_type` ∈ guide/index）

`guides/`、`onboarding/`、`infra/`、`workflow/`、`perf/` 操作手册以及各 `README.md` 导航页不强制 9 节，
但必须具备：

- 一级标题 + 开头一句话说明用途/适用对象；
- 可执行的命令/路径，注明工作目录与前置条件；
- 相关文档链接（相对路径）；
- 指向 `docs/README.md` 或所属模型 README 的返回链接；
- 若为知识/原理类长文（`doc_type: knowledge`），仍按 S1–S9 组织（结论先行 + 原理图 + 代码对应 + 适用边界）。

写作要求：

- **结论先行**：S1 之前可再放一行 `> 一句话结论：…`。
- 正文超过 150 行时，在标题下加目录（TOC）。
- 章节可以**裁剪但不能换名**；不适用时保留标题并写「不适用：原因」。
- 导航/索引页必须列全本模型/本目录的 Markdown 文档，确保从 `docs/README.md` 可逐级到达每一份文档。

---

## 6. 分类增补要求

### 6.1 按 `doc_type`（报告类型）

通用骨架之外，按 `doc_type` 追加（✅ 必有，⚪ 可选，➖ 通常不写）：

| 章节 | 复现 | 测试 | 优化 | 冒烟 | 知识 | 发布 | 复盘 |
| --- | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| S1 摘要 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| S2 元信息 | ✅ | ✅ | ✅ | ✅ | ⚪ | ✅ | ✅ |
| S3 背景与目标 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| S4 方法与过程 | ✅ | ✅ | ✅ | ✅ | ⚪ | ⚪ | ✅ |
| S5 结果 | ✅ | ✅ | ✅ | ✅ | 改为「要点论证」 | ⚪ | ✅ |
| S6 结论 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| S7 问题与未覆盖 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| S8 后续工作 | ✅ | ✅ | ✅ | ⚪ | ⚪ | ✅ | ✅ |
| S9 附录 | ✅ | ✅ | ✅ | ⚪ | ✅ | ⚪ | ✅ |

各类必选增补：

**复现（reproduction）**
- 官方声称值 vs 本次实测值**对照表**（含「未验证」行）；
- 覆盖矩阵：功能点 × 是否验证 × 证据链接；
- 差异归因：版本 / 配置 / 硬件 / 数据四个维度逐一排除；
- 阻塞问题清单与绕过方式。

**测试（testing）**
- 用例矩阵：用例 ID / 预期 / 实际 / 结论；
- 通过率与失败用例根因；
- 环境矩阵（OS / 驱动 / 依赖版本）；
- 回归风险评估。

**优化（optimization）**
- baseline / optimized **同条件**对比表（同硬件、同 batch、同数据）；
- 收益归因：哪个改动带来多少提升，逐项拆开；
- 代价：启动时间、显存、复杂度、可维护性；
- 回退方案与开关。

**冒烟（smoke）**
- 最小闭环清单：每一步骤 / 是否通过 / 耗时；
- 端到端总耗时；
- 产物能否被下游加载（严格加载 / key 对齐）；
- 为省磁盘删除的内容要注明（否则后人误以为缺失）。

**知识（knowledge）**
- 结论先行，再展开推导；
- 原理图 / 流程图 / 时序图；
- 与代码的对应关系：`文件:行号`；
- 适用边界与反例；
- 参考资料（带链接，标注访问日期）。

**发布（release）**
- 变更清单：feat / fix / breaking 分类；
- 破坏性变更与迁移步骤；
- 升级验证入口与回滚方案；
- 关联的报告链接。

**复盘（incident）**
- 时间线：时间 / 事件 / 处置动作；
- 影响面：范围、时长、数据损失；
- 根因（技术根因 + 流程根因）；
- 改进项：责任人 + 期限 + 验证方式。

**调研（survey）**
- 使用 `<skills>/research-survey/templates/survey-report.md`，正文保留 S1–S9 标题；
- 必须包含论文筛选总表、逐篇论文卡片（论文链接 + 官方代码链接 + 代码核验 + 关键结果 + 局限）、横向对比、趋势/空白与复现建议；
- 每篇论文必须有可访问的官方代码；无代码论文只计入筛选统计，不进入正文与推荐；
- 校验命令：`validate_survey.py`（报告硬门槛）+ `verify_links.py --report`（外链/GitHub 元数据）。

### 6.2 按模型专题（`projects/<model>/<environment>/`）

- **`knowledge/`**：原理讲解、论文笔记、机制示意；图放同目录或 `figures/`/`assets/`，配 caption 与来源；
- **`simulation/`**：写清 benchmark 名称/版本、任务集与条数、评测协议、随机种子、并发配置；
- **`real-robot/`**：写清机器人平台/硬件、权重版本、启动单路径、安全边界；涉及数据的注明采集/回放口径；
- 跨模型共用的性能/数据/基础设施文档走通用桶，并在模型 README 中链接，不复制正文。

---

## 7. 证据与资产

| 类型 | 放置位置 | 说明 |
| --- | --- | --- |
| 图片 / 截图 | `docs/<...>/assets/<slug>_<date>/` | 正文用相对路径引用；存量图片可保留在就近 `figures/` |
| 日志片段 | 同上，或正文内贴关键 20 行 | 全文另存为 `.log` 放同目录 |
| 大文件（>10 MB） | **不入库** | 记录绝对路径 + 文件大小 + sha256 前 12 位 |
| 权重 / 数据集 | **不入库** | 记录下载来源、版本（commit/revision）、校验值 |

补充规则：

- 截图必须裁到有效区域，并配 caption 说明「看图看什么」；
- 禁止无信息量截图（整屏终端、空白图表）；
- 图表须有坐标轴标签与单位；表格须有表头单位；
- 引用外部资源时给出链接，并标注访问日期；
- 本地产物（per-run 启动单、对比视频、viewer 构建产物、idea 草稿等）按 `docs/README.md` 约定放已 gitignore 的路径，不入库。
- 多项目布局下（项目文件夹与 skills 文件夹同级），任何正文/中间产物都必须落在归属项目内，**禁止落 skills 同目录或 skills 目录本身**；归属判定与临时目录命名见 [`../repo-layout/SKILL.md`](../repo-layout/SKILL.md) §5。

---

## 8. 索引维护（`docs/README.md`）

### 8.1 总索引

新增/移动/重命名文档后，必须更新 `docs/README.md`，并按日期**倒序**排列（通用桶按文档列表维护，项目部分指向模型 README）：

```markdown
| 报告 | 分类 | 日期 | 状态 | 一句话结论 |
| --- | --- | --- | --- | --- |
| [示例项目 单卡复现](projects/pi05/simulation/robotwin/demo-single-gpu-reproduction_2026-12-11.md) | 复现 | 2026-12-11 | final | 推理 405 ms，bbox IoU 0.89 |
```

规则：

- 链接用**相对 `docs/` 的路径**；
- 「一句话结论」必须含数字或明确判定，不写「详见正文」；
- 报告状态变化（draft → final）时同步更新索引；
- 被取代的报告保留行，状态标 `superseded` 并链到新报告。

### 8.2 项目索引

- `docs/projects/README.md`：维护「模型 × 环境」矩阵与目录约定，链接各模型 README；
- `docs/projects/<model>/README.md`：列出本模型全部文档入口、按环境分组，导航页要保证本模型每份 Markdown 都可从总索引逐级到达；
- 子目录 README（如 `训练报告/README.md`、`推理标准/README.md`）可作为子索引，但需保持相对链接有效；
- 移动文档时同步改所有索引链接和旧路径迁移对照（迁移对照放 `docs/README.md` 末尾）。

---

## 9. 写作与数据质量

1. **数字三要素**：数值 + 单位 + 样本量（如 `405 ms（n=10，382–446）`）。
2. **对比必须同条件**：同硬件、同 batch、同数据版本；测性能前确认 GPU 空闲
   （`nvidia-smi --query-compute-apps`）。
3. **禁止无量化表述**：「效果不错」「明显提升」「基本一致」→ 必须给数字与判定阈值。
4. **命令可复跑**：注明工作目录（默认仓库根 `<repo>/`）与前置条件；优先链接
   `<scripts>/*.sh`，而不是重复贴长命令。
5. **术语**：首次出现给中英对照（如「流匹配（flow matching）」），之后统一用英文原词。
6. **脱敏**：token、密钥、内网地址、个人路径必须替换为 `<REDACTED>`。
7. **一致性**：报告里的指标命名在同一份文档内保持一致，不与代码/日志里的叫法冲突。
8. **可核查**：每个结论都要能追到一个表格、一张图或一段日志。

---

## 10. 执行流程（被调用时按此步骤走）

1. **查重**：先在 `docs/README.md` 及相关模型/桶目录检索同主题文档；已有则优先**更新**（升版本用 `supersedes`），不新建重复文件。
2. **定目录**：按 [§2](#2-分类目录) 判通用桶还是 `projects/<model>/<environment>/`；不确定就问用户，给 2–3 个候选。
3. **定日期**：优先用实验实际发生日；无法确认时用 `date +%F`，并在 S2 注明。
4. **建目录**：`mkdir -p docs/<bucket>/assets/<slug>_<date>` 或 `docs/projects/<model>/<environment>/<benchmark>/assets/<slug>_<date>`。
5. **复制模板**：`cp <skills>/report-spec/templates/report-template.md <目标>.md`（导航/手册可用现有同桶文档体例）。
6. **填 front matter**：按 §4 逐字段填，`category`/`model`/`environment` 与路径一致。
7. **写正文**：按 §5 骨架 + §6 类型/模型增补；不适用的报告章节写「不适用」。
8. **放证据**：图片/日志按 §7 归位，正文用相对路径引用。
9. **更新索引**：按 §8 在 `docs/README.md` 加行；项目文档同步更新 `docs/projects/<model>/README.md`（必要时 `projects/README.md`）。
10. **自检**：跑 `python3 agent_skills/report-spec/check_docs.py docs` 并逐条过 §11 清单，不通过就改。
11. **提交**（用户要求时）：
    ```bash
    git add docs/
    git commit -m "docs(<bucket-or-model>): <slug>"
    ```

---

## 11. 自检清单

提交前逐条打勾，任一不满足则不得标记 `status: final`：

- [ ] 文件位于正确的桶或 `projects/<model>/<environment>/` 目录下，无 `docs/zerith/` 残留
- [ ] 新文件名符合 `<slug>_<YYYY-MM-DD>.md`（**日期在后缀**），ASCII、无空格；新目录 ASCII kebab-case
- [ ] 存量 legacy 文档保留原名且在迁移对照中可查（新文档不得援引 legacy 体例）
- [ ] front matter 字段齐全，`category`/`model`/`environment` 与路径一致，`doc_type` 合法
- [ ] 日期三处一致（文件名 / `date` / S2 元信息表；report 类型）
- [ ] report 类型有带数字的 S1 摘要；S3 的目标有可判定验收标准，S6 逐条回应
- [ ] 每个数字都有单位与样本量；每个对比都注明条件
- [ ] 所有命令可直接复制执行，且注明了工作目录
- [ ] 图片/日志路径真实存在，相对路径可点开（本地产物已按约定忽略并在正文说明）
- [ ] 未验证项已写进 S7，没有把推测写成结论
- [ ] 敏感信息已脱敏
- [ ] `docs/README.md` 索引已更新；项目文档同步更新模型 README
- [ ] 所有相对链接有效；长文档已加 TOC；文档可从 `docs/README.md` 逐级到达
- [ ] 调研报告（`doc_type: survey`）：每篇正文论文都有论文链接 + 官方代码链接，`validate_survey.py` 与 `verify_links.py` 通过；无代码论文未进入正文

### 11.1 一键校验脚本

仓库已提供校验脚本（位于本 skill 目录）：

```bash
cd "$(git rev-parse --show-toplevel)"
python3 agent_skills/report-spec/check_docs.py docs
```

脚本会检查：
- `docs/zerith/` 不存在；顶层桶与 `projects/<model>/<environment>/` 层级合法；
- 活跃文件中无残留 `docs/zerith/` 引用（迁移对照页与 archive 除外）；
- Markdown 相对链接全部可达（跳过代码块/行内代码，gitignore 中的本地产物缺文件仅告警）；
- 所有内部 Markdown 可从 `docs/README.md` 沿链接到达（每份文档都被索引/导航页收录）；
- 带 front matter 的文件字段齐全、日期/路径一致；新命名文档缺 front matter 报错，存量 legacy 缺 front matter 仅告警。

脚本只保证机械项，语义项（结论质量、数字口径、脱敏）仍需人工过上面的清单。

---

## 12. 存量文档与例外

- **上游根级文档**（`faq.md`、`model_zoo.md`、`WM4A.md`、`starVLA_guideline.md`、`branching_strategy.md`、`PR_readme.md`、`CONTRIBUTING.md`）
  保持原位，不改名、不加 front matter，不适用本规范的文件名/结构要求；
- **`docs/storage.md`** 是 `storage-planning` skill 写入的本地存储规范 SSoT（gitignore，不入库），允许位于 `docs/` 根级；从 `docs/README.md` 链接时写 `storage.md`，不要写 `../storage.md`；
- 原 `docs/zerith/` 下历史文档已于 2026 年按「通用桶 + 模型×环境」重组并迁入新目录；
  **存量中文文件名与内层中文目录保留原名**，不强制追溯改名；它们可暂不补 front matter（脚本仅告警），
  **下次实质性修改时应补齐并遵守新规范**；
- 存量文档**不得**作为新报告的模板使用 —— 新报告一律从 `templates/report-template.md` 开始；
- 确需破例时，在 front matter 写 `conventions_exempt: "<原因>"`，并在 `docs/README.md` 索引备注里说明；
- 旧路径迁移对照保存在 `docs/README.md` 文末；`openspec/changes/archive/` 中的历史路径保留原文不改。

---

## 13. 生命周期

```text
draft ──► review ──► final ──► superseded
```

| 状态 | 含义 | 允许的操作 |
| --- | --- | --- |
| `draft` | 正在写，数字可能变 | 自由修改 |
| `review` | 内容完成，待复核 | 只改错别字/链接 |
| `final` | 已定稿，可作为引用来源 | 只做勘误，需在附录记录变更 |
| `superseded` | 被新报告取代 | 冻结，链接到 `superseded_by` |

同一主题的更新方式：**新建** `<slug>_<新日期>.md`，在旧报告 front matter 写
`superseded_by: <新文件名>`，在新报告写 `supersedes: <旧文件名>`，索引两行都保留。

---

## 附录 A：最小可用示例

文件名：`docs/projects/pi05/simulation/robotwin/train-pipeline-smoke_2026-12-11.md`

````markdown
---
title: "训练链路冒烟验证"
category: projects
doc_type: smoke
model: pi05
environment: simulation
date: 2026-12-11
status: final
author: alex
tags: [training, smoke]
related:
  commits: [<commit-hash>]
---

# 训练链路冒烟验证

> 一句话结论：单卡 10 步训练跑通，loss 20.63 → 6.10（从发布权重起步），产物可严格加载。

## 1. 摘要
- 从零 10 步：loss 20.63，19.3 s，2.0 it/s（n=1 次运行）。
- 从发布权重 10 步：loss 6.10，23.6 s（n=1）。
- 训练产物 1043 个 key 与发布权重逐名一致，严格加载通过。

## 2. 元信息
| 项目 | 值 |
| --- | --- |
| 代码版本 | `<commit-hash>` |
| 环境 | torch 2.7.1+cu126 / transformers 4.57.0 |
| 硬件 | 单卡 RTX 4090 46 GB |
| 数据 | <dataset> 2 shard（1.5 GB） |
| 日期 | 2026-12-11 |
| 总耗时 | ~3 min |

## 3. 背景与目标
目标：确认训练入口在单卡上可跑通；验收标准：loss 正常下降、产物可被 `VLAAgent` 加载。

## 4. 方法与过程
```bash
./<scripts>/prepare_mini_dataset.sh
STEPS=10 ./<scripts>/run_train_smoke.sh
```

## 5. 结果
（表格 + 结论）

## 6. 结论
（逐条回应第 3 节）

## 7. 问题、风险与未覆盖项
- 未验证：多卡 FSDP、200k 步全量训练。

## 8. 后续工作
| 优先级 | 事项 | 验证方式 |
| --- | --- | --- |
| P1 | 8 卡 FSDP 冒烟 | `--fsdp full_shard` 跑通 10 步 |

## 9. 附录
- 日志：`assets/train-pipeline-smoke_2026-12-11/train.log`
````

---

## 附录 B：模板

- 模板文件：`<skills>/report-spec/templates/report-template.md`
- 校验脚本：`<skills>/report-spec/check_docs.py`
- 用法：`cp <skills>/report-spec/templates/report-template.md docs/projects/<model>/<environment>/<topic>/<slug>_<date>.md`
- 模板里的 `{{…}}` 为占位符，必须全部替换，**提交前 `grep "{{"` 应为空**。
