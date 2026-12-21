---
name: lark-local-upload
description: 将本地文件上传到飞书：保留原件存云空间/知识库、导入为在线文档（docx/sheet/bitable/slides）、创建原生 Markdown 文件，或把文件发到飞书群/私聊。包含范围筛选（目录/用途/作者）、目的地定位、文件类型分流、批量串行、覆盖与权限核对。当用户说「上传到飞书」「传到飞书云盘/云空间」「把本地文件传到飞书」「把 Word/Markdown/Excel/PPT 转成飞书在线文档」「上传到知识库」「把文件发到飞书群」「发文件给某人」「批量上传飞书」「只上传实验报告」「只上传某个目录」「覆盖飞书上的文件」时使用。
---

# lark-local-upload：把本地文件上传到飞书

> **前置条件：** 本机已有可用的 `lark-cli`，并已登录目标账号。先看当前身份 `lark-cli whoami`；换账号/跨租户问题看 [`../lark-cli-account-switch/SKILL.md`](../lark-cli-account-switch/SKILL.md)。
> 下文 `<skills>` 表示本技能集合在宿主仓库里的位置（例如 `agent_skills/`）。
>
> **一句话版本：** 原样存云空间用 `drive +upload`；要在线可编辑用 `drive +import --type ...`；原生 `.md` 用 `markdown +create`；发群/私聊用 `im +messages-send --file`。写前先确认目的地与产物形态，批量同目标串行，写后用 `ok == true` 和返回的链接/token 核对。

## 0. 铁律 / 核心判据

1. **先定「产物形态」，再定「放哪里」。** 用户只说「上传到飞书」时，先问清三件事：保留原文件还是转成在线文档？目标是云空间根目录、某个文件夹还是知识库节点？用本人身份还是应用身份？不要默认把 Word 转在线文档，也不要默认传根目录。
2. **不要用转档冒充原件。** PDF、图片、压缩包、代码文件、数据集等不能转在线文档，按普通文件 `drive +upload`；`drive +import` 只支持文档/表格/幻灯片格式（见 §1.3）。
3. **写前必须确认。** 确认具体本地文件、目标位置、身份；批量先跑 `plan` 展示清单，再执行 `apply`。确认前不传、不建文件夹、不改标题、不覆盖。
4. **身份显式。** 默认 `--as user`（本人云空间）。只有用户明确要自动化/Bot，且应用已具备目标位置权限时，才用 `--as bot`。省略 `--as` 会由 CLI 自动选身份，结果不可控。
5. **路径必须能通过 CLI 的本地文件策略。** `--file` 只接受当前工作目录内的相对路径；脚本会在每个文件所在目录执行并传 `./文件名`。CLI 还会拒绝受保护根目录（系统目录、凭据目录；以 root 运行时整个 root 主目录也在内）：报 `... protected by the built-in denylist`。此时用批量脚本的 `--stage`，或把**用户明确要传的那个文件**复制到独立临时目录后再执行；不要用软链、整目录复制或修改安全目录来绕过。
6. **批量同目标必须串行。** 同一文件夹/根目录/同一个 Base 上并发 `drive +import` 会撞 232140101 / 232140100 / 233523001。串行执行；失败重试前等待几秒，最多 3 次，仍失败就停并报告冲突。
7. **成功判据是退出码 0 且 JSON `ok == true`。** 不要用旧 OpenAPI 的 `code == 0` 判断；成功信封没有顶层 `code`。`--dry-run` 也返回 `ok: true`，不能当成已写入。
8. **覆盖要显式且只覆盖目标。** 只有用户确认「覆盖已有文件」后，才能用 `drive +upload --file-token <existing_token>`；先核对已有 token、标题和目标文件夹。`drive +import` 会新建在线文档，不是覆盖。
9. **默认最小权限。** 不改公开链接/分享范围，不转移 owner，不批量添加协作者；这些是高风险写操作，需要单独确认具体资源与成员。Bot 新建资源时检查返回的 `permission_grant`，`skipped` / `failed` 要如实报告。
10. **按用途圈定范围，再列清单。** 「我生成的文档」不等于「全部新增 Markdown」：实验报告、架构分析、调研、提案、规格（openspec）和本机配置是不同池子。先按目录/用途分组列清单，让用户明确勾选；不要顺手带 spec、本机配置或 scratch 文件。
11. **标题默认不带路径前缀。** 平铺上传时标题就是本地文件名（导入去掉扩展名）；不要为了平铺一律加 `docs__...` 前缀。只有批次内出现同名冲突时才用 `--name-mode path` 或 `--name` 消除歧义。

