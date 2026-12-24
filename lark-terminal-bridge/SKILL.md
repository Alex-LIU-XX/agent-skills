---
name: lark-terminal-bridge
description: "把 DSH 终端里的 AI 会话与飞书打通：回合结束自动发飞书完成通知；可用飞书私聊远程给运行中的 DSH 会话发指令，回复完成通知可继续同一会话；首次使用会自动完成全部安装。当用户说「启用飞书通知」「开启飞书远程控制」「工作完成发飞书」「飞书通知我」「终端跑完了发消息」「用飞书控制终端」「飞书远程指挥 AI」「在飞书里继续这个任务」时使用。"
---

# lark-terminal-bridge：DSH 终端 ↔ 飞书

> 让人离开终端也能收到「AI 干完了」的飞书消息；更进一步，在飞书里回一句话，就能让原来那个 DSH 会话继续干活。

## 首次使用：自动安装（先做）

只要本 skill 第一次被调用，或用户第一次要求飞书通知/远程控制，**不要先让用户敲 setup**，先运行：

```bash
python3 <skills>/lark-terminal-bridge/scripts/bootstrap.py
```

它会自动完成全部安装：检测 profile/config/hooks，缺什么就调用 `setup.py` 补齐；首次安装默认开启 Stop hook、`SessionStart` 远程自启、`min_seconds=0`（每个回合都通知）；并启动/确保远程 daemon。已安装则只检查/ensure，不覆盖已有配置。只有 lark-cli 未登录/缺权限时，才让用户处理登录。

首次安装/补齐 profile 后，要告诉用户：**重启 dsh-tui 让新 hook 生效**；当前 daemon 已启动。需要固定远程默认目标可加 `--workspace <当前工作区>`。

## 0. 铁律（先读）

1. **远程控制 = 以目标会话的权限预设执行模型指令**。通知里的「权限 …」就是该会话的预设；`danger-full-access` 下等于把整台机器的执行能力接到了飞书。只在自己的机器人私聊里用，不要加陌生人。
2. **只接收白名单私聊**。`remote.allowed_open_ids` 为空时守护进程拒绝启动；本桥接**不处理群聊**。不要在群里 @机器人 指望远程控制。
3. **Stop hook 不能以退出码 2 结束**。DSH 的 hooks 协议把 exit 2 当作「阻塞 Stop 并强制模型继续」，会导致额外回合甚至循环。`hooks.json` 的命令必须保留 `|| true`；不要把 `lark_notify.py` 改成阻塞语义。
4. **目标 TUI 必须停在对话页**。DSH 的注入 socket 只在对话页把 `prompt.append` 落进输入框；停在主界面/设置页的会话收不到远程指令。
5. **输入框有草稿时会被拼接**。注入是 `prompt.append` + `prompt.submit`，会追加到当前草稿后。准备用远程控制时，终端输入框保持为空。
6. **只支持文本**（`text` / `post`）。图片、文件、语音不会转发；飞书消息也**不会**当 shell 执行，只会作为对话提示词交给 DSH。
7. **安装会修改 DSH profile 补丁**。DSH 可能 live reload；先确认当前可以重开会话，安装后按提示重启。不要在重要长任务运行时安装。
8. **平台范围：macOS / Linux（POSIX）**。TUI 注入走 Unix domain socket，Windows 不支持。

## 0.5 语言指令入口（用户不需要敲命令）

用户只需要说一句话；加载本 skill 后按下面执行，**不要把一长串 python 命令丢回给用户**：

| 用户说 | 你应该做 |
|---|---|
| 首次使用 / 「启用飞书通知」「开启完成通知」「安装这个 skill」 | 运行 `scripts/bootstrap.py`（自动完整安装，已装则检查/ensure）；不要先让用户自己跑 setup。它会调用 setup 并确保 daemon；明确告知需要重启 DSH 才生效。 |
| 「开启远程控制」「用飞书远程指挥」 | 未安装则先运行 `setup.py`；再运行 `remote_control.py --daemon`，并用 `--status` 确认；让用户在飞书私聊机器人发 `!ping`。 |
| 「开启远程控制并让它随 dsh-tui 自启」 | 运行 `setup.py --auto-start-remote`（写 SessionStart hook + `remote.autostart=true`）；再运行 `remote_control.py --ensure-daemon`。重启 dsh-tui 后让用户发 `!ping`。 |
| 「关闭远程控制」 | 运行 `remote_control.py --stop`；关闭随 dsh-tui 自启用 `setup.py --no-auto-start-remote`；用户要彻底停用通知 hook 时再运行 `setup.py --uninstall`。 |
| 「为什么没收到通知」 | 运行 `setup.py --check`，看 `logs/notify.log` / `logs/remote.err`，按 §7 排障；不要把命令丢给用户自己查。 |

