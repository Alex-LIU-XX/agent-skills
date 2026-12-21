# <实验名> 对比实验 Charter

> 跑之前填完；跑完之后不要改主指标、比较单位、停止规则和剔除规则。

## 0. 一句话结论（待填）

> 在 <范围/条件> 下，<A> 与 <B> 的 <主指标> 分别为 <数值> 和 <数值>（n=<trial 数>，95% CI <区间>）；差异 <大于/小于/不确定> 预先声明的实用阈值。

## 1. 问题与估计量

- 主问题：<一句话>
- 估计量：<比较单位> + <指标> + <A/B 对照> + <测量边界> + <条件范围>
- 这是：部署对比 / 机制对比 / 两者都做（分别列出）

## 2. 实验臂

| 臂 | 名称 | 权重/配置/实现 | commit + dirty | 备注 |
| --- | --- | --- | --- | --- |
| A | <baseline> | <path> | <hash> |  |
| B | <candidate> | <path> | <hash> |  |

## 3. 控制项（必须逐项核对）

| 因素 | A | B | 相同？ | 说明 |
| --- | --- | --- | --- | --- |
| 代码 commit + diff |  |  |  |  |
| 权重/训练数据 |  |  |  |  |
| 动作头/超参开关 |  |  |  |  |
| 输入形状/分辨率/相机/帧数 |  |  |  |  |
| 精度/量化/编译 |  |  |  |  |
| batch/并发/缓存/chunk |  |  |  |  |
| 硬件/驱动/功耗 |  |  |  |  |
| 随机种子 |  |  |  |  |

## 4. 主指标与判定

- 主指标：<metric>，单位 <unit>，方向 <lower/higher is better>
- 比较方式：<paired by ... / independent>
- 每条件 trial 数：<n>
- 实用阈值：<min effect>
- 判定规则：<CI 不含 0 且 |effect| >= threshold 才算“有实际意义的差异”；否则写“未检出……”>

## 5. 次指标（exploratory）

- <metric 1>
- <metric 2>
- <metric 3>

## 6. 负载与协议

- 输入集：<path>，样本数 <n>，固定方式 <hash/seed>
- batch/并发梯度：<list>
- warm-up：<数量>
- 计时边界：模型前向 / 服务端计算 / 端到端
- 顺序：固定 / 随机 block / ABBA
- 失败处理：OOM/timeout/NaN 如何记录与停止
- 预计耗时：<minutes>

## 7. 停止与剔除

- 固定跑满：<n> trials
- 停止条件：<OOM / 服务崩溃 / 预先声明的误差>
- 允许剔除的 trial：只有 <预先声明的失败类型>；其他一律保留
- 异常值处理：<不删 / 使用稳健统计 / 预先声明的规则>

## 8. 产物

| 产物 | 路径 |
| --- | --- |
| manifest | `<artifact>/manifest.json` |
| 原始 trial | `<artifact>/raw/*.csv` |
| 汇总 | `<artifact>/results/*.json` |
| 日志 | `<artifact>/logs/` |
| 报告 | `<report-dir>/<slug>_<date>.md` |