## 1. 标准流程

### 1.1 先选模式

| 用户要的结果 | 使用命令 | 产物 |
|---|---|---|
| 保留原文件，存到云空间文件夹/根目录 | `lark-cli drive +upload` | 普通文件（附件） |
| 保留原文件，存到知识库节点下 | `lark-cli drive +upload --wiki-token <node_token>` | 知识库下的普通文件 |
| 转成可在线编辑的飞书文档/表格/多维表格/幻灯片 | `lark-cli drive +import --type docx\|sheet\|bitable\|slides` | 新建在线文档 |
| 导入到**已有**多维表格里追加数据 | `lark-cli drive +import --type bitable --target-token <base_token>` | 已有 Base 增加数据，不是替换 |
| 创建飞书原生 Markdown 文件 | `lark-cli markdown +create --file <local.md>` | 云空间原生 `.md` 文件 |
| 作为附件发到飞书群或私聊 | `lark-cli im +messages-send --file <local_file>` | 聊天文件消息 |

- 用户说「上传到飞书」但没有说在线文档还是原件，且文件是 `.docx/.xlsx/.pptx/.md` 时，先确认：「保留原文件，还是转成飞书在线文档？」。
- `.md` 的默认转档目标是 `docx`；只有用户明确要「原生 Markdown 文件」时才走 `markdown +create`（见 §1.6）。

### 1.2 预检与目标定位

```bash
lark-cli whoami                         # 确认 profile 与实际身份
lark-cli drive +inspect --url '<folder_or_doc_url>' --as user
```

- 用户给的是文件夹 URL，先用 `+inspect` 拿到类型与 token；类型不是 `folder` 就不要猜。
- 只给文件夹/知识库标题时先搜索，搜到多个候选就列出来让用户选，不自动挑一个：

```bash
lark-cli drive +search --query '<标题关键词>' --doc-types folder --as user
```

- 用户要新建文件夹时才创建：

```bash
# 在指定父文件夹下创建
lark-cli drive +create-folder --name '<文件夹名>' --folder-token <parent_folder_token> --as user

# 在云空间根目录创建：省略 --folder-token
lark-cli drive +create-folder --name '<文件夹名>' --as user
```

- 用户明确说「传我的空间/云盘根目录」：省略 `--folder-token` 和 `--wiki-token`。**不要传空字符串**，二者互斥。
- 知识库节点用 `--wiki-token <wiki_node_token>`，不是 `space_id`；节点 token 从 `/wiki/<node_token>` 取。若用户要把转换后的在线文档放进知识库，见 §1.7。

### 1.3 原样上传

```bash
cd <file_dir>
lark-cli drive +upload --file ./report.pdf --folder-token <folder_token> --as user
lark-cli drive +upload --file ./report.pdf --wiki-token <wiki_node_token> --as user
lark-cli drive +upload --file ./report.pdf --as user        # 云空间根目录
```

- 上传后默认沿用本地文件名；要改远程文件名用 `--name '<远程文件名>'`。
- 覆盖已有文件：先确认 `file_token`，再执行；`--name` 用**现有文件名**，避免顺手改名：

```bash
lark-cli drive +upload \
  --file ./report.pdf \
  --file-token <existing_file_token> \
  --name '<现有文件名>' \
  --as user --dry-run

# 确认预览无误后去掉 --dry-run
```

- PDF、图片、压缩包、代码、数据集等一律走这里；不要交给 `+import`。
- 上传大于 20MB 的文件时，`+upload` 会自动分片；不需要自己拆。

### 1.4 导入为在线文档

| 本地扩展名 | 可用 `--type` | 大小上限（约） |
|---|---|---|
| `.doc` `.docx` | `docx` | 600MB |
| `.txt` `.md` `.markdown` `.mark` `.html` | `docx` | 20MB |
| `.xlsx` | `sheet` 或 `bitable` | 800MB |
| `.csv` | `sheet`（20MB）或 `bitable`（100MB） | 见左 |
| `.xls` | 仅 `sheet` | 20MB |
| `.base` | 仅 `bitable` | 20MB |
| `.pptx` | `slides` | 500MB |