执行 setup 前提醒：会改 DSH profile 的 `cordis.patch.yml`，可能需要重启当前会话。除非用户明确要求，不要用 `--force` 重写已有配置。hook 在 DSH 启动时读取，**重启是硬性的**。

## 1. 它由什么组成

```
DSH 回合结束
  └─ Stop hook ──▶ lark_notify.py ──▶ lark-cli（机器人）──▶ 飞书完成通知
                                                │
                                        记录 通知 message_id → 会话
                                                │
飞书私聊消息 ──▶ lark-cli event consume ──▶ remote_control.py
                                                │
                           (白名单 / 去重 / 命令 / 回复通知定位会话)
                                                ▼
                              ~/.dsh-tui/inject/<sessionId>.sock
                                                │
                                    prompt.append + prompt.submit
                                                ▼
                                        DSH 会话继续执行
```

关键部件：

| 部件 | 作用 |
|---|---|
| `scripts/lark_notify.py` | Stop hook 入口。读 hook JSON，取会话标题/最后回复/耗时/工具调用数/权限预设，经 lark-cli 发飞书；后台化（`--detach`）不拖慢 TUI。 |
| `scripts/inject_prompt.py` | 往运行中的 DSH TUI 会话注入文本。供守护进程和人工调试使用。 |
| `scripts/remote_control.py` | 守护进程。消费 `im.message.receive_v1`，做白名单/去重/命令处理，再注入会话；也可回放事件做离线测试。 |
| `scripts/setup.py` | 一次性安装：写 `config.json`、`hooks.json`，把 Stop hook 托管块写入 profile 的 `cordis.patch.yml`，并做 profile 组成校验。 |
| `scripts/bootstrap.py` | 首次使用自动安装：检测未安装/不完整就调 `setup.py`（默认含 Stop hook、远端自启、`min_seconds=0`），再 ensure daemon；已安装则只检查/ensure。 |
| `scripts/selftest.py` | 全离线自测（不访问飞书、不碰真实 TUI 会话）。 |

**为什么 hook 要用隔离的本地 shell 组**：DSH 的 `workspace-write` 沙箱在某些主机上没有可用后端（会直接拒绝执行），而且即使有，`lark-cli` 可能需要在工作区之外刷新凭证、桥接也要写日志。`setup.py` 因此在 profile 补丁里插入一个只隔离 `shell` 的 group，用 `dsh-bash-local` 执行**这一条**桥接 hook。不要随手删掉这个 group，否则通知会因沙箱失败而静默。

安装后的状态目录（默认）：

```
$DSH_HOME/lark-bridge/          # 或 $LARK_BRIDGE_HOME
├── config.json
├── hooks.json                  # Stop hook 命令，指向本 skill 的 lark_notify.py
├── logs/
│   ├── notify.log
│   ├── remote.log
│   └── remote.err              # lark-cli event consume 的 stderr
└── state/
    ├── target.json             # !use 选择的会话
    ├── seen.json               # 去重
    ├── remote.json             # 守护进程 pid / 最近状态
    ├── remote.lock             # 单实例锁
    └── notifications.jsonl     # 通知 message_id → session_id / title
```

## 2. 前置检查

1. **lark-cli 身份**：`lark-cli auth status` 里 user 和 bot 都 `ready`。缺权限时按 `lark-shared` skill 处理。
2. **飞书应用**：事件订阅已启用 `im.message.receive_v1`，机器人能给你发私聊。可用下面的命令确认：
   ```bash
   lark-cli event consume im.message.receive_v1 --as bot --timeout 3s
   # 期望看到 ready event_key=... 和 feishu-websocket: connected
   ```
   也可以用 `setup.py --check --check-events` 代查。
