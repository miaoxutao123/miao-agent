# 设备用电报告示例

本目录是 Beta 5 四模型能耗工程的主代理修订版，使用 Python 3 标准库。保留模型候选的模块边界，修订计费时长、极限日期和 CSV 功率字段的验证。只用于软件测试，未用于实际账单。

## 试用

在此目录打开 Python 3.11 或以上解释器。

```python
from report import summarize
from alerts import streaks

text = """device,start,end,watts
Pump,2024-02-29 23:00,2024-03-01 01:00,1000
"""
print(summarize(text, 80))
print(streaks(text, 80, 50))
```

两天各用 1 千瓦时，每天 80 分。总计 160 分，连续两天超过 50 分。使用半开时间区间，按设备和自然日累计瓦分钟，再按日四舍五入到整数分。时间无时区。相同记录去重，冲突记录拒绝。

- `meter.parse` 处理严格 CSV 与重叠区间。
- `billing.daily` 计算每日用量和费用。
- `report.summarize` 输出明细、合计及峰值日。
- `alerts.streaks` 输出连续至少两天、严格超过阈值的区间。

原始 26 项核心和 10 项增量题在模型第二次返工后已通过。额外检查发现整数算术、最大日期和输入边界问题。这里的代码经主代理修订，原题和 5 项补充检查均通过。