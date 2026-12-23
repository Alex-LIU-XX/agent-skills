---
name: univpn-git-push
description: 容器/沙箱里没有 CAP_NET_ADMIN 或 /dev/net/tun 时，用用户命名空间 + slirp4netns 在容器内拉起 Sangfor UniVPN，再覆盖 SSH ProxyCommand 直接 git push 内网 Git 远端；含权限判定、VPN 认证与残留进程清理、内网 DNS、push 被拒后的 fetch/rebase。当用户说「git push 内网 GitLab 失败」「VPN 连不上」「UniVPN 报 Failed to enable network extension」「没有 /dev/net/tun」「连接 VPN 后 git 还是 Connection refused / 域名解析不了」「push 被拒绝」时使用。
---

# univpn-git-push：无 TUN 权限容器里的内网 Git 推送

> 本技能集合下的 skill 之一，总览见 [`../README.md`](../README.md)。本目录：`SKILL.md` + `push_via_vpn_ns.sh`。
> 下文 `<skills>` 表示本集合在宿主仓库里的位置；`<vpn-iface>`、`<vpn-dns>`、`<git-host>` 等占位符见第 6 节。

**一句话**：容器里没有 `CAP_NET_ADMIN`，VPN 客户端建不了 TUN 网卡；那就用 `unshare -Urn` 开一个有权限的子网络空间，让父命名空间的 `slirp4netns` 给它接上出网口，再在子空间里连 VPN、跑 `git push`。

## 0. 铁律 / 核心判据

| # | 铁律 | 判据 / 反例 |
|---|---|---|
| 1 | **先分清是认证问题还是权限问题** | 日志已出现 `Successful login.`、随后 `Failed to enable network extension.` → 密码没错，是父 netns 没有 `CAP_NET_ADMIN`，不要反复重试密码（会锁 AD 账号） |
| 2 | **`slirp4netns` 必须跑在父 netns**，通过 PID 挂到子 netns | 在子 netns 里直接跑 `slirp4netns`，它自己的出网 socket 也会绕回 tap，最后连接超时 |
| 3 | **一个 VPN 客户端只能跑一个** | 上次失败的 `UniVPNCS` 没清干净时会报 `Client has been running, you can not run this program again.`；先杀残留再连 |
| 4 | **密码只放环境变量** | 不写进脚本、文件、命令历史、commit；用 `read -rsp` 读入后 `export` |
| 5 | **VPN 起来后要绕开失效的本机 SSH 代理** | `~/.ssh/config` 里 `ProxyCommand ... connect_proxy.py` 指向的本地端口没监听时，即使 VPN 已通 SSH 也会 `Connection refused`；用 `--ssh-direct` 或显式 `GIT_SSH_COMMAND` |
| 6 | **`/etc/resolv.conf` 是被所有命名空间共享的** | 子空间里改 DNS，父空间立刻受影响；脚本退出时恢复原文件 |
| 7 | **push 被拒先 fetch，不要强推共享分支** | `! [rejected] ... (fetch first)` 说明远端有新提交；本地未推送提交 rebase 到远端之上即可，保留远端提交、无需 force |

## 1. 先判定：是不是命名空间问题

### 1.1 看 VPN 网卡与权限

```bash
ip -brief addr show <vpn-iface> 2>/dev/null || echo "no VPN interface"
grep CapEff /proc/self/status
# 解码看有没有 NET_ADMIN（capsh 来自 libcap2-bin）：
capsh --decode="$(awk '/CapEff/{print $2}' /proc/self/status)" 2>/dev/null | tr ',' '\n' | grep NET_ADMIN
```

- 输出里**没有 `NET_ADMIN`**：父 netns 里 VPN 无法创建 TUN / 添加路由，这正是本 skill 要解决的场景。
- 快速验证：父空间执行 `ip link add vpn-test0 type dummy` 返回 `Operation not permitted`，而下面这条应该成功：

```bash
unshare -Urn sh -c 'ip link add dummy0 type dummy && ip link show dummy0'
```

- `/dev/net/tun` 缺失时可以补设备节点，但这**不等于**有权限建网卡：

```bash
[ -e /dev/net/tun ] || { mkdir -p /dev/net; mknod /dev/net/tun c 10 200; chmod 666 /dev/net/tun; }
```

### 1.2 看工具与网络链路

```bash
command -v unshare slirp4netns
# 缺 slirp4netns 时（Ubuntu/Debian 示例）：
# apt-get install -y slirp4netns

# 本机 SSH 代理配置里有没有 ProxyCommand？对应端口是否在听？
grep -n '^Host\|ProxyCommand' ~/.ssh/config
ss -tlnp | grep <local-proxy-port>
```

判据：`ProxyCommand` 指向的本地端口**没有任何监听** → 它是死代理，VPN 通了以后要跳过它。

### 1.3 直接连 VPN 的常规做法什么时候失效