- `.xlsx` 和 `.csv` 同时支持 `sheet` 与 `bitable`：必须根据用户意图选择，不能默认。说「表格」通常指 `sheet`；说「多维表格 / Base / 台账」指 `bitable`。拿不准就问。
- `.base` 只能 `bitable`，`.xls` 只能 `sheet`，`.pptx` 只能 `slides`；扩展名与类型不匹配会直接校验失败。
- `--target-token` 只用于 `--type bitable`，表示向已有 Base 追加数据，不是替换原表。用户要「覆盖 Base」时停下确认，不要擅自建新 Base 或清空旧数据。

```bash
cd <file_dir>

# Word -> 飞书 docx
lark-cli drive +import --file ./report.docx --type docx --folder-token <folder_token> --as user

# Markdown -> 飞书 docx（标题默认取 report；要改名用 --name）
lark-cli drive +import --file ./report.md --type docx --name '<文档标题>' --as user

# Excel -> 电子表格 / 多维表格
lark-cli drive +import --file ./data.xlsx --type sheet --folder-token <folder_token> --as user
lark-cli drive +import --file ./crm.xlsx --type bitable --name '<台账名称>' --as user

# PPTX -> 飞书幻灯片
lark-cli drive +import --file ./deck.pptx --type slides --folder-token <folder_token> --as user

# 追加到已有 Base（不是覆盖）
lark-cli drive +import --file ./rows.xlsx --type bitable --target-token <base_token> --as user

# 先看底层请求，不实际写入
lark-cli drive +import --file ./report.docx --type docx --folder-token <folder_token> --as user --dry-run
```

- **未指定 `--name` 时的默认标题**：标题取本地文件名去掉扩展名。执行前按 CLI 约定先提示用户默认标题；如果文件内容里也有同名标题，导入后可能出现视觉重复，先问是否需要改名。
- `--folder-token` 省略表示导入到云空间根目录；不能把它换成 wiki 节点 token 来试错。要进知识库，先导入到 Drive，再按 §1.7 迁移。
- 批量导入同一个目标时必须串行，不能用并行任务或 `xargs -P`。优先用 §1.5 的脚本，它已串行执行。
- 批量平铺到同一文件夹时，标题默认用本地文件名（导入去掉扩展名），不带路径前缀；脚本会拒绝重名批次，只有重名时才用 `--name-mode path` 或 `--name` 区分。
- `.md` 开头的 YAML frontmatter 会被飞书当成正文；导入前加 `--strip-frontmatter`，或按 §1.10 从已导入文档里删掉。
- Markdown 里的本地相对图片不会自动嵌入，导入后会显示「无法导入该图片」占位块；按 §1.10 用 `docs +update` 原地替换。
- 返回 `ready=false` / `timed_out=true` 时不是失败。保存 `ticket`，用返回的 `next_command` 或下面的命令继续查：

```bash
lark-cli drive +task_result --scenario import --ticket <ticket> --as user
```

### 1.5 批量预演与执行（推荐）

单文件或少量文件可以手敲；多文件用脚本，它只依赖 Python 标准库，内部逐项更新进度、串行调用 `lark-cli`，并把结果收敛成一份 JSON 报告。

```bash
# 1) 先预演：只检查类型/大小/目标，不写飞书
python3 <skills>/lark-local-upload/upload_local_docs.py plan \
  --mode import --as user \
  --folder-token <folder_token> \
  --spreadsheet-as sheet \
  ./docs/report.docx ./docs/data.xlsx

# 2) 用户确认后执行（参数与 plan 相同，只把子命令换掉）
python3 <skills>/lark-local-upload/upload_local_docs.py apply \
  --mode import --as user \
  --folder-token <folder_token> \
  --spreadsheet-as sheet \
  ./docs/report.docx ./docs/data.xlsx

# 只选一个目录并平铺：默认标题=文件名去扩展名，不带路径前缀
python3 <skills>/lark-local-upload/upload_local_docs.py plan \
  --mode import --as user \
  --folder-token <folder_token> --strip-frontmatter \
  ./<reports_dir>/*.md
```

