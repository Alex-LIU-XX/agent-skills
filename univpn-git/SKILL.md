---
name: univpn-git
description: 容器/沙箱里没有 CAP_NET_ADMIN 或 /dev/net/tun 时，用用户命名空间 + slirp4netns 在容器内拉起 Sangfor UniVPN，再覆盖 SSH ProxyCommand，通过 VPN 执行 git clone / fetch / pull / push 等内网 Git 操作；含权限判定、VPN 认证与残留进程清理、内网 DNS 恢复、600 权限凭据文件加载、大仓库 clone 与分支选择，以及 push 被拒后的 fetch/rebase。当用户说「git clone 内网 GitLab 失败」「git pull/push 内网 GitLab 失败」「VPN 连不上」「UniVPN 报 Failed to enable network extension」「没有 /dev/net/tun」「连接 VPN 后 git 还是 Connection refused / 域名解析不了」「push 被拒绝」时使用。
---

# univpn-git：无 TUN 权限容器里的内网 Git clone / pull / push

> 本技能集合下的 skill 之一，总览见 [`../README.md`](../README.md)。本目录：`SKILL.md` + `push_via_vpn_ns.sh`。
> 目录名已改为 `univpn-git`（覆盖通用 Git 操作），脚本名 `push_via_vpn_ns.sh` 沿用历史名称；脚本实际执行任意命令，`clone` / `fetch` / `pull` / `push` / `ls-remote` 都适用。
> 下文 `<skills>` 表示本集合在宿主仓库里的位置；`<vpn-iface>`、`<vpn-dns>`、`<git-host>` 等占位符见第 6 节。

**一句话**：容器里没有 `CAP_NET_ADMIN`，VPN 客户端建不了 TUN 网卡；那就用 `unshare -Urn` 开一个有权限的子网络空间，让父命名空间的 `slirp4netns` 给它接上出网口，再在子空间里连 VPN、跑 `git clone` / `git pull` / `git push`。

## 0. 铁律 / 核心判据

| # | 铁律 | 判据 / 反例 |
|---|---|---|
| 1 | **先分清是认证问题还是权限问题** | 日志已出现 `Successful login.`、随后 `Failed to enable network extension.` → 密码没错，是父 netns 没有 `CAP_NET_ADMIN`，不要反复重试密码（会锁 AD 账号） |
| 2 | **`slirp4netns` 必须跑在父 netns**，通过 PID 挂到子 netns | 在子 netns 里直接跑 `slirp4netns`，它自己的出网 socket 也会绕回 tap，最后连接超时 |
| 3 | **一个 VPN 客户端只能跑一个** | 上次失败的 `UniVPNCS` 没清干净时会报 `Client has been running, you can not run this program again.`；先杀残留再连 |
| 4 | **密码只放环境变量或本机 600 权限凭据文件** | 推荐 `--vpn-pass-file "$HOME/.config/univpn/pass"` 读入环境变量（或 helper 自己读取）；不写进脚本、仓库、命令历史、commit；日志里不要回显 |
| 5 | **VPN 起来后要绕开失效的本机 SSH 代理** | `~/.ssh/config` 里 `ProxyCommand ... connect_proxy.py` 指向的本地端口没监听时，即使 VPN 已通 SSH 也会 `Connection refused`；用 `--ssh-direct` 或显式 `GIT_SSH_COMMAND` |
| 6 | **`/etc/resolv.conf` 是被所有命名空间共享的** | 子空间里改 DNS，父空间立刻受影响；脚本退出时恢复原文件。UniVPN 断开后可能残留 `#UniVPN DNS Begin ... #UniVPN DNS END` 块，脚本会一并清理；手工跑要自己删 |
| 7 | **`git clone` 失败不会留下半成品目录** | clone 被中断/超时会删掉目标目录，重试只能从头来；大仓库先 `--progress` 看总量、给足时间并后台跑，必要时用 `--depth 1` / `--filter=blob:none` |
| 8 | **clone 成功 ≠ 以后能直接 `git pull`** | 仓库 `origin` 仍是内网地址；VPN 关闭或 SSH 代理失效时普通 `git fetch/pull/push` 一样失败，后续操作仍要走本 skill（或保持 VPN 常连 + 绕开死代理） |
| 9 | **push 被拒先 fetch，不要强推共享分支** | `! [rejected] ... (fetch first)` 说明远端有新提交；本地未推送提交 rebase 到远端之上即可，保留远端提交、无需 force |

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

