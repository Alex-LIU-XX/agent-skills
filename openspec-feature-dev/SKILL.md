---
name: openspec-feature-dev
description: 新功能开发的固定顺序与护栏：先用 OpenSpec 建 change 写清开发目标、范围、验收场景与增量任务，用户确认后再以小步增量、继承/扩展既有抽象的方式实现，逐步验证并保留旧行为。当用户说「开发新功能」「加个 feature」「新增功能」「增量开发」「继承式开发」「先写 spec 再写代码」「用 OpenSpec 规划」时使用。
---

# openspec-feature-dev：先 OpenSpec 定目标，再增量、继承式开发

新功能最常见的三种坏法：**目标没对齐就写代码、一次性大改重写、把旧行为改坏**。
本 skill 把顺序定死：**调查现状 → OpenSpec 写清目标/验收/任务 → 用户确认 → 继承式增量实现 → 对照规格验证 → 归档**。
顺序不能交换；任何一步想「先写起来再说」都视为违规。

> 配套文件（都在本 skill 目录下）：
> - `templates/design-inheritance.md`：追加到 `design.md` 的**附加小节**（扩展点映射、契约保持、增量边界、回滚；不重复 OpenSpec 已有标题）
> - `templates/tasks-incremental.md`：增量任务清单骨架（先锁旧行为、再开扩展点、再实现；测试/文档随组走）
> - `scripts/check_change.py`：OpenSpec change 门禁（硬错：目标/结构/任务；质量项默认 warning，`--strict` 升级；可调用 OpenSpec CLI 校验）
> - `scripts/check_increment.py`：单次增量 diff 提醒（默认 warning，`--strict` 失败；默认排除 `openspec/` 规划文件）
> - `scripts/selftest.py`：两个脚本的自测（临时目录 + git，不联网；`python3 <skills>/openspec-feature-dev/scripts/selftest.py`）
>
> 占位符：`<skills>` = 本 skill 集合在宿主仓库的位置；`<repo>` = 宿主仓库根；`<change-id>` = OpenSpec change 名；`<capability>` = 规格能力路径。

## 0. 铁律 / 核心判据

1. **没有 OpenSpec change 不写业务代码。** 动手前必须有活跃 change，且 `proposal.md`、`tasks.md`、delta specs（或显式 `skip_specs: true`）齐全，目标与验收可读。
   - `design.md`：修改既有行为（MODIFIED/REMOVED/RENAMED）、`skip_specs` 纯重构、或 `--require-design` 时必须；纯 ADDED 的小功能可省略但建议写最小扩展/回滚说明。
   - 用户说「直接写/别搞流程」也要先落最小 OpenSpec change，再实现；可以压缩篇幅，不能跳过目标与任务。
   - 纯错别字、单行 bugfix 不属于「新功能」，不必套本 skill；一旦是新能力、行为变更或接口扩展，就适用。
2. **目标先于方案，且必须可观察。** 目标写成「在什么入口、给谁、在什么条件下、产生什么可观察结果、旧行为保持什么」，不能是「优化架构」「重构一下」「支持扩展」。
   - 目标必须落在 `--goal`（或 `proposal.md` 的 `**Goal:**`）里；没有明确目标不进入实现。
3. **一个 change 只做一件事。** 目标是新功能，就不要顺手重构、重命名、升级依赖、整理格式。发现第二件事：新建 change，或先完成当前 change 再开。
   - 目标中途变了：先更新 proposal/specs/design/tasks；意图根本改变就新建 change，不要在原 change 里悄悄换题。
4. **增量：每个增量从绿到绿，独立可回滚。** 每个增量只做一个小目标，包含它自己的测试与文档，完成即验证；不允许「全部写完最后一起测」。
   - 第一个增量通常是**锁定旧行为的表征测试**，第二个增量是**不改变行为的扩展点**，之后才是新行为。
5. **继承：扩展既有契约，不复制、不重写。** 先判断 is-a + 基类稳定 + 模板方法，满足才用子类/实现接口/覆写钩子；否则优先组合、策略、注册表、装饰器或包装。无论哪种，都保留父类或旧实现的输入输出、异常、副作用与默认行为。
   - 「继承」是复用既有契约，不等于强制 OOP；不适合 is-a 时用组合/装饰/适配器，但仍然是在旧实现上**增量扩展**。
   - 禁止为了一个调用方去改共享基类的默认行为；需要新行为就加可选参数、hook、strategy 或新子类。
