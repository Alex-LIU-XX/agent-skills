---
record_type: training-status
training_name: {{training_name_yaml}}
status: {{status_yaml}}
start_time: {{start_time_yaml}}
end_time: {{end_time_yaml}}
planned_duration_s: {{planned_duration_s_yaml}}
gpus: {{gpus_yaml}}
gpu_type: {{gpu_type_yaml}}
owner: {{owner_yaml}}
platform: {{platform_yaml}}
objective: {{objective_yaml}}
command: |
{{command_yaml_block}}
plan: |
{{plan_yaml_block}}
queue_note: {{queue_note_yaml}}
progress: {{progress_yaml}}
log_path: {{log_path_yaml}}
notes: {{notes_yaml}}
keep: {{keep_yaml}}
created_at: {{created_at_yaml}}
updated_at: {{updated_at_yaml}}
---
# 训练状态 · {{training_name}}

> 临时状态文档，由 `training-status` skill 自动生成；训练结束后自动清理，请勿手工修改。

## 1. 基本信息

| 项目 | 内容 |
| --- | --- |
| 训练名称 | {{training_name}} |
| 当前状态 | {{status_label}} |
| 启动 / 提交时间 | {{start_time_display}} |
| 结束时间 | {{end_time_display}} |
| 已运行 / 总时长 | {{duration_display}} |
| 计划时长 | {{planned_display}} |
| 预计剩余 / 预计结束 | {{eta_display}} |
| 使用 GPU | {{gpu_display}} |
| 负责人 | {{owner_display}} |
| 平台 / 队列 | {{platform_display}} |
| 训练目标 | {{objective_display}} |
| 当前进度 | {{progress_display}} |

## 2. 执行命令

```bash
{{command}}
```

## 3. 训练规划

{{plan}}

## 4. 排队与并发

| 任务 | 状态 | GPU | 启动时间 | 预计结束 |
| --- | --- | --- | --- | --- |
{{queue_rows}}

排队结论：{{queue_summary}}

队列备注：{{queue_note_display}}

## 5. 关联信息

- 日志 / 产物：{{log_path_display}}
- 备注：{{notes_display}}
- 最后更新：{{updated_at_display}}
