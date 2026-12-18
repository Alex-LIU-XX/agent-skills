---
name: lark-cli-account-switch
description: 本机 lark-cli 的飞书账号切换手册：查当前身份与 profile、同一租户内换人（auth login 设备码）、跨租户换组织（config init --new 重建应用）、退出清理、踩坑与验收清单。当用户说「切换飞书 CLI」「换一个飞书 CLI」「换飞书账号」「切飞书 profile」「lark-cli 登录不上/授权失败/没有使用权限」时使用。
---

# lark-cli-account-switch：本机 lark-cli 飞书账号切换手册

> 写给未来的自己、以及下一个接手这台机器的 AI：读完这一页就应该知道怎么换账号、为什么有时候换不了、以及哪些坑已经踩过。
> 下文 `<skills>` 表示本技能集合在宿主仓库里的位置（例如 `agent_skills/`）。
>
> **一句话版本**：换账号先跑 `lark-cli profile list`；**同一租户内换人用 `auth login`；跨租户必须用 `config init --new` 在目标账号自己的租户里重建应用**。跨租户去改「可用范围」是死路，不要浪费时间。

## 0. 铁律 / 核心判据

1. **先认清租户关系**：飞书自建应用天生只属于一个租户。目标账号不在该租户内时，用户授权会被拒绝——改「可用范围」、重发链接、换浏览器都救不回来，只能新建应用（见 §1.5）。
2. **同一租户换人**：走标准设备码（device flow），先发起拿链接，用户确认后再兑码，**不要挤在同一步**。
3. **跨租户换组织**：用 `lark-cli config init --new --name <新profile>` 在目标账号自己的租户里新建应用，再切换、再登录。
4. **不要重复发起 `auth login`**：每发起一次，上一个 device code 立即作废；没过期就继续用旧链接，别「重发一次更保险」。
5. **读个人资源显式带 `--as user`**：省略 `--as` 时 CLI 自动挑身份，结果不可控；用 `lark-cli whoami` 确认实际生效身份。
6. **判断成功用 `ok == true` 或退出码 0**：成功信封没有顶层 `code` 字段，按 `code == 0` 判断会把所有成功调用误判成失败。
7. **路径只认相对路径**：`--file`、`--output`、`@path` 等参数以当前工作目录（CWD）为基准，传绝对路径会报 `unsafe file path`。

## 1. 标准流程

### 1.1 先搞清楚：我现在是谁（三条只读命令，不动配置）

```bash
lark-cli whoami                        # 当前生效身份（bot / user）与所属 profile
lark-cli auth status --json --verify   # 两种身份各自的详细状态
lark-cli profile list                  # 本机所有 profile 及哪个处于 active
```

重点看这几个字段：

| 字段 | 含义 |
|---|---|
| `identity` | 当前实际生效的身份。`bot` 代表应用本身，`user` 代表某个人 |
| `identities.user.status` | `missing` 表示没有用户登录态，此时一切「以本人身份」的操作都会失败 |
| `onBehalfOf.userName` | 当前 `user` 身份具体代表哪个账号，登录后才有值 |
| `identities.bot.status` | `ready` 表示应用级凭证可用；bot 与 user 是**两套独立凭证** |

### 1.2 快速判定：为什么换不了 / 该走哪条路

出现「你没有 XX 的使用权限」时，按下面的顺序判断，不要先怀疑配置写错：

1. 飞书自建应用天生属于**唯一一个租户**，只在创建它的那个组织内可用。
2. 其他组织、以及个人版账号，都无法授权该应用，也无法被加进它的「可用范围」——跨租户的账号根本不出现在可选成员列表里。
3. 所以跨租户场景下，改可用范围、重发授权链接、换浏览器，**全都没有用**。唯一出路是在目标账号自己的租户里新建一个应用（见 §1.5）。

### 1.3 本机 profile 与切换命令

先看 `lark-cli profile list` 的输出；本机已有 profile 的记录见 §3，切换命令：

```bash
lark-cli profile use personal                  # 切到自有应用
lark-cli profile use cli_aaffff54cb789d06      # 切回外部组织那套
lark-cli profile use -                         # 在最近使用的两个 profile 之间来回切
```

> AI agent 注意：除非用户明确要求，不要擅自 `profile use` / `profile remove`。

### 1.4 场景 A：同一租户内换用户账号

应用已经属于目标租户，只是要换一个用户登录：

```bash
# 1) 清掉旧登录态（可选；换人时建议做）
lark-cli auth logout

# 2) 发起授权，立刻返回链接与 device code
lark-cli auth login --no-wait --json

# 3) 把 verification_url 转成二维码给用户扫
lark-cli auth qrcode "VERIFICATION_URL" --output "qr.png"

# 4) 用户确认后（关键：必须由发起方自己执行），兑码完成登录
lark-cli auth login --device-code DEVICE_CODE

# 5) 验证
lark-cli whoami
```

