# 顶会审稿人 rubric、反方预演与改造手册

> 说明：以下是按 NeurIPS / ICLR / ICML 等 ML 顶会常见审稿维度整理的**内部工作用 rubric**，不是官方打分表。具体形式以目标会议当年的 review form / paper checklist 为准。
> 用法：在 `research-innovation-mining` §2.9 中，对每个候选方案跑一遍四类审稿人 + meta-review 预演；把缺失证据写进实验计划，把无法回答的 claim 收窄或删掉。

## 1. 审稿维度：审稿人到底在问什么

| 维度 | 审稿人在问什么 | 需要什么证据 | 常见红旗 |
| --- | --- | --- | --- |
| 新颖性 Originality / Novelty | 相对最近邻，多了什么？是新问题、新机制、新洞见，还是只是新组合？ | 最近邻 delta 表；与 A+B 基线的差异；消融；对贡献类型的清晰表述 | 标题/摘要就是 A+B；贡献第一条是 combine；最近邻没引 |
| 重要性 Significance / Impact | 这个问题值得社区关心吗？解决了会改变什么？ | 任务/部署/科学意义；与失败代价的关联；适用面 | 只在一个人造小 benchmark 上有效；动机是「别人没做过」 |
| 严谨性 Soundness / Quality | 证据支持 claim 吗？对比公平吗？ | 多 seed、误差条、强基线、compute-matched、完备消融、假设检验 | 单 seed；基线没调；算力不对齐；消融缺失；test 调参 |
| 清晰度 Clarity / Presentation | 读者能复述核心 insight 吗？ | 一句话主张；Figure 1 现象图；贡献-证据矩阵；符号/术语一致 | 八股文；贡献堆砌；符号混乱；主次不清 |
| 可复现性 Reproducibility | 我能复现吗？代码/数据/超参在哪？ | 代码/配置/种子/数据划分/算力；附录细节 | 无代码；关键超参缺失；数据不可得且无说明 |
| 伦理 / 限制 Ethics & Limitations | 有没有过度主张、数据/许可/安全/负外部性问题？ | 限制节；许可；失败案例；目标会议 checklist | 隐藏局限；数据许可不清；把相关当因果；滥用风险不讨论 |

## 2. 内部评分锚点（1–5，不是录用概率）

| 分数 | 含义 | 典型形态 |
| --- | --- | --- |
| 5 | 强接受档 | 新问题/新洞见 + 干净机制 + 扎实证据；审稿人学到东西 |
| 4 | 接受档 | 有明确新意，证据完整，只有小缺口 |
| 3 | 边缘 | 增量但有趣，或想法好但证据/清晰度不足 |
| 2 | 弱拒 | 主要是组合/迁移，消融或基线不足，增量有限 |
| 1 | 拒 | 已知结果、证据不成立、或伦理/复现问题严重 |

> 不要把这个分数换算成「录用概率」。顶会录用还依赖 pooled review、area chair、分值校准和当年分布。

## 3. 四类审稿人

### R1：新颖性考古学家

**关注**：这跟最近邻到底差在哪？是不是把两篇论文拼起来？有没有 concurrent work？

**必问**：

- What is the new problem / insight / mechanism relative to `<nearest>`?
- Is this just A+B applied to C?
- Is the gap real and field-level, or manufactured from the repo?
- Did you check the most recent 6 months of work?
- What would the community learn if this paper appeared?
- Are the components actually interacting, or is this additive?

**要准备的证据**：最近邻 3–5 篇的 delta 表；naive A+B 基线；交互消融；新问题/新证据的清晰陈述。

### R2：实证主义者

**关注**：增益是真的吗？公平吗？是不是靠更多数据/算力/调参？换数据还成立吗？

**必问**：

- Is the gain within seed noise?
- Is the baseline tuned as much as your method?
- Is the comparison compute-matched / parameter-matched / data-matched?
- Did you tune on test?
- Does it hold across datasets, seeds, scales, and strong baselines?
- What happens with a naive A+B baseline?
- Why is this metric the right one?

**要准备的证据**：≥3 seeds、误差条、配对检验、调参预算、compute-matched、强基线、跨设定。

### R3：理论 / 假设审计员

**关注**：为什么有效？假设成立吗？什么时候会失效？是机制还是巧合？

**必问**：

- What assumption makes this work? Does it hold in your setting?
- Why does the mechanism help? Can you isolate it?
- Does the theory make a prediction that the experiment confirms?
- Is the improvement explained by a known confound?
- What is the failure mode?
- Is the claim causal or only correlational?

**要准备的证据**：假设检验、边界实验、机制消融、可检验预测、失败分析/失效地图。

### R4：清晰度、可复现与伦理

