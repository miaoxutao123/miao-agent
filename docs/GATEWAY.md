# 独立模型网关 · 选路与用量

Beta 6 新增[多媒体输入](GW_MEDIA.md)、[嵌入与重排](GW_RETRIEVAL.md)和[Gemini 原生批处理](GEMINI_B6.md)。

[Strata 配置](../gateway/config.strata.json)默认单路运行本机 Qwen4，最多另排队 6 个请求，未配置单价和费用上限。离线模型继续使用 [config.example.json](../gateway/config.example.json)。[双模型配置示例](../gateway/config.routing.example.json) 展示两台独立服务的接线，数字仅用于演示计算。不要把同一服务重复注册为两个别名来扩大并发。

## 三方模型与分配策略

新版 [三方接入](CLOUD.md) 提供 `--cloud`、`--kimi` 联测，使用 [Responses](RESPONSES.md) 和 Chat Completions。模型目录返回并发、排队、价格、订阅与配置窗口。另见[按任务分配模型](ROUTING.md)。

`--cloud` 的 OpenAI 请求使用配置指定的本机 10808 代理。其他服务独立直连。Kimi 直连时首次 TCP 建连等待 9 秒，仅在建连超时且连接上下文仍有效时，再拨一次相同地址。此时尚未发送 HTTP 请求。TLS、服务端响应和流式返回中断均不触发这一补拨。`GET /v1/models` 提供 `via_proxy` 和暂时有效的 `retry_at`。上游限流后的新请求在冷却期内返回 `429 upstream_rate_limited`，不会重复派发。详见[链路检查](CLOUD.md)。

## 早期 Strata 与 OpenAI Chat Completions 配置

`python scripts/multimodel_check.py --check-credentials` 只输出存在性与隔离检查。旧版 `--openai` 验收沿用进程环境，和新版 `--cloud` 选择的模型及凭据来源不同。

Codex 云端保险库的网络秘密条目不保证出现在本机进程中。本机运行时通过启动进程注入独立的 `MIAO_OPENAI_KEY`，再用上述命令核对。避免把密钥粘贴进聊天或写入工作目录。

[混合配置](../gateway/config.hybrid.example.json)为本机模型和两个云模型各留一个槽。所有默认角色仅指向本机 Qwen4，云模型须显式选择。通过进程环境单独注入 `MIAO_OPENAI_KEY`。本地 Strata 使用 `MIAO_STRATA_KEY` 或默认本机密钥文件。请勿将任何密钥放入命令行、项目文件或日志。

随包启动器固定使用 OpenAI 官方接口。兼容已有 `OPENAI_API_KEY` 的前提是 `OPENAI_BASE_URL` 未设置或是官方地址，且该密钥与本机服务不同。若环境指向其他兼容服务，请单独注入 `MIAO_OPENAI_KEY`。两个密钥相同会在请求发出前停止。只有网关子进程持有供应商凭据。单独运行 Go 网关时，按下方定义 URL 和模型 ID，并显式提供专用密钥。

```powershell
$env:MIAO_OPENAI_URL = "https://api.openai.com/v1/chat/completions"
$env:MIAO_GPT54_MINI = "gpt-5.4-mini"
$env:MIAO_GPT5_MINI = "gpt-5-mini"
.\Miao-Both.cmd --config .\gateway\config.hybrid.example.json --workspace "E:\Projects\示例"
```

在规划和复核选择器、成员设置中指定 `qwen4`、`mini54`、`mini5`。在 CLI 普通会话中用 `--model model:mini54` 切换本轮。云端规划可能看到文件片段，复核可能看到代码、日志与差异，切换普通会话会携带历史。仅选用已经获准处理这些数据的供应商。默认 Strata 启动和离线 CI 无需云密钥。

云模型使用 Chat Completions 流式接口，`max_completion_tokens: true` 将输出上限写到同名字段，不额外指定温度。`token_counter: byte_estimate` 在本地按序列化请求的 UTF-8 字节数加 64 估算输入，需配置 `window_tokens`。估算会使允许放入的上下文偏小，不代表供应商实际分词。存在计价配置时请求流式用量，按回执结算。显式双零单价只允许数值型回环地址，表示未产生外部 API 费用。