关于授权范围：不传 `--scope` / `--domain` / `--recommend` 时默认请求全部业务域，可能超出应用后台已开通的 scope 而报错。稳妥做法是先查看该应用已开通的用户权限，再按实际范围请求：

```bash
lark-cli auth scopes
# 按需缩小：
lark-cli auth login --domain docs --no-wait --json
# 或按具体 scope：
lark-cli auth login --scope "docx:document:readonly" --no-wait --json
```

### 1.5 场景 B：跨租户换组织（必须新建应用）

目标账号属于另一个组织时，先在该账号下创建一个属于它自己的应用，再把本地配置指向它：

```bash
# 打开浏览器完成应用创建，成功后写入一个新 profile（追加，不覆盖旧的）
lark-cli config init --new --name NEW_PROFILE

# 切到新 profile
lark-cli profile use NEW_PROFILE

# 再走 1.4 的扫码登录流程，拿到 user 身份
lark-cli auth login --no-wait --json
```

新建应用后记得确认它已开通所需权限；lark-cli 创建的应用通常自带一批常用 scope，可用 `lark-cli auth scopes` 核对，尤其是读文档必需的这几个：

- `docx:document:readonly`
- `docs:document.content:read`
- `drive:drive.metadata:readonly`

### 1.6 退出与清理

| 命令 | 作用 | 影响面 |
|---|---|---|
| `lark-cli auth logout` | 清除本机的用户登录态 | 只影响 `user` 身份；应用配置与 `bot` 身份保留 |
| `lark-cli profile remove NAME` | 删除指定 profile | 该应用的本地配置与 token 一并移除 |
| `lark-cli config remove` | 删除当前 profile 的应用配置 | 当前应用配置整体清空，之后需重新 `config init` |

注意：`auth logout` 只清本机登录态。要撤销服务端对该应用的授权，需要用户本人到飞书的「设置 → 授权管理」里手动取消，命令行无法代劳。

### 1.7 切换后的验证清单（四条全过才算闭环）

```bash
lark-cli whoami                       # identity 应为 user，onBehalfOf.userName 是目标账号
lark-cli auth status --json --verify  # user 身份 verified 为 true
lark-cli doctor                       # 整体健康检查
lark-cli docs +fetch --doc "任意一篇自己的文档链接" --as user   # 端到端确认能读到内容
```

四条全部通过，说明这台机器的飞书登录已经切换到目标账号，可以正常读写该账号下的文档、表格、多维表格、日历、邮件等资源。

## 2. 常见踩坑

| 现象 | 原因与处理 |
|---|---|
| 授权页显示「你没有 XX 的使用权限」 | 跨租户应用无法被目标租户账号授权，也无法加进「可用范围」。不要改可用范围/重发链接/换浏览器，直接按 §1.5 在目标租户新建应用 |
| `need_user_authorization`、`token_missing` | user 身份未登录（`identities.user.status=missing`）；按 §1.4 走 `auth login` 设备码流程 |
| bot 身份报 `No permission to operate on this document` | bot 只能访问自己的或被显式授权的资源；显式 `--as user` 用已登录的用户身份，或把应用/机器人加为文档协作者 |
| 重复发起 `auth login` 后旧链接失效 | 每发起一次，上一个 device code 立即作废。链接没过期就继续用旧的，不要重复发起 |
| device code 超时 | 有效期 **600 秒**；超时才重新发起，不要在超时前用短超时反复重试 |
| 跨租户去改「可用范围」没用 | 跨租户账号不在可选成员列表里，改也改不了、救不回来；唯一出路是新应用 |
| `config init` 被拒绝执行 | 存在 `OPENCLAW_HOME` / `HERMES_HOME` 环境变量时默认拒绝；确实要建独立应用需显式加 `--force-init`，或改用 `config bind` |
| 省略 `--as` 后身份不对 | CLI 自动挑身份不可控；读个人资源显式带 `--as user`，用 `whoami` 确认 |
| `unsafe file path` | `--file` / `--output` / `@path` 只接受 CWD 下的相对路径，改用相对路径或 stdin |
| 按 `code == 0` 判断失败 | 成功信封没有顶层 `code`；用 `ok == true` 或退出码 0 判断 |

## 3. 本机约定（环境专用：换机/换租户后更新此表）

> 下面记录本机已有 profile 的快照（截至 2026-12-17 手册编写时）；动手前以 `lark-cli profile list` 实际输出为准，有出入先更新此表。

| profile | appId | 归属 | 可用性 |
|---|---|---|---|
| `personal` | `cli_aaee8cadeff85cc2` | 本机使用者自己的应用 | 可用；已登录 user 身份 `emi`，可读写个人文档 |
| `cli_aaffff54cb789d06` | `cli_aaffff54cb789d06` | 外部组织（应用名「Alex的飞书 CLI」） | 不可用；跨租户，用户授权会被拒绝，仅有 bot 身份 |