# 内网域名当前能否解析（VPN 连上后再测；失败时给脚本加 --dns）
getent hosts <git-host> || echo "DNS fail"
```

判据：`ProxyCommand` 指向的本地端口**没有任何监听** → 它是死代理，VPN 通了以后要跳过它。

### 1.3 直接连内网的常规做法什么时候失效

| 情况 | 结果 |
|---|---|
| 父 netns 有 `CAP_NET_ADMIN` | 直接运行 VPN 客户端即可，本 skill 非必需 |
| 父 netns 没 `NET_ADMIN`，但 `unshare -Urn` 可用 | 用本 skill 的用户命名空间方案 |
| 用户命名空间被内核禁用（`unshare` 报 Operation not permitted） | 需要宿主机放开权限，或换到有权限的机器/容器 |
| 已有可用的本机代理隧道（`ProxyCommand` 指向的端口在监听） | 先试常规 `git clone` / `git pull` / `git push`，不必连 VPN |

## 2. 标准流程（推荐直接用脚本）

### 2.1 准备凭据

按 VPN 客户端要求的变量名，把密码读入环境变量（下面 `<PASSWORD_ENV>` 换成实际变量名）。推荐把密码存成本机 600 权限文件，**不要**放进仓库、脚本或命令行历史：

```bash
# 一次性写入（输入不回显，也不进 shell history）
install -d -m 700 "$HOME/.config/univpn"
read -rsp 'VPN password: ' p; echo
printf '%s' "$p" > "$HOME/.config/univpn/pass"; unset p
chmod 600 "$HOME/.config/univpn/pass"
```

之后脚本用 `--vpn-pass-file` 读取该文件并自动 `export` 到环境变量（默认 `UNIVPN_PASS`，可用 `--vpn-pass-env` 改）；凭据不会出现在命令行参数里。本仓库的 `~/bin/univpn-connect.sh` 也会在 `UNIVPN_PASS` 未设置时自动读 `~/.config/univpn/pass`。

临时用环境变量也可以：

```bash
read -rsp 'VPN password: ' <PASSWORD_ENV>; echo
export <PASSWORD_ENV>
```

### 2.2 一条命令完成：连 VPN → 内网 DNS → 执行 Git 命令

在本项目仓库根目录执行（本环境实测可用的完整命令）：

```bash
cd /root/workspace/starvla
bash /root/workspace/agent-skills/univpn-git/push_via_vpn_ns.sh \
  --vpn-connect "$HOME/bin/univpn-connect.sh" \
  --vpn-disconnect "$HOME/bin/univpn-disconnect.sh" \
  --vpn-cleanup 'pkill -x UniVPNCS || true' \
  --vpn-iface cnem_vnic \
  --dns 10.10.210.1 \
  --vpn-pass-file "$HOME/.config/univpn/pass" \
  --ssh-direct \
  --workdir /root/workspace/starvla \
  -- git push origin dev/Alex_ali_h200
```

通用模板（换其它仓库/分支时改参数）：

```bash
bash <skills>/univpn-git/push_via_vpn_ns.sh \
  --vpn-connect "$HOME/bin/<vpn-connect>" \
  --vpn-disconnect "$HOME/bin/<vpn-disconnect>" \
  --vpn-cleanup 'pkill -x UniVPNCS || true' \
  --vpn-iface <vpn-iface> \
  --dns <vpn-dns> \
  --vpn-pass-file "$HOME/.config/univpn/pass" \
  --ssh-direct \
  -- <git-command...>
```

`--dns` 不是必填：如果 VPN 客户端连接时会自动改写 `/etc/resolv.conf`，先省略它，用 `-- getent hosts <git-host>` 或直接跑 git 命令验证；解析不了再加。不写最后的命令时，脚本只在 Git 仓库内默认执行 `git push`，否则报错要求显式传命令。

脚本内部做五件事：

1. 用 `unshare -Urn` 启动子进程（新的 user + net namespace）。
2. 父进程用 `slirp4netns --userns-path=/proc/<child>/ns/user <child> tap0` 给子空间接出网口；子进程等 `tap0` 出现。
3. 若传了 `--vpn-pass-file`，把 600 权限文件内容读入环境变量；随后在子空间内执行 `--vpn-connect`，检查 `--vpn-iface` 已创建；有 `--dns` 时临时写 `/etc/resolv.conf`。
4. 在子空间内运行命令；退出时子空间执行 `--vpn-disconnect` / `--vpn-cleanup`。
5. 父进程在子进程退出后杀掉 `slirp4netns` 并恢复 `/etc/resolv.conf`（同时清理 UniVPN DNS 残留块）。

### 2.3 clone 内网仓库

在目标父目录执行：

```bash
cd <parent-dir>
bash <skills>/univpn-git/push_via_vpn_ns.sh \
  --vpn-connect "$HOME/bin/<vpn-connect>" \
  --vpn-disconnect "$HOME/bin/<vpn-disconnect>" \
  --vpn-cleanup 'pkill -x UniVPNCS || true' \
  --vpn-iface <vpn-iface> \
  --vpn-pass-file "$HOME/.config/univpn/pass" \
  --ssh-direct \
  -- git clone --progress git@<git-host>:<group>/<repo>.git <repo-dir>