**关注**：我能不能读懂、复现、信任这篇论文？有没有过度主张或隐藏问题？

**必问**：

- Is the core claim stated in one sentence?
- Is Figure 1 telling the story, or just a pipeline?
- Are data/license/compute/limitations disclosed?
- Is the method reproducible from the text and appendix?
- Are the LLM/tool use, data provenance, and potential harms disclosed as required?
- Does the claim match the evidence, or is it broader?

**要准备的证据**：一句话主张、Figure 1 现象图、代码/配置、数据许可、限制节、checklist。

## 4. 杀手问题清单

1. What is new compared to `<nearest work>`?
2. Is this just A + B? If so, what is the non-obvious insight?
3. What is the new problem? Why is it important now?
4. Did the components interact, or are the gains additive?
5. Is the gain significant beyond seed noise?
6. Is the gain explained by more compute/data/parameters?
7. Is the baseline tuned fairly?
8. Does the method work across datasets/scales/stronger baselines?
9. What assumption is required? Is it satisfied?
10. Why does the mechanism work? Can you isolate it?
11. What is the failure mode / negative result?
12. Is the claim broader than the evidence?
13. Does the paper hide prior work or provenance?
14. Is the data/license/compute/ethics handled?
15. What would change the community's mind?

## 5. 预演 meta-review

假设论文已经被拒，写一份 5 条 meta-review，然后逐条改：

```text
Summary: <一句话复述论文>
Strengths: <1–2 条>
Weaknesses:
  (1) <novelty>
  (2) <evidence/fairness>
  (3) <clarity/reproducibility>
Novelty: <new problem / mechanism / insight / incremental>
Decision: reject / borderline / poster
```

对每条 weakness，填：

| Weakness | 它是否真实？ | 已有证据 | 最小补证实验/引用 | 补不了怎么办 |
| --- | --- | --- | --- | --- |
| {{...}} | {{是/部分/否}} | {{...}} | {{...}} | {{收窄 claim / 改投 / kill}} |

> 预演 meta-review 的目的不是自我打击，而是在写 proposal 时就知道「最后会被问什么」。

## 6. 反驳/预回应结构

对每个强 objection，按四步准备回应：

1. **承认**：承认它指出的真实缺口（不要假装审稿人蠢）。
2. **事实**：给出具体数字/设定/引用，而不是形容词。
3. **证据**：对应实验、消融、图/表；没有就承认还没有。
4. **边界**：说明 claim 的适用范围；必要时主动收窄。

反例：`We respectfully disagree; our method is novel.`——没有信息。
正例：`We agree the previous work X already does Y. Our contribution is Z: under condition C, X fails because ..., and we show ... (Table 2, ablation ...).`

## 7. 新颖性审计流程

1. **拆关键词**：机制名、任务名、数据/benchmark、约束（如无标签、低算力、安全）、作者/实验室。
2. **多源检索**：arXiv、OpenReview、Semantic Scholar、Google Scholar、会议 proceedings、GitHub。顶会审稿人常来自最近邻作者，必须查 concurrent work。
3. **读原文**：至少摘要 + 方法 + 实验设置；不能只看标题/搜索摘要。
4. **填 delta 表**：`它已经做了什么 | 重叠 | 我们的增量 | 证据`。
5. **判定**：`新问题 / 新机制 / 新洞见 / 新证据 / 新理论 / 新基准 / 增量`。只能归到「增量」的，不要包装成主会创新点。
6. **记录**：检索日期、检索式、命中、决策。未检索就标「未检索」，降置信度。

### 检索式模板

```text
"<机制关键词>" + "<任务/领域>"
"<来源 A>" + "<来源 B>" + "<任务>"
"<问题关键词>" + benchmark + <YYYY>..<YYYY>
"<候选标题的核心短语>"
site:openreview.net "<机制关键词>"
site:arxiv.org "<机制关键词>" "<任务>"
```

### 7.1 先审调研简报

在审候选方案前，先检查报告 §2 的调研简报。以下五项不过，后面的新颖性审计不可信：

- [ ] 是否自主检索了 3+ 来源、5–8 篇近邻，并覆盖最近 6 个月 concurrent work？
- [ ] 近邻工作卡是否写到方法、关键假设、实验/局限，而不是只有摘要？
- [ ] `G1–G5` 缺口是否有证据（失败案例/矛盾/缺失评测），而不是「没人做过这个组合」？
- [ ] 每个方案是否明确挂到 `Gx`，并解释「我们的资产为什么能回答」？
- [ ] 检索日志是否有日期、检索式、来源、纳入/排除理由，能复核？

> 调研简报是提案的输入。若调研只用来给已想好的方案找引用，审稿人通常会从 gap 的牵强程度看出来。

## 8. A+B 拼盘红旗