3. **DSH TUI**：本机版本带每会话注入 socket（`~/.dsh-tui/inject/servers.json`）和 `@deepseek-ai/dsh-hooks-claude-code`。`scripts/setup.py` 会自动检查 profile。
4. **不要求** `im:message.send_as_user`。桥接收发都用机器人身份；用用户身份发消息会报这个 scope，属于正常现象。

## 3. 安装（手动 / 改配置）

首次使用优先让 AI 运行 `bootstrap.py`（见上文）。下面是手动安装或调整配置用的 `setup.py`：

```bash
python3 <skills>/lark-terminal-bridge/scripts/setup.py \
  --workspace <你的工作区>
```

常用参数：

| 参数 | 说明 |
|---|---|
| `--workspace <dir>` | 远程控制默认目标会话的工作区；不填则默认最新在线会话。 |
| `--min-seconds N` | 完成通知最短触发耗时，默认 `0` = 每个回合都通知；调大可以过滤短回合。 |
| `--chat-id <oc_...>` | 完成通知发到指定群/会话；默认发给 `owner` 私聊。远程控制仍只收私聊。 |
| `--allow-open-id <ou_...>` | 额外允许远程控制的用户，可重复。默认 owner 自己。 |
| `--profile <name>` | DSH profile，默认 `$DSH_PROFILE` 或 `dsh-tui`。 |
| `--bridge-home <dir>` | 覆盖 `$DSH_HOME/lark-bridge`。 |
| `--force` | 重写已有 `config.json`（默认保留已有设置）。 |
| `--auto-start-remote` | 每次 dsh-tui 会话启动时自动 ensure 远程 daemon（写 SessionStart hook + `remote.autostart=true`）；手动 setup 默认关，`bootstrap.py` 首次安装默认开启。 |
| `--no-auto-start-remote` | 关闭自启（保留手动 `--daemon`）。 |
| `--skip-profile-patch` | 只生成配置和 `hooks.json`，不动 profile。 |
| `--check` | 检查配置、登录、hook、在线会话、守护进程。 |
| `--check-events` | 配合 `--check`，额外探测事件订阅。 |
| `--uninstall` | 从 profile 补丁移除托管块；配置和日志保留。 |

安装会：

- 校验 lark-cli 的 user + bot 身份；
- 写 `config.json`（600）与 `hooks.json`；
- 在 `cordis.patch.yml` 末尾追加带 `# >>> lark-terminal-bridge managed start` 标记的块；
- 用 `dsh --profile <profile> --dump-config` 校验补丁能组成。

> 如果安装时有在线 DSH 会话，脚本会提示：profile 可能触发 live reload。**装完请重启 DSH 会话/终端**；hook 插件和 `hooks.json` 都在启动时读取。

装完自检：

```bash
python3 <skills>/lark-terminal-bridge/scripts/setup.py --check --check-events
python3 <skills>/lark-terminal-bridge/scripts/lark_notify.py --test
```

`--test` 会真的发一条飞书消息。

## 4. 日常使用

### 4.1 完成通知

重启 DSH 后自动生效。回合结束会收到类似：

```
✅ DSH 工作完成
会话：修复评测脚本
工作区：/path/to/project
耗时 4 分 12 秒 · 工具调用 18 次 · 权限 workspace-write · 会话 1a2b3c4d

💬 最后回复：
修好了，测试通过；改动在 xxx。

↩️ 直接回复本条消息即可继续这个会话。
```

- 短于 `min_seconds` 的回合不通知；默认 `0`（每个回合都通知），调大可以过滤短回合。
- 保护项：`stop_hook_active=true` 或非 Stop 事件会跳过；hook 命令带 `|| true`，失败只进日志、不阻塞 Stop。
- 最后回复末尾可在 `notify.max_chars` 截断；完整内容在终端。

> 完成通知**没有常驻进程/守护进程**：它是 profile 级的 Stop hook，`dsh-tui` 启动时自动加载。安装一次后，每次开 `dsh-tui` 都会自动生效，不需要再手动启动任何服务。只有“收飞书消息并注入会话”的远程控制才需要 `remote_control.py --daemon`；如果开了 `remote.autostart`，它也会在每次 dsh-tui 启动时自动 ensure。

### 4.2 启动远程控制

