# 顶会审稿人 rubric、反方预演与改造手册

> 说明：以下是按 NeurIPS / ICLR / ICML 等 ML 顶会常见审稿维度整理的**内部工作用 rubric**，不是官方打分表。具体形式以目标会议当年的 review form / paper checklist 为准。
> 用法：在 `research-innovation-mining` §2.9 中，对每个候选方案跑一遍四类审稿人 + meta-review 预演；再用 §2.10 的 10 分制审稿评分给总分；把缺失证据写进实验计划，把无法回答的 claim 收窄或删掉。

## 1. 审稿维度：审稿人到底在问什么

| 维度 | 审稿人在问什么 | 需要什么证据 | 常见红旗 |
| --- | --- | --- | --- |
| 新颖性 Originality / Novelty | 相对最近邻，多了什么？是新问题、新机制、新洞见，还是只是新组合？ | 最近邻 delta 表；与 A+B 基线的差异；消融；对贡献类型的清晰表述 | 标题/摘要就是 A+B；贡献第一条是 combine；最近邻没引 |
| 重要性 Significance / Impact | 这个问题值得社区关心吗？解决了会改变什么？ | 任务/部署/科学意义；与失败代价的关联；适用面 | 只在一个人造小 benchmark 上有效；动机是「别人没做过」 |
| 严谨性 Soundness / Quality | 证据支持 claim 吗？对比公平吗？ | 多 seed、误差条、强基线、compute-matched、完备消融、假设检验 | 单 seed；基线没调；算力不对齐；消融缺失；test 调参 |
| 清晰度 Clarity / Presentation | 读者能复述核心 insight 吗？ | 一句话主张；Figure 1 现象图；贡献-证据矩阵；符号/术语一致 | 八股文；贡献堆砌；符号混乱；主次不清 |
| 可复现性 Reproducibility | 我能复现吗？代码/数据/超参在哪？ | 代码/配置/种子/数据划分/算力；附录细节 | 无代码；关键超参缺失；数据不可得且无说明 |
| 伦理 / 限制 Ethics & Limitations | 有没有过度主张、数据/许可/安全/负外部性问题？ | 限制节；许可；失败案例；目标会议 checklist | 隐藏局限；数据许可不清；把相关当因果；滥用风险不讨论 |

## 2. 10 分制顶会审稿评分（主评分）

> 用法：对 `research-innovation-mining` 的每个方案卡给一个 **0–10** 的审稿总分。旧版 1–5 分项评分卡已废弃；需要分项时，用下面的六维。10 分制是内部排序/止损工具，不是录用概率，也不是官方 review score。

### 2.1 立场、口径与禁用事项

- **身份**：你是 NeurIPS / ICLR / ICML 主会审稿人（PC），不是作者或共同作者。默认怀疑，只认证据、近邻 delta、对照实验和可证伪假设。
- **对象**：当前方案卡的 claim + 当前证据 + 可执行计划；不是「实验全成功」的潜力，也不是整篇论文的录用预测。潜力上限写在敏感性里，不能计入总分。
- **时点**：先按 §3 的四类审稿人跑反方，再按 §2 打分；先打分再补论证是本末倒置。
- **禁用**：不写「录用概率 73%」；不把 10 分制换算成接收率；不因为选题热门、作者有名、故事好听、模块多而加分；不把 E0 提案当成 E2 论文；不先定总分再倒推分项。
- **一个方案一个总分**：一篇论文有多个贡献时，分别给每个方案打分；论文整体看主贡献 + 支撑证据，不简单平均。

### 2.2 总分档位

| 分数 | band | 审稿含义 |
| --- | --- | --- |
| 9.0–10.0 | 强接受 | 新问题/新机制 + 决定性证据；几乎无硬伤；审稿人学到东西。10 基本留给领域级 landmark。 |
| 8.0–8.9 | 接受 | 明确新意 + 完整证据；只有小缺口。 |
| 7.0–7.9 | 边缘偏接受 | 有真贡献，但需要 major revision；关键实验/对照尚未完成。 |
| 6.0–6.9 | 边缘 | 想法有趣，但新颖性/证据/可行性有明显短板；当前版本不能接受。 |
| 5.0–5.9 | 弱拒 | 主要是组合/增量/迁移，或关键假设未验证。 |
| 3.0–4.9 | 拒 | 已知结果、拼盘、无法证伪、证据不成立或不可行。 |
| 0–2.9 | 强拒/无效 | trivial、伪造/不可追溯、伦理/许可红线。 |