6. **默认行为不变是默认契约。** 除非规格明确要求并且用户确认，旧路径的结果、默认配置、错误类型、日志/指标语义都不变；破坏性变更必须在 proposal 标记 **BREAKING** 并单独确认。
   - 新行为优先默认关闭（feature flag / 可选参数默认旧值）；开关打开与关闭两条路径都要测。
7. **先锁旧行为再动旧代码。** 修改已有模块前，先补 characterization/golden 测试跑通；重构与行为变更必须拆成不同增量，不能混在一个 diff 里。全新模块没有旧行为可锁时，直接从契约测试开始。
8. **验证先于勾选。** 只有实际运行过对应测试/命令，才能把 `tasks.md` 的复选框改成 `[x]`；没跑就写「未验证」，不能写「应该通过」。
9. **计划是活文档，也是唯一真源。** 目标与任务只维护在 OpenSpec change（proposal/tasks）里，不另建第二份 TODO；临时笔记不能替代 `tasks.md` 的勾选状态。实现中发现假设错误：先改 OpenSpec artifacts 并重新校验，再改代码；不要在代码里偷偷偏离规格。
10. **不越界、不破坏现场。** 不删除/覆盖用户未提交的改动，不顺手清理无关文件，不擅自提交或推送（除非用户要求）。不确定的先问。

## 1. 标准流程

### 1.1 侦查：先读懂现有实现与基线

只读探索，先不改任何文件。

```bash
cd <repo>
git status --short
command -v openspec && openspec --version
openspec list --specs
openspec list
```

- **工作区脏**：先弄清哪些是用户改动；不要 `git reset`、`git checkout`、`git stash` 用户文件。看不懂就先问。
- **分支隔离**：确认当前分支与基线；建议在 feature branch 或 worktree 上开发，别在 main/他人分支上直接叠增量；并行开发见 `git-worktree`。
- **找既有规格**：读相关 `openspec/specs/<capability>/spec.md`，确认能力路径与旧行为；用 `openspec show "<capability>" --type spec --json --no-scenarios` 先扫，再读全文（含 scenarios）。
- **找继承点**：目标功能相关的基类、接口/Protocol、抽象方法、hook、注册表/工厂、配置层级、pipeline 阶段、装饰器/中间件。
- **跑基线**：先跑与改动最相关的现有测试（以及后续会用于回归的命令）。基线是红的就停下报告，不要在红基线上叠功能。
- **没有测试框架**：至少写一个可重复运行的断言/数值基线/最小 smoke 脚本，并把命令作为每个任务的验证方式；不要用「读代码看过了」代替验证。ML 项目可参考 `testing-layers` / `project-reproduction`。
- **相关 skill**：不熟悉仓库先 `codebase-onboarding`；提交用 `git-commit`；测试分层用 `testing-layers`。
- 把「现状、可扩展点、要保留的行为、基线命令/结果」记下来，稍后写进 `design.md` 的 Context 与验证节。

找扩展点时至少确认三件事：**旧实现由谁调用、契约是什么、是否有现成的子类/插件先例**。没有先例就优先新增扩展点，而不是改旧逻辑。

### 1.2 初始化 OpenSpec（仅当仓库还没有 `openspec/`）

```bash
# 已安装 CLI 时；--tools none 只建 openspec/，不生成各 agent 的命令文件
openspec init --tools none
```

- CLI 缺失时先问用户再安装：`npm install -g @fission-ai/openspec@latest`；不想全局安装可临时用 `npx --yes @fission-ai/openspec@latest <子命令>`。
- 团队若统一用某个 agent 的 OpenSpec 集成，把 `--tools none` 换成对应 `--tools <tool-id>`（以 `openspec init --help` 为准）。
- 已有 `openspec/` 就直接用；不要重复 init，不要覆盖已有 specs/changes。
- `openspec/` 不在仓库根、或使用 OpenSpec store/自定义 schema：脚本传 `--openspec-root <path>`；自定义 schema 时以 `openspec validate` 为权威。

### 1.3 建 change 并写清开发目标

change 名用动词开头的小写 kebab-case，例如 `add-export-csv`、`extend-retry-policy`；不要用 `feature-1`、`wip`、`update`。