```bash
python3 <skills>/lark-terminal-bridge/scripts/remote_control.py --daemon
python3 <skills>/lark-terminal-bridge/scripts/remote_control.py --status
```

- 守护进程会自己 double-fork 到后台；`--status` 显示 pid、日志、当前目标、最近事件。
- 默认目标选择优先级：`!use` 选择（`state/target.json`）→ `config.remote.target_session` → `target_cwd` 匹配 → 最新在线会话。
- 然后在飞书**私聊机器人**：
  - `!ping` 测试连通；
  - 直接发普通文本，转发给目标会话；
  - **回复某条完成通知**，这条消息会发给该通知对应的会话（回复优先于当前目标，并把目标切过去）；
  - `!sessions` 列出在线会话，`!use 2` / `!use <id前缀>` 切换。

想让远程 daemon 也随 `dsh-tui` 自启：

```bash
python3 <skills>/lark-terminal-bridge/scripts/setup.py --auto-start-remote
python3 <skills>/lark-terminal-bridge/scripts/remote_control.py --ensure-daemon
```

- `setup.py --auto-start-remote` 会在 `hooks.json` 写入 `SessionStart` hook；每次 dsh-tui 会话启动时运行 `remote_control.py --ensure-daemon`，已在运行就跳过。
- **写完要重启 dsh-tui**（hook 插件在启动时读取 `hooks.json`）；也可以先 `--ensure-daemon` 让当前会话立即生效。
- 关闭：`setup.py --no-auto-start-remote` + `remote_control.py --stop`。

停止：

```bash
python3 <skills>/lark-terminal-bridge/scripts/remote_control.py --stop
```

> 开启自启后，重启机器再开 dsh-tui 会自动 ensure；未开启时需要手动 `--daemon`。不要用 `kill -9` 直接杀 lark-cli 的 Node 包装进程；那会把真正的消费进程留成孤儿。用 `--stop`。

### 4.3 多终端 / 多会话行为

以下指**同一台机器、同一个 DSH profile** 下的多个 TUI 会话：

- **通知**：Stop hook 挂在 profile 上，所以两个终端都会发完成通知，发到同一个机器人私聊。每条通知带自己的标题、cwd 和会话短 id。
- **回复路由**：一个远程守护进程同时服务所有在线会话。**回复 A 的通知会回到 A，回复 B 的通知会回到 B**（按通知 message_id 精确路由）。
- **普通文本**：只发给当前目标会话，**不会广播**给两个终端。目标由 `!use` 选择；没选过则是最新在线会话。用 `!sessions` 看所有终端，`!use 1` / `!use 2` / `!use <id前缀>` 切换。
- **守护进程只开一个**：`remote_control.py --daemon` 带单实例锁；两个终端各执行一次时，第二个会报已有实例。一个守护进程就能管理所有会话。
- **终端页面状态**：两个终端都要停在各自的对话页，才能接收飞书注入；停在主界面的终端仍然能发完成通知，但收不到远程指令。
- **不同 profile**：hook 按 profile 安装；另一个 profile 需要单独 `setup.py --profile <name>`。不同机器/不同 bridge home 是两套独立状态，别把同一机器人账号同时跑多个远程守护进程当广播用。

### 4.4 手动注入（不经过飞书）

```bash
python3 <skills>/lark-terminal-bridge/scripts/inject_prompt.py --list
python3 <skills>/lark-terminal-bridge/scripts/inject_prompt.py \
  --session <id前缀> "继续跑一下评测"
python3 <skills>/lark-terminal-bridge/scripts/inject_prompt.py \
  --cwd <workspace> --text "继续"
```

- 默认选最新在线会话；`--cwd` 按工作区挑。
- `--append-only` 只放进输入框不提交；`--json` 输出结构化结果。
- 目标会话必须在对话页，且输入框建议为空。

## 5. 飞书侧命令

| 消息 | 行为 |
|---|---|
| 普通文本 | 转发给当前目标 DSH 会话 |
| 回复某条完成通知 | 转发给那条通知对应的会话，并把目标切过去 |
| `/...` | 原样交给 DSH（如 `/plan`、`/compact`） |
| `!!文本` | 去掉一个 `!` 后作为普通文本转发（用于发送以 `!` 开头的文本） |
| `!help` / `!帮助` | 桥接帮助 |
| `!ping` / `!在吗` | 连通性测试 |
| `!status` / `!状态` | 守护进程、目标、通知阈值 |
| `!sessions` / `!会话` | 列出在线 DSH TUI 会话与编号 |
| `!use <编号\|id前缀>` / `!切换` | 切换目标；`!use default` 恢复默认 |
| `!off` / `!停止` | 停止远程桥接（本地重新 `--daemon`） |

