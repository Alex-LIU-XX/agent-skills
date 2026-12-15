# 存储规范

> 本文件是本项目**具体存储路径与存放规则的唯一真源**。
> 由 `storage-planning` skill 首次使用时与使用者确认后生成；之后所有落位、整理、校验都先读本文件。
> 修改规范时**先改本文件，再动目录**；改完同步更新文末变更记录。
> 注意：本文件包含本机具体路径，属于本地配置；请勿提交到公开仓库或同步给外部。

## 1. 存储根目录

- **根目录**：`{{ROOT}}`
- **适用环境 / 挂载说明**：{{ENV_NOTE}}

## 2. 顶层目录结构

```text
{{ROOT}}/
{{TIER_TREE}}
```

顶层只允许 {{TIERS_INLINE}}；如确有其他合法顶层目录，先在本文件登记，再填进下方 `storage-config` 的 `extras`。

## 3. 分类规则

| 内容类型 | 归入目录 | 判定示例 |
|---|---|---|
{{CLASSIFICATION_ROWS}}

## 4. 命名规则

{{NAMING_RULES}}

## 5. 豁免与特例

{{EXEMPTIONS}}

## 6. 硬约束

{{HARD_CONSTRAINTS}}

## 7. 机器可读配置（校验脚本读取）

```storage-config
root={{ROOT}}
tiers={{TIERS}}
extras={{EXTRAS}}
forbidden_prefixes={{FORBIDDEN_PREFIXES}}
check_depth={{CHECK_DEPTH}}
check_broken_symlinks={{CHECK_BROKEN}}
ignore={{IGNORE}}
weights_tiers={{WEIGHTS_TIERS}}
datasets_tiers={{DATASETS_TIERS}}
```

## 8. 变更记录

| 日期 | 变更 | 原因 |
|---|---|---|
| {{DATE}} | 初始版本 | 首次配置（由 `init_storage_doc.sh` 生成） |