```bash
CHANGE=add-export-csv
openspec new change "$CHANGE" \
  --goal "<一句话可验证目标>" \
  --description "<为什么做、范围边界>"
```

**目标句式**（可直接套）：

> 在 `<入口/场景>` 为 `<调用方/用户>` 提供 `<新能力>`；当 `<触发条件>` 时 `<可观察结果>`，且默认 `<旧行为>` 保持不变。

- `--goal` 会写入 `openspec/changes/<change-id>/.openspec.yaml`，这是**唯一真源**；目标仍要能在 `proposal.md` 的 `## Why` 里读懂。
- 旧版 CLI 没有 `--goal`、或 change 已建好时：在 `proposal.md` 的 `## Why` 段首写一行 `**Goal:** ...`，或在 `.openspec.yaml` 补 `goal: ...`；`check_change.py` 两种都认，但会提示优先落到 `.openspec.yaml`。不要两处写不同目标。
- 旧版没有 `openspec new change` 时，用 `openspec --help` 找对应建 change 命令；实在没有就按 §4 的目录布局手工脚手架，但目标与 artifacts 不能省。
- 运行环境若已提供 OpenSpec slash commands（如 `/opsx:propose`、`/opsx:apply`、`/opsx:archive`），可用它们替代对应 CLI 步骤；change 布局、goal 与门禁要求不变。

### 1.4 写 artifacts（proposal / specs / design / tasks）

先用 CLI 取每个产物的当前指引，再按仓库实际结构填写；模板里的 `<!-- ... -->` 注释和占位符必须删干净。

```bash
openspec status --change "$CHANGE"
openspec instructions proposal --change "$CHANGE"
openspec instructions specs --change "$CHANGE"
openspec instructions design --change "$CHANGE"
openspec instructions tasks --change "$CHANGE"
```

产物位置：

```text
openspec/changes/<change-id>/
├── .openspec.yaml          # schema / created / goal（可选元数据）
├── proposal.md             # Why / What Changes / Capabilities / Impact
├── design.md               # 触旧行为/纯重构必须；纯 ADDED 建议（OpenSpec 允许省略）
├── tasks.md                # 可勾选的增量任务，每条带验证方式
└── specs/<capability>/spec.md
```

各项最低要求：

- **proposal.md**：`## Why` 写清问题与为什么现在做（含 Goal）；`## What Changes` 写可观察变化，破坏性变更标 **BREAKING**；`## Capabilities` 列出新建/修改的能力精确路径；`## Impact` 写受影响代码/接口/依赖。
- **delta specs**：只写行为契约，不写类名/函数名/库选型。用 `## ADDED Requirements` / `## MODIFIED Requirements` / `## REMOVED Requirements`；每个 `### Requirement:` 下至少一个 `#### Scenario:`，场景含 `WHEN`/`GIVEN` 与 `THEN`。新建能力首段写 `## Purpose`；MODIFIED 必须整块复制原 requirement 再改；REMOVED 写 Reason 与 Migration。
  - 纯重构/工具/文档且**确实没有任何行为变化**，才在 `.openspec.yaml` 写 `skip_specs: true`；新功能通常必须有 delta specs。
- **design.md**：先用 OpenSpec 的 design 模板写 `Context` / `Goals` / `Decisions` / `Risks`；再把 `templates/design-inheritance.md` 的**附加小节**（Extension Map、Contract Preservation、Increment Boundaries、Rollback）追加进去，不要重复已有标题。必须说明：复用了哪个既有抽象/扩展点、是继承还是组合/包装及理由、如何保持旧契约与默认行为、兼容/迁移、回滚方式、开关生命周期。
  - 强制范围：delta 含 MODIFIED/REMOVED/RENAMED、`skip_specs`、或 `--require-design`；纯 ADDED 小功能可省略（门禁 warning），但改动既有代码时仍应补最小设计。
- **tasks.md**：每条都是 `- [ ] X.Y ...`，按依赖排序；每条写清**怎么验证**（测试命令、断言、可观察结果）。把测试与文档放进它们所属的任务组，不要最后堆一个「补测试/补文档」组；第一组放基线/表征测试，第二组放扩展点，再接功能增量。
  - 绿地功能（没有旧行为可锁、没有旧抽象可继承）可合并/跳过基线 + 扩展点两组，从契约测试 + 实现开始。
  - 套用 `templates/tasks-incremental.md`；任务粒度以「一次会话能完成并验证」为准。

