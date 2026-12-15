# 训练状态看板

> 临时公共状态页，由 `training-status` skill 自动生成；训练完成后自动清理。请勿手工修改。
> 最后更新：{{updated_at}}

## 1. 结论

- 正在训练：{{conclusion_training}}
- 训练内容：{{conclusion_objective}}
- 计划与时长：{{conclusion_plan}}
- 使用 GPU：{{conclusion_gpu}}
- 排队情况：{{conclusion_queue}}
- 最近一次：{{conclusion_last}}

## 2. 进行中 / 排队中

| 训练名称 | 状态 | GPU | 启动时间 | 已运行 | 预计剩余 / 结束 | 详情 |
| --- | --- | --- | --- | --- | --- | --- |
{{active_rows}}

## 3. 最近一次训练

| 训练名称 | 状态 | 启动时间 | 结束时间 | 训练时长 | GPU | 结果 |
| --- | --- | --- | --- | --- | --- | --- |
{{last_rows}}

## 4. 记录文件

- 本地目录：`{{local_dir}}`
- 公共目录：`{{public_dir}}`