| 情况 | 结果 |
|---|---|
| 父 netns 有 `CAP_NET_ADMIN` | 直接运行 VPN 客户端即可，本 skill 非必需 |
| 父 netns 没 `NET_ADMIN`，但 `unshare -Urn` 可用 | 用本 skill 的用户命名空间方案 |
| 用户命名空间被内核禁用（`unshare` 报 Operation not permitted） | 需要宿主机放开权限，或换到有权限的机器/容器 |
| 已有可用的本机代理隧道（`ProxyCommand` 指向的端口在监听） | 先试常规 `git push`，不必连 VPN |

## 2. 标准流程（推荐直接用脚本）

### 2.1 准备凭据

按 VPN 客户端要求的变量名，把密码读入环境变量（下面 `<PASSWORD_ENV>` 换成实际变量名）：

```bash
read -rsp 'VPN password: ' <PASSWORD_ENV>; echo
export <PASSWORD_ENV>
```

### 2.2 一条命令完成：连 VPN → 内网 DNS → push

在仓库根目录执行：

```bash
bash <skills>/univpn-git-push/push_via_vpn_ns.sh \
  --vpn-connect "$HOME/bin/<vpn-connect>" \
  --vpn-disconnect "$HOME/bin/<vpn-disconnect>" \
  --vpn-cleanup 'pkill -x UniVPNCS || true' \
  --vpn-iface <vpn-iface> \
  --dns <vpn-dns> \
  --ssh-direct \
  -- git push origin <branch>
```

不写最后的命令时，默认执行 `git push`。脚本内部做四件事：

1. 用 `unshare -Urn` 启动子进程（新的 user + net namespace）。
2. 父进程用 `slirp4netns --userns-path=/proc/<child>/ns/user <child> tap0` 给子空间接出网口；子进程等 `tap0` 出现。
3. 子空间内执行 `--vpn-connect`，检查 `--vpn-iface` 已创建；有 `--dns` 时临时写 `/etc/resolv.conf`。
4. 运行命令；退出时执行 `--vpn-disconnect` / `--vpn-cleanup`，父进程杀掉 `slirp4netns` 并恢复 `/etc/resolv.conf`。

### 2.3 核心原理（不用脚本时手工拆解）

```bash
# 父 netns：起子命名空间，里面连 VPN 并推代码
unshare -Urn bash -c '
  while ! ip link show tap0 >/dev/null 2>&1; do sleep 0.5; done
  bash -c "<vpn-connect-cmd>"                  # 需要能读到密码环境变量
  ip -brief addr show <vpn-iface>
  printf "nameserver <vpn-dns>\n" > /etc/resolv.conf
  GIT_SSH_COMMAND="ssh -o ProxyCommand=none -o StrictHostKeyChecking=accept-new" \
    git push origin <branch>
' &
child=$!

# 父 netns：必须在这里跑 slirp，并用 --userns-path 挂到子进程
sleep 1
slirp4netns --configure --mtu=65520 --disable-host-loopback \
  --userns-path="/proc/$child/ns/user" "$child" tap0 &
wait "$child"
```

手工版没有清理与 resolv 恢复；正式使用请走 §2.2 的脚本。

### 2.4 推送被拒：同步远端

`git push` 返回 `fetch first` / `non-fast-forward` 时，说明远端分支在你上次 fetch 后前进了：

```bash
# 在 VPN 内拉取（也可以本地先 fetch 完再退出）
bash <skills>/univpn-git-push/push_via_vpn_ns.sh \
  --vpn-connect "$HOME/bin/<vpn-connect>" --vpn-iface <vpn-iface> \
  --dns <vpn-dns> -- git fetch origin

git log --oneline HEAD..origin/<branch>        # 远端新增了什么
git rebase origin/<branch>                     # 把本地未推送提交放到远端之上
# 有冲突就解决并 git rebase --continue；验证后再走 §2.2 push
git push origin <branch>
```

如果远端那个提交是别人推的，**不要** `--force` 覆盖；rebase 只重放自己的未推送提交，最终仍是普通 fast-forward。只有确认分支由自己独占且已推送历史需要重写时，才考虑 `--force-with-lease`。

### 2.5 验收清单

```bash
git status                                     # 工作区干净
git rev-list --left-right --count origin/<branch>...HEAD   # 期望 0 0
ip -brief addr show <vpn-iface> 2>/dev/null       # 父 netns 里应为空（VPN 只活在子空间）
ps -eo pid,cmd | grep -E '[s]lirp4netns|[U]niVPNCS'   # 期望无残留
cat /etc/resolv.conf                           # 应恢复为连接前的 DNS
```

推送成功时输出应类似 `old..new  <branch> -> <branch>`；如果看到 `Everything up-to-date`，说明本地没有待推送提交。

## 3. 脚本参数速查

`bash <skills>/univpn-git-push/push_via_vpn_ns.sh --help` 可随时查看完整说明。