注意：

- 以 `!` 开头的消息是**桥接本地命令**，不会进入 DSH；要发以 `!` 开头的普通文本用 `!!`。
- 只有白名单用户的**私聊**会被处理；群聊、机器人自己的消息、其他用户消息一律忽略。
- 桥接启动前创建的旧消息会按 `create_time` 过滤，不会被补发。
- 只接受 `text` / `post`；其他消息类型忽略。
- 文本上限 `remote.max_text_chars`（默认 4000）。

## 6. 配置

`$DSH_HOME/lark-bridge/config.json` 常用字段：

| 字段 | 默认 | 说明 |
|---|---|---|
| `owner.open_id` / `owner.name` | 当前 lark-cli 用户 | 通知接收人；也是默认允许的远程控制人。 |
| `notify.enabled` | `true` | 是否发完成通知。 |
| `notify.min_seconds` | `0` | 短于该耗时的回合不通知；`0` = 全部通知。 |
| `notify.max_chars` | `800` | 最后回复摘要截断长度。 |
| `notify.title` | `DSH 工作完成` | 通知首行标题。 |
| `notify.chat_id` | 空 | 非空则发到这个 chat；空则发 owner 私聊。 |
| `remote.allowed_open_ids` | `[owner]` | 允许远程控制的 open_id 列表；空则拒绝启动。 |
| `remote.target_session` | 空 | 固定目标会话 id（`!use` 状态优先）。 |
| `remote.target_cwd` | 空 | 按工作区自动选目标；空则按最新在线会话。 |
| `remote.max_text_chars` | `4000` | 飞书文本长度上限。 |
| `remote.reply_to_notification` | `true` | 是否记录通知→会话映射，支持“回复通知继续”。 |
| `remote.autostart` | `false` | 是否在每次 dsh-tui 启动时自动 ensure 远程 daemon（对应 `setup.py --auto-start-remote`）。 |
| `paths.lark_cli` / `paths.dsh_tui` | 安装时探测 | 可执行文件路径。 |
| `paths.tui_data_dir` | `~/.dsh-tui` | DSH TUI 数据目录（注入 socket 与 session index）。 |
| `hook.timeout_sec` | `10` | hooks.json 里 Stop hook 的父进程超时（实际通知已 detach）。 |

改完配置：

- 通知脚本每次运行都会重新读配置，立即生效；
- `remote_control.py` 需要 `--stop` 再 `--daemon`；
- 改 `paths.*` 后建议重新运行 `setup.py` 更新 `hooks.json`（hook 命令里内嵌 python/脚本路径）。

安全相关：

- 不要把不信任的人加进 `remote.allowed_open_ids`。远程消息进入的是**有权限的 DSH 会话**，而该会话可能拥有 shell/文件写权限。
- `setup.py` 会把 owner 和 `--allow-open-id` 写入白名单；显式换 owner 时会移除旧 owner 的白名单项（要保留请再传 `--allow-open-id`）。
- 提醒用户查看通知里的「权限 …」；不给不可信对象开放 `danger-full-access` 会话。

## 7. 常见踩坑