### 2.3 六维权重与 0–10 锚点

`加权分 = 0.25*D1 + 0.15*D2 + 0.20*D3 + 0.20*D4 + 0.10*D5 + 0.10*D6`

| 代码 / 维度 | 权重 | 9–10 | 7–8 | 5–6 | 3–4 | 0–2 |
| --- | --- | --- | --- | --- | --- | --- |
| D1 新颖性与近邻差异 | 25% | 新问题/新机制；最近邻做不到；delta 一句话；concurrent 已查 | 清晰新意；需新适配/新分析；不是模块替换 | 组合/迁移为主；有非显然接口/约束；A+B 攻击成立 | 最近邻覆盖 >70%；换 backbone/数据/benchmark | 已发表/复现/无新 claim |
| D2 重要性与影响 | 15% | 领域级瓶颈；改变做法；多场景/多任务 | 重要子问题；科学或部署价值明确 | 有意义但窄；主要一个 benchmark | 单系统/人为造题；动机是「没人做过」 | 不重要/无影响 |
| D3 机制洞见与反拼盘 | 20% | 非显然机制/洞见；交互可证伪；四道测试过 | 明确交互假设和预测；不是堆叠 | 故事合理但交互未证；依赖来源模块 | 正交可加；四道测试两道不过；贡献是组件清单 | wrapper/改名/复现 |
| D4 严谨性与证据 | 20% | 多 seed/强基线/compute-matched/消融/假设检验/OOD；claim 与证据对齐 | 有 pilot/单设定 + 完整强对照计划 | 无 pilot，但可证伪计划完整（强基线、消融、kill、统计） | 只「跑 benchmark」；缺 naive A+B/强基线/消融/统计 | 不可证伪/无基线/无数据/不公平 |
| D5 可行性与资源 | 10% | 数据/权重/算力就绪；2 周决定性探针 | 主要资产可得；探针清楚；有缓存/降本 | 关键资产/算力待确认；有替代路径 | 依赖未获取数据/权重/大算力；探针不确定 | 不可行 |
| D6 清晰度与定位 | 10% | 一句话/标题/Figure 1/delta/许可/复现齐全；5 分钟能复述 | 主张与定位清楚；少量表述问题 | 可读但贡献/符号/实验需整理；related work 有漏 | 主张不清；A+B 叙事；缺关键引用 | 无法理解/复现/伦理问题 |

**打分要求**：每一维必须写「给分依据 + 为什么不是更高」；没有证据的 claim 按 0 分计入该维，不用印象补。D4 评的是「当前证据 + 计划严谨性」，不是「未来可能的结果」。

### 2.4 证据等级与阶段封顶

| 等级 | 定义 | 阶段封顶 |
| --- | --- | --- |
| E0 | 只有提案/文献/计划，无新增实验 | 7.5 |
| E1 | 2 周 pilot / 单设定 / 单 seed 初步结果 | 8.5 |
| E2 | 主实验：≥3 seeds、强基线、隔离消融、至少一个 OOD/长时/低数据设定 | 9.2 |
| E3 | 多任务/多域/真机/跨尺度，compute-matched、完整误差条、机制验证 | 9.7 |

> 10 分基本不给：留给领域级 landmark。E0 提案即使想法很美也不能超过 7.5；要 9+ 必须 E2 以上且多设定证据。

### 2.5 硬性封顶（取最小）