| 红旗 | 审稿人脑内翻译 | 先做什么 |
| --- | --- | --- |
| 标题/摘要是 `A+B` | 这是组合，不是发现 | 改标题为问题/ insight；重写贡献 |
| 两个模块「正交」，增益可加 | 没有交互，只是堆叠 | 补 naive A+B 和交互消融；没有交互就改故事 |
| 只和原始 A/B 比，不跟 A+B 比 | 不敢面对组合基线 | 必跑 naive A+B |
| 没有消融，或消融只去掉新模块 | 不知道哪个部分在起作用 | 去掉每个组件；用简单替代；假设检验 |
| 增益只在新数据/大算力下 | 可能是数据/算力红利 | compute-matched、同数据、跨尺度 |
| 模块改名但结构没变 | 这是重新包装 | 不要改名字掩盖；找机制级差异 |
| 最近邻只引「经典」，不引最近 | 作者不知道或不想提 | 补 3–5 个最近邻 + delta 表 |
| 贡献列表 5 条，主次不清 | 没有核心 claim | 收敛到 1 个核心 claim + 2 条支持 |
| 只有主结果，没有失败案例 | 可能不稳健 | 补 failure taxonomy/边界实验 |
| 摘要说「首次」 | 审稿人会去查 | 把「首次」删掉或给出检索证据 |
| 基线没调参 | 比较不公平 | 调参预算/自己重跑/compute-matched |
| 只在一个人造 benchmark 上 | 重要性/泛化可疑 | 补真实设定/跨域；或收窄 claim |
| 代码/数据/许可不清 | 复现/伦理风险 | 查 license、作者许可、数据来源 |
| 隐藏来源/不引自己借用的工作 | 学术不端风险 | 来源写进 related work/来源矩阵 |

## 9. 改造手册

| 症状 | 改造动作 | 具体做法 |
| --- | --- | --- |
| 一眼 A+B | **换问题** | 从「A 能否提升 B」改成「A 在什么条件下会破坏 B / 为什么」；把条件/失败模式变成研究问题 |
| 两模块正交、可加 | **找共享瓶颈 / 做减法** | 两者共同失败的 X 是什么？只保留解决 X 的最小机制；或写成「简单方法足够好」的负结果 |
| 新意只在模块 | **机制级迁移** | 迁移原则/假设，不搬代码；证明新场景假设不同；给出新适配 |
| 最近邻重叠高 | **做测量 / 做理论** | 把「谁更好」改成「为什么/何时/如何测量」；新基准/新度量/可识别性 |
| 没有新问题 | **做诊断 / 负结果** | 系统刻画失败模式；给领域一个可操作的边界/工具 |
| 系统太复杂 | **简化** | 删到 1–2 个核心机制；用强基线+洞见替代模块堆叠 |
| 只有相关性 | **干预实验** | 加消融/干预/机制探针；不能做因果就降级 claim |
| 证据不足 | **先探针** | 2 周小实验；不过就 kill；不要把 proposal 写成已成立 |
| 算力/时间不够 | **降级/换赛道** | workshop、技术报告、benchmark track；保留主会版本 |
| 资产本身不支撑 | **换仓库对/换问题** | 不要硬凑；如实告诉用户这组资产不够 |

## 10. 投稿前检查表

- [ ] 一句话主张能说清「多了什么知识」，不是「组合了什么」。
- [ ] 标题/摘要没有把 A+B 当主贡献。
- [ ] 最近邻 3–5 篇已读、已引、有 delta 表。
- [ ] 最近 6 个月的 concurrent work 已查。
- [ ] naive A+B 基线已跑。
- [ ] 最近邻/强基线已跑或说明为什么不能跑。
- [ ] compute-matched / parameter-matched / data-matched 至少做到一项并说明。
- [ ] ≥3 seeds，误差条/配对检验/效应量齐全。
- [ ] 消融能隔离每个新贡献；没有「去掉后没变化」的尴尬。
- [ ] 假设有检验；失败模式/边界有实验。
- [ ] 没有 test 调参/数据泄漏。
- [ ] 主要 claim 都有对应的表/图/引用。
- [ ] Figure 1 能讲清现象/洞见，不只是 pipeline。
- [ ] 代码/配置/种子/数据划分足够复现。
- [ ] 数据/代码许可、作者贡献、来源披露清楚。
- [ ] Limitations/伦理/负外部性已写；目标会议 checklist 已填。
- [ ] 没有一稿多投/香肠切片/隐藏来源。
- [ ] 没有编造引用、指标、审稿意见或录用概率。
- [ ] 用户已确认最终方案；kill 条件已写。
- [ ] 失败也有可交付结论（负结果/诊断/边界），而不是硬编故事。