示例的 `project_budget_micros` 为 1,000,000，以美元计即本项目账本 1 美元。不同状态目录分别计数。不是账户全局限额，费率与模型可用性请按 [GPT-5.4 mini](https://developers.openai.com/api/docs/models/gpt-5.4-mini) 和 [GPT-5 mini](https://developers.openai.com/api/docs/models/gpt-5-mini) 的实际账号及标准费率复核。只计输入与输出，不含其他服务费用。

```powershell
# 仅临时合成文件和会话，开启 OpenAI 接口，每次新建独立账本
python scripts/multimodel_check.py --openai --cross-review --output .runtime/hybrid.json
# 纯本机双模型，外部准备 llama-server 与支持对话的 GGUF
python scripts/multimodel_check.py --llama-server "E:\Models\llama-server.exe" --gguf "E:\Models\worker.gguf" --cross-review --output .runtime/local.json
```

两种路径都验证同会话切换后回忆随机编号、规划分工、每个分支的模型回执、文件证据和最终合成。`--cross-review` 再由 Qwen4 在一次性工作树中提出加法修复。脚本只批准精确匹配的编辑和固定测试，核对两次独立请求使用同一证据、投票结论、历史指标及主目录保持原样。`review.verdict` 记录验收意见。脚本退出成功表示分歧处置等协议符合预期，还需查看投票评估模型本身的质量。多工作树编码另见[并行手册](PARALLEL.md)。

## 配置与选路

在受信终端设置示例中 `MIAO_FIRST_*` 和 `MIAO_SECOND_*` 指向的 URL、模型 ID 与凭据。URL 指向完整的 `/v1/chat/completions`，跨机使用 HTTPS。两端都须实现 Strata 的 `/v1/models` 及 `/v1/messages/count_tokens`。确认两端都允许处理该项目内容，并按实际情况修改或删除示例的 `price` 和 `project_budget_micros`。使用独立状态目录启动。

```powershell
.\.venv\Scripts\python.exe scripts/local.py --config gateway/config.routing.example.json --workspace .runtime/work --state .runtime/routing-state
```

- `clients` 将令牌绑定到一个项目，`projects` 指定允许使用的模型。`role:main` 按角色列表顺序选择首个有余量、允许访问、支持所需工具的模型。`model:first` 只使用指定别名。容量不足且无法排队时返回 429 `busy`，没有合格模型返回 422 `no_allowed_model`。
- 全局 `max_inflight` 和模型的同名上限同时生效。模型未配置或为 0 时沿用全局值。并发按别名汇总，多个项目共享同一别名的容量。`GET /v1/models` 返回当前项目可用的别名，各项含 `tools`、`max_inflight`、`inflight`、`queued`。
- `POST /v1/context` 不占生成名额。按相同请求 ID 复测和生成，后续直接使用预检返回的 `model:别名`。网关另在内存中保留 5 分钟的路由与内容指纹。预检时已满载仍可计数，生成时若该模型没有名额，会排队或返回 429，避免将一种分词器的结果用于另一种模型。
- 一旦登记，模型就已选定。网关不会在流中断、上游拒绝、取消或受理状态未知后切换模型和重新发起推理。重复 ID 返回 409，原状态可查 `GET /v1/requests/{id}`。单次请求只会触发一次上游生成。

## 等待上限

随包本机配置处理单次推理的期限为 90 秒，云端配置为 120 秒。AgentFlow 的推理流读取超时为 130 秒，连接超时为 5 秒。这让 Go 网关有机会先返回终态。若调整自定义服务期限，还需核对调用端的等待上限。只收到部分内容的工具请求不会执行。发生网络中断时先依据请求 ID 核对账本，不能推断未计费或直接重发。

## 排队与优先级

`max_queue` 默认 0，设置正整数启用全局有界等待队列。一个模型满载时，其他模型仍可使用空闲槽位。网关在登记和预留前排队，排队用时计入请求总时限，排队期间可按 ID 取消。重复请求不占第二个队列位置。角色请求的 `queued` 按当前优先候选统计。

`X-Miao-Priority` 由 AgentFlow 设置。后台编码按到达时间排序，交互请求提早两秒，独立复核提早四秒。较早的后台任务因此仍然会取得槽位。优先级不会打断正在运行的推理。取消和上游失败均不会触发自动切换供应商。

## 计量和费用

`GET /v1/usage` 只返回当前令牌的项目。网关使用自身 Bearer 令牌，普通终端经 AgentFlow 查询。统计范围为该项目在当前网关数据库中的全部记录，包含已移出路由的历史别名。

```json
{
  "project": "routing-demo",
  "budget_micros": 10000000,
  "spent_micros": 14,
  "reserved_micros": 0,
  "models": [
    {"model":"first","requests":1,"completed":1,"metered":1,"unmetered":0,"unknown":0,
     "input_tokens":10,"output_tokens":2,"cost_micros":14,"reserved_micros":0},
    {"model":"second","requests":0,"completed":0,"metered":0,"unmetered":0,"unknown":0,
     "input_tokens":0,"output_tokens":0,"cost_micros":null,"reserved_micros":0}
  ]
}
```

`requests` 为登记量，`completed` 为完整响应数。`metered` 及输入、输出 Token 仅统计完整响应中真实的 `prompt_tokens/completion_tokens` 或 `input_tokens/output_tokens`。只有 `total_tokens`、字段不完整或没有用量的成功响应，以及未确认结果，计入 `unmetered`。`unknown` 为未确认结果数，包含中断和取消。运行中、明确拒绝的请求均未计入上述 Token。账本保留原始用量回执。

费用以本项目统一币种的百万分之一为单位，单价按每百万 Token 的微单位填写正整数。启用价格后网关向 Chat 上游请求 `stream_options.include_usage`。每次将输入、输出费用相加后向上取整至微单位。示例第一台服务输入 10 个、输出 2 个 Token，共 14 微单位。模型没有可结算记录时 `cost_micros` 为 null。`spent_micros` 只累计已计价的确认金额，0 不能证明上游免费。

### 启用项目上限

1. 为项目所有允许的模型配置 `strata` 或 `byte_estimate` 计数器与双向单价。只有单价时可统计累计费用。添加 `project_budget_micros` 后，要求预检和生成使用相同请求 ID、消息、工具、输出上限及模型。缺少有效计数或内容改变时返回 422 `context_required`。
2. 登记时按实测输入和最大输出一次性预留。并发请求串行校验已结算与预留总额，超限返回 429 `budget_exceeded`，未派发上游。完成且收到完整用量时按实际结算，明确拒绝时释放预留。中断、取消、未知和缺失用量均保留预留，重启后继续有效。
3. 预算覆盖当前项目账本的生命周期。分词差异、供应商附加计费、币种与折扣需另行核对。实际回执超过预留时按真实用量记账，后续请求继续受限。系统没有自动清空未决预留的操作。
4. 首次升级给 `requests` 增加可空的 `reserved_micros`、`cost_micros` 两列，旧记录按原回执读取。调价不追溯历史。若同一项目已有无法定价且无预留的旧请求，新开启的预算将返回 429 `budget_unresolved`。核对历史费用后可使用独立项目和新状态目录分别制定额度。升级前停服备份，旧版本可读取新库，回退后不再执行预算控制。

## 回归

在 `gateway` 目录运行 `go test ./...`。测试使用临时账本、内存适配器和回环虚拟服务，覆盖并发名额、路由锁定、计量一致性、费用预留与重启、旧库升级和项目隔离。

## v0.14.0 预检与健康度

- `/v1/context` 可为尚未固定的角色请求改选可用模型，避开冷却、计数失败或项目预算不足的候选，按最终模型重新测量。成功的选择与测量摘要暂存 5 分钟，实际扣费以提交时账本预留和最终回执为准。预检期间并不占用项目余额。
- 路由从健康模型中选可用槽位。健康模型全忙时按队列等待。上游建连失败可触发 30 秒冷却。固定模型、已固定的测量和已经提交的请求不会被自动转发到另一模型。本机单路分词允许最长 75 秒，给 Strata 冷加载留出时间。
- `GET /v1/models` 返回每个可见别名在当前项目最近 100 份终态回执的计数。`unknown` 单列取消、断流等无法计为成功的回执。观察窗口不跨项目，质量排序仍来自任务测试和复核证据。