| 触发 | 封顶 |
| --- | --- |
| 完备性：缺 `Gx` / 可证伪假设+kill / 近邻检索 delta / 2 周探针 任一 | 5.5 |
| 严谨性：缺 naive A+B 或强基线 / compute-matched / ≥3 seeds / 隔离新贡献的消融 任一（计划或实际） | 6.5 |
| 拼盘：裁缝痕迹 >2 | 6.5 |
| 拼盘：裁缝痕迹 >3 | 5.5 |
| 拼盘：裁缝痕迹 >4 | 4.5 |
| claim 明显超出证据，或把相关写成因果 | 6.5 |
| 主证据只在单一已饱和 benchmark，且无 OOD/长时/低数据/真机 | 6.5 |
| 伪造引用/实验、来源/许可不清、隐藏来源 | **不评分（FAIL）**，先修合规 |

### 2.6 评分流程

1. **冻结证据**：列出 claim、证据、检索日期、资产状态；标 E0–E3；未验证项写「未验证」。
2. **写 delta**：最近 3–5 个工作的「它做了什么 / 我们多了什么」；没有检索就没有新颖性分。
3. **跑四道测试**：一句话、减法、朴素 A+B、交互；记录通过/部分/不过。
4. **六维独立打分**：每维一个分数 + 两句理由（依据 / 为什么不是更高）；先不要算总分。
5. **加权**：按 0.25/0.15/0.20/0.20/0.10/0.10 求和，保留一位小数。
6. **封顶**：逐条检查 §2.4–§2.5，取 min；写出触发的封顶。
7. **敏感性与置信度**：写最敏感的假设；若失败降到几分；检索覆盖/证据质量决定置信度（低/中/高）。
8. **写结论**：band + 最强拒绝理由 + 下一步（探针/补对照/降级/kill）；决定必须与 band 一致。

### 2.7 输出格式（模板字段 12）

```markdown
**审稿总分：6.0 / 10**（证据等级 E0；置信度 中；阶段封顶 7.5 未触发）

| 维度 | 权重 | 分数（0–10） | 证据与评分理由 |
| --- | --- | --- | --- |
| D1 新颖性与近邻差异 | 25% | 5.5 | ... |
| D2 重要性与影响 | 15% | 6.5 | ... |
| D3 机制洞见与反拼盘 | 20% | 5.5 | ... |
| D4 严谨性与证据 | 20% | 6.0 | ... |
| D5 可行性与资源 | 10% | 6.5 | ... |
| D6 清晰度与定位 | 10% | 7.0 | ... |

- **分项加权**：6.0 / 10
- **硬性封顶**：未触发（E0 ≤ 7.5；裁缝 1.7 ≤ 2；完备性/严谨性门槛均有计划覆盖）
- **最敏感假设**：H2；若不成立，预计降到 4.5 / 10。
- **上行/下行**：...
- **审稿结论**：边缘（borderline）6.0/10；先做 2 周探针。
- **说明**：内部审稿评分，不是录用概率；当前证据等级 E0。
```

### 2.8 校准与反通胀

- **8 分是「我愿意在 PC 会上辩护接受」**，不是「这想法不错」。7.0–7.9 是边缘偏接受，需要 major revision；6.0–6.9 是边缘/不够；5.0–5.9 弱拒。
- **E0 提案**：常见 5.0–7.0；只有近邻 delta 清楚、四道测试过、计划含强对照才给 7.0+；封顶 7.5。
- **E1 pilot**：常见 6.5–8.0；只有 pilot 支持核心机制且对照干净才到 8+。
- **E2 主实验**：常见 7.5–9.0；E3 才谈 9+。
- **反通胀**：如果所有方案都 ≥7.5，重读 §2.5 封顶；如果裁缝分 >3 但审稿分 ≥7，必须解释；如果审稿分 <6 但决策写「主会候选」，改决策。
- **不要**：把「idea 很新」当 D4 证据；把「实验还没做」当 D4 满分；把「相关」当「因果」；把「只有一个 benchmark 的 SOTA」当 E2/E3；把「10 分制」当录用概率。
- **记录分歧**：如果四类审稿人给分差异大（≥2 分），在敏感性/置信度里写清分歧来源，不要只报一个漂亮数字。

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

- [ ] 每个创新点有 10 分制审稿总分（六维、权重、证据等级、封顶、敏感性），总分与证据等级/决策一致。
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