### 1.5 规划门禁与用户确认（动代码前最后一关）

```bash
openspec validate "$CHANGE" --strict
python3 <skills>/openspec-feature-dev/scripts/check_change.py --change "$CHANGE" --stage plan
```

- 默认门禁只把**结构/目标/任务缺失**当失败；设计措辞、任务验证提示、goal 未落到元数据等是 warning。CI 或更严门槛加 `--strict`（warnings 升级为失败）；要强制 design 加 `--require-design`。
- 脚本检测到 `openspec` CLI 时会自动跑 `openspec validate <change> --strict`（`--no-openspec` 关闭）；外部 root/store 用 `--openspec-root <path>`。
- 门禁通过后，把下面几项**压缩成可读摘要**发给用户，等确认再实现：

1. 目标（一句话）与验收场景；
2. In scope / Out of scope；
3. 继承/扩展方案：复用哪个旧抽象、新增什么扩展点、旧默认行为如何保持；
4. 增量任务清单与每步验证方式；
5. 风险、未验证项、需要用户决定的问题。

- 用户明确说「不用确认，直接做完」时，可以省略等待，但仍必须落 artifacts、过门禁，并在回复里留一份目标/任务摘要与这条授权。
- 用户只确认了部分内容或改了目标：先更新 artifacts、重新 validate/check，再继续；不要带着未确认的偏差写代码。

### 1.6 增量实现循环

拿到实现指引，逐组推进，绝不一次把所有任务全做完再测：

```bash
openspec instructions apply --change "$CHANGE"
python3 <skills>/openspec-feature-dev/scripts/check_change.py --change "$CHANGE" --stage apply
```

每轮循环（一个增量）：

1. **只选当前一个任务/一组**，确认它依赖的前置任务已完成；不顺手做下一组。
2. **写代码 + 本增量的测试**：新行为与旧行为各测一条；触旧代码时先有表征测试。
3. **跑本增量验证命令**（目标测试 + 受影响回归），实际看到通过；失败就修到通过，或回退本增量。
4. **跑增量守卫**：

   ```bash
   python3 <skills>/openspec-feature-dev/scripts/check_increment.py --base HEAD
   ```

   它会提示：删除已跟踪文件、疑似整文件重写、单次 diff 过大、未触及测试、重命名等。默认只是 warning，`--strict` 才升级为失败；默认不统计 `openspec/` 规划文件（需要时加 `--include-planning`）。报警时优先拆增量或改成扩展，不要直接放宽阈值。
5. **验证通过后**才把 `tasks.md` 对应项改成 `[x]`；再进入下一个增量。
6. 若用户要求提交：一个增量一个 commit（`feat(<scope>): ...`），把测试与实现放在同一提交；重构准备单独 `refactor:`；README/docs 单独提交。提交前遵循 `git-commit` skill 的守卫，**不要自动 push**。

**遇到阻塞**（旧契约不清、基线红、需要改共享基类、需求与 spec 冲突）：停下来写清选项与影响，先更新 OpenSpec 或问用户；不要自行扩大范围或绕过测试。

### 1.7 对照规格验证

```bash
openspec validate "$CHANGE" --strict
python3 <skills>/openspec-feature-dev/scripts/check_change.py --change "$CHANGE" --stage verify
```

逐项核对：

- 每个 requirement/scenario 都有实现与测试/可观察证据；没有「只实现了 happy path」的遗漏。
- **旧行为回归**：默认配置/旧入口的结果、异常、副作用不变；新开关关闭时等于旧行为。
- **继承契约**：子类/实现满足父类或接口的输入输出、异常与生命周期约定；没有把共享基类改成只为新功能的特例。
- 没有越界改动：`git diff --stat <base>...HEAD` 里没有无关文件、格式大改、调试代码、临时脚本。
- 实际跑过的命令与结果记录下来；未跑的明确标注「未验证」。
- 需要把质量 warning 也当失败时（如 CI 交付门槛）加 `--strict`。

验证不通过就回到对应的增量修复，不要把失败藏在「已完成」里。

### 1.8 归档与交付

仅在**全部任务勾选、validate/check 通过、验证完成、用户接受交付**后归档：

```bash
openspec archive "$CHANGE" --yes
openspec validate --all
```

