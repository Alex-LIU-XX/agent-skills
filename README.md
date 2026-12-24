# Agent Skills

本目录是**给 AI coding agent 用的技能集合**，每个子目录是一个独立、可复用的 skill：
一个 `SKILL.md`（说明 + 流程 + 踩坑），加可选的配套脚本。

独立 git 仓库（不随任何上游项目分发），便于跨项目复用与单独演进。

---

## 1. Skill 清单

| Skill | 目录 | 解决什么问题 | 触发场景 | 附带脚本 |
|---|---|---|---|---|
| **git-commit** | [`git-commit/`](git-commit/) | 原子提交、大文件/数据集拦截、提交信息规范、误提交恢复 | "提交代码"、"整理后提交"、"拆提交"、"清理仓库" | `check_staged.sh`（暂存区守卫，可装 pre-commit hook） |
| **git-upstream-sync** | [`git-upstream-sync/`](git-upstream-sync/) | 维护 fork 的补丁治理：M/A 判据、补丁登记表、标记区块、merge 同步与冲突处理、M→A 瘦身 | "同步上游"、"拉上游最新"、"上游冲突"、"维护 fork"、"补丁登记"、"上游改了怎么办"、"rebase 到最新" | `list_unregistered_patches.sh`（漏登记检查） |
| **git-worktree** | [`git-worktree/`](git-worktree/) | 用工作树并行开发：主工作区留在集成分支、一分支一树、每树独立环境、缓存放大盘 | "开个 worktree"、"并行开发两个分支"、"新分支隔离环境"、"工作树"、"切分支不影响当前改动" | `new_worktree.sh`（建树 + 可选装环境） |
| **univpn-git-push** | [`univpn-git-push/`](univpn-git-push/) | 容器没有 TUN/CAP_NET_ADMIN 时，用用户命名空间 + slirp4netns 在容器内拉起 UniVPN，覆盖失效的 SSH ProxyCommand 后执行 git clone / fetch / pull / push 等内网 Git 操作；含权限判定、DNS 恢复、残留进程清理、600 权限凭据文件加载、大仓库 clone 与分支选择，以及 push 被拒后的 fetch/rebase | "git clone 内网 GitLab 失败"、"git pull/push 内网 GitLab 失败"、"VPN 连不上"、"UniVPN 报 Failed to enable network extension"、"没有 /dev/net/tun"、"连 VPN 后还是 Connection refused / 域名解析不了"、"push 被拒绝" | `push_via_vpn_ns.sh`（命名空间内连 VPN + 执行 git clone/fetch/pull/push 等命令；支持 `--workdir`、`--vpn-pass-file`） |
| **repo-layout** | [`repo-layout/`](repo-layout/) | 按文件角色分类归位（tools/scripts/configs/docs/results/logs），把杂乱目录整理成标准结构；skills 同目录治理（agent-skills 所在父目录只允许文件夹，散落文件必须归入归属项目） | "整理代码"、"整理仓库"、"规范目录"、"代码管理"、"目录乱"、"整理工作区"、"agent-skills 同目录有散落文件"、"workspace 根有散落文件" | `check_skills_siblings.sh`（skills 同目录散落文件审计） |
| **codebase-onboarding** | [`codebase-onboarding/`](codebase-onboarding/) | 新项目代码库人类阅读版导览：生成单文件 `docs/codebase-overview.md`，按“为什么 → 是什么 → 怎么跑 → 怎么工作 → 怎么改 → 怎么读”组织，配有阅读路线与风险说明 | "刚进新项目"、"读懂代码库"、"梳理项目结构"、"了解项目架构"、"代码库导览"、"新人上手" | `templates/codebase-overview.md`（12 节人类阅读版模板）、`scripts/check_codebase_doc.py`（结构/元信息/相对链接校验） |
| **model-architecture-analysis** | [`model-architecture-analysis/`](model-architecture-analysis/) | 从源码还原模型结构与逐段 forward/推理链路：定位模型入口与配置、盘点组件和权重归属、追张量形状与数据契约、区分训练前向与推理/解码分支，输出带生成日期的 12 节架构分析文档 `docs/model-architecture-<YYYY-MM-DD>.md` | "分析模型结构"、"这个模型怎么 forward"、"模型架构是怎样的"、"梳理前向推理流程"、"画模型结构图"、"看懂模型代码"、"推理链路怎么走" | `templates/model-architecture.md`（12 节模板）、`scripts/scan_model_structure.py`（候选模型类/构造接线/forward 调用静态扫描）、`scripts/check_model_architecture_doc.py`（结构/引用/链接校验） |
| **report-spec** | [`report-spec/`](report-spec/) | 仓库 `docs/` 下报告与文档的统一归档规范（通用桶 + `projects/<模型>/<仿真/真机/原理>`、命名/日期、front matter、必备章节、索引维护、自检清单与链接校验） | "写报告"、"整理文档"、"归档报告"、"按模型整理"、"仿真/真机文档"、"补复现报告"、"测试报告"、"优化报告"、"冒烟报告"、"知识笔记" | `templates/report-template.md`（可复制模板）、`check_docs.py`（目录/索引/链接校验） |
| **research-survey** | [`research-survey/`](research-survey/) | 可复现导向的论文调研：近 1–2 年顶会/大厂检索、官方代码硬门槛、逐篇精读、领域发展时间脉络（阶段/里程碑/转折/证据链接）、固定模板报告与链接核验 | "调研这个方向"、"找论文"、"写文献综述"、"找有代码的论文"、"生成调研报告"、"梳理这个领域的发展时间脉络/时间线" | `search_arxiv.py`（arXiv 候选）、`verify_links.py`（外链/GitHub 元数据）、`validate_survey.py`（报告硬门槛）；`templates/survey-report.md` |
| **paper-reading** | [`paper-reading/`](paper-reading/) | 单篇论文通俗精读与学习导览：30 秒速览 + 问题/方法/模型结构/公式图表/结果证据/术语/边界/延伸，关键图表直接嵌原图，关键结论带原文定位，通俗不失真，输出可留存中文阅读笔记 | "读这篇论文"、"这篇论文讲了什么"、"帮我读懂这篇"、"通俗讲讲这篇 paper"、"精读这篇 PDF"、"看看这篇 arXiv" | `fetch_arxiv_paper.py`（抓 arXiv 元数据/PDF/HTML）、`extract_figures.py`（提取并检查可嵌入图片）、`validate_note.py`（笔记结构与图片校验）；`templates/paper-note.md`（9 节模板） |
| **paper-qa** | [`paper-qa/`](paper-qa/) | 论文/解读报告的定向追问答疑：只回答被问到的术语、句子、公式、图表、结果或设计动机，默认 1 句结论 + 最多 2 句补充；没懂就换例子/换表示继续追问，不重讲整篇 | "这里什么意思"、"这段没看懂"、"这个公式怎么看"、"作者为什么这么做"、"这张图怎么看"、"再讲一遍"、"换个说法"、"还是不懂" | 无（纯对话，按需转 paper-reading） |
| **research-innovation-mining** | [`research-innovation-mining/`](research-innovation-mining/) | 先自主检索领域/近邻工作、产出 G1–G5 缺口简报，再从多个项目代码库提炼可复用机制，按 NeurIPS/ICLR 等顶会审稿标准生成创新点提案：机制账本、A+B 拼盘痕迹诊断与改造、近邻工作/新颖性审计、审稿人反方预演、最小可行实验与论文包装 | "找创新点"、"这几个项目怎么组合成一篇论文"、"学术裁缝"、"从代码里挖 idea"、"这个 idea 够不够顶会"、"审稿人会怎么骂"、"把 A 和 B 结合发论文" | `scripts/scan_research_assets.py`（多仓库资产盘点）、`scripts/validate_proposals.py`（提案结构与裁缝评分校验）；`templates/innovation-proposals.md`、`references/reviewer-rubric.md`、`references/innovation-patterns.md` |
| **research-ppt-builder** | [`research-ppt-builder/`](research-ppt-builder/) | 把论文/创新点/实验材料做成中文科研汇报 PPT：按“背景→动机→创新点→方法→实验设计”搭建叙事，保留适度多的解释文字、模型结构图、证据状态与讲稿；校验 outline、渲染自检并交付可编辑 PPTX | "做PPT"、"做汇报PPT"、"科研汇报PPT"、"组会PPT"、"答辩PPT"、"把这个创新点做成PPT"、"中文PPT"、"科研PPT"、"帮我重做PPT" | `scripts/check_deck_outline.py`（outline 章节/字段/中文/实验设计校验）；`templates/research-deck-outline.md`、`references/research-deck-playbook.md` |
| **dataset-integration** | [`dataset-integration/`](dataset-integration/) | 把自有机器人数据集接入训练框架、落成新 benchmark（modality/数据配置/训练 yaml/评测桥模板） | "接入新数据集"、"加个 benchmark"、"用我自己的数据训练"、"写 model2bench interface" | `templates/`（5 个可复制模板） |
| **dataset-analysis** | [`dataset-analysis/`](dataset-analysis/) | 数据集体检与出报告：对象存储幂等取数、目录名收敛、结构与分布分析、合并一致性、同骨架 Markdown 报告 | "分析数据集"、"数据体检"、"这个包能不能用"、"数据质量"、"出数据报告"、"合并两个包" | `dataset_sanity.py`（结构门禁） |
| **norm-stats-audit** | [`norm-stats-audit/`](norm-stats-audit/) | 归一化统计量审计：跨度比 r、分辨率/loss 权重/越界/反变换放大、模型空间重算与验收 | "归一化统计量对不对"、"norm stats"、"动作幅度不对"、"换统计量"、"静默变差" | `audit_norm_stats.py`（逐维审计） |
| **submit-training** | [`submit-training/`](submit-training/) | 跨云训练任务统一提交（预热/自检/监控/训后补救） | "提交训练任务"、"跑一版训练"、"上 GPU 集群训练"、"补评测报告" | `submit_train.sh` 等 5 个脚本 |
| **aliyun-dlc-training** | [`aliyun-dlc-training/`](aliyun-dlc-training/) | 阿里云 PAI-DLC 训练挂载与提交：先强制复验 storage-planning、train-infra 与 SwanLab API 三个门禁；把模型/数据/代码/产物挂载、镜像、资源配额与训练命令写进一份 YAML，展示给使用者确认；确认后按文件哈希锁定并提交 DLC PyTorchJob | "挂到阿里云 DLC 训练"、"上 DLC 训练"、"DLC 挂载训练"、"把模型挂载到阿里云训练"、"提交阿里云训练" | `new_plan.py`（生成）、`validate_plan.py`（三门禁/挂载/哈希校验）、`approve_plan.py`（确认锁定）、`submit_dlc.py`（脱敏干跑/提交）、`check_swanlab_api.py`（API 核对）、`record_train_infra_review.py`（审核证据）；`templates/dlc-training-plan.yaml`；`tests/selftest.py` |
| **ckpt-pull-verify** | [`ckpt-pull-verify/`](ckpt-pull-verify/) | 云端权重拉到本地并验证能加载：云识别、路径推导、选档（无 final 必问人）、sidecar 同档、三校验、注册与探活 | "拉权重"、"下模型"、"云端权重到本地"、"校验 checkpoint"、"权重加载失败"、"部署权重" | `verify_ckpt.sh`（落位与大小校验） |
| **train-infra** | [`train-infra/`](train-infra/) | 训练基础设施审计与补齐：训练 YAML 命名规范、YAML 参数入口与模型权重加载生效校验、bash 启动器、产物/冒烟存储合规（对照 storage-planning 的 `docs/storage.md`）、训练完成固定最终报告（含开环测试/权重位置/数据集/基本参数） | "检查训练代码"、"训练入口"、"YAML 参数加载"、"模型权重加载"、"写训练启动脚本"、"训练配置命名"、"改配置文件名"、"训练产物落盘"、"训练最终报告"、"补齐训练 infra" | `templates/training-final-report-template.md`（固定最终报告模板，含开环测试）；`scripts/check_final_report.sh`（终报结构校验） |
| **train-perf-tuning** | [`train-perf-tuning/`](train-perf-tuning/) | 训练吞吐优化方法论：可信基线、算力/等待分诊、L0–L7 分层归因（含 FlashAttention/CUDA 算子与开源加速方案）、消变量实验、数值把关、优化报告与负结果地图 | "训练太慢"、"GPU 利用率低"、"MFU 上不去"、"优化训练速度"、"步时抖动"、"FlashAttention 没生效"、"算子优化"、"开源加速方案"、"写优化报告" | `steady_throughput.py` / `batch_sweep.sh`；`open-source-accelerators.md`（开源方案速查） |
| **gpu-profiling** | [`gpu-profiling/`](gpu-profiling/) | 性能观测与读数判据：四种利用率、吞吐口径、trace 求和 vs 并集、kernel 名解码、kernel→aten→代码三层归因 | "看 trace"、"kernel 时间花在哪"、"谁在等谁"、"profiler 怎么开"、"占用率低" | `kernel_classify.py` / `trace_span.py` |
| **gpu-status** | [`gpu-status/`](gpu-status/) | 查询 GPU 使用情况（谁在用卡/跑的什么脚本/按用户汇总/空闲卡）并从训练日志估算剩余时间(ETA)，结果按固定 9 段模板输出 | "看显卡"、"查 GPU"、"谁在用卡"、"显卡使用情况"、"谁在训练"、"训练的脚本"、"训练剩余时间"、"显存占用"、"GPU 利用率"、"找空闲卡" | `gpu_status.py` / `estimate_eta.py` / `trainlog.py` |
| **error-triage** | [`error-triage/`](error-triage/) | 多进程服务链路现场排错：变化点定层、五级探针逐级放行、只读取证快照、按 PID 杀、症状树与上报六项 | "报错"、"起不来"、"不响应"、"时延高"、"排错"、"现场排查"、"假故障" | `triage_snapshot.sh`（只读取证） |
| **testing-layers** | [`testing-layers/`](testing-layers/) | 测试分层：五层金字塔（单元/模块 smoke/过拟合/短全链路/完整）、改动→层矩阵、每层判据、门禁、本地 vs 集群 | "改完要跑什么测试"、"测试怎么分层"、"冒烟跑哪层"、"能不能只跑单测"、"PR 门禁" | `suggest_layer.sh`（按改动路径建议层） |
| **batch-eval** | [`batch-eval/`](batch-eval/) | 批量评测：五步流程、模式与口径、分片进度分母陷阱、误差量级与配对判读 | "批量评测"、"跑评测"、"评测报告"、"成功率对比"、"分片评测"、"两个权重对比" | `eval_progress.py` / `paired_compare.py` |
| **comparison-experiment** | [`comparison-experiment/`](comparison-experiment/) | 可复现 A/B 对比：先定估计量与混杂矩阵，再做预热/配对或独立组/随机化测量，用 bootstrap CI 判读速度、精度、显存与训练吞吐，区分「部署对比」与「机制归因」 | "做对比实验"、"A/B 测试"、"两个权重对比"、"AR vs FM"、"哪个更快"、"消融实验"、"公平对比"、"速度对比" | `capture_manifest.py` / `paired_bootstrap.py`；`experiment-charter.md` / `comparison-report.md` |
| **eval-speed-tuning** | [`eval-speed-tuning/`](eval-speed-tuning/) | 评测吞吐定档：固定窗口测稳态 steps/s、扫每卡并发 × 分片 × 策略副本，按显存/CPU 边界收敛出本机最快配置，识别「0 步假数字」 | "评测太慢"、"最快推理配置"、"测评速度优化"、"吞吐还能提升吗"、"扫并发"、"K 调多少" | `measure_throughput.py`（窗口法吞吐扫描） |
| **smoke-artifact-cleanup** | [`smoke-artifact-cleanup/`](smoke-artifact-cleanup/) | 扫描 + 清理冒烟/dry-run/canary 产物，多道安全护栏 + 默认预演 | "检查冒烟残留"、"清理冒烟产物"、"腾点磁盘" | `scan_smoke_artifacts.sh` / `clean_smoke_artifacts.sh` |
| **storage-planning** | [`storage-planning/`](storage-planning/) | 项目存储规范治理：首次使用先问使用者存储规范（主动提醒权重/数据集/资产包/冒烟产物/推理可视化等常见文件夹）并**用脚本渲染模板**落成本地 `docs/storage.md`（唯一真源，skill 内不写具体路径）；再次使用先读文档做结构校验与内容错放告警（如数据集出现在权重目录），有违规先告警并询问是否协助处理；同时统计汇报模型权重与数据集数量（不写死路径、不识别服务器） | "整理存储"、"检查存储结构"、"校验 data 目录规范"、"存储路径怎么放"、"配置存储规范"、"统计模型和数据集" | `init_storage_doc.sh` / `check_storage.sh` / `storage_stats.sh`；`templates/storage.md` |
| **project-reproduction** | [`project-reproduction/`](project-reproduction/) | 项目复现流水线：首次确认存储规范；准备隔离环境、仿真环境、官方数据集/权重；下载前先查已有资产，官方数据集 >200GB 先问子集还是完整；产物默认落 `<root>/smoke/`；冒烟通过后有训练须完整正式训练并确认 loss 收敛、有评测须完整评测一次；完成后输出含可照跑过程、踩坑与结果/产物路径的复现报告 | "复现这个项目"、"帮我复现"、"复现论文"、"配置复现环境"、"复现冒烟"、"训练 loss 收敛"、"完整评测"、"写复现报告" | `scripts/find_existing_assets.py`（下载前查已有权重/数据集）、`scripts/new_smoke_run.py`（创建 smoke run 与运行记录）；`templates/repro-run.md`、`templates/reproduction-report.md`（复现报告模板） |
| **training-status** | [`training-status/`](training-status/) | 临时记录并查询对话中启动的模型训练：按固定模板写 `<训练名>_<时间>.md`（启动时间/执行命令/时长/结束时间/GPU/规划/排队），同步到 docs 子目录与公共目录，训练完成自动清理并保留最近一次摘要 | "启动训练"、"记录这次训练"、"现在在训练什么"、"最近一次训练"、"训练状态"、"还要多久"、"几张卡"、"有没有排队" | `training_status.py`（record/update/finish/show/prune + selftest）；`templates/training-status.md` / `training-board.md` |
| **lark-cli-account-switch** | [`lark-cli-account-switch/`](lark-cli-account-switch/) | 本机 lark-cli 飞书账号切换手册：查当前身份/profile、同租户换人（auth login 设备码）、跨租户换组织（config init --new 重建应用）、退出清理、踩坑与验收清单 | "切换飞书 CLI"、"换一个飞书 CLI"、"换飞书账号"、"切飞书 profile"、"lark-cli 授权失败/没有使用权限" | 无（纯手册） |
| **lark-local-upload** | [`lark-local-upload/`](lark-local-upload/) | 本地文件到飞书的统一上传手册与批量工具：按目的地/产物分流（云空间/知识库原件、在线 docx/sheet/bitable/slides、原生 Markdown、群聊附件），含目标定位、范围筛选、路径保护、批量串行、无前缀标题与重名检测、frontmatter 清理、导入后图片占位修整、覆盖与权限验收 | "上传到飞书"、"传到飞书云盘"、"把 Word/Markdown/Excel/PPT 转成飞书文档"、"上传到知识库"、"把文件发到飞书群"、"批量上传飞书"、"只上传实验报告" | `upload_local_docs.py`（plan/apply 批量预演与执行、默认无前缀标题/重名检测、frontmatter 清理、逐项报告）；`selftest.py`（自测） |
| **lark-terminal-bridge** | [`lark-terminal-bridge/`](lark-terminal-bridge/) | DSH 终端 ↔ 飞书：首次使用自动完成全部安装，AI 回合结束自动发飞书完成通知（会话/耗时/工具数/权限/最后回复）；飞书私聊远程给运行中的 DSH TUI 会话发指令，回复通知继续同一会话；白名单私聊、注入 socket、hook 隔离组、可选随 dsh-tui 自启远程 daemon 与排障 | "启用飞书通知"、"开启飞书远程控制"、"工作完成发飞书"、"飞书通知我"、"终端跑完了发消息"、"用飞书控制终端"、"飞书远程指挥 AI"、"在飞书里继续这个任务" | `bootstrap.py`（首次使用自动安装）、`setup.py`（安装/自检/卸载）、`lark_notify.py`（Stop hook 通知）、`remote_control.py`（事件守护）、`inject_prompt.py`（TUI 注入）、`selftest.py` |
| **aliyun-oss** | [`aliyun-oss/`](aliyun-oss/) | 阿里云 OSS 零依赖检索与传输：列桶/列目录、按名或内容找文件、stat/cat、上传（大文件分片）/下载（幂等+断点续传+整目录）、签名链接、预演式删除；凭证放 `$HOME/.ossenv`（600）、按桶区域自动路由、403 不误判为空 | "在阿里云找…"、"阿里云 OSS"、"oss://"、"上传到阿里云"、"从阿里云下载"、"列出阿里云的桶/文件" | `oss_cloud.py`（纯标准库 CLI） |
| **openspec-feature-dev** | [`openspec-feature-dev/`](openspec-feature-dev/) | 新功能开发固定顺序：先用 OpenSpec change 写清目标/范围/验收场景/增量任务，用户确认后按增量、继承式扩展实现（先锁旧行为、默认行为不变、每步验证可回滚；纯 ADDED 小功能可走精简路径） | "开发新功能"、"加个 feature"、"新增功能"、"增量开发"、"继承式开发"、"先写 spec 再写代码"、"用 OpenSpec 规划" | `templates/design-inheritance.md`（design 附加小节：扩展点/契约/回滚）、`templates/tasks-incremental.md`（增量任务，测试文档随组）；`scripts/check_change.py`（分级门禁：默认 warning，`--strict` 严格，可调 OpenSpec CLI）、`scripts/check_increment.py`（diff 提醒：默认 warning，排除 `openspec/`）、`scripts/selftest.py`（自测） |