| 现象 | 原因与处理 |
|---|---|
| 装完不通知 | profile hook 在启动时读取；**重启 DSH 会话/终端**。再跑 `setup.py --check` 与看 `logs/notify.log`。 |
| hook 日志里有 `sandbox mode "workspace-write" is requested but no sandbox backend is usable` | 本机没有可用沙箱后端。`setup.py` 已用隔离的 `dsh-bash-local` 执行桥接 hook；确认 profile 托管块没有被删/改。 |
| hook 日志里有 `lark-cli` 权限/无输出错误 | 检查机器人身份是否 ready；`lark_notify.py --test` 直接试发；用 `lark-shared` 处理登录/权限。 |
| 模型被 Stop hook 逼着继续跑 | hooks.json 命令或包装脚本以 2 退出。保留 `|| true`，不要把通知脚本改成阻塞语义。 |
| 一条自己消息都没收到 | `owner.open_id` 不对；`notify.chat_id` 指向了别的群；通知阈值把短回合滤掉了（`min_seconds`）。 |
| 飞书私聊 `!ping` 没回 | 守护进程没启动；事件订阅没配；不是白名单账号；发在群里；启动前的旧消息被过滤。看 `logs/remote.err` 与 `logs/remote.log`。 |
| `!ping` 回了但普通文本不生效 | 目标会话不在对话页；输入框有草稿；目标会话已退出。发 `!sessions`、`!use`，并让终端进入会话页、清空输入框。 |
| 报 `missing scope im:message.send_as_user` | 这是用“用户身份”发消息才需要的 scope，本桥接用机器人身份，不需要；不要为这个反复重新授权。 |
| 每次开 dsh-tui 没自动拉起远程 | 还没开自启：运行 `setup.py --auto-start-remote`，然后重启 dsh-tui 让 `SessionStart` hook 生效；确认 `setup.py --check` 显示 autostart 开。只收通知则不需要 daemon。 |
| 会话标题显示“未命名会话” | TUI 的 `session-index.json` 对新会话有延迟；第一次完成通知会把标题写入 `state/notifications.jsonl` 作为缓存。也可用 `!sessions` 看 cwd/id 后用 `!use <id前缀>`。 |
| 回放/调试时守护进程连接秒退 | `lark-cli event consume` 把 **stdin EOF** 当退出信号。`remote_control.py` 用管道保持 stdin 打开，并给消费进程独立进程组；**用 `--stop` 停**，不要只杀包装进程（会留下孤儿 native 进程并占用管道）。 |
| 切换 lark-cli 账号后通知不到 | 换了应用/租户后 `open_id` 会变；重新 `setup.py --force`（或用 `--check` 查看 owner 是否一致）。 |
| 多个终端会话目标不对 | `!sessions` 看编号/ID，`!use` 切换；回复某条完成通知会自动定位该会话。 |
| 群里机器人不响应 | v1 只处理私聊，这是有意的安全边界。 |
| 修完 skills 目录后 hook 失效 | `hooks.json` 内嵌了 skill 的绝对路径；移动 skill 后重跑 `setup.py` 并重启。 |
| 看到 `_notice` 更新提示 | lark-cli 的更新提示，脚本会忽略，不是错误。 |

## 8. 调试与自测

```bash
# 离线自测（不访问飞书）
python3 <skills>/lark-terminal-bridge/scripts/selftest.py

# 不发送，只看会发什么
python3 <skills>/lark-terminal-bridge/scripts/lark_notify.py \
  --session <sessionId> --dry-run --min-seconds 0

# 回放合成事件（--dry-run 不会真回复/注入）
python3 <skills>/lark-terminal-bridge/scripts/remote_control.py \
  --replay events.ndjson --dry-run

# 检查安装
python3 <skills>/lark-terminal-bridge/scripts/setup.py --check --check-events
```

排障顺序：`logs/notify.log`（通知）→ `logs/remote.log`（命令处理）→ `logs/remote.err`（`lark-cli` 事件流）→ `state/` 下的目标/去重/映射。

## 9. 环境约定

| 占位 | 默认/填法 |
|---|---|
| `<skills>` | 本 skill 集合所在目录（如 `agent-skills/`）。命令里的 `<skills>/lark-terminal-bridge/...` 用它代入。 |
| `<profile>` | `$DSH_PROFILE` 或 `dsh-tui`；安装/检查时保持一致。 |
| `<bridge-home>` | `$LARK_BRIDGE_HOME`，否则 `$DSH_HOME/lark-bridge`；`$DSH_HOME` 未设时为 `~/.dsh`。 |
| `<workspace>` | 远程控制目标工作区；不填则最新在线会话。 |
| TUI 数据目录 | `~/.dsh-tui`；inject socket 在 `inject/<sessionId>.sock`，会话发现文件在 `inject/servers.json`。 |

> 本桥接的 Stop hook 挂在**整个 DSH profile** 上，会对该 profile 下所有会话生效；不是单仓库开关。需要更强隔离时，可给特定项目单独建 profile，再只在该 profile 安装。
