# AgentFlow 上下文压缩

本机 Strata 由 Go 网关读取模型实际窗口，再对将要提交的系统消息、工具定义、历史、当前问题和完整工具回执分词。AgentFlow 保留 2,048 个输出 Token，在剩余空间不足时压缩历史。原始消息与审批记录继续保存在 SQLite。

## 窗口和计数

1. AgentFlow 请求 `POST /v1/context`，请求体与 `POST /v1/inference` 一致。网关采用同一身份、项目、角色和模型路由。计数不占推理名额，也不会提前登记推理 ID。
2. [Strata 配置](../gateway/config.strata.json) 的模型条目设置 `"token_counter": "strata"`。网关从同一服务的 `/v1/models` 中按模型 ID 获取 `context_length`，把工具定义、调用与结果映射为 Messages 格式后调用 `/v1/messages/count_tokens`。实际推理继续走 Chat Completions，工具目录在计数和推理期间保持一致。
3. 省略 `--context-tokens` 时使用模型报告的窗口，传正整数时取该值与模型窗口的较小者。上限包含输入和预留输出。超出上限时，AgentFlow 按字节比例尝试缩短工具预览或折叠整轮历史，再对完整候选分词。只有满足上限的 Token 压缩结果才会写入检查点。无法容纳当前内容时，运行转为 `blocked`，原因为 `token budget exceeded`，不发起本次推理。
4. 运行事件 `context_budget` 记录模型、请求 ID、计数方法、实际窗口 `window_tokens`、生效上限 `effective_tokens`、本轮 Token 压缩前后的 `before_tokens` 和 `input_tokens`、`max_output_tokens` 及 `fits`。历史折叠的 `checkpoint.trigger` 为 `tokens`。可根据相同请求 ID 与 `model.usage.prompt_tokens` 比较。不同服务版本或对话模板可能影响两者的一致性。

未配置计数接口的模型默认仅按字节处理。若为这类模型明确指定正数 Token 上限，AgentFlow 会提示 `model has no token counter`。已配置的计数接口不可用时返回 `token counter unavailable` 并阻止本次生成。传 `--context-tokens 0` 可以显式关闭分词预检。

字节上限独立计算历史消息数组序列化后的 UTF-8 JSON，系统消息和工具定义另计。`scripts/local.py --strata` 默认设为 512,000 字节，其他启动方式默认为 131,072 字节。可用 `--context-bytes` 在 1,024 到 512,000 之间调整软阈值。字节保护可能早于实际 Token 窗口触发。

## 本机实测

本机 Strata 报告 Qwen4 窗口为 262,144 个 Token。在基础工具配置下使用 `--context-tokens 4096`，示例第二轮输入从 2,275 降至 1,702 个 Token，仍能复述首轮编号。四次推理分词结果依次为 1,692、1,702、1,045、1,176，与对应的实际回执一致。其中后两次为一次文件查询和读取后的回复。单独提交 4,041 个输入 Token 的不可折叠问题时，预检直接阻止了请求。测试仅使用合成小样本，没有进行 262,144 个 Token 的极限压力测试。

## 使用

按 [README](../README.md) 准备独立工作区、状态目录和 `MIAO_DAEMON_TOKEN`。以下示例在仓库根目录启动离线服务。已有实例可在下次启动时调整阈值。

```powershell
python scripts/local.py --workspace .runtime/work --state .runtime/state --context-bytes 65536
```

在带有相同令牌的客户端终端，对已有会话 `example` 手动压缩。参数为会话名。检查原文时，把 `RUN_ID` 换成返回的 `sources` 中的 `run_id`，按 `seq` 定位原始事件。

```powershell
Push-Location agentflow
python -m miao.cli compact example
python -m miao.cli events RUN_ID
Pop-Location
```

## 模型会看到什么