```

常见变体（参数放在 `--` 之后，由 `git` 自己解析）：

| 需求 | 写法 |
|---|---|
| 直接克隆指定分支 | `-- git clone --progress -b <branch> git@<git-host>:<group>/<repo>.git <repo-dir>` |
| 仓库很大，只要当前快照 | `-- git clone --progress --depth 1 git@<git-host>:<group>/<repo>.git <repo-dir>` |
| 仓库很大，暂不下载所有 blob | `-- git clone --progress --filter=blob:none git@<git-host>:<group>/<repo>.git <repo-dir>`（要求服务端支持 partial clone） |
| 跳过 LFS 下载，clone 后单独拉 | `GIT_LFS_SKIP_SMUDGE=1` 加在命令前，clone 完再在 VPN 内执行 `git lfs pull` |
| 已验证权限/路径，只想快速看远端分支 | `-- git ls-remote --heads git@<git-host>:<group>/<repo>.git` |
| clone 到指定父目录 | 命令里加 `--workdir <parent-dir>`，省去 `cd` |

大仓库 clone 可能在 95%+ 停留很久（大对象/大文件），并且 `git clone` 不支持断点续传；**不要给过短的超时**，放后台跑并观察 `.git` 体积或 `--progress` 输出。被中断后目标目录会被清理，重试前先确认路径不存在。

clone 完成后的验收与分支检查：

```bash
git -C <repo-dir> status -sb
git -C <repo-dir> remote -v
git -C <repo-dir> branch -r
git -C <repo-dir> log -1 --oneline
```

如果发现当前分支只有 README 之类的占位文件，通常说明代码在其它分支：`git branch -r` 找到目标分支后，在 `<repo-dir>` 里执行

```bash
git checkout -b <branch> --track origin/<branch>
```

或重新用 `-b <branch>` clone。

### 2.4 fetch / pull / push / 其它 Git 命令

```bash
# 在仓库目录里直接跑
cd <repo-dir>
bash <skills>/univpn-git/push_via_vpn_ns.sh \
  --vpn-connect "$HOME/bin/<vpn-connect>" --vpn-iface <vpn-iface> --ssh-direct \
  -- git pull --ff-only

# 或者不 cd，用 --workdir（会先校验目录，再连 VPN）
bash <skills>/univpn-git/push_via_vpn_ns.sh \
  --vpn-connect "$HOME/bin/<vpn-connect>" --vpn-iface <vpn-iface> --ssh-direct \
  --workdir <repo-dir> -- git fetch origin

# push 某个分支
bash <skills>/univpn-git/push_via_vpn_ns.sh \
  --vpn-connect "$HOME/bin/<vpn-connect>" --vpn-iface <vpn-iface> --ssh-direct \
  --workdir <repo-dir> -- git push origin <branch>
```

`--ssh-direct` 已经带 `StrictHostKeyChecking=accept-new` 和 SSH keepalive，适合长连接 clone/fetch。

### 2.5 推送被拒：同步远端

`git push` 返回 `fetch first` / `non-fast-forward` 时，说明远端分支在你上次 fetch 后前进了：

```bash
# 在 VPN 内拉取（也可以本地先 fetch 完再退出）
bash <skills>/univpn-git/push_via_vpn_ns.sh \
  --vpn-connect "$HOME/bin/<vpn-connect>" --vpn-iface <vpn-iface> \
  --dns <vpn-dns> --workdir <repo-dir> -- git fetch origin