> 默认标题不带目录前缀，脚本会检查同批重名并拒绝；确实重名时才用 `--name-mode path`（以 `--name-root` 为基准生成 `目录__文件名`）或逐个 `--name`。先用 `plan` 确认清单，再 `apply`。
>
> 若 `lark-cli` 报 `protected by the built-in denylist`（例如以 root 在主目录下工作时），在 `plan` / `apply` 里加 `--stage` 重新执行；脚本会按文件逐个暂存，并在结束后清理。

参数与行为：

| 参数 | 说明 |
|---|---|
| `plan` / `apply` | `plan` 永不写飞书；`apply` 才执行上传/导入 |
| `--mode raw` | 走 `drive +upload`，保留原文件 |
| `--mode import` | 走 `drive +import`，按扩展名转在线文档 |
| `--as user` / `--as bot` | 必填，显式指定身份 |
| `--folder-token <token>` | 目标文件夹；省略且不传 `--wiki-token` 时是根目录 |
| `--wiki-token <node_token>` | 仅 `raw` 模式可用；`import` 直接拒绝，防止拿 wiki token 当 folder token |
| `--spreadsheet-as sheet\|bitable` | `.xlsx` / `.csv` 的目标类型；批次里遇到这两类文件但没给此参数会预检失败 |
| `--name '<名称>'` | 只在单个文件时可用；远程文件名/导入标题 |
| `--name-mode default\|path` | 默认 `default`：无前缀本地文件名；仅重名时用 `path`：按相对 `--name-root` 的路径生成 `目录__文件名` |
| `--name-root <dir>` | `--name-mode path` 的基准目录，默认当前目录；文件必须在其下 |
| `--strip-frontmatter` | import 模式：上传前去掉 `.md/.markdown/.mark` 开头的 YAML frontmatter，避免它变成正文标题 |
| `--stage` | 把待传文件逐个复制到系统临时目录后再交给 CLI；用于避开受保护目录的本地路径限制 |
| `--report <path>` | 把完整 JSON 报告写到该文件；stdout 仍只输出 JSON |

- `apply` 会重新校验文件是否存在、大小是否变化；单个失败不会悄悄吞掉，结果里逐项列出。
- 退出码：`0` 全部成功；`1` 参数/预检错误；`2` 至少一项失败；`3` 没有失败但还有待异步完成的导入（看 `ticket`）。
- 同一批 `.xlsx` / `.csv` 若既有要 `sheet` 又有要 `bitable`，拆成两批，分别给 `--spreadsheet-as`。
- `--stage` 复制的是用户指定的具体文件，不复制目录、不跟随软链；临时目录会在结束后清理。大文件会额外占用一份临时空间；没有路径保护问题时不必加。

### 1.6 创建原生 Markdown 文件

仅当用户明确要「飞书里的 `.md` 文件」而不是在线文档时使用：

```bash
cd <file_dir>
lark-cli markdown +create --file ./README.md --folder-token <folder_token> --as user
lark-cli markdown +create --file ./README.md --wiki-token <wiki_node_token> --as user
```

- 本地文件名必须带 `.md` 后缀；`--name` 若提供也必须带 `.md`。
- 这不是 §1.4 的 Markdown 转 docx；用户只说「上传 Markdown」且没有强调原生 `.md` 时，先确认要哪一种。
- 该模式不在批量脚本里；多文件时手动串行，并同样遵守路径保护与写前确认。

### 1.7 把转换后的在线文档放进知识库

`drive +import` 不直接接受 wiki 目标。需要「在知识库里变成在线文档」时，按两步来：

```bash
# 1) 先导入到一个可用的 Drive 文件夹，拿到新的 docx/sheet/... token
lark-cli drive +import --file ./report.docx --type docx --folder-token <staging_folder_token> --as user

# 2) 读目标知识库节点，拿到 space_id 与父节点 token
lark-cli wiki +node-get --node-token <target_wiki_node_token> --as user

# 3) 迁入知识库（先用 --dry-run 预览）
lark-cli wiki +move \
  --obj-type docx --obj-token <new_doc_token> \
  --target-space-id <space_id> --target-parent-token <parent_node_token> \
  --as user --dry-run

# 4) 去掉 --dry-run 执行；返回 task_id 时按 next_command 查询
```

- 目标知识库空间必须明确；不要拿知识库 URL 里的 node token 直接当 `--folder-token`。
- `wiki +move` 会改变文档归属与权限继承，执行前再次确认源文档、目标空间与父节点。
- 知识库根目录可省略 `--target-parent-token`；`--target-space-id` 仍是必需的。

