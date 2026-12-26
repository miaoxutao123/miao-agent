# 在模型网关使用 Responses

AgentFlow 继续使用 `/v1/context`、`/v1/inference` 和原来的工具审批流程。为某个别名设置 `protocol: "openai_responses"`，Go 网关会把这一别名的对话、团队分支、执行和复核请求转成 OpenAI Responses 请求。只有配置了该别名的项目可选用它。模型名称由网关进程环境提供，可用性取决于账号和模型本身。

## 接入示例

以下片段是网关配置 `models` 中的一个条目。窗口仅为示例，应按所选模型和项目限制设置。将别名加入对应的 `projects` 列表，再通过角色、显式模型选择或[任务分配](ROUTING.md)指定使用场景。

```json
{
  "remote_worker": {
    "protocol": "openai_responses",
    "tools": true,
    "url_env": "MIAO_RESPONSES_URL",
    "key_env": "MIAO_OPENAI_KEY",
    "model_env": "MIAO_RESPONSES_MODEL",
    "reasoning_effort": "low",
    "token_counter": "byte_estimate",
    "window_tokens": 65536,
    "max_inflight": 1
  }
}
```

- 上例中的 `MIAO_RESPONSES_URL` 取值为 `https://api.openai.com/v1/responses`。网关使用 `MIAO_OPENAI_KEY` 时会校验协议对应的官方地址，并拒绝复用本机 Strata 的凭据。不要把凭据写入配置、命令行参数或验收输出。
- 支持的 `reasoning_effort` 配置为 `low`、`medium`、`high`，省略时使用 `low`。具体模型支持的档位可查阅 [OpenAI 推理指南](https://developers.openai.com/api/docs/guides/reasoning)。网关设置 `stream: true`、`store: false` 和 `max_output_tokens`，不发送 Chat Completions 的采样或输出上限字段。
- `byte_estimate` 使用实际 Responses 请求体的 UTF-8 字节数加 64 估算输入，预检不会发起上游推理。网关按终态回执中的 `usage.input_tokens`、`usage.output_tokens` 和配置单价结算。启用项目费用上限时，请按[网关计价规则](GATEWAY.md)补齐双向单价和窗口。估算与实际计费可能不同。
- `GET /v1/models` 按项目返回别名及工具支持、并发、排队、静态窗口、单价和订阅标志。接口不包含供应商地址、凭据、密钥环境变量名或实际部署名。

## 工具与对话

普通消息按角色放入 `input`。工具定义使用 Responses 的扁平函数格式和 `strict: false`，保留现有可选参数。AgentFlow 仍负责校验工具与参数。助手一次发起的多个 `function_call` 各自使用 `call_id` 对应后续的 `function_call_output`。上游的输出条目 ID 不参与工具审批。详见 [OpenAI 函数调用指南](https://developers.openai.com/api/docs/guides/function-calling)。

带工具请求会索取加密的推理条目。网关按模型别名、客户端、项目和同轮首个调用 ID 匹配，在下次提交这组调用时带回密文。每个模型别名只保留最近 32 组，超过 30 分钟不再复用。密文仅存在网关进程内，不进入 AgentFlow 消息、事件或 SQLite 账本。进程重启、超时或缓存淘汰后，仍可根据当前消息还原显式调用和结果，但需要原密文才能继续的上游可能拒绝该请求。网关不会为此重放原调用。

`store: false` 控制上游响应存储选项。选择远程别名时，任务文本、所需项目片段和工具结果仍会发送给所选服务。请按项目的数据边界配置可见别名。

## 流结束与故障

- 文本增量用于即时显示。带最终答复标志的正文优先于过程说明，便于解析纯文本复核意见。
- 只接收 `response.completed` 且状态为 `completed` 的完整结果。函数参数按终态解析为 JSON 对象。重复调用 ID、无效参数、超出调用数量上限或缺失终态时，不会把部分工具请求交给执行层。事件语义见 [OpenAI 流式响应指南](https://developers.openai.com/api/docs/guides/streaming-responses)。
- 明确拒绝、流中断和受理状态不明沿用[网关账本](GATEWAY.md)的处理。网关不会自动切换协议或重发请求。可通过请求 ID 核对原有状态。

当上游连接失败或请求被明确拒绝时，网关在标准错误流写一行 `upstream_rejected` 诊断。后缀 `dns` 表示域名解析失败，`dial_timeout` 表示建立连接超时，`connect` 表示其他建连失败，`http_429` 等表示上游返回的 HTTP 状态码。这条日志不含地址、凭据、原始错误、请求和响应内容。成功时不写诊断，客户端仍收到原有状态。

## 订阅模型

使用 `MIAO_KIMI_KEY` 的模型必须配置为 `openai_chat`，地址固定为 `https://api.kimi.com/coding/v1/chat/completions`。其凭据须与 Strata 和 OpenAI 分开。确认订阅内调用不另收 API 费用后，项目可在模型条目中显式设置以下字段。

```json
{
  "subscription": true,
  "price": {
    "input_micros_per_million": 0,
    "output_micros_per_million": 0
  }
}
```

订阅标志本身不会补造单价。双零价格只表示按本项目配置计算的额外 API 费用为零，不代表没有订阅费、调用次数限制或其他服务限制。

## 离线验证

在 `gateway` 目录执行 `go test ./internal/service -run 'Responses|TestKimi'`。测试仅使用临时账本和回环模拟服务，覆盖多轮双工具往返、预检与结算、流中断、密文隔离、地址限制以及订阅标志。
