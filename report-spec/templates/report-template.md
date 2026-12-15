---
title: "{{标题：与正文一级标题一致}}"
category: "{{顶层桶名：projects | guides | perf | ...}}"
doc_type: "{{reproduction|testing|optimization|smoke|knowledge|release|incident|guide|index|survey}}"
model: "{{projects 必填：pi05 | qwenpi | pi06 | cross；通用桶填 null}}"
environment: "{{projects 必填：knowledge | simulation | real-robot | cross；通用桶填 null}}"
date: {{YYYY-MM-DD}}
status: draft
author: "{{作者}}"
tags: []
related:
  commits: []
  paths: []
supersedes: null
superseded_by: null
conventions_exempt: null
---

# {{标题}}

> 一句话结论：{{含数字或明确判定，不写「效果良好」这类表述}}。

<!--
用法：
  cp <skills>/report-spec/templates/report-template.md docs/projects/<model>/<environment>/<topic>/<slug>_<date>.md
  或 cp ... docs/<bucket>/<slug>_<date>.md（通用桶：model/environment 填 null）
  然后替换所有 {{…}} 占位符；提交前 grep -n "{{" 应为空。
  category 必须等于相对 docs/ 的第一段目录名；model/environment 必须与 projects/ 下路径一致。
  不适用的章节保留标题并写「不适用：原因」，不要删标题、不要改标题名。
-->

**目录**

- [1. 摘要](#1-摘要)
- [2. 元信息](#2-元信息)
- [3. 背景与目标](#3-背景与目标)
- [4. 方法与过程](#4-方法与过程)
- [5. 结果](#5-结果)
- [6. 结论](#6-结论)
- [7. 问题、风险与未覆盖项](#7-问题风险与未覆盖项)
- [8. 后续工作](#8-后续工作)
- [9. 附录](#9-附录)

---

## 1. 摘要

<!-- 3–5 条，每条独立可引用，必须带数字 -->

- {{结论 1，含数值 + 单位 + 样本量}}
- {{结论 2}}
- {{结论 3}}

## 2. 元信息

| 项目 | 值 |
| --- | --- |
| 代码版本 | `{{commit hash}}`（分支 `{{branch}}`） |
| 环境 | {{python / torch / transformers / lerobot 等版本}} |
| 硬件 | {{GPU 型号与显存 / CPU / 内存}} |
| 数据 | {{数据集名称、版本、规模}} |
| 日期 | {{YYYY-MM-DD}} |
| 耗时 | {{总耗时 / 单次耗时}} |
| 复跑入口 | `{{脚本或命令}}` |

## 3. 背景与目标

<!-- 要回答的问题 1–3 条；每条配可判定的验收标准 -->

1. 问题：{{…}}　验收标准：{{满足什么算通过}}
2. 问题：{{…}}　验收标准：{{…}}

## 4. 方法与过程

<!-- 可复制执行的命令；注明工作目录与前置条件 -->

工作目录：仓库根 `<repo>/`；前置条件：{{环境已装 / 权重已下载}}。

```bash
{{命令 1}}
{{命令 2}}
```

关键参数：

| 参数 | 值 | 说明 |
| --- | --- | --- |
| {{name}} | {{value}} | {{why}} |

## 5. 结果

<!-- 表格优先；每个数字带单位与样本量；对比须同条件；图配 caption -->

| 指标 | 基线 / 声称 | 本次实测 | 差异 | 条件 |
| --- | --- | --- | --- | --- |
| {{metric}} | {{value}} | {{value}}（n={{n}}） | {{delta}} | {{硬件/配置}} |

![{{caption：这张图要看什么}}](assets/{{slug}}_{{date}}/{{figure}}.png)

## 6. 结论

<!-- 逐条回应第 3 节；明确成功 / 部分成功 / 失败 -->

| 目标 | 结论 | 依据 |
| --- | --- | --- |
| {{问题 1}} | ✅ 达成 / ⚠️ 部分 / ❌ 未达成 | {{对应表格或图}} |

## 7. 问题、风险与未覆盖项

- 已知问题：{{…}}
- 风险：{{…}}
- 未覆盖：{{没跑的部分，写清原因}}

## 8. 后续工作

| 优先级 | 事项 | 验证方式 |
| --- | --- | --- |
| P0 | {{…}} | {{怎么算做完}} |

## 9. 附录

### 9.1 证据文件

| 文件 | 内容 |
| --- | --- |
| `assets/{{slug}}_{{date}}/{{file}}` | {{说明}} |

### 9.2 原始日志

{{路径，或贴关键片段}}

### 9.3 参考链接

- {{标题}}：{{URL}}（访问日期 {{YYYY-MM-DD}}）