### 1.8 发到飞书群或私聊

先确认收件人，再发送：

```bash
# 按群名定位 group chat
lark-cli im +chat-search --query '<群名关键词>' --as user

cd <file_dir>
lark-cli im +messages-send \
  --chat-id <oc_chat_id> \
  --file ./report.pdf \
  --as user \
  --idempotency-key '<本次发送的唯一键>'
```

- 私聊改用 `--user-id <ou_open_id>`；需要先按姓名/邮箱解析 open_id，不要猜。`--chat-id` 与 `--user-id` 互斥。
- `im +messages-send` 省略 `--as` 时默认是 `bot`；这里显式写 `--as user`。用 `--as bot` 时，机器人必须已在群里或已与对方建立会话。
- 只能带一个媒体文件；多个文件就分多次发送，并把每个文件的名称/大小/接收人列清楚。
- `--idempotency-key` 最长 50 字符，同一键 1 小时内只发送一次；重试前复用它，避免重复发消息。
- 发消息前的上传同样受路径保护；文件在受保护目录时先按 §0.5 暂存。

### 1.9 写后验收

- 每个写操作先看进程退出码，再看 JSON `ok == true`；批量看报告里的 `summary` 和逐项 `url` / `token`。
- `drive +upload` 的结果应有文件 token / 链接；需要二次确认时：

```bash
lark-cli drive +inspect --url '<返回的飞书链接>' --as user
```

- 导入任务若只返回 `ticket` 或 `ready=false`，必须继续轮询到终态，不能把「已提交」当成「已生成文档」。
- `--as bot` 时核对 `permission_grant`：`granted` 表示当前 CLI 用户已拿到该资源的管理权限；`skipped` / `failed` 要在回复里明确说明，别宣称用户已可编辑。
- 最终回复至少给出：上传/导入成功的文件清单、飞书链接或 token、目标位置、未完成项或失败原因。不要只回一句「上传成功」。

### 1.10 导入后的两类常见修整

飞书导入 Markdown 有两个固定现象，批量后要单独检查：

1. **YAML frontmatter 变成正文标题**：优先在导入前加 `--strip-frontmatter`。如果已经导入，先取带 block ID 的内容：

   ```bash
   lark-cli docs +fetch --doc <doc_token> --detail with-ids --scope full --as user
   ```

   找到文档开头的 `<hr id="..."/>` 和紧随其后的 `<h2 id="...">`（其中文本含 `title:` / `date:`），用一次范围删除清掉：

   ```bash
   lark-cli docs +update --doc <doc_token> --command block_delete \
     --start-block-id <hr_block_id> --end-block-id <h2_block_id> --as user
   ```

2. **本地图片变成占位块**：导入结果里会出现 `<img name="default.png" width="1460" .../>` 之类的错误占位图。先把 `docs +fetch --detail with-ids` 拿到每个 `<img>` 的 `block-id`，在图片所在目录（或把图片复制到允许的临时目录）执行原地替换：

   ```bash
   cd <image_dir>
   lark-cli docs +update --doc <doc_token> --command block_replace \
     --block-id <placeholder_img_block_id> \
     --content '<img path="@./figure.png" width="900" caption="图注"/>' \
     --as user
   ```

   替换前用原始 Markdown 的 `![](...)` 顺序核对图片与 block 的对应关系；替换后 fetch 一次，确认结果里不再有 `name="default.png"`。图片保持 cwd 相对路径，受保护目录先按 §0.5 暂存。

## 2. 常见踩坑