- 归档会把 delta specs 合入 `openspec/specs/`，并把 change 移到 `openspec/changes/archive/YYYY-MM-DD-<change-id>/`。归档前确认目标路径与当前分支，别在未提交的工作区上归档。
- 团队流程要求先评审、暂不归档时，保留活跃 change，报告它的路径与状态即可。
- 最终回复至少包含：
  1. 目标与本次交付范围；
  2. 增量列表（每增量改了什么、如何验证）；
  3. 继承/扩展决策：复用了什么、新增了什么扩展点、旧默认行为如何保持；
  4. 验证命令与实际结果、未验证/已知风险；
  5. OpenSpec change 路径（或归档路径）与回滚方式（关开关 / `git revert` 哪个增量）。

## 2. 继承式开发：先找扩展点，再决定怎么扩

### 2.1 先盘点「可继承的东西」

```bash
grep -RInE 'class .*Base|abstract class|interface |Protocol|@abstractmethod|register|Registry|Factory|Hook' <source-dir>
grep -RIn '<target-function-or-class>' <source-dir>
```

至少读：**基类/接口定义 + 一个现有子类/实现 + 调用入口 + 相关测试**。确认：

- 旧契约：输入/输出、异常、副作用、线程/生命周期、默认配置；
- 扩展点：已有 hook/strategy/注册表/配置项，还是只能改基类；
- 先例：仓库里同类别名怎么扩展，照着既有风格走；已有同类实现时优先把它当父类/模板，而不是另写一套平行实现。

### 2.2 扩展方式选择（继承不是默认答案）

决策顺序：先看是否 is-a 且基类稳定、有模板方法/hook；满足才继承/实现接口；否则优先组合、策略、注册表、装饰器/适配器。不要为了复用几行继承具体类，也不要为「以后可能复用」预设抽象层。

| 既有形态 | 首选扩展方式 | 不要做 |
|---|---|---|
| 已有基类 + 模板方法 | 新子类只覆写差异步骤，必要时 `super()`；基类只加受保护的 hook | 复制基类整段到新类；为单个子类改基类默认路径 |
| 已有接口/协议 + 注册表/工厂 | 新增实现并注册，旧实现仍是默认；用配置/枚举选择新实现 | 在工厂里堆 `if/else` 改旧实现行为 |
| 已有配置对象 | 新增可选字段，默认值等于旧行为；未配置时走旧分支 | 改旧字段默认值或改变未配置时的语义 |
| 已有 pipeline / forward / middleware | 在边界插 hook、decorator、wrapper 或新阶段 | 修改流程中每个调用点来支持一个新功能 |
| 多处调用的函数 | 新增函数/新可选参数包装旧函数；旧签名保留或向后兼容 | 直接改签名/返回类型，破坏调用方 |
| 第三方或不可继承实现 | adapter / wrapper / composition 包一层 | fork 或复制大段再改 |
| 全新模块（无旧代码） | 先写契约测试，再实现最小模块；需要扩展时再加 hook/接口 | 为未来假设预设抽象层，或复制旧模块改 |
| 完全没有扩展点 | 先加最小扩展点（可选项默认关、hook 默认 no-op）+ 回归测试，作为独立前置增量 | 直接在旧函数里塞 `if new_feature` 改默认行为 |
| 必须改变旧行为 | 写 MODIFIED spec，标兼容/迁移/回滚，单独确认；必要时新版本接口 | 偷偷改默认值，让旧调用方静默变行为 |

### 2.3 继承纪律

- **先判断是不是 is-a。** 真实 is-a（同契约的不同实现）才用继承/实现接口；只是「想复用几行」用组合或函数抽取，避免为复用继承具体类。
- **遵守父类契约（Liskov）。** 不缩窄可接受输入、不改变返回语义、不新增调用方没预期的副作用/异常；覆写只改必要步骤，扩展时调用 `super()` 或既有前后钩子。
- **基类保持稳定。** 新增行为优先落到新子类/新实现；确需动基类，只加**默认等价旧行为**的扩展点，并把「为什么不能在新类里做」写进 design Decisions。
- **继承层次要浅、要显式。** 优先组合 + 一层子类；不要多层多重继承。子类依赖的基类方法/字段写进 design 或注释，便于后续迁移。
- **契约不变，内部可换。** 回滚/替换实现时调用方不应无感破裂；共享状态、配置优先级、默认值都要过回归测试。
- **开关有生命周期。** 默认关闭的兼容开关写明 owner、清理条件与删除旧路径的 change；功能稳定后另开清理，不把兼容分支永久留着。

