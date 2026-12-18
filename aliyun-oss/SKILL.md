---
name: aliyun-oss
description: 阿里云对象存储（OSS）检索与传输：列桶/列目录、按名字或内容找文件、查看元信息/预览文本、上传/下载/断点续传/整目录同步、生成临时链接与删除。当用户说「在阿里云找…」「阿里云 OSS」「oss://」「上传到阿里云」「从阿里云下载」「列出阿里云的文件/桶」「云端有没有某个文件」时使用。
---

# aliyun-oss：阿里云对象存储检索与传输

需要一个**零依赖**、凭证不落仓库、能跨区域自动路由的 OSS 操作入口：找东西（按名/按内容）、看内容、上传、下载、删改都在一个脚本里完成。

配套脚本：`oss_cloud.py`（与本文同目录，只依赖 Python 3 标准库）。
下文 `<skill-dir>` 指本 skill 所在目录，即 `oss_cloud.py` 的父目录。

## 0. 铁律 / 核心判据

1. **凭证不落仓库、不打印明文**：AK/SK 只存在 `$HOME/.ossenv`（`chmod 600`）或环境变量 `OSS_ACCESS_KEY_ID` / `OSS_ACCESS_KEY_SECRET`。只允许打印「已配置/缺失」和长度，**任何输出、日志、提交里都不得出现 AK/SK 明文**。反例：`cat ~/.ossenv`、把凭证明文贴进报告。
2. **先定位、后读取、再传输**：先用 `ls` / `find` / `stat` 确认 key 与大小，再 `cat` / `get`；不盲拉几十 GB。下载前看大小量级是否合理。
3. **403 不等于「没数据」**：`AccessDenied`（尤其 `The bucket you access does not belong to you`）表示**桶存在但当前 AK 没权限**，不是空桶，也不是 AK 写错了。不要拿别的云凭证反复试，直接如实告诉用户哪个桶/前缀被拒。
4. **写操作有边界**：只在用户指定或约定的桶/前缀下写入；删除默认只预演，必须显式 `--yes` 才执行；不删不属于本次任务的数据。
5. **下载幂等 + 断点续传**：本地已存在且大小一致 → 跳过；中断保留 `.part`，重跑自动续传；校验大小一致才原子改名，半成品不当作成品。
6. **大文件走分片**：单文件默认 ≥64MiB 自动分片上传（16MiB/片），脚本内置重试；上传前确认本地文件存在且大小正常。
7. **内容检索有上限**：`find --content` 默认只扫 ≤1MiB 的文本类对象、最多扫 5000 个候选；先用 `--prefix` / `--ext` / `--glob` 缩小范围，不要全桶盲扫大二进制。
8. **区域自动路由**：脚本通过 ListBuckets 拿到每个桶的 `ExtranetEndpoint` 并缓存；同 VPC 内可加 `--internal` 走内网。手动 `--endpoint` 只用于兜底或强制覆盖。

## 1. 标准流程（可直接复制的命令）

### 1.1 检查凭证与连通性

```bash
python3 <skill-dir>/oss_cloud.py check
```

- 凭证文件不存在时，**向用户要 AK/SK**，写入 `$HOME/.ossenv` 并 `chmod 600`，格式：

```bash
OSS_ACCESS_KEY_ID=<ak>
OSS_ACCESS_KEY_SECRET=<sk>
# 可选：OSS_ENDPOINT=https://oss-cn-beijing.aliyuncs.com
```

- 写完后重跑 `check`，应看到「连通性: OK」和桶列表；输出不含明文。
- 只想看凭证是否就位（不打印值）：

```bash
test -f "$HOME/.ossenv" && echo "凭证文件: 有 ($(stat -c '%a' "$HOME/.ossenv"))" || echo "凭证文件: 无"
```

### 1.2 找东西