| 现象 | 原因与处理 |
|---|---|
| `unsafe file path` | `--file` 传了绝对路径、包含 `..` 越界，或指向 cwd 外。切到文件所在目录传 `./name`；批量脚本会自动处理。不要用软链绕过。 |
| `... protected by the built-in denylist` | 文件在受保护根目录（例如以 root 运行时整个 root 主目录）。按提示把**明确指定的文件**复制到独立临时目录后上传；批量用 `--stage`。不要复制凭据、配置或整个目录。 |
| 上传/导入都成功返回，但按 `code == 0` 判断成失败 | 成功信封没有顶层 `code`。看退出码和 `ok == true`。 |
| `unsupported file extension` / `validation` 说文件类型不匹配 | `.pdf` / 图片 / 压缩包不能 `+import`，改 `+upload`；`.xls` 只能 `sheet`，`.base` 只能 `bitable`，`.pptx` 只能 `slides`。 |
| `.xlsx` 或 `.csv` 导错目标 | 这两者 `sheet` 与 `bitable` 都合法。说「表格」通常要 `sheet`，说「多维表格/Base/台账」要 `bitable`；拿不准先问。批量加 `--spreadsheet-as`。 |
| 报 `232140101` / `232140100` / `233523001` | 同一位置并发导入。改成串行；每个失败项等几秒重试，最多 3 次，仍失败就停并报告冲突。 |
| `drive +import` 生成了新文档，旧文档没变 | `+import` 永远新建，不能覆盖。要覆盖普通文件只能 `+upload --file-token`；要更新在线文档正文属于文档编辑，不要用导入冒充覆盖。 |
| `--target-token` 的结果和预期不同 | 它只配合 `--type bitable`，表示追加数据到已有 Base，不是替换。用错类型或想覆盖时停下确认。 |
| wiki token 传给了 `--folder-token` | 二者不是同一个东西。知识库节点用 `--wiki-token`；转换后的在线文档先导入 Drive，再按 §1.7 用 `wiki +move` 迁入。 |
| 传了 `--folder-token ""` / `--wiki-token ""` | CLI 会把空字符串当参数错误。目标是根目录时直接省略两个参数。 |
| Bot 上传成功但本人看不到/改不了 | Bot 只能访问自己的资源；检查 `permission_grant`，或改用 `--as user`。必要时让用户先登录，再按返回提示补权限；不要擅自转移 owner。 |
| 发群消息变成了机器人发的 | `im +messages-send` 没显式 `--as`，默认身份是 bot。重发前确认；如已发错，先告知用户，别静默重发。 |
| 文件在群里显示为链接而不是附件 | 用了 `drive +upload` 拿到的云空间链接再发文本。要发附件应直接 `im +messages-send --file <本地文件>`。 |
| `--name` 让导入标题带上了扩展名或重复 | 导入标题默认取本地文件名去扩展名。显式给 `--name` 时不要带扩展名（除非用户确实要）；先预览标题，避免正文同名导致视觉重复。 |
| 导入超过对应大小上限 | `.xlsx` 800MB、`.pptx` 500MB、`.docx` 600MB；`.txt/.md/.html` 20MB、`.csv` 作为 sheet 20MB / bitable 100MB、`.base` 20MB、`.xls` 20MB。超限先拆文件或改原样上传。 |
| `drive +task_result` 查不到结果 | 导入票据是 `--scenario import --ticket <ticket>`，不是 `--task-id`；超时后按 `next_command` 查。 |
| 想加协作者/改公开范围时被拒绝 | 这些是高风险写操作。先只读查询设置，向用户确认具体资源、成员、权限档位；不要默认公开链接或批量加人。 |
| 把「我生成的文档」自动当成全部新增 Markdown | 先把候选按用途分组（reports / architecture / survey / innovation / specs / local），让用户勾选；不要默认带上 openspec spec、本机配置或 scratch。 |
| 平铺标题想保持干净但又怕重名 | 默认就是无前缀文件名；脚本会先校验同批重名。只有真的重名时才加 `--name-mode path --name-root <dir>` 或 `--name`。不要默认加 `docs__` 前缀。 |
| 导入后正文开头出现 `title: ... date: ...` | 是 YAML frontmatter。下次导入加 `--strip-frontmatter`；已导入的按 §1.10 删掉顶部 block。 |
| 导入后图片显示「无法导入该图片」 | 飞书对本地 Markdown 图片生成占位块。按 §1.10 用真实图片 `block_replace` 替换，不能直接当成成功。 |

## 3. 本机/项目约定（可选，按需填写）

> 如果宿主仓库对飞书目标有固定约定（默认文件夹 token、默认身份、文件命名），才在下面补充；没有就保持空白。填完删掉模板说明。

| 项目 | 约定 |
|---|---|
| 默认目标 | `<默认文件夹 token 或留空表示根目录>` |
| 默认身份 | `<user 或 bot>` |
| 命名规则 | `<例如：不改文件名；导入标题不带扩展名>` |