### 2.4 增量切片顺序（默认模板）

1. **锁旧行为**：给将被复用/修改的路径补 characterization/golden 测试；产品代码不变，确认测试能捕获旧行为。
2. **开扩展点**：加可选参数、hook、strategy、注册项；默认关闭/no-op；旧路径结果与之前完全一致，回归测试通过。
3. **加新实现**：写新子类/新实现/包装器 + 单测；先不接到主流程，或保持默认不选用。
4. **接线/启用**：把新实现接到入口（配置/flag 默认旧行为）；测开关关闭 = 旧行为、开启 = 新行为。
5. **集成与清理**：端到端/集成测试、清理；文档已随各组落地。若删除旧路径，另起一个明确的清理 change，确认迁移完成后再删。

没有旧行为或旧抽象可继承（绿地模块）时，跳过 1–2，直接从契约测试 + 新实现开始；不要为了模板形式加 hook。

切片判据：**一个切片能被单独 revert，且 revert 后仓库仍绿**。切片内只做一件事；重构准备与行为变更分开；测试和文档随所属切片一起落地，不要最后补。`check_increment.py` 默认只给 warning（`--strict` 才失败）：单次 diff 过大、删除文件或大面积删行时，先想「能不能拆成扩展点或前置重构」。

## 3. OpenSpec artifact 质量门槛

### 3.1 文档布局与 delta 语义

```text
openspec/
├── specs/<capability>/spec.md                  # 当前行为的唯一真源
└── changes/<change-id>/
    ├── .openspec.yaml
    ├── proposal.md
    ├── design.md                               # 触旧行为/纯重构必须；纯 ADDED 建议
    ├── tasks.md
    └── specs/<capability>/spec.md              # 只写变化（delta）
```

| Delta | 用法 | 在「继承」里的含义 |
|---|---|---|
| `## ADDED Requirements` | 新增行为/能力 | 对旧契约的扩展，优先用这个 |
| `## MODIFIED Requirements` | 改变既有 behavior | 必须整块复制旧 requirement 再改；先确认兼容与迁移 |
| `## REMOVED Requirements` | 删除行为 | 破坏性变更；写 Reason/Migration，单独确认 |
| `## RENAMED Requirements` | 仅改名 | 不改变行为；用 FROM/TO 写清 |

- 新能力 delta 首段写 `## Purpose`；已有能力不要重复加 Purpose。
- 能力路径必须与 `openspec/specs/` 中现有路径一致；不确定先 `openspec list --specs`，不要制造近义重复能力。
- 每条 requirement 只写一个可观察行为，避免超过 500 字符；细节放 scenarios。
- 每个 scenario 用 `#### Scenario:` + `WHEN/GIVEN` + `THEN`，可验证、覆盖边界与失败路径。
- `skip_specs: true` 只用于确实无行为变化的纯重构/工具/文档；不要为了绕过校验而写。

### 3.2 各产物检查表

| 产物 | 要求 | 不合格例子 |
|---|---|---|
| goal | 一句话、可观察、含旧行为约束 | 「优化一下」「支持扩展」「重构模块」 |
| proposal | Why/目标、What Changes、Capabilities 精确路径、Impact、非目标 | 只有「加个功能」；把实现细节写满 |
| delta specs | ADDED/MODIFIED/REMOVED、requirement + scenario、WHEN/THEN | 只有一句「支持 X」；场景没有触发/结果；写内部类名 |
| design | 触旧行为/纯重构必须有；纯 ADDED 可省略但建议。写扩展点/继承或组合决策、旧契约保持、兼容/迁移、回滚、风险 | 只复述 proposal；没有说旧路径怎么办；没有回滚 |
| tasks | 可勾选、按增量排序、每步有验证方式、测试随组走 | 「1.1 实现功能」「最后统一补测试」「只写任务不写验收」 |
| `.openspec.yaml` | schema、created、goal；需要时 `skip_specs` | goal 缺失；`skip_specs` 与 specs 冲突 |

### 3.3 门禁脚本

