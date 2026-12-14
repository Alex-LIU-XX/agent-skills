---
name: report-spec
description: 仓库 docs/ 下所有报告与文档的统一归档规范（复现、测试、优化、冒烟、知识、发布、复盘，含但不限于这些类型）。当用户要写报告、整理/归档文档、补复现报告、测试报告、优化报告、冒烟报告、知识笔记，或要新增/重命名/归类 docs 下的 Markdown 时，先加载本 skill，按其目录分类、日期命名、front matter、必备章节、索引维护与自检清单执行。
---

# 报告文档规范（Report Spec）

> skill 名：`report-spec`　｜　目录：`<skills>/report-spec/`

> 占位符：`<repo>` = 宿主仓库根（`git rev-parse --show-toplevel`）；`<skills>` = 本技能集合在宿主仓库里的位置（如 `agent_skill/`）。
> 目标：让 `<repo>/docs/` 下每一份文档都能 **按类型找到、按日期排序、按结构读懂、按命令复跑**。

**一句话流程**：定分类 → 定日期 → 建目录 → 复制模板 → 填 front matter → 按章节矩阵写正文
→ 证据放 `assets/` → 更新 `docs/README.md` 索引 → 跑自检清单 → 需要时 `git add`。

## 触发场景

- 「写个复现报告」「出个测试报告」「优化报告」「冒烟跑一下顺便记一下」「整理知识笔记」
- 「把这份文档归档到 docs」「重命名这份报告」「docs 目录太乱了」
- 任何在 `<repo>/docs` 下**新增、移动、重命名** Markdown 的请求
- 不确定属于哪类时，看 [§2 分类目录](#2-分类目录)，仍不确定就问用户（给 2–3 个候选，附一句话说明）

本规范默认覆盖 7 类报告；新类型按 [§2.3](#23-扩展新分类) 扩展，**不要自创命名或章节规则**。

---

## 1. 文档分层

| 层 | 位置 | 职责 |
| --- | --- | --- |
| 索引层 | `docs/README.md` | **唯一**文档入口，列出所有报告 |
| 规范层 | `<skills>/report-spec/` | 本规范 + 模板 |
| 报告层 | `docs/<category>/<slug>_<YYYY-MM-DD>.md` | 单篇报告正文 |
| 资产层 | `docs/<category>/assets/<slug>_<YYYY-MM-DD>/` | 图片、截图、日志片段、导出数据 |

硬性规则：

1. **索引只有一份**，即 `docs/README.md`；禁止在分类目录里再建第二套列表。
2. 分类目录下的 `README.md` 只用于**解释该分类**（如 `docs/reproduction/README.md` 是复现操作手册），
   不承担列表职责。
3. 报告正文里的资产用**相对路径**引用（`assets/<slug>_<date>/xxx.png`），保证目录可整体搬迁。

---

## 2. 分类目录

### 2.1 默认分类

| 目录 | 中文 | 收什么 | 典型触发 |
| --- | --- | --- | --- |
| `reproduction/` | 复现 | 复现论文/仓库/官方结果，含操作手册与逐项比对 | 「复现一下这个仓库」 |
| `testing/` | 测试 | 功能、回归、兼容、集成、性能测试的结论 | 「跑一遍测试」「验收一下」 |
| `optimization/` | 优化 | 性能 / 显存 / 吞吐 / 成本调优的前后对比 | 「优化一下延迟」「降显存」 |
| `smoke/` | 冒烟 | 小规模跑通、联调、最小闭环验证 | 「先冒烟跑一下」「环境通没通」 |
| `knowledge/` | 知识 | 原理剖析、调研、方案对比、FAQ、读书笔记 | 「搞清楚 X 怎么实现的」 |
| `release/` | 发布 | 版本发布说明、变更日志、升级与回滚指引 | 「发版」「写 release notes」 |
| `incident/` | 复盘 | 故障、事故、线上问题的根因分析 | 「挂了，复盘一下」 |

### 2.2 归属规则

- **一份报告只落在一个分类**；跨类内容放在主分类里，用链接指向另一份报告，不复制粘贴。
- 冒烟 vs 测试：只验证「能不能跑通」→ `smoke/`；有断言、通过率、用例矩阵 → `testing/`。
- 复现 vs 冒烟：目标是「对齐官方声称的指标」→ `reproduction/`；目标只是「链路能跑」→ `smoke/`。
- 优化 vs 测试：有 before/after 对比表 → `optimization/`；只有是否通过 → `testing/`。
- 目录名一律 kebab-case、小写 ASCII（如需多词：`model-compression/`）。

### 2.3 扩展新分类

出现默认 7 类都装不下的报告时，按顺序做 4 件事：

1. 在 [§2.1](#21-默认分类) 表格加一行（目录 / 中文 / 收什么 / 典型触发）；
2. `mkdir -p docs/<new-category>/assets`；
3. 在 `docs/README.md` 索引里加一个分组标题；
4. 在 [§6](#6-分类增补要求) 写清该类的「必选增补章节」。

**不得**改动命名规则、front matter 字段、§5 的通用章节骨架 —— 这三者是所有分类的公共契约。

---

## 3. 命名规范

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

正例：

```
docs/reproduction/<project>-single-gpu-reproduction_2026-12-11.md
docs/optimization/serving-latency-torch-compile_2026-12-15.md
docs/knowledge/cot-flow-matching-explained_2026-12-20.md
docs/smoke/train-pipeline-smoke_2026-12-11.md
```

反例（禁止）：中文名、空格、大写、`report.md` / `文档.md` / `temp.md` / `new.md` / `最终版.md`；
以及**日期前缀**的旧写法 `2026-12-11_xxx.md`。

> slug 描述的是**主题**，不需要重复 "report/报告"，因为分类目录已经说明它是报告。

### 3.1 为什么日期放后缀

- **按主题聚合**：同一主题的多份报告（`supersedes` 链）在目录里相邻，比按日期聚合更有用；
- **改名不动 slug**：补规范命名时只动后缀，`git mv` 的 diff 更小、更可读；
- **代价**：目录按文件名排序时**不再按时间**。因此 **`docs/README.md` 的索引表是唯一的时间视图**，
  必须严格按日期倒序维护（见 [§8](#8-索引维护docsreadmemd)）。

### 3.2 改名 / 迁移流程

规范变更、或存量文档补规范命名时，按 4 步走：

```bash
cd "$(git rev-parse --show-toplevel)"

# 1) 改名（有资产目录则一并改，保持同名对应）
git mv docs/<category>/<旧名>.md        docs/<category>/<slug>_<YYYY-MM-DD>.md
git mv docs/<category>/assets/<旧名>    docs/<category>/assets/<slug>_<YYYY-MM-DD>

# 2) 找出所有引用（索引、其他报告、README）
grep -rn "<旧名>" docs/ README.md

# 3) 逐个更新为相对路径下的新名

# 4) 跑 §11.1 的校验脚本，确认命名/日期/category 三处自洽
```

---

## 4. Front matter（必填）

每份报告文件开头必须是 YAML front matter：

```yaml
---
title: "示例项目 单卡复现报告"     # 必填，与正文一级标题一致
category: reproduction            # 必填，必须等于所在目录名
date: 2026-12-11                  # 必填，ISO 8601，与文件名后缀一致
status: draft                     # 必填：draft | review | final | superseded
author: alex                      # 必填
tags: [示例项目, 4090, 单卡]       # 建议，3–6 个
related:                          # 建议
  commits: [<commit-hash>]              # 相关提交
  paths: [<scripts>/serve.py]
supersedes: null                  # 可选，被本报告取代的旧报告文件名
superseded_by: null               # 可选
conventions_exempt: null          # 仅有例外时填写原因
---
```

**日期三处必须一致**：文件名后缀、front matter `date`、正文 §2 元信息表里的「日期」行。

---

## 5. 必备章节（通用骨架）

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

写作要求：

- **结论先行**：S1 之前可再放一行 `> 一句话结论：…`。
- 正文超过 150 行时，在标题下加目录（TOC）。
- 章节可以**裁剪但不能换名**；不适用时保留标题并写「不适用：原因」。

---

## 6. 分类增补要求

通用骨架之外，按分类追加（✅ 必有，⚪ 可选，➖ 通常不写）：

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

---

## 7. 证据与资产

| 类型 | 放置位置 | 说明 |
| --- | --- | --- |
| 图片 / 截图 | `docs/<category>/assets/<slug>_<date>/` | 正文用相对路径引用 |
| 日志片段 | 同上，或正文内贴关键 20 行 | 全文另存为 `.log` 放同目录 |
| 大文件（>10 MB） | **不入库** | 记录绝对路径 + 文件大小 + sha256 前 12 位 |
| 权重 / 数据集 | **不入库** | 记录下载来源、版本（commit/revision）、校验值 |

补充规则：

- 截图必须裁到有效区域，并配 caption 说明「看图看什么」；
- 禁止无信息量截图（整屏终端、空白图表）；
- 图表须有坐标轴标签与单位；表格须有表头单位；
- 引用外部资源时给出链接，并标注访问日期。

---

## 8. 索引维护（`docs/README.md`）

新增报告后，必须在 `docs/README.md` 里登记一行，并按日期**倒序**排列：

```markdown
| 报告 | 分类 | 日期 | 状态 | 一句话结论 |
| --- | --- | --- | --- | --- |
| [示例项目 单卡复现](reproduction/<project>-single-gpu-reproduction_2026-12-11.md) | 复现 | 2026-12-11 | final | 推理 405 ms，bbox IoU 0.89 |
```

规则：

- 链接用**相对 docs/ 的路径**；
- 「一句话结论」必须含数字或明确判定，不写「详见正文」；
- 报告状态变化（draft → final）时同步更新索引；
- 被取代的报告保留行，状态标 `superseded` 并链到新报告。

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

1. **查重**：`ls docs/<category>/`，已有同主题报告则优先**更新**（升版本用 `supersedes`），不新建重复文件。
2. **定分类**：按 [§2](#2-分类目录) 判定；不确定就问用户，给 2–3 个候选。
3. **定日期**：优先用实验实际发生日；无法确认时用 `date +%F`，并在 S2 注明。
4. **建目录**：`mkdir -p docs/<category>/assets/<slug>_<date>`。
5. **复制模板**：`cp <skills>/report-spec/templates/report-template.md docs/<category>/<slug>_<date>.md`。
6. **填 front matter**：按 §4 逐字段填，`category` 与目录名必须一致。
7. **写正文**：按 §5 骨架 + §6 分类增补；该分类 ❌ 的章节写「不适用」。
8. **放证据**：图片/日志按 §7 归位，正文用相对路径引用。
9. **更新索引**：按 §8 在 `docs/README.md` 加行。
10. **自检**：逐条过 §11 清单，不通过就改。
11. **提交**（用户要求时）：
    ```bash
    git add docs/
    git commit -m "docs(<category>): <slug>"
    ```

---

## 11. 自检清单

提交前逐条打勾，任一不满足则不得标记 `status: final`：

- [ ] 文件名符合 `<slug>_<YYYY-MM-DD>.md`（**日期在后缀**），ASCII、无空格
- [ ] 文件位于正确的分类目录下
- [ ] front matter 字段齐全，`category` 与目录名一致
- [ ] 日期三处一致（文件名 / `date` / S2 元信息表）
- [ ] S1 摘要有 3–5 条带数字的结论
- [ ] S3 的目标都有可判定的验收标准，S6 逐条回应
- [ ] 每个数字都有单位与样本量；每个对比都注明条件
- [ ] 所有命令可直接复制执行，且注明了工作目录
- [ ] 图片/日志路径真实存在，相对路径可点开
- [ ] 未验证项已写进 S7，没有把推测写成结论
- [ ] 敏感信息已脱敏
- [ ] `docs/README.md` 索引已新增/更新该行
- [ ] 长文档已加 TOC

### 11.1 一键校验脚本

把下面这段贴进终端跑一遍，能自动查「命名 / 日期 / category / S2 日期行」四项：

```bash
cd "$(git rev-parse --show-toplevel)"
fail=0
for f in $(find docs -mindepth 2 -maxdepth 2 -name '*.md'); do
  case "$f" in
    docs/*/README.md) continue ;;   # 分类目录下的说明手册不算报告
  esac
  slug_date="$(basename "${f%.md}")"
  dir="$(basename "$(dirname "$f")")"
  date="$(sed -n 's/^date:[[:space:]]*//p' "$f" | head -1)"
  cat_="$(sed -n 's/^category:[[:space:]]*//p' "$f" | head -1)"
  case "$slug_date" in
    *"_$date") ;;
    *) echo "✗ 文件名与 date 不一致: $f (date=$date)"; fail=1 ;;
  esac
  [ "$cat_" = "$dir" ] || { echo "✗ category≠目录: $f ($cat_ vs $dir)"; fail=1; }
  grep -q "^| 日期 | ${date} |" "$f" || { echo "✗ S2 缺日期行: $f"; fail=1; }
done
[ "$fail" -eq 0 ] && echo "✓ 全部合规" || echo "✗ 存在不合规文件"
```

脚本不会检查「正文质量」，只保证机械项不串味；语义项仍需人工过上面的清单。

---

## 12. 存量文档与例外

- 规范建立**之前**的文档保留原名，不强制追溯重命名：
  - `docs/reproduction/README.md`（复现操作手册）
  - `docs/reproduction/REPRODUCTION_REPORT.md`（复现报告）
  
  两者已在索引登记；**下次实质性修改时**应重命名为
  `docs/reproduction/<slug>_<date>.md`，并用 `grep -rn "<旧文件名>" docs/` 更新所有引用。
- 存量文档**不得**作为新报告的模板使用 —— 新报告一律从 `templates/report-template.md` 开始。
- 确需破例时，在 front matter 写 `conventions_exempt: "<原因>"`，并在索引备注里说明。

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

文件名：`docs/smoke/train-pipeline-smoke_2026-12-11.md`

````markdown
---
title: "训练链路冒烟验证"
category: smoke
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
- 用法：`cp <skills>/report-spec/templates/report-template.md docs/<category>/<slug>_<date>.md`
- 模板里的 `{{…}}` 为占位符，必须全部替换，**提交前 `grep "{{"` 应为空**。