| 参数 | 环境变量 | 说明 |
|---|---|---|
| `--vpn-connect <cmd>` | `VPN_CONNECT` | 必填；子空间内执行的 VPN 连接命令 |
| `--vpn-disconnect <cmd>` | `VPN_DISCONNECT` | 退出时断开 VPN 的命令 |
| `--vpn-cleanup <cmd>` | `VPN_CLEANUP` | 断开后额外清理（如 `pkill -x UniVPNCS`） |
| `--vpn-iface <name>` | `VPN_IFACE` | 连接后必须存在的 VPN 网卡；默认 `cnem_vnic`，传 `''` 跳过检查 |
| `--dns <ip>` | `VPN_DNS` | 命令运行期间临时使用的内网 DNS |
| `--slirp-iface <name>` | `SLIRP_IFACE` | slirp 创建的 TAP 名，默认 `tap0` |
| `--wait <sec>` | `VPN_WAIT_SEC` | 等 TAP 出现的秒数，默认 `30` |
| `--ssh-direct` | `VPN_SSH_DIRECT=1` | 设置 `GIT_SSH_COMMAND`，绕过失效的 `ProxyCommand` |
| `-- <command...>` | — | 在子空间执行的命令，默认 `git push` |

退出码：命令成功返回其自身退出码；参数/工具缺失返回 `2`；子空间初始化或 VPN 网卡检查失败返回 `1`。

## 4. 常见踩坑

| 现象 | 原因与处理 |
|---|---|
| 认证成功但 `Failed to enable network extension.` | 父 netns 缺 `CAP_NET_ADMIN`。不要重试密码；用 `unshare -Urn` + `slirp4netns` 方案 |
| `Client has been running, you can not run this program again.` | 上次失败的 `UniVPNCS` 还在。先 `ps -eo pid,cmd | grep -E '[U]niVPNCS|[s]leep infinity'`，按 PID 杀掉，再重连 |
| `Authentication failed` / `ssl connect failed` | 账号或密码不对（注意特殊字符没漏）；不要连续试错锁 AD 账号。确认后只重试一次 |
| 子空间内连接超时、`tap0` 没配置 | `slirp4netns` 没启动、挂错 PID，或错在子空间内部运行；必须在父 netns 用 `--userns-path=/proc/<pid>/ns/user` 启动 |
| `error: TAP interface 'tap0' was not configured` | 父进程没起 slirp，或子进程 PID 已消失；看 `unshare` 子进程日志 |
| `Could not resolve hostname <git-host>` | 子空间没有内网 DNS；先 `getent hosts <git-host>`，失败时加 `--dns <vpn-dns>` |
| `Connection refused` / `kex_exchange_identification`，目标是 `127.0.0.1:<port>` | SSH `ProxyCommand` 指向死端口；VPN 通了以后用 `--ssh-direct` 或 `GIT_SSH_COMMAND='ssh -o ProxyCommand=none'` |
| `Host key verification failed` | 非交互环境没有确认新主机密钥；用 `StrictHostKeyChecking=accept-new`（脚本的 `--ssh-direct` 已带）或预先写入 `known_hosts` |
| `! [rejected] ... (fetch first)` | 远端有新提交；按 §2.4 fetch + rebase，不要直接强推 |
| 命令跑完 VPN 进程还在 / 网络空间不消失 | 子空间里的后台 VPN 客户端没清掉；加 `--vpn-cleanup`，或退出后按 PID 杀掉残留进程 |
| 退出后 DNS 被改坏 | `/etc/resolv.conf` 被共享；用脚本的 `--dns`（自动恢复）或手工恢复备份 |
| `unshare: unshare failed: Operation not permitted` | 内核/容器禁用了用户命名空间；需要宿主机放开，或换有权限的节点 |
| `slirp4netns: command not found` | 安装 `slirp4netns`；旧版本若不支持 `--userns-path` 需升级 |
| `ip link add ... Operation not permitted`（父空间） | 这就是权限根因；不是命令写错，不要在父空间继续折腾 VPN 路由 |

## 5. 为什么不用其它替代方案

| 方案 | 为什么不选 |
|---|---|
| 在父 netns 反复重连 VPN | 没有 `CAP_NET_ADMIN`，永远到不了“创建网卡”那一步，只会消耗认证次数 |
| 直接 `sudo` 提权 | 能力上限（bounding set）在容器启动时就已确定，`sudo` 无法补回 `NET_ADMIN` |
| 在子空间里直接跑 `slirp4netns` | 它的出网 socket 也在子空间里，会从 tap 绕回自己，连接超时 |
| 直接 `git push` 走已有的 `ProxyCommand` | 需要该隧道端口真的在监听；若 `ss -tlnp` 看不到端口，先走 VPN |
| 强推覆盖远端提交 | 共享分支上会抹掉别人的提交；用 fetch + rebase 保留远端历史 |

## 6. 项目约定（按你的环境填写，填完删掉本段说明）

| 项 | 本项目的值 |
|---|---|
| 内网 Git 主机 | `<git-host>` |
| VPN 连接命令 | `$HOME/bin/<vpn-connect>` |
| VPN 断开 / 清理命令 | `$HOME/bin/<vpn-disconnect>` / `<vpn-cleanup>` |
| VPN 网卡名 | `<vpn-iface>`（如 `cnem_vnic`） |
| 内网 DNS | `<vpn-dns>` |
| SSH 配置里是否要绕过 `ProxyCommand` | `<yes/no>`，对应端口 `<local-proxy-port>` |
| 默认推送分支 | `<branch>` |
| 凭据环境变量名 | `<PASSWORD_ENV>` |