```bash
python3 <skills>/openspec-feature-dev/scripts/check_change.py \
  --change "$CHANGE" --stage plan|apply|verify|archive

# 质量项也当失败（CI/交付门槛）；强制 design；外部 root/store
python3 <skills>/openspec-feature-dev/scripts/check_change.py \
  --change "$CHANGE" --stage verify --strict --require-design
python3 <skills>/openspec-feature-dev/scripts/check_change.py \
  --change "$CHANGE" --stage plan --openspec-root <path>
```

| stage | 硬门禁 | 质量提示（默认 warning） |
|---|---|---|
| `plan` | change 存在；goal 明确；proposal/tasks 存在；delta specs（或 `skip_specs`）；需要时 design 存在；无模板占位；新能力有 Purpose；场景结构基本完整 | design 是否写扩展/兼容/回滚/风险；任务是否写验证方式；goal 是否落到元数据；未触发时缺 design |
| `apply` | 同 plan | 同 plan，并列出下一批未完成任务 |
| `verify` / `archive` | 同 plan，且**所有任务已勾选**、无 TODO/TBD 等残留 | 同 plan |

- 默认是**结构门禁 + 建议**；`--strict` 把质量 warning 升级为失败；`--require-design` 让纯 ADDED 也必须写 design。
- 脚本默认会调用 `openspec validate <change> --strict`（CLI 缺失或外部 root 时降级为提示，且这些环境提示不会被 `--strict` 升级；`--no-openspec` 关闭）；OpenSpec 校验仍是权威，两者都过才算过关。
- 自定义 schema 会给出提示；artifact 检查仍按 proposal/tasks 组织，结构以 `openspec validate` 为准；store/外部根的变更用 `--openspec-root <path>`。

## 4. 命令与产物速查

```bash
# 现状
openspec list --specs
openspec list
openspec show "<capability>" --type spec --json --no-scenarios

# 初始化（仅当没有 openspec/）
openspec init --tools none

# 建 change（change id 用动词开头 kebab-case）
CHANGE=add-export-csv
openspec new change "$CHANGE" --goal "<一句话可验证目标>" --description "<为什么/范围>"

# 取模板指引 + 看进度
openspec instructions proposal --change "$CHANGE"
openspec instructions specs --change "$CHANGE"
openspec instructions design --change "$CHANGE"
openspec instructions tasks --change "$CHANGE"
openspec status --change "$CHANGE"

# 动代码前（质量项更严时加 --strict）
openspec validate "$CHANGE" --strict
python3 <skills>/openspec-feature-dev/scripts/check_change.py --change "$CHANGE" --stage plan

# 实现中
openspec instructions apply --change "$CHANGE"
python3 <skills>/openspec-feature-dev/scripts/check_change.py --change "$CHANGE" --stage apply
python3 <skills>/openspec-feature-dev/scripts/check_increment.py --base HEAD
# 提交前/CI：加 --strict（默认只给 warning）

# 收尾
openspec validate "$CHANGE" --strict
python3 <skills>/openspec-feature-dev/scripts/check_change.py --change "$CHANGE" --stage verify
openspec archive "$CHANGE" --yes
openspec validate --all

# 外部 root / store / 自定义 schema
python3 <skills>/openspec-feature-dev/scripts/check_change.py \
  --change "$CHANGE" --stage plan --openspec-root <path>

# 脚本自测
python3 <skills>/openspec-feature-dev/scripts/selftest.py
```

- 归档后 change 不在 `changes/` 下；需要看历史去 `openspec/changes/archive/`。
- 并行多个 change 时，所有命令都显式带 `--change <id>`，不要靠交互式选择。
- `check_increment.py` 默认排除 `openspec/` 规划文件；要统计它们加 `--include-planning`，自定义排除用 `--exclude '<glob>'`。
- 旧版 CLI 没有某个子命令：先 `openspec --help` / `openspec <子命令> --help` 找等价命令；仍然以同一套 `openspec/changes/<id>/` 产物为准，不要因为 CLI 旧就退回无规格开发。

## 5. 常见踩坑