```bash
# 列所有桶（含区域 endpoint）
python3 <skill-dir>/oss_cloud.py buckets

# 列桶根/某前缀（默认只一层，DIR 为目录）
python3 <skill-dir>/oss_cloud.py ls oss://<bucket>/
python3 <skill-dir>/oss_cloud.py ls oss://<bucket>/<prefix>/ --limit 50
python3 <skill-dir>/oss_cloud.py ls oss://<bucket>/<prefix>/ -r -l   # 递归 + 大小/时间

# 按对象名搜索（默认跨所有桶；不可访问的桶自动跳过并汇总）
python3 <skill-dir>/oss_cloud.py find <关键词> --limit 20
python3 <skill-dir>/oss_cloud.py find <关键词> --bucket <bucket> --prefix <prefix>/ --ext .json
python3 <skill-dir>/oss_cloud.py find --glob '*.parquet' --bucket <bucket> --max-scan 20000

# 按内容搜索（文本类小对象；输出命中行号）
python3 <skill-dir>/oss_cloud.py find <文本关键词> --prefix oss://<bucket>/<prefix>/ --content
python3 <skill-dir>/oss_cloud.py find --regex '<正则>' --prefix oss://<bucket>/<prefix>/ --content

# 查看单个对象元信息 / 预览文本
python3 <skill-dir>/oss_cloud.py stat oss://<bucket>/<key>
python3 <skill-dir>/oss_cloud.py cat oss://<bucket>/<key>
```

判读要点：
- `find` 的汇总行写到 stderr（`扫描 N 个桶 / M 个对象，命中 K 个`），命中结果写到 stdout；需要机器解析加 `--json`。
- 命中被截断时按提示调大 `--limit` / `--all` / `--max-scan`，或缩小 `--prefix`。
- `cat` 默认拒绝 >2MiB 的对象（`--max-bytes` 可调），大文件先 `get`。

### 1.3 下载

```bash
# 单文件（默认幂等 + 断点续传；dest 省略则落到当前目录同名）
python3 <skill-dir>/oss_cloud.py get oss://<bucket>/<key> ./local/path

# 整前缀下载（保留相对目录结构，并发 4）
python3 <skill-dir>/oss_cloud.py get oss://<bucket>/<prefix>/ ./local_dir --recursive

# 强制重下 / 保留 mtime
python3 <skill-dir>/oss_cloud.py get oss://<bucket>/<key> ./dst --no-resume --preserve-mtime
```

输出里 `[跳过]` 或「跳过（本地已完整）」表示本地已有同大小文件；失败返回非 0 并保留 `.part` 供续传。

### 1.4 上传

```bash
# 单文件（>=64MiB 自动分片）
python3 <skill-dir>/oss_cloud.py put ./local_file oss://<bucket>/<key>

# 上传目录（保留相对路径）
python3 <skill-dir>/oss_cloud.py put ./local_dir oss://<bucket>/<prefix>/

# 建目录标记
python3 <skill-dir>/oss_cloud.py mkdir oss://<bucket>/<prefix>/
```

### 1.5 其他

```bash
# 生成限时签名下载链接
python3 <skill-dir>/oss_cloud.py url oss://<bucket>/<key> --expires 3600

# 删除：默认只预演并返回非 0，确认后加 --yes
python3 <skill-dir>/oss_cloud.py rm oss://<bucket>/<key>
python3 <skill-dir>/oss_cloud.py rm oss://<bucket>/<key> --yes
python3 <skill-dir>/oss_cloud.py rm oss://<bucket>/<prefix>/ --recursive --yes
```

## 2. 命令速查