> 新增 skill 后**务必更新此表**（第 4 节有检查清单）。
>
> **训练类 skill 推荐使用顺序**：先 [`storage-planning`](storage-planning/) 确定/检查存储规范（`docs/storage.md`）→
> 再 [`train-infra`](train-infra/) 审计并补齐训练 infra（YAML 参数入口与权重加载、bash 启动器、存储合规、最终报告与开环测试）→
> 最后 [`train-perf-tuning`](train-perf-tuning/) 做训练吞吐优化。infra 未对齐前不做加速优化。
>
> 需要上阿里云 DLC 时，在 train-infra 通过后使用 [`aliyun-dlc-training`](aliyun-dlc-training/)：先复验 storage-planning、train-infra 与 SwanLab API 三门禁，生成挂载/提交 YAML 并让使用者确认，确认记录按文件哈希锁定后再提交；infra 未对齐或未确认时不要提交。
>
> **研究类 skill 推荐顺序**：先 [`research-survey`](research-survey/) 摸清领域与近邻工作 → [`paper-reading`](paper-reading/) 精读关键论文（读中/读后细节追问用 [`paper-qa`](paper-qa/)）→ [`research-innovation-mining`](research-innovation-mining/) 自主调研缺口并从代码资产生成创新点、做审稿预演 → [`research-ppt-builder`](research-ppt-builder/) 把创新点/论文/实验材料做成中文科研汇报 PPT。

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
| 长度 | **不限**；以把要求、流程、判据和踩坑说清楚为准，不以行数拆分 skill |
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

- 一个 skill 承担两件不相干的事时，拆成两个目录；篇幅长本身不是拆分理由（长度不限）。
- 废弃 skill：先在清单表标 `(deprecated, 见 <替代>)`，保留一个提交周期后再删目录。
- 本仓库不引入构建/依赖管理；脚本只依赖 POSIX shell 与 `git`，Python 脚本用标准库。