| 现象 | 原因与处理 |
|---|---|
| 一上手就改代码，最后补文档 | 违反顺序。先停下，补 change/proposal/design/tasks/specs 并让用户确认，再继续 |
| goal 写得很宽，验收全靠感觉 | 用 §1.3 的句式重写；补 In/Out scope 与场景；没有可观察结果不准实现 |
| 一个 change 里塞了新功能 + 重构 + 改格式 | 拆 change；重构准备单独做并先跑旧测试；不要混 diff |
| 为了新功能直接改共享基类 | 优先新增子类/hook/可选参数；确需改基类就按继承纪律加默认 no-op 的扩展点并补回归 |
| 新实现复制了旧实现一大段 | 用继承/组合/抽取共用；只保留差异部分；design 记录选择理由 |
| 整文件重写被认为更快 | `check_increment.py` 默认提示、`--strict` 拦截；用 adapter/wrapper 逐步替换，或先做独立重构 change |
| 规划文件写得很长，增量守卫报「too large」 | 默认已排除 `openspec/`；只有显式 `--include-planning` 才统计规划文件 |
| design 被门禁关键词误报，或为了过审堆关键词 | 默认只是 warning，`--strict` 才升级；写真实决策即可。纯 ADDED 小功能可省略 design；需要强制时用 `--require-design` |
| 删文件/大重写是合法迁移，却被提示 | 拆成独立的 `refactor:` change，或确认后加 `--allow-delete`；不要全局关掉 `--strict` |
| 仓库没有测试框架 | 先写最小可重复断言/数值基线/smoke 脚本并纳入任务验证；参考 `testing-layers`，ML 复现可结合 `project-reproduction` |
| 使用 OpenSpec store / 自定义 schema | 传 `--openspec-root <path>`；自定义 schema 只做提示，结构以 `openspec validate` 为准 |
| 任务先勾完再测试 | 违规；先跑验证，失败就取消勾选/回退增量；勾选必须有证据 |
| 只有新路径测试，旧路径静默变坏 | 默认行为和开关关闭路径必须回归；表征测试先行 |
| 新功能默认开启导致旧行为变化 | 新行为默认关闭或显式迁移；proposal 标 **BREAKING** 并单独确认 |
| 任务太大，一个增量做不完 | 拆成「锁旧行为 → 扩展点 → 新实现 → 接线 → 集成」；每条写验证 |
| 需求中途变化，代码和 spec 对不上 | 先改 proposal/specs/design/tasks 并重新 validate/check；意图变了就新建 change |
| 所有测试最后一起跑，失败定位困难 | 每个增量跑目标测试 + 相关回归；测试随任务组落地 |
| 归档后才发现规格没合并 | 归档前 `openspec validate --strict` 并检查 delta；归档后看 `openspec/specs/` 是否更新 |
| 使用旧版 OpenSpec 没有 `new change`/`--goal` | 用 `openspec --help` 找等价命令；手工建 change 目录并保留 goal 与所需 artifacts；仍用 `check_change.py` 把关 |

## 6. 项目约定（用 `<占位符>` 填；通用流程在 §0–§5）

| 项 | 填什么 |
|---|---|
| OpenSpec 根 | `<openspec-root>`（通常 `openspec/`；如有 store/外部根/自定义 schema，写清路径、id 与命令） |
| 能力组织 | `<capability-layout>`（如按子系统分目录；哪些能力已有） |
| 既有抽象/扩展点 | `<base-classes>` / `<interfaces>` / `<hooks>` / `<registry>`（新功能优先扩哪里） |
| 基线测试 | `<baseline-cmd>`（接手前必跑；无测试框架时写最小 smoke/断言脚本） |
| 增量回归 | `<unit-cmd>` / `<integration-cmd>`（每个增量跑哪条） |
| 默认开关 | `<feature-flag-convention>`（如何默认关闭、如何启用） |
| 分支/提交 | `<base-branch>` / `<worktree-policy>` / `<commit-policy>`（是否用 feature branch/worktree、是否每增量提交、是否归档后 push） |
| 归档策略 | `<archive-policy>`（立即归档 / 评审后再归档 / 保留 active change） |

填完删掉本模板说明；只写项目事实（入口、命令、路径、约定），不要把通用规则改成项目特例。

## 7. 交付回复格式

最终回复不要只说「已完成」。按固定顺序写：

1. **目标与范围**：一句话目标 + 本次做了什么/没做什么；
2. **增量与验证**：按顺序列每个增量（改动点 + 验证命令/结果）；
3. **继承/扩展**：复用的旧抽象、新增扩展点、旧默认行为如何保持（或为何必须改变）；
4. **未验证/风险**：诚实列出未跑的验证与已知限制；
5. **OpenSpec 与回滚**：change 路径 / 归档路径，回滚方式是关哪个开关或 revert 哪个增量。