| 命令 | 作用 | 关键参数 |
|---|---|---|
| `check` | 凭证/连通性/桶列表 | `--json` |
| `buckets` | 列出账号下所有桶及区域 | `--json` |
| `ls <oss://bucket/prefix>` | 列目录/对象 | `-r` 递归、`-l` 大小+时间、`--limit N`、`--all`、`--json` |
| `find <kw>...` | 按名/按内容搜索，默认跨桶 | `--bucket`、`--prefix`、`--ext`、`--glob`、`--regex`、`--content`、`--limit`、`--max-scan`、`--jobs`、`--json` |
| `stat <uri>` | 对象元信息（大小/ETag/时间/类型/元数据） | `--json` |
| `cat <uri>` | 输出文本内容 | `--max-bytes` |
| `get <uri> [dest]` | 下载对象或整前缀，断点续传 | `-r`、`--no-resume`、`--preserve-mtime`、`--jobs` |
| `put <local> <uri>` | 上传文件或目录（大文件分片） | `--jobs`、`--progress` |
| `mkdir <uri>` | 创建目录标记对象 | — |
| `rm <uri>` | 删除对象或前缀（预演优先） | `-r`、`--yes` |
| `url <uri>` | 临时签名 GET 链接 | `--expires` |

全局参数：`--endpoint <url>`（强制 endpoint）、`--internal`（内网 endpoint）、`--timeout <秒>`。
退出码：`0` 成功；`1` OSS/网络/删除预演未确认；`2` 用法或凭证缺失。

## 3. 常见踩坑

| 现象 | 原因与处理 |
|---|---|
| `403 AccessDenied: The bucket you access does not belong to you` | 桶名存在但当前 AK 对该桶无权限（ListBuckets 能列出 ≠ 有桶级读写权限）。只访问有权限的桶/前缀，并把被拒桶名反馈给用户；不要换别家 AK 硬试 |
| `403 SignatureDoesNotMatch` | 本机时钟偏差（校准 NTP）或自写签名把查询参数/子资源处理错了；直接用本脚本。注意 `continuation-token` 等参数在 V1 签名里属于子资源，需要拼进 CanonicalizedResource |
| `403 InvalidAccessKeyId` / `AccessDenied` 且桶列表为空 | AK 失效/写错/被禁用；让用户核对或更换凭证，确认后只写 600 文件、不打印明文 |
| `IllegalLocationConstraint` / `NoSuchBucket` | endpoint 与桶所在区域不匹配。脚本会按桶的 `ExtranetEndpoint` 自动路由；手动 `--endpoint` 时选对区域 |
| 列桶成功但大部分桶 403 | ListAllMyBuckets 与桶级权限是两套权限；以单个桶 `ls` 结果为准，403 的桶归档为「不可访问」而非「空」 |
| 下载中断后重跑 | 自动读 `.part` 续传（Range）；只有大小与云端一致才原子改名。若对象被覆盖过（大小变了）会丢弃旧 `.part` 重下 |
| 上传大文件失败 | 脚本 >=64MiB 自动分片并重试，失败会 abort 分片任务；重跑 `put` 即可（覆盖式上传） |
| key 含中文/空格/`#`/`?` | 整个 URI 用单引号包住（`'oss://bucket/a b/中文.txt'`）；URL 编码由脚本负责，不要手工拼 |
| 内容搜索没结果 | 默认跳过二进制后缀且只扫 ≤1MiB 的文本对象；先 `--prefix` 缩范围，必要时 `--all-files` 或调大 `--max-content-bytes`。超大对象先 `get` 到本地再 grep |
| venv 里 `python3` 报 `ModuleNotFoundError` | 本脚本只用标准库，任意 Python 3.8+ 均可；换系统 `python3` 或项目解释器都行 |

## 4. 项目约定

> 以下为模板：填完删掉本行说明，只保留实际约定。

| 项 | 约定 |
|---|---|
| 默认桶与前缀 | `<bucket>` / `<prefix>/`（用户个人工作目录，写入只允许落在这里） |
| 只读/可写范围 | 可读写：`<rw-prefix>`；只读或不可访问：`<ro-or-denied>` |
| endpoint 偏好 | 默认公网自动路由；同 VPC 机器加 `--internal` |
| 凭证文件位置 | `$HOME/.ossenv`（`chmod 600`，不入库） |