- 超过软阈值时，先将大工具结果换成带状态、首尾摘录及 `source_run`、`source_seq` 的预览，保留可用的文件摘要、作业 ID 等信息。原始回执仍在 SQLite。若仍超限，从最早完成的轮次开始折叠，尽量保留最近的完整轮次。
- 手动压缩也能处理低于阈值的历史。多轮时优先保留最新一轮，只有一轮完成时也可生成摘要。连续手动执行且没有新的可折叠轮次时返回 `compacted=false`。仅生成工具预览不会写检查点。
- 摘要以一条 assistant 历史消息进入模型。首个目标保留，剩余摘要空间最多一半优先保存用户以「约束」「必须」「禁止」「决定」「记住」等明确开头的记录，再优先放入最近一轮用户目标和最近事件。工具输出和模型回答不能自行提升优先级。摘要由本地规则生成，不额外调用模型。超出空间的条件仍可能省略。
- 当前问题包含反引号或引号内的名称、`NODE_FLAGS` 一类代码标识符时，按最多 4 个关键词查询同一会话已完成且已折叠的用户原话。大小写敏感，每词从最近 8 条子串命中记录中选择最新一条符合边界的非问句。按可用空间最多附加 2,048 字节。原话以历史资料进入本次投影，不改变长期摘要或审批。折叠时的 `recalled_sources` 记录在该次检查点中。引用标记 `#序号` 对应原始事件。
- 已完成的原始历史超过软阈值的两倍并积累了多轮时，按完整轮次推进检查点，避免仅做预览导致每次重读大工具正文。保留最近轮次的调用和回执配对。
- 当前未完成轮次的用户输入和工具调用组始终保留。调用和回执按原 ID 配对，审批仍绑定原始参数和指纹。此类内容可能超过软阈值，处理后仍超过 512,000 字节则阻止本次生成，运行状态为 `blocked`。

## 超长会话复现

```powershell
python scripts/long_context_check.py --output .runtime/long-synthetic.json
python scripts/long_context_check.py --source <已核对的开源源码目录> --output .runtime/long-source.json
python scripts/long_context_check.py --source <已核对的开源源码目录> --strata --output .runtime/long-live.json
```

使用新建的临时 SQLite 数据库，以源码片段模拟成对的读取记录，默认遍历两次。`--passes` 指定次数，`--budget` 为历史字节预算，`--tokens` 指定最后一轮的模型窗口上限。只选择已审查的公开源码目录。脚本不执行项目代码，不向云端发送文件。每轮检查工具调用和回执的顺序及 ID，最后关闭并重新打开数据库，按首目标、早期明确约束、中段标识符、近期目标检查四个合成编号。

- `history_lexical_units` 是离线正则拆分的词法单元，不能当作模型 token 数。
- `--strata` 经独立的本机 Go 网关，对原始历史分块计数。`history_tokens_chunk_sum` 包含每块的消息封装开销。此值是累积历史计量，未把全部历史作为单次推理输入。`raw_history_bytes` 为各轮消息 JSON 字节数之和，`max_incremental_input_bytes` 为单次投影处理的最长未归档输入。
- `projected_facts` 验证最终字节投影。实机再经 AgentFlow 的 token 预检，`measured_tokens` 记录最后一次预检，`usage` 记录实际推理用量。只调用一次真实生成，`exact_order` 要求四个编号全部按顺序召回。此实验验证长历史下的定点检索，不能推断任意问题或全部历史细节的准确率。

## 检查点与恢复

折叠完整轮次时，AgentFlow 在触发压缩的运行上追加 `checkpoint` 事件。版本 1 记录触发方式、阈值、`before_bytes`、`after_bytes`、摘要及每行来源。`through_seq` 是已折叠的最后一条消息序号，`pending_operation_ids` 是当时尚未结束的操作快照。实时审批状态以操作表为准。

使用相同工作区、项目和状态目录重启后，AgentFlow 从本会话最新检查点继续读取 `through_seq` 之后的有效消息。原始消息、运行结果和审批记录不变。沿用原数据库结构，旧版可忽略检查点并按原规则重放消息历史，长历史可能再次触发旧版上限。压缩节省模型输入，不会缩小状态库。

## 离线回归

```powershell
Push-Location agentflow
python -m unittest discover -s tests -p test_compact.py -v
python -m unittest discover -s tests -p test_tokens.py -v
python -m unittest discover -s tests -p test_context_stress.py -v
Pop-Location
Push-Location gateway
go test ./internal/service -run 'TestStrataContext|TestCounterUnavailableAndByteMode'
Pop-Location
```

测试使用临时数据库，覆盖中英文和 emoji、超长输出、连续检查点、跨会话隔离、重启后调小阈值、审批中途重启与拒绝后继续执行，以及回执不明时禁止重放。
