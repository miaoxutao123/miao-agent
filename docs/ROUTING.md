# 并行任务的模型分配

`POST /v1/parallel/route` 对一份[并行任务图](PARALLEL.md)做只读预览。它读取模型目录和当前项目的质量历史，给每项任务填入执行模型 `model`，不启动任务、不向上游发起推理、不消耗重试额度。确认后再将返回的任务图交给 `POST /v1/parallel`。规划模型、复核模型和第二审模型仍按原设置选择。

## 预览并确认

在 `agentflow` 目录使用已连接项目服务的终端。先用 `python -m miao.cli models` 确认可用别名。下面的 `group.json` 采用[双模型示例配置](../gateway/config.routing.example.json)，示例价格只用于演示计算。

```json
{
  "message_id": "quota-01",
  "title": "更新两地配额和合计",
  "test_profile": "python_unittest",
  "routing": {
    "models": ["second", "first"],
    "complex": [],
    "input_tokens": 4096,
    "output_tokens": 1024,
    "max_cost_micros": 10000
  },
  "tasks": [
    {"id": "north", "text": "仅把 north.py 的 NORTH 设为 300。", "model": "second"},
    {"id": "south", "text": "仅把 south.py 的 SOUTH 设为 600。"},
    {"id": "total", "text": "把 total.py 的 TOTAL 更新为两个区域的和。", "depends_on": ["north", "south"]}
  ]
}
```

默认 Strata 项目只有 `qwen4`。使用该配置时将 `models` 改为 `["qwen4"]`，去掉示例中的固定 `model` 和费用上限。未设置单价时估算费用为 `null`。

```powershell
python -m miao.cli parallel route --file group.json | Set-Content -Encoding utf8 preview.json
Get-Content -Encoding utf8 preview.json
```

检查 `allocation.assignments` 中每项的模型、理由、样本数和预估费用。可以手工修改 `tasks[].model`。需要重算时，移除希望重新分配的模型字段，再运行预览。确认后执行 `python -m miao.cli parallel start --file preview.json`。启动时以任务中的模型为准，直接提交未分配的原图不会自动执行预览。

## 每项任务如何选模型

- `routing.models` 按基础到高级排列，别名不能重复。所有候选都必须在项目目录中可见且支持工具。手工固定的模型可以在名单之外，仍须满足可见性、工具、窗口和预算约束。无法使用固定模型时预览失败。
- `input_tokens` 和 `output_tokens` 是每项任务的共同估计值，默认分别为 4096 和 1024。若目录里的 `window_tokens` 大于 0 且装不下两项之和，则排除该模型。`0` 表示未配置静态窗口，运行中仍由网关预检。
- 普通任务优先采用预估费用最低的候选，同价按名单顺序。没有设置费用上限且候选中含未定价模型时，按名单顺序处理，避免把未知单价视为免费。
- 至少有两个直接依赖，或在 `routing.complex` 中列出 ID 的任务，优先采用平滑首过率高的候选。同分时优先选名单中更靠后的模型。平滑首过率为 `(首次通过次数 + 1) / (样本数 + 2)`，无样本时为 0.5。实际首过率 `first_pass_rate` 在无样本时为 `null`。统计使用项目最近 100 次同测试预设记录中有实际编辑、完整测试和明确首过结论的单执行模型样本，排除取消记录。这些历史记录仅供参考，不代表某个任务的成功概率。
- `allocation.models` 按别名返回样本数、实际首过率、平滑首过率、单项估算、分配数量及可选的排除原因 `excluded`。无历史数据时，上例将两地任务交给 `second`，将合计交给 `first`，预估总费用为 `1844 + 1844 + 6144 = 9832` 微单位。

上游限流期间，网关目录附带 `retry_at`，新的预览会将该模型暂时排除。若任务已经固定到被限流的模型，预览会说明原因并停止。刷新模型目录后可重新预览。计划中的执行者保持固定，另有[值守接管授权](PARALLEL.md)时只对替换成员生效。

## 费用边界

模型目录按别名返回 `price` 和 `window_tokens`。单价采用[网关计价规则](GATEWAY.md)，输入与输出的每百万 token 单价分别为 `input_micros_per_million` 与 `output_micros_per_million`。每项先合并输入、输出费用，再向上取整至本项目币种的微单位。任一已分配模型未定价，`allocation.estimated_cost_micros` 就为 `null`。

`max_cost_micros` 可省略。设置时仅使用有明确价格的模型，设为 0 时只有显式零价模型可用。系统先为固定模型和每个待分配任务的最低费用留足额度，再按拓扑顺序为困难任务选择剩余预算负担得起的首选项。若连最低费用也无法覆盖，会在预览时返回错误。

**预览上限只约束本次估算。** 每项按给定的 token 数估算一次，实际执行可能多轮推理、调用工具、重试和复核。预览不预留网关余额。需要限制项目实际开销时，请配置网关的 `project_budget_micros`，通过 `python -m miao.cli usage` 核对已结算和预留费用。

## 按项目余额预览

设置 `routing.respect_balance=true` 时读取当前项目账本，使用项目限额减去已用及预留后的非负余额。如果同时设置 `max_cost_micros`，取二者较小值。无账本限额时明确返回参数错误。此选项默认关闭。显式固定的别名不会为节省费用而更换。预览与执行之间可能有其他请求，执行时网关仍会核对实时预算。

## 递归编码的自适应分配

`miao.adaptive_route.select` 是纯选择器，`POST /v1/project/propose` 通过它选择模型并请求一次无工具提案。请求携带 `task` 和非空 `prompt`，可附加 `synthetic` 和剩余费用 `remaining`。网关请求将工具列表显式设为空，不附加项目笔记或工作区片段。若网关回传其他模型或工具调用，提案会被拒绝。

提案先请求网关的 `/v1/context`，通过后使用相同的请求编号、消息和空工具列表请求 `/v1/inference`。预检失败、模型不符或上下文超出窗口时，不继续生成。

真实源码默认只允许本地 `qwen4`。部署时须把此别名绑定到本机 Strata。它不可用时请求会停止。只有所有者明确传入布尔值 `synthetic=true` 的合成任务才可使用云模型。这个标记由调用方负责，切勿标注含真实源码的请求。OpenAI 候选还需要模型目录明确提供 `via_proxy=true`。

| 任务类型 | 无历史记录时的候选顺序 |
| --- | --- |
| `read` | 本机 Qwen4 |
| `examples` | Kimi k3.2-flash、本机 Qwen4 |
| `design` | gpt-6.2-sol、gpt-6.1-terra、本机 Qwen4 |
| `review` | gpt-6.1-terra、gpt-6.2-sol、本机 Qwen4 |

`complexity` 取 0 到 1。读取任务复杂度达到 0.7，或遇到循环依赖、至少六个直接前置任务时转入设计。已失败或累计两次失败的任务进入复核。先按窗口、冷却、代理和余额筛选候选。`estimated_micros` 使用当前输入与输出 token 估算，按每百万 token 的微美元价格向上取整。订阅和本地调用按零边际成本计算。剩余额度不足时，历史成绩不能放宽限制。

同一类型有已核验历史后，通过率使用 `(成功次数 + 1) / (样本数 + 2)`。为估算参考成本，把当前报价作为一次观测与历史费用求平均，再除以候选中最高参考成本，分母最小为 1。排序分数等于平滑通过率减去 `0.25 × (1 − complexity) × 归一化参考成本`。同分优先低成本，再按表中顺序。预算始终依据当前报价。历史来源为[项目交付记录](MEMORY.md)，选择器不会读取模型回复或源文件正文。