git -C <repo-dir> log --oneline HEAD..origin/<branch>   # 远端新增了什么
git -C <repo-dir> rebase origin/<branch>                # 把本地未推送提交放到远端之上
# 有冲突就解决并 git rebase --continue；验证后再走 §2.2 push
git -C <repo-dir> push origin <branch>
```

如果远端那个提交是别人推的，**不要** `--force` 覆盖；rebase 只重放自己的未推送提交，最终仍是普通 fast-forward。只有确认分支由自己独占且已推送历史需要重写时，才考虑 `--force-with-lease`。

### 2.6 核心原理（不用脚本时手工拆解）

```bash
# 父 netns：起子命名空间，里面连 VPN 并执行 git 命令
unshare -Urn bash -c '
  while ! ip link show tap0 >/dev/null 2>&1; do sleep 0.5; done
  bash -c "<vpn-connect-cmd>"                  # 需要能读到密码环境变量
  ip -brief addr show <vpn-iface>
  printf "nameserver <vpn-dns>\n" > /etc/resolv.conf
  GIT_SSH_COMMAND="ssh -o ProxyCommand=none -o StrictHostKeyChecking=accept-new" \
    git clone --progress git@<git-host>:<group>/<repo>.git <repo-dir>
' &
child=$!

# 父 netns：必须在这里跑 slirp，并用 --userns-path 挂到子进程
sleep 1
slirp4netns --configure --mtu=65520 --disable-host-loopback \
  --userns-path="/proc/$child/ns/user" "$child" tap0 &
wait "$child"
```

手工版没有清理与 resolv 恢复；正式使用请走 §2.2 的脚本。

### 2.7 验收清单

```bash
# 仓库/分支状态（clone 或 pull/push 后）
git -C <repo-dir> status                                     # 工作区干净
git -C <repo-dir> remote -v                                  # origin 指向内网地址
git -C <repo-dir> rev-list --left-right --count origin/<branch>...HEAD   # 期望 0 0
git -C <repo-dir> log -1 --oneline                           # HEAD 符合预期

# 环境清理
ip -brief addr show <vpn-iface> 2>/dev/null                  # 父 netns 里应为空（VPN 只活在子空间）
ps -eo pid,cmd | grep -E '[s]lirp4netns|[U]niVPNCS'          # 期望无残留
cat /etc/resolv.conf                                         # 应恢复为连接前的 DNS，且没有 UniVPN 残留块
```

clone 成功时最后一行输出应类似 `Resolving deltas: 100% (...), done.`；push 成功时输出应类似 `old..new  <branch> -> <branch>`；如果看到 `Everything up-to-date`，说明本地没有待推送提交。

## 3. 脚本参数速查

`bash <skills>/univpn-git/push_via_vpn_ns.sh --help` 可随时查看完整说明。

| 参数 | 环境变量 | 说明 |
|---|---|---|
| `--vpn-connect <cmd>` | `VPN_CONNECT` | 必填；子空间内执行的 VPN 连接命令 |
| `--vpn-disconnect <cmd>` | `VPN_DISCONNECT` | 退出时断开 VPN 的命令 |
| `--vpn-cleanup <cmd>` | `VPN_CLEANUP` | 断开后额外清理（如 `pkill -x UniVPNCS`） |
| `--vpn-iface <name>` | `VPN_IFACE` | 连接后必须存在的 VPN 网卡；默认 `cnem_vnic`，传 `''` 跳过检查 |
| `--vpn-pass-file <path>` | `VPN_PASS_FILE` | 从本机绝对路径文件读密码到环境变量（文件应为 600；不经过命令行） |
| `--vpn-pass-env <name>` | `VPN_PASS_ENV` | 存放密码的环境变量名；默认 `UNIVPN_PASS` |
| `--dns <ip>` | `VPN_DNS` | 命令运行期间临时使用的内网 DNS |
| `--workdir <dir>` | `WORKDIR` | 命令运行目录；连 VPN 前先校验存在，适用于 clone 的父目录或已有仓库 |
| `--slirp-iface <name>` | `SLIRP_IFACE` | slirp 创建的 TAP 名，默认 `tap0` |
| `--wait <sec>` | `VPN_WAIT_SEC` | 等 TAP 出现的秒数，默认 `30` |
| `--ssh-direct` | `VPN_SSH_DIRECT=1` | 设置 `GIT_SSH_COMMAND`，绕过失效的 `ProxyCommand`，并带 host key accept-new 与 keepalive |
| `-- <command...>` | — | 在子空间执行的命令；默认仅在 Git 仓库内执行 `git push`，否则必须显式传 |

`git` 自己的参数（`-b`、`--depth`、`--filter`、`--progress` 等）全部写在 `--` 之后。退出码：命令成功返回其自身退出码；参数/工具缺失返回 `2`；子空间初始化或 VPN 网卡检查失败返回 `1`。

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
| clone 完 `<repo-dir>` 里只有 README | 默认分支不是代码分支；`git -C <repo-dir> branch -r` 找分支，`git checkout -b <branch> --track origin/<branch>` 或 clone 时加 `-b <branch>` |
| clone 到 97% 停留很久，或被 timeout 杀掉 | 仓库里有大对象；`--progress` 看总量、给足时间并后台跑；只读快照可 `--depth 1`，需要历史可 `--filter=blob:none`。clone 不支持续传，被杀后目标目录会被删除 |
| clone 中断后目标目录不存在 | `git clone` 失败会自动清理；确认非误删后重试即可 |
| clone 成功但第二天 `git pull/push` 又 `Connection refused` / 域名解析失败 | VPN 已断或 SSH 代理仍指向死端口；重新走本 skill。`core.sshCommand` / `GIT_SSH_COMMAND` 只能绕开本机代理，不能替代 VPN |
| clone 卡在 LFS / 大文件下载 | 先 `GIT_LFS_SKIP_SMUDGE=1` clone，再在 VPN 内 `git lfs pull`；内网 LFS 服务器同样需要 VPN |
| `--depth 1` 后发现需要完整历史 | 在 VPN 内执行 `git fetch --unshallow` |
| `! [rejected] ... (fetch first)` | 远端有新提交；按 §2.5 fetch + rebase，不要直接强推 |
| 命令跑完 VPN 进程还在 / 网络空间不消失 | 子空间里的后台 VPN 客户端没清掉；加 `--vpn-cleanup`，或退出后按 PID 杀掉残留进程 |
| 退出后 DNS 被改坏 / 残留 `#UniVPN DNS` 块 | `/etc/resolv.conf` 被共享；用脚本的 `--dns`（自动恢复并清理 UniVPN 残留块）或手工恢复备份 |
| `unshare: unshare failed: Operation not permitted` | 内核/容器禁用了用户命名空间；需要宿主机放开，或换有权限的节点 |
| `slirp4netns: command not found` | 安装 `slirp4netns`；旧版本若不支持 `--userns-path` 需升级 |
| `ip link add ... Operation not permitted`（父空间） | 这就是权限根因；不是命令写错，不要在父空间继续折腾 VPN 路由 |

## 5. 为什么不用其它替代方案

| 方案 | 为什么不选 |
|---|---|
| 在父 netns 反复重连 VPN | 没有 `CAP_NET_ADMIN`，永远到不了“创建网卡”那一步，只会消耗认证次数 |
| 直接 `sudo` 提权 | 能力上限（bounding set）在容器启动时就已确定，`sudo` 无法补回 `NET_ADMIN` |
| 在子空间里直接跑 `slirp4netns` | 它的出网 socket 也在子空间里，会从 tap 绕回自己，连接超时 |
| 直接 `git clone` / `git pull` / `git push` 走已有的 `ProxyCommand` | 需要该隧道端口真的在监听；若 `ss -tlnp` 看不到端口，先走 VPN |
| 用内网 GitLab 的 HTTPS zip 包代替 clone | 没有 `.git` 历史和远端配置，不能 pull/push；同样需要先连 VPN，只适合只读快照 |
| 强推覆盖远端提交 | 共享分支上会抹掉别人的提交；用 fetch + rebase 保留远端历史 |

## 6. 项目约定（已按本机环境填写）

| 项 | 本项目的值 |
|---|---|
| 内网 Git 主机 | `gitlab.zerith.com` |
| VPN 连接命令 | `$HOME/bin/univpn-connect.sh` |
| VPN 断开 / 清理命令 | `$HOME/bin/univpn-disconnect.sh` / `pkill -x UniVPNCS \|\| true` |
| VPN 网卡名 | `cnem_vnic` |
| 内网 DNS | `10.10.210.1` |
| SSH 配置里是否要绕过 `ProxyCommand` | 是，死代理端口 `127.0.0.1:64500`（用 `--ssh-direct` 绕过） |
| 默认推送分支 | `dev/Alex_ali_h200` |
| 常用仓库地址 | `git@gitlab.zerith.com:researchteam/starvla.git` |
| clone 的默认父目录 | `/root/workspace` |
| 凭据环境变量名 | `UNIVPN_PASS` |
| 本机凭据文件（推荐，chmod 600） | `$HOME/.config/univpn/pass` |
