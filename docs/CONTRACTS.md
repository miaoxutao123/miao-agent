# v1 接口契约

1.0.0 的 `GET /v1/workspace` 增加 `demo`、`demo_reason` 和 `run_snapshot`。当服务声明 `run_snapshot` 时可用 `GET /v1/runs/{id}/events?after=N&snapshot=1` 一次取得 `run` 与 `events`，游标仍以最后一条事件的 `seq` 为准。不带标志保持原有事件数组格式。

[RC1](RC1.md) 新增 [POST /v1/workflows](WORKBENCH_RC.md) 任务与文件下载、单次明确授权的本机视觉定位 `POST /v1/desktop/ground`，并在原有 recall 协议中加入[别名和迁移](MEMORY_RC1.md)。

[Beta 9](BETA9.md) 扩展项目记忆的版本、恢复、固定、合并、经验和反馈，详见[记忆机制](MEMORY_B9.md)。新增 `prepare_variants` 媒体动作，Google 直连向量使用 `embed-google`。云语音见[说明](VOICE_B9.md)。原生 `fill` 在最终确认时绑定用户值。

[Beta 8](BETA8.md) 增加所有者 `POST /v1/recall`、`POST /v1/desktop/plan` 和媒体动作 `refine_image`、`compare_images`、`image_limit`。规划仅返回建议，执行在原生 IPC 中完成。见[操作边界](ACTIONS_B8.md)、[记忆接口](MEMORY_B8.md)和[语音路由](VOICE_B8.md)。

[Beta 7](BETA7.md) 增加[向量来源管理](KNOWLEDGE_B7.md)、[图片任务与本机复核](IMAGE_B7.md)和所有者语音入口 `POST /v1/voice`。Go 增加 `POST /v1/images/generations`、`POST /v1/audio/transcriptions` 与 `POST /v1/audio/speech`。后两者只接收本机选路标志，使用 Bearer 项目令牌、`request_id`、`project_id`、语言和正文或 WAV，不存储媒体原文。

Beta 6 的 Go `GET /v1/capabilities` 和 AgentFlow `GET /v1/model-capabilities` 提供模型操作目录。AgentFlow `/v1/capabilities` 仍管理工作区能力。Go 新增 [POST /v1/embeddings 与 /v1/rerank](GW_RETRIEVAL.md)，AgentFlow 提供 [POST /v1/vectors](VECTOR_B6.md)。见[报文](../protocols/multimodal.v1.json)与[云端标志](GEMINI_B6.md)。

本版扩充[风控与复核记录](SUPERVISION_020.md)，保留原有操作和授权指纹。[插件清单](PLUGIN_SDK.md)使用独立版本 `miao.plugin.v1`，沿用 MCP stdio。工具可见性由项目所有者在宿主配置中指定。

项目所有者接口沿用回环认证。`GET /v1/project/plan` 返回只读任务图和分片，详见[仓库规划](REPO_PLAN.md)。`GET /v1/memory` 用于列举或检索，`POST /v1/memory` 用于新增或覆盖，`POST /v1/memory/forget` 用于删除，`POST /v1/memory/search` 是按需调用本机模型的查询入口。字段、来源验证和范围见[项目记忆](MEMORY.md)。这些接口不增加 Rust 工具权限。现有状态库首次打开时按工作区和项目验证身份，再添加独立的 `project_memory` 表，旧版本可忽略这张表。

适用于 v1.0.0-beta.5。App、TUI 和 CLI 共用 Python AgentFlow 的 HTTP 接口。AgentFlow 调用 Go 网关进行推理，通过私有管道调用 Rust 工具。HTTP 路径继续使用 `/v1`，工具握手继续使用 `miao.tools.v1`。机器可读样例见[网关与工具往返](../protocols/roundtrip.v1.json)和[内置工具定义](../protocols/tools.v1.json)。

协议使用 UTF-8，HTTP 请求体使用 JSON 对象。除健康检查外，客户端发送 `Authorization: Bearer <token>`。客户端连接 AgentFlow 使用 `MIAO_DAEMON_TOKEN`，AgentFlow 连接网关使用 `MIAO_GATEWAY_TOKEN`。两个令牌必须不同，各至少 24 个字符。状态库、可信配置、执行器均放在工作区之外。

## 1. Python AgentFlow

### 1.0 Beta 5 增量

| 所有者接口 | 用途 |
|---|---|
| `GET /v1/capabilities` | 返回 `items`、`services`。只含公开元数据，项目变量清单仍由 `/v1/variables` 管理 |
| `POST /v1/capabilities` | `action` 为 enable、disable 时传 id。bind 需要 name 和 origin，替换需 replace=true。unbind 传 name |
| `GET /v1/media`、`POST /v1/media` | 工作台快照、导入、预览、下载、提交、取消。该路由和向量请求上限均为 12 MiB，见[媒体契约](MEDIA_B5.md) |
| `POST /v1/library` | 显式导入、搜索、选择分支及附件、续聊和移除。上限 44 MiB，见[会话库契约](LIBRARY_B5.md) |

模型工具 `activate_capability` 只处理本轮授权目录，`create_landscape` 每次都需批准。宿主记录 `capability_activated` 和 `candidate_guard` 事件。项目状态库增加 `capability_grants` 与 `variable_endpoints` 表，使用增量建表。备份原有状态后再升级。旧版不解释这些权限表，回退前停止待审操作和外部扩展，避免把旧配置当成新版禁用策略。知识库与媒体另存，备份时一并保留相应目录。

### 1.0 Beta 4 增量

聊天接口新增 `secret_choices` 以及直接发送的 `direct_confirmed`。预检、列举和删除见[变量指南](VARIABLES_B4.md)。`POST /v1/library/chat` 只在本机项目使用已核验的本地 Qwen4 进行无工具问答。不得将导入附件、历史授权或运行记录误作审批，详见[会话库](LIBRARY_B4.md)。

### 1.0 Beta 3 增量

会话消息新增可选 `self_manage`，仅适用本机 Qwen4 普通单人运行。新事件和输入见[会话控制](SELF_MANAGEMENT.md)。AnySearch 的 MCP 绑定增加 `origin`、`transport` 和 `upstream_sha256`，执行回执的 `mcp` 对象列明服务、工具、传输与目标，绝不携带认证头。`GET /v1/tools?mode=code` 列出可能用于手动编码的检索工具，实际列表按运行和步骤收窄。普通本地 MCP 和 Rust 消息协议保持不变。

### 1.0 Beta 2 增量

`source_selection` 新增 `locations` 和 `dependencies`，提供定义、调用方向和调用点。`source_retry` 记录从受限格式到编号多块的单次切换。`prepared_proposal.request_id` 将版本证据绑定到这批操作。等待审批时项目源码漂移会让当前修改以 `source_version_changed` 失败。旧版未记录新字段的历史仍可展示。整数分段断言的 `domain` 为 `piecewise_integers`，与有限样例结果分开。参见[调用关系与验证](SOURCE_BETA2.md)。

### 1.0 Beta 1 增量

会话发消息时可传 `python_repair: true`。字段默认关闭。仅支持 `mode=isolated`、`approval_mode=manual`、`role_or_model=model:qwen4`，不得混用跨运行依赖、并行、整合、工程模式和指定复核别名。幂等重发需保持该选项不变。定位选择写入 `source_selection`，无法解析或组装提案会留下 `source_fallback` 并交回普通隔离流程。版本冲突需重新发起。复用现有 `edit_files`，审批之前可从[恢复记录](RECOVERY_BETA.md)核对归一化和重提。

### v0.19.0 增量

- 所有者 `GET /v1/workspace/hub` 新增 `git.worktrees[]` 和可空 `dependency`。POST 为 `{"action":"worktree","branch":"feature/demo","head":"当前提交"}`、`{"action":"pin","id":"最近项目 ID"}` 或 `{"action":"unpin"}`。新的 code 或 isolated 运行在创建前验证依赖，并追加 `project_dependency` 事件。相同消息 ID 重放不改动原快照。
- `approval_model` 仅接受 `gpt-6.1-terra` 或 `gpt-6.2-sol`。需所有者使用 cloud 配置，显式 `synthetic: true`、`approval_mode: "smart"` 和 `approval_paths`。此声明表示所有者确认材料均为合成内容，系统无法自动判断来源。选择绑定消息 ID。不要对项目实码使用该选项。
- `judge.checks[]` 记录有限试验、反例与适用域，`judge.prediction` 是独立预测的请求 ID 和一致性。`judge.review` 包含第二意见、模型、请求 ID 及可用的用量或错误阶段。相应模型事件 phase 是 `approval_prediction` 和 `approval_review`。展示以最终 `allowed` 为准。
- `engineering.comparisons[]` 可选，表示同一行简单比较在整数值域上的变化。`difference` 给出一组不同结果，字段 before 和 after 为旧、新条件结果。它不决定新结果是否符合需求。

### v0.18.0 增量

- `GET /v1/workspace/hub` 新增 `git`（非仓库或不可读时为空，其他情况含 branch、head、branches、dirty）、`instructions` 和 `environment`（name、available）。`recent[]` 多出 pending、observed_at，旧记录未知时为 null。
- `POST /v1/workspace/hub` 接受 `{"action":"instructions","instructions":"使用现有命名规则"}`，上限 2000 字符，空串清除。新建并切换分支使用 `{"action":"branch","head":"完整提交 ID","branch":"feature/limits","create":true}`。切换已有本地分支传 false。仅接受所有者直接操作，失败返回 400 或 409。响应沿用完整 hub。参见[工作区](WORKSPACE.md)。
- 智能监督的判断可附 `signals` 字符串数组，模型建议被服务收紧时可附 `model_reason`。工程诊断沿用 `engineering` 事件和 `source="interface"`。Go 和 TypeScript 的语法检查不计入 Python 的 `compiled` 数量。
- 项目库首次使用时创建 `project_instructions`，本机共享索引在记入项目时添加两个可空字段。旧库的收藏和默认设置保持原值。回退前备份整个状态目录，停止新服务后使用匹配版本的备份。运行和操作状态机、Rust 工具协议不变。

### v0.17.0 增量

| 所有者接口 | 约定 |
|---|---|
| `GET /v1/workspace/hub` | 返回 `recent`、`preferences`、`inbox`。最近项目只有 ID、展示路径、收藏和当前标记。收件箱按当前库 waiting、unknown、paused 分组，每项含 id、session、title、state、updated_at |
| `POST /v1/workspace/hub` | `{"action":"preferences","preferences":{"isolated":true,"test_profile":"python_unittest","max_reworks":1}}` 整体替换三个字段，返工范围 0–2。收藏用 `{"action":"favorite","id":"…","favorite":true}`，移出列表用 `{"action":"forget","id":"…"}`。返回新快照。没有添加任意路径或跨项目审批接口 |
| `GET /v1/workspace` | 新增 `preferences`。首次使用在本项目库建立 `workspace_defaults` 表，表中不保存权限 |
| `POST /v1/sessions/{session}/messages` | 默认 `approval_mode="manual"`，可选规则 `auto` 或 `smart`。只有智能监督可附 `approval_paths`，为 1–3 个不同的普通项目相对路径，省略则每批只允许单文件。`engineering` 为独立布尔选项，默认 false。显式代批和工程模式只适用于独立隔离运行，重试同一消息 ID 时须保持选择一致 |
| `GET /v1/runs/{rid}` | `auto` 增加 mode、paths、judging。`auto.history[].judge` 在触发模型时保存判断，含 request_id、operation_id、fingerprint、model、paths、verdict、reason 和可用的 intent、risk、usage 等。`engineering` 见[报告字段和示例](ENGINEERING.md) |
| `GET /v1/models` | `local_strata` 由网关按配置的实际回环地址、协议和计量方式计算。监督还检查请求得到的实际模型、上下文长度和计量方法 |

`auto_judging` 是评估开始记录。`auto_decision` 解释最终决定，`approval.actor` 区分 auto 和 smart。监督超时、不可用、判断不确定或实际编辑违反约束均需人工接管。`POST /v1/runs/{rid}/auto/stop` 停止后续授权，不回答待审操作。`engineering` 事件逐批记录编译、签名、调用方和诊断。以上记录都不能当作下一轮授权。

### v0.16.1 增量

| 所有者接口 | 约定 |
|---|---|
| `GET /v1/workspace` | `run_counts` 为当前主目录下未结束运行的状态计数。未返回的状态数量为零。待审批和暂停数量独立于 `/v1/activity` 中正在调度的任务 |
| `POST /v1/sessions/{session}/messages` | `approval_mode` 默认为 `manual`，仅独立的 `mode: "isolated"` 可选 `"auto"`。与正文等字段一起参与消息 ID 幂等校验 |
| `GET /v1/runs/{rid}` | `auto` 默认空。启用后包含 `state`、`reason`、`used`、`limit`、`expires_at`（Unix 秒）和 `history`。状态有 `active / stopped / expired / exhausted / ended` |
| `POST /v1/runs/{rid}/auto/stop` | 请求体 `{}`。停止后续代批，返回最新快照。不会批准、拒绝或撤销正在等待的操作。对已停止的授权重复提交不改变既有决定 |

判断记录字段为 `at, operation_id, fingerprint, name, paths, allowed, reason`。`auto_decision.allowed=false` 表示交给人工，最终结果由独立的 `approval` 和工具回执决定。自动批准在 `approval` 中标记 `actor="auto"`。客户端只在待审 ID 和指纹均一致时关联判断。运行时没有开启或追加授权的操作。参见[工作区与审批](WORKSPACE.md)。

### v0.16.0 增量

| 所有者接口 | 约定 |
|---|---|
| `POST /v1/project/propose` | `prompt` 和 `task` 必填。`task` 包含 `lane`，可加 `complexity`、`depends_on`、`failures`。默认 `synthetic=false`、`remaining=0`。合成任务显式启用云端时剩余额度以微美元计。返回实际模型、选路原因、预估、网关请求 ID、用量和回答。无工具、无隐式历史、无工作区检索 |
| `POST /v1/project/delivery` | 请求含 `snapshot` 与 `delivery`。同一源码快照的交付修订号从 1 递增，独立于只读规划。已合并时核对各产物摘要和依赖。交付与自动记忆同一事务更新 |
| `GET /v1/project/study` | 增加可空的 `delivery`。字段契约及计量方式见[编码验收](PROJECT_016.md)。历史提交以 `state` 区分进行中、失败、已合并 |
| `GET /v1/project/learning` | 当前可验证的 `facts` 及供模型选路使用的 `history`。文件摘要、依赖失效或同名人工记录会影响返回的事实列表 |

任务请求预检和正式推理使用同一请求 ID、输入和空工具列表。推理失败返回 502 以及可用的安全分类，绝不返回供应商原始请求头或正文。回执只记录所有者提交的进度，不能触发执行或审批。

### v0.15.0 增量

| 所有者接口 | 请求与响应 |
|---|---|
| `GET /v1/project/study` | 空请求体。当前源码 `snapshot`、修订号 `revision`、任务与来源、记忆分层计数和适用的 `semantic` 摘要。无断点时返回初始计划预览 |
| `POST /v1/project/recursive` | `{}` 创建或恢复断点。选填 `budget`、`max_depth`、`max_splits`、`snapshot`。`reset:true` 可重建。提交 `feedback:[{id,status,result}]` 时必须带当前 `revision`，仅接收本轮已就绪叶。返回递归树、断点和新修订号 |
| `POST /v1/project/advance` | 本地只读执行，使用相同规划选项，额外接受 `rounds`（1–128，默认 1）和 `capacity`（64–12288 字节，默认 4096），不收外部反馈。返回 `waves` 各轮读取尝试数、`summary`、快照和修订号 |
| `POST /v1/project/semantic` | 导入 `miao.semantic.v1` 汇总，要求 `bindings.snapshot` 匹配。保存最近摘要并增加修订号。报告可含失败，`origin=owner` |
| `GET /v1/memory?q=…&focus=…` | 路径提示用于[分层检索](MEMORY.md)。写入接受 `level` 和 `module` |

参数格式不符返回 400，计划过期、反馈越过依赖或快照不符返回 409。所有接口沿用 64 KiB 请求上限。格式和重启示例见[项目分析](PROJECT_015.md)。

### v0.14.0 增量

- `GET /v1/models` 按别名返回 `reliability` 的 `completed`、`failed`、`unknown` 三项计数。`POST /v1/parallel/route` 可传 `routing.respect_balance` 布尔值。网关 `/v1/context` 发生改选时返回 `fallback_from`、`fallback_reason`，AgentFlow 将其写入 `context_budget`。
- 组快照增加 `verifications`，参见[失败来源追踪](PARALLEL.md)。`GET /v1/parallel/{gid}/watch` 增加 `elapsed_seconds`、`idle_seconds`、`ended_at`、`receipts`。后者以 `seq` 倒序列出最近 32 个相关事件，每项含 `seq, at, kind, run_id, task, result`。终态用结束时间冻结计时。
- `POST /v1/quality/contest` 可传 `{"runs":["ID1","ID2"],"budget":{"limit":4,"max_calls":28,"max_tokens":165000}}`。`limit` 为 2 至 6，默认 4，另两项为可选非负整数。响应增加 `totals` 和 `decision`，后者含 `action`（`append` 或 `stop`）、`reason`、`selected`、`remaining_calls`、`remaining_tokens`。未设置上限或用量未知时对应余量为 null。`ranked[].semantic_of` 指向同内容或同 Python 语法树的在先候选。该接口不会启动任务或重用审批。

### v0.13.0 增量

- `GET /v1/models` 的别名记录增加 `via_proxy` 和可选的 `retry_at`。后者为冷却截止 Unix 秒，过期后省略。`POST /v1/parallel/route` 跳过冷却模型，固定不可用别名时拒绝预览。
- `POST /v1/parallel` 可传 `deferred: true`。值守请求增加 `start_at`、`idle_minutes` 与 `autonomy`。组快照的 `automations` 记录自动调整，详见[任务图](PARALLEL.md)和[排期与恢复](WATCH.md)。
- `GET /v1/quality/history` 的 `comparable` 仅用于筛选。`POST /v1/quality/contest` 接收 `{"runs":["ID1","ID2"]}`，按输入顺序提供 2 至 6 个不同的独立隔离运行。返回 `selected`（可为 null）、`distinct`、`duplicates`、`ranked`。排名条目含 `id`、`rank`、`eligible`、`reason`、`patch_sha256`、`duplicate_of`、`model`、`changed_lines`、`test`、`review`。比较为只读操作。目标、预设、Git HEAD 或原始文件不一致时拒绝，已发布或丢弃的副本不能参选。

### v0.12.0 增量

- `GET /v1/models` 按可见别名增加 `price`、`window_tokens`、`subscription`。未知价格为 null。`POST /v1/parallel/route` 接收图与候选约束，返回分配后的 tasks、预估占用及原因。只预览，详见[调度契约](ROUTING.md)。
- `GET /v1/quality/history` 的 `models` 记录全程参与者，`workers` 只列执行者。分配样本排除人工操作、多执行者、取消、没有改动或未全量测试的运行。
- 组快照的 `watch` 由[限时授权](WATCH.md)维护。`GET /v1/parallel/{gid}/watch` 查看当前轮与审批历史，POST 提交启停请求。`/v1/activity` 有活动授权时返回 watches。`watch_approval`、`watch_revoked` 分别记录代批和派发前撤回。
- 失败证据增加 `analysis.cause`，用于区分连续失败与新原因。[策略与任务图](PARALLEL.md)记录自动重试的消耗和停止条件。

默认地址 `http://127.0.0.1:8722`，单进程、单 ASGI worker、一个工作区和一名 owner。状态库绑定工作区规范路径、项目、`local` 和工具协议版本。服务拒绝带 `Origin` 的业务请求。请求体上限 65,536 字节，空请求体视作 `{}`。

### 1.1 工作区、会话与运行

| 方法 | 路径 | 输入与返回 |
|---|---|---|
| GET | `/healthz` | `{"alive":true}`，只检查进程存活 |
| GET | `/v1/workspace` | `project`、`workspace` 绝对路径、常规工具数 `tools`、编码工具数 `code_tools` 和技能数 `skills`。编码模式不提供技能加载工具 |
| GET | `/v1/models`、`/v1/usage` | 代理读取当前项目的可用模型和累计用量，详见第 2 节。网关请求失败返回 `502 gateway_unavailable` |
| GET | `/v1/activity` | 返回 `runs` 运行 ID 数组和 `local_jobs` 本机活跃作业 ID 数组。范围见第 1.4 节 |
| POST | `/v1/shutdown` | `{}`。请求本地 AgentFlow 收尾并退出，返回 `{"stopping":true}` |
| GET | `/v1/sessions` | 会话数组，每项含 `session`、`title`、`run_id`、`state`、`run_count`、`updated_at` |
| GET | `/v1/sessions/{session}/runs` | 此会话的运行数组，每项含 `id`、`session`、`message_id`、`text`、`state`、`selector`、`steps`、`mode`、`updated_at`。可用 `?message_id=…` 精确查找 |
| POST | `/v1/sessions/{session}/messages` | 新消息。请求字段和响应码见下文 |
| POST | `/v1/sessions/{session}/compact` | `{}`。返回 `compacted`、`through_seq`、`before_bytes`、`after_bytes`、`summary`、`sources` 等[检查点信息](CONTEXT.md) |
| GET | `/v1/sessions/{session}/export?format=markdown` | `format` 可选 `markdown`（默认）或 `jsonl`，返回同名字符串字段。无此会话或格式错误返回 `400` |
| GET | `/v1/runs/{rid}` | 运行快照，包含当前待办操作、可用的最终回答或失败诊断 |
| GET | `/v1/runs/{rid}/events?after=N` | 按 `seq` 升序返回此运行中严格大于 N 的全部已存事件 |
| GET | `/v1/runs/{rid}/stream?after=N` | SSE 回放并跟随当前推进任务，支持 `Last-Event-ID` |
| POST | `/v1/runs/{rid}/approvals/{op}` | `{"fingerprint":"…","allow":false}`。只接受 JSON 布尔值 |
| POST | `/v1/runs/{rid}/resume` | 兼容 `{}`。隔离任务传 `{"checkpoint_seq":64}` 从当前快照继续，明确补记中断回执时再传 `"verify_receipt":true`。陈旧序号、副本漂移或证据不符返回 409 |
| GET | `/v1/checkpoints` | `items` 为最近 50 个未结束的隔离任务，按最近事件排序 |
| GET | `/v1/runs/{rid}/checkpoints` | `current` 返回 `run_id/session/state/at/seq/step_id/title/completed/total/reason/action/files/steps/group_id/task`，`history` 返回按序号倒序的阶段、审批、编辑、测试、复核和恢复事件。[接续规则](CHECKPOINTS.md) |
| POST | `/v1/runs/{rid}/cancel` | `{}`。返回 `200` 和当前快照。检查 `cancel_requested` 与 `state`，在途操作可能仍在收尾 |
| POST | `/v1/runs/{rid}/close` | `{"note":"已核验实际状态…"}`。仅人工关闭 `unknown`，说明为 1 至 1,024 个字符，不能全为空白 |

两个索引接口 `/v1/sessions` 和 `/v1/sessions/{session}/runs` 支持 `limit`（默认 50，范围 1 至 200）和 `offset`（默认 0）。返回裸数组，查无记录返回 `[]`。会话标题取首条原始消息的前 72 个字符，`run_id` 和 `state` 来自最近创建的运行。会话按该运行的最新事件序号倒序，运行按创建顺序倒序。`updated_at` 和事件 `at` 均为 Unix 秒。刷新时按 `session` 或 `id` 合并，新增记录可改变分页位置。

导出按创建顺序包含会话所有运行，包括中断轮次。Markdown 以缩进代码块引用消息、回执和选定诊断，适合阅读。JSONL 为每轮先写一行以 `run` 为键、快照对象为值的记录，再按 `seq` 写各事件，每行一个 JSON 对象。两种响应都是 JSON 对象里的字符串，无须解析 SSE。导出可能含工作区原文、模型上下文和工具参数。恢复服务状态使用第 1.10 节的离线快照。

### 1.2 提交、并发与幂等

向 `POST /v1/sessions/review/messages?async=1` 提交以下对象。`session` 与 `message_id` 各由 1 至 96 个英文字母、数字、下划线或连字符组成。`text` 必须是非空白字符串。`mode` 取 `single`（默认）、`team`、`code` 或 `isolated`。后两种均可传 `test_profile`，默认 `python_unittest`，使用 `role:code`。省略 `role_or_model` 时，编码模式用 `role:code`，其他模式用 `role:main`。显式传入的角色或 `model:<alias>` 优先。

```json
{
  "message_id": "review-001",
  "text": "分别读取 left.txt 和 right.txt 中的编号，汇总两个编号。",
  "role_or_model": "role:main",
  "mode": "team"
}
```

消息可携带 `depends_on`，取当前项目内已完成的前序运行 ID。前序隔离任务需通过复核，发生过编辑时需已回写且未撤销。`mode=isolated` 还可传整数 `max_reworks`，取 0 至 2，默认 1。前序未就绪返回 409，未知 ID 或非法参数返回 400。使用同一消息 ID 重试时，这两项也参与内容比对。

| 请求 | 响应 |
|---|---|
| 新消息、审批、恢复、手动单元测试、手动回滚，默认同步 | 等到本次推进结束后返回 `200` 和运行快照。此时可能还在等待审批或核对回执 |
| 上述请求带 `?async=1` 或 `Prefer: respond-async` | 调度成功即返回 `202`、`Location: /v1/runs/{rid}` 和当前快照。审批决定在调度前入库，模型与工具结果稍后查询 |
| 同一会话内重复提交相同 `message_id`、正文、选择器、模式和测试预设 | 无论是否请求异步，均直接返回 `200` 和原运行的当前快照，不等待也不再次调度 |
| 复用消息 ID 但正文、选择器、模式或测试预设变化，或会话内已有未结束的运行时提交新消息 ID | `409` |
| 已有推进任务时再次审批、恢复或人工关闭同一运行 | `409`。重复审批也返回 `409` |

客户端在发送前记录 `session` 与 `message_id`。响应丢失时先查 `GET /v1/sessions/review/runs?message_id=review-001`，也可以使用原 ID 和相同参数再次提交。同步请求断开或 SSE 退订不会取消已调度任务。审批响应丢失时先查快照和 `approval` 事件。手动测试和回滚由服务生成新的会话与消息 ID，响应丢失后先查会话及待批操作，避免重复申请。

同一会话最多只有一个未结束的运行，`waiting`、`paused` 和 `unknown` 都会占用会话。不同会话可并发推进。进程内 `--generations` 限制同时生成的数量，直接启动默认 1，`scripts/local.py` 使用网关的 `max_inflight`。主模型、规划器和子任务共享额度，本机 Strata 配置为 1。等待生成名额时可以处理其他会话、分词和工具回执。

### 1.3 快照与 SSE 续传

运行快照的字段为 `id`、`session`、`message_id`、`text`、`selector`、`mode`、`state`、`steps`、`request_id`、`pending`、`cancel_requested`。另含 `depends_on`、`handoff`、`max_reworks`、`reviews`、`test_profile`、`pause_requested`、`plan`、`review`、`isolation`、`published` 和 `discarded`。`steps` 统计主模型已登记的生成次数，普通主运行默认上限 8 次。隔离运行预算为初始交付项数乘以 8，加计划和审查各一次，每次触发返工追加 9 次。`request_id` 是最近一次主模型请求 ID，首次生成前为 `null`。手动操作不发模型请求。`pending` 是按入队顺序找到的首个待处理操作，无待办时为 `null`。`completed` 增加 `answer`，`blocked` 和 `unknown` 有诊断时增加 `failure`。`cancel_requested` 初始为 `false`，一旦记录取消请求便保持 `true`。

`/events` 的每一项与 `/stream` 的 `data` 相同，均包含 `seq`、`run_id`、`at`、`kind`、`body`。`body` 按事件类型取字符串、对象、数组或布尔值。SSE 返回 `Content-Type: text/event-stream` 和 `Cache-Control: no-store`。一条完整事件以空行结束。

```text
id: 42
event: state
data: {"at":1798000000,"body":"waiting","kind":"state","run_id":"4bc8017ac6c54e439579c30721950a0b","seq":42}

```

1. 首次从 `after=0` 开始。`after` 与各接口的 `offset` 都是 0 至 9,223,372,036,854,775,807 的整数。`/stream` 的非空 `Last-Event-ID` 优先于 `after`，`/events` 只使用 `after`。
2. `seq` 在整个 SQLite 库内递增，单次运行允许跳号。客户端按运行保存已处理的最后一个 `seq`，按 `(run_id, seq)` 去重。断线后用该值续传，服务只发送更大的序号。不要使用事件数或时间戳推算游标。
3. 服务先回放，再跟随当前任务，等待期间约每 10 秒发送一次 `: keepalive` 注释。任务结束且事件读完后关闭流。当前没有推进任务时只回放已有事件。流结束后读取快照，审批或恢复成功后从原游标重新订阅。
4. 主模型的 `text_delta` 是分批存储的预览，可能在生成失败前出现。按新的 `request` 重置预览，按 `message` 和快照中的 `answer` 确认内容。预览不进入后续对话，不能据此执行工具。

| 事件 `kind` | `body` 与用途 |
|---|---|
| `state` | 运行状态字符串。创建时初始状态为 `ready`，第一条事件为用户 `message` |
| `message` | `role`、`content`，助手可含 `tool_calls`。工具消息含 `tool_call_id`，`content` 是序列化的完整回执 |
| `checkpoint`、`context_budget` | 历史折叠检查点及模型窗口预检。可按 `sources` 回查原始事件 |
| `request`、`text_delta`、`model` | 主模型请求 ID 字符串、预览字符串、含 `model`、`request_id`、`usage` 的结果对象 |
| `approval` | `operation_id`、`actor`、`allowed`、`expired`。待批参数从运行快照读取 |
| `dispatched`、`tool_result` | 派发前记录 `operation_id`、`name`，取得确定结果时记录 `operation_id`、`status`。被拒绝的操作也有结果 |
| `limit`、`gateway_failure`、`uncertain` | 限制原因字符串、网关错误对象、含 `operation_id` 和 `reason` 的不确定结果 |
| `gateway_reconciliation`、`job_reconciliation`、`owner_review` | 网关状态核对、远端作业核对、人工核验说明 |
| `team_requested`、`code_requested` | 值为 `true`，分别标记团队模式、编码模式。旧记录两者均无时按 `single` 处理 |
| `team_*` | 同一运行内的规划、分支进度和证据，详见第 1.5 节 |
| `manual_action` | 手动操作名，`bg_start` 或 `rollback_changes`。后续仍有独立的审批记录 |
| `read_version` | 编码模式下成功读文件返回的 `path` 和 `sha256`，用于本轮版本绑定 |
| `change` | 成功写入后记录 `change_id` 和 `files`，文件字段见第 1.8 节 |
| `rollback` | 已撤销的原 `change_id` 字符串 |
| `test_started` | `{"job_id":"…"}`。测试已启动，可查作业状态及日志 |
| `test_result` | `job_id`、`error` 和可用的进程回执字段，如 `state`、`exit_code`、`stdout_tail`、`stderr_tail`。测试未发现用例时 `error=no_tests` |
| `cancel_requested` | 首次取消写入 `true`。后续跟踪 `state` 事件和快照，避免把取消意图展示为终态 |

### 1.4 状态、错误与恢复

| `state` | 客户端处理 |
|---|---|
| `ready` | 已受理或准备处理下一步。任务仍活跃时跟随事件，重启后可用 `resume` 继续未派发的工作 |
| `delegating`、`inferring` | 正在分工或主模型生成中，跟随事件 |
| `waiting` | 展示待批原始参数。`resume` 保留等待状态，审批通过或拒绝后继续推进 |
| `paused` | 已停在安全边界，`resume` 加载原隔离工作树并从下一项或待办继续 |
| `completed` | 读取 `answer`，允许同一会话发送新消息 |
| `blocked` | 读取 `failure` 和事件。当前运行已结束，允许提交新消息 |
| `cancelled` | 取消已经收尾，允许发送新消息。已完成的写入和其他副作用保留 |
| `unknown` | 回执不能确认。先核对外部状态，必要时由 owner 调用 `close` 记录结论，再提交新消息 |

`200` 和 `202` 描述 HTTP 处理结果，运行是否完成看快照。参数无效或运行 ID 不存在返回 `400`，身份校验失败返回 `401`，冲突返回 `409`，请求体过大返回 `413`。错误响应通常为 `{"error":"…"}`。异步受理后的执行失败通过事件和快照查询。`failure` 包含 `request_id` 与原因 `reason`，按实际情况附带 `http_status`、`received_delta`、`operation_id` 或核对结果。

#### 取消、停服与恢复

- `cancel` 是本轮操作。对 `ready`、`waiting`、`paused`、`inferring` 或 `delegating` 调用时，服务先持久化取消意图。无工具在途时，`queued`、`waiting` 和 `approved` 的操作变为 `cancelled`，运行随之结束，并终止其推进任务。重复取消已取消的运行返回原快照。`completed`、`blocked` 或 `unknown` 返回 `409`。
- 若操作已经进入 `dispatching`，服务等待原回执，客户端应继续订阅。自动测试在收到取消意图后请求终止该测试作业，并等待进程状态。其他独立作业仍须按作业流程处理。回执丢失仍可能进入 `unknown`。取消不自动撤销文件，也不能证明上游停止计费。
- `activity.runs` 列出当前调度中的任务，空闲待批运行需另查会话。`local_jobs` 从最近 50 条作业记录中筛选本机、启动回执为 `ok` 且仍在运行的作业。它不代表所有进程。`shutdown` 停止接纳新 POST，请求中的任务有 5 秒收尾窗口，超时后取消剩余推进任务并请求独立服务退出。关停期间的新 POST 返回 `503 daemon_stopping`。

- 预算耗尽、规划无效、分词预检失败、明确未连接或模型请求被拒绝时，主运行进入 `blocked`。生成断流、执行器丢失回执等无法确认的情况进入 `unknown`。`resume` 不重发状态未知的操作。
- 服务重启时，已进入 `dispatching` 的工具、`inferring` 的主模型和 `delegating` 的团队运行分别按 `runner_receipt_lost`、`gateway_receipt_lost`、`team_interrupted` 转为 `unknown`。正常关停中被取消的任务也可能已记入 `uncertain`。原 `waiting` 审批和 `ready` 工作持久保留，启动时不自动调度。
- 当运行处于 `unknown`、主模型请求 ID 已知且无待办操作时，`resume` 查询网关。查得 `rejected` 转为 `blocked`。查得 `completed` 但无正文时保留 `unknown`，原因记为 `result_unavailable`。其他未确认结果也保持 `unknown`。SSH 作业按下文规则单独核对。对已结束的运行调用 `resume` 保留原状态。
- `close` 仅接受非活跃的 `unknown`。服务把该运行中 `queued` 或 `unknown` 的操作标为 `unresolved`，写入 `owner_review` 并将运行转为 `blocked`。原诊断仍可查询，人工核验不会生成成功回执。

### 1.5 团队模式

`mode=team` 可附 `"team_models":{"planner":"qwen4","workers":["qwen4","small"]}`。字段可省略，最多指定四个成员别名，按分支编号循环。`role_or_model` 用于汇总和未指定的角色。规划需要能生成任务的模型。只支持文本的指定成员不能调用工具。路由进入消息幂等校验，事件 `team_models` 保存分工设置，实际结果看 `team_model`。分支与父运行共用 `rid` 和事件序号。每次模型调用有独立的 `request_id`。

| 事件 | 内容 |
|---|---|
| `team_request`、`team_model` | `agent` 为 `planner` 或分支编号，按 `request_id` 对应预检信息与模型用量 |
| `team_plan` | `tasks` 数组，每项含 `agent` 和 `task`，编号从 `A1` 开始 |
| `team_agent` | `agent`、`task`、`state`。状态为 `running`、`completed`、`failed` 或 `unknown`。终态含 `sources` 及 `answer` 或 `error` |
| `team_dispatch`、`team_tool` | 只读操作参数与回执，通过 `agent` 和 `operation_id` 关联 |
| `team_summary` | 交给父运行的证据字符串，含成功和未完成项，按计划顺序排列 |

规划器只接收当前原始问题，将任务分为 2 至 4 个上下文独立的分支。每支最多 3 次生成、4 次文件调用，最后一轮只给结论。仅允许 `read_file`、`glob` 和 `grep`，越权调用整批拒绝。启用分词时，团队阶段按各次输入及预留输出累计，最多 65,536 Token。

至少一支完成才汇总，否则运行进入 `blocked`。分支的 `unknown` 单独记录，其他分支仍可完成。`team_summary` 仅加入本轮父运行的用户消息，审批续跑时复用，不重新分工。写入、远端执行等操作由父运行按常规审批流程处理。完整限制和示例见[团队模式](TEAM.md)。

### 1.6 工具与审批

| 方法 | 路径 | 返回 |
|---|---|---|
| GET | `/v1/skills` | 已索引的 Skill 元数据数组，含 `name`、`description`、`sha256` 和可选 `profile`。未配置返回 `[]` |
| GET | `/v1/tools` | 默认返回常规模式工具定义数组，各项含 `name`、`description` 和 `parameters`。`?mode=code` 或 `?mode=isolated` 返回[编码工具目录](../protocols/coding.v1.json)，只读交付项去掉写入工具，规划和审查均无工具 |
| POST | `/v1/mcp/reload` | 提交 `{}`，重读启动时指定的配置并返回工具数组。新目录发现失败返回 `502`，保留原目录 |

模型返回消息与所有待办操作一起入库。`pending` 含 `id`、`run_id`、`request_id`、`call_id`、`body`、`state`、`expires` 和 `fingerprint`。操作可能处于 `queued`、`waiting`、`approved`、`dispatching` 或 `unknown`。只在运行和操作都处于 `waiting` 时提交审批，路径中的 `{op}` 取 `pending.id`。`call_id` 是配对模型回执所用的工具调用 ID。

审批指纹绑定工作区、项目、执行环境、工具协议版本、运行 ID、操作 ID 和完整调用。客户端展示原始参数，原样回传 `pending.fingerprint`。指纹不符、操作已变化或重复审批均返回 `409`。`expires` 为 Unix 秒，待批窗口为 300 秒。超时不会主动推进，到期后回复按拒绝处理，派发前再次校验有效期。拒绝产生 `denied` 回执，模型可继续回答。工具已配对但参数无效或未注册时，产生 `failed` 和 `invalid_arguments` 或 `unknown_tool`，无需派发。服务在调用执行器前写入 `dispatched`。令牌和票据不进入模型上下文。

`pending.body` 含 `id`、`name`、`arguments`。外部工具、自定义后台预设、测试和回滚还含 `binding`，参与指纹计算，仅向 owner 展示，不加入模型对话。派发前重新比对当前定义，已更换的调用返回 `failed/tool_changed`。`read_file`、`grep`、`glob`、`git_status`、`git_diff`、`symbol_lookup`、`project_context`、`lsp_inspect`、`bg_status`、`ssh_job_status`、`skill_load` 免审批，其他工具逐项单次审批。手动操作和系统追加的测试会有独立的操作请求 ID，对应的主模型请求可以为空。

- `--skills` 在启动时索引指定目录下的 `*/SKILL.md`。`skill_load` 只接收 `name`，返回元数据与 `instructions`。若存在 `scripts/check.py`，脚本源码快照注册为 `skill_` 加技能名的预设，连字符换为下划线。执行须另行提交 `bg_start` 并审批，时限 15 秒。加载说明不会运行脚本或改变审批策略。
- [MCP](MCP.md) 工具名为 `mcp__别名__工具`，绑定服务、版本、原名、定义摘要和连接标识。重载先发现新目录，旧审批不能切换到新连接，已派发调用等待原连接回执。[Blender 配置](../agentflow/mcp.blender.json) 注册 `mcp__blender__inspect_scene`，参数 `path` 为工作区相对路径，返回场景对象、几何统计、帧范围及分辨率。
- [SSH](SSH.md) 短命令 `ssh_exec` 接收 `target`、`profile`，绑定实际主机、端口、账号、命令和超时。返回 `exit_code`、`stdout`、`stderr`、`truncated`。执行后断线且无法确认退出时保留 `unknown`，不自动重发。

### 1.7 作业与回执

| 方法 | 路径 | 返回 |
|---|---|---|
| GET | `/v1/jobs` | 最近 50 条本地和远端作业记录，按创建时间倒序。返回 `job_id`、`run_id`、`profile`、`target`、`receipt`。一般为已启动的 `ok` 或已有派发记录的 `unknown`。已启动的受管测试也可在 `dispatching` 或 `failed` 时查到。进程状态另查作业详情 |
| GET | `/v1/jobs/{job_id}` | 直接返回本地或 SSH 作业详情。没有登记或查不到作业返回 404，远端绑定变化返回 409，执行器查询失败返回 502 |
| GET | `/v1/jobs/{job_id}/logs?stream=stdout&offset=0` | 本地日志分页。`stream` 可选 `stdout` 或 `stderr`，`offset` 是字节位置。一次至多读取 32 KiB，返回 `stream`、`offset`、`next_offset`、`text`。后续请求使用 `next_offset`，避免跨页截断 UTF-8 字符。远端仅支持详情中的尾部，分页返回 400 `remote_tail_only`，本地文件缺失返回 404 |

`bg_start` 和 `ssh_job_start` 均以启动操作的 `operation_id` 作为 `job_id`。工具回执 `status=ok` 表示操作已获回执，进程状态取 `result.state`。详情接口直接返回 `result` 的内容。两类作业都有 `job_id`、`profile`、`state`、`exit_code` 和两路各最多 4,096 字节的 `stdout_tail`、`stderr_tail`。常见终态为 `succeeded`、`failed`、`cancelled` 和 `timed_out`。

| 远端工具 | 参数 | 行为 |
|---|---|---|
| `ssh_job_start` | `target`、`profile` | 审批绑定 SSH 入口和固定预设 `spec`，含 `argv` 和以秒计的 `timeout`。远端再次核对预设 |
| `ssh_job_status` | `target`、`job_id` | 重连查询。远端详情另含 `target`、`cancel_requested`、`reconciled` |
| `ssh_job_kill` | `target`、`job_id` | 单独审批，登记取消请求。`cancel_requested=true` 时仍须检查实际终态 |

远端查询与取消必须匹配原启动记录和当前目标定义。SSH 入口从标准输入接收 `name`、`job_id`，启动额外携带 `profile` 和 `spec`。远端以 32 位小写十六进制作业 ID 登记后再运行。同 ID 同预设返回原记录，参数不同返回 `job_conflict`。活动状态为 `queued` 或 `running`，心跳超过 20 秒未更新时详情显示 `unknown`。

启动或取消回执丢失时，SSH 适配器只重连查询一次。可确认的结果标记 `reconciled=true`，否则本地运行保留 `unknown`。显式 `resume` 再次查询，记录 `job_reconciliation` 事件，成功核对后写回原工具结果并继续运行。单纯读取作业详情不会推进运行。

若 SSH 配置被移除、目标或参数绑定变化，`resume` 在连接前停止。同步恢复返回 `409`，异步恢复先返回 `202`。两种方式都保留 `unknown`，写入带原 `operation_id` 和 `reason=job_target_changed` 的 `uncertain` 事件，更新快照中的 `failure`。服务不会向新目标查询或重发操作。

### 1.8 Git、文件变更与编码

| 方法 | 路径 | 输入与返回 |
|---|---|---|
| GET | `/v1/git/status` | 返回 `status`（含分支信息的 porcelain v1 文本）和 `truncated` |
| GET | `/v1/git/diff` | 返回 `staged`、`unstaged` 和 `truncated`。未跟踪文件的内容另用 `read_file` 查看 |
| GET | `/v1/changes` | 最近 100 条成功的变更，最新在前。每项含 `change_id`、`run_id`、`files` 和 `rolled_back` |
| POST | `/v1/changes/{change_id}/rollback` | `{}`。为指定原变更创建新的待批撤销运行。记录不存在或已撤销返回 `409` |
| GET | `/v1/test-profiles` | 六个预设的 `name`、`label`、`available`、`command`、`args`、`timeout_ms` |
| POST | `/v1/tests` | `{"profile":"pytest"}`。原工作区单独申请检查，缺省为 `python_unittest`，未知或不可用返回 409 |
| GET | `/v1/project/index` | 增量刷新。返回文件、符号、变更、删除和跳过计数 |
| GET | `/v1/project/symbols?q=NAME&path=FILE` | 查定义、引用、调用者、下游、上游三层 `impact` 和模块依赖，`path` 可省略 |
| GET | `/v1/project/context?q=TASK` | 按任务取片段 |
| GET | `/v1/project/lsp?path=PATH&line=1&column=1` | [按位置查询](LSP.md) |
| GET | `/v1/project/tree` | 已索引文件，最多 2000 个。含 `path/language/lines` 及列表级 `truncated` |
| GET | `/v1/project/file?path=FILE&line=1` | 返回所在源码片段、起始行与总行数。项目接口均可加 `run_id=RID` 读取隔离副本，路径须已被索引 |
| GET | `/v1/runs/{rid}/recovery` | 只读核对未知文件操作。逐文件及整批状态参见[中断核对](RECOVERY.md)，无未知操作返回 409 |
| POST | `/v1/runs/{rid}/pause` | 空对象请求在下一安全边界暂停。`{"after_step":true}` 预约当前项成功交付后暂停，传 `false` 撤销。快照返回 `pause_after_step` |
| GET | `/v1/runs/{rid}/isolation` | 来源、工作树、快照摘要、文件状态、差异、跳过清单和发布标志。查看 `truncated` 了解预览截断 |
| POST | `/v1/runs/{rid}/publish` | 仅复核通过的隔离运行可创建新主目录 `edit_files` 审批。响应为新运行，`pending.body.binding.source_run` 指向隔离运行 |
| POST | `/v1/runs/{rid}/discard` | 删除此运行的工作树及专有数据，成功返回 `{"id":"…","discarded":true}`。运行未结束、发布待定或副本不可用返回 409 |

Git 查询从当前工作区根目录执行，失败返回 `409` 及工具错误，例如 `not_git_repository`、`git_unavailable`。两段差异独立读取，每段上限 16 KiB。Git 查询不参与编辑、生成撤销记录或恢复文件。

**编码模式。** `mode=code` 和 `mode=isolated` 的模型工具集为 `symbol_lookup`、`project_context`、`lsp_inspect`、`read_file`、`glob`、`grep`、`git_status`、`git_diff` 和 `edit_files`。一条助手消息最多含一次 `edit_files`，同一批次覆盖 1 至 16 个不同路径。下面是模型提出的参数示例。

```json
{
  "edits": [
    {"path":"maths.py","old":"return a - b","new":"return a + b","expected_sha256":"read"},
    {"path":"test_maths.py","old":"","new":"import unittest\nfrom maths import add\n\nclass TestMaths(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n","expected_sha256":"new"}
  ]
}
```

1. 已有文件先读回原文。AgentFlow 在审批前将 `read` 替换为本轮相同路径最近一次成功读取的完整 SHA-256。未解析的 `read` 返回 `failed/read_file_required`。新文件使用 `new`，`old` 为空。审批绑定整批实际参数，Runner 对所有目标进行预检并在写入时复核版本。
2. `edit_files`、`write_file` 和 `apply_patch` 成功时，`change_id` 等于原操作 ID。`files` 逐项给出 `path`、`before_sha256`（新建时为 `null`）、写后 `sha256` 与 `bytes`。两种单文件工具还保留顶层 `sha256` 和 `bytes`。
3. 编码运行成功记录变更且未取消时，服务追加独立的 `bg_start` 审批，预设按 `test_profile` 选择。隔离任务可先进行定向检查。此时 `arguments.targets` 和 `binding.targets` 都含一个测试文件路径，`binding.args` 展示完整派生命令。只有定向成功才追加全量审批。未启用定向时直接申请全量。`binding.identity` 和 `binding.cache` 分别在启用受限身份和对应依赖缓存时出现。每次执行须单独批准，拒绝只写 `denied`。
4. 通过 `test_started`、`test_result` 和 `tool_result` 追踪结果。`test_result.scope` 为 `targeted` 或 `full`，`targets` 为路径数组，全量时为空。按[预设规则](TEST_PROFILES.md)识别空测试集，记为 `no_tests`，其他未成功的进程记为 `tests_failed`。零项测试即使退出码为 0 也不算通过。编码运行收到结果后可继续生成答复或提出新编辑，任何后续编辑仍需要审批。
5. 撤销使用 `rollback_changes`，参数为 `{"change_id":"…"}`，审批绑定 `binding.files`。文件版本仍与写后记录相符时恢复原文或删除本批新建的文件。版本冲突会拒绝撤销。批量变更先预检，再逐文件写入，失败时尝试补偿。`compensation_failed` 或异常中断后应人工核对。详见[编码工具与回滚](CODING_TOOLS.md)。

手动测试与回滚直接由 owner 申请，使用新会话 `local_<随机标识>`、`mode=code`、`selector=local`。默认同步返回 `200` 待批快照，异步时可能先看到 `202 ready`。只有后续审批通过才执行。服务用工具回执生成最终答复，无需模型。手动运行的 `completed` 只表示本轮已给出答复，操作成败需查看回执。

**隔离任务事件**　`isolated_requested` 标记运行模式，`isolation` 是创建时的元数据，`project_context` 为 `items`、`stats` 和 `truncated`。`handoff` 保存 `run_id` 和 `summary`。`review_context` 保存关联测试片段、行数、直接调用方、诊断覆盖和新增错误。`plan` 事件每次返回完整步骤列表，`review` 含 `round`、`verdict`、`summary`、`model`、`findings`、`checked` 和 `unverified`。发现项含 `path`、`line`、`message`、`severity`、`source`。快照的 `reviews` 为按时间排序的全部审查，`review` 是最新一次。`pause_requested` 为布尔值。`isolated_change` 的字段与 `change` 相同，主目录 `changes` 不返回副本内的编辑。`edit_rejected` 记录失败的编辑及原因。`publication` 的值为回写申请的新 ID，`published` 为回写后的 `run_id` 和 `change_id`，`discarded` 为清理标记。完整状态和发布条件见[分步交付](MILESTONES.md)。

### 1.9 CLI 对照

在 `agentflow` 目录运行 `python -m miao.cli [--port 8722] 子命令`。默认从环境变量 `MIAO_PORT` 取得端口，未设置时使用 8722。身份令牌取 `MIAO_DAEMON_TOKEN`。下表中大写单词为占位符，方括号表示可选参数。

| 子命令 | 用途 |
|---|---|
| `workspace`、`sessions`、`history SESSION` | 查看工作区、会话或运行首页。更多分页和按消息 ID 检索使用 HTTP |
| `send SESSION TEXT [--id MID] [--model SELECTOR] [--team / --code / --isolated] [--test-profile NAME] [--depends-on RID] [--max-reworks N] [--async]` | 三种显式模式互斥。编码和隔离开发可选测试预设 |
| `index`、`symbols NAME [--path FILE]`、`context TASK` | 项目查询，可加 `--run RID` |
| `lsp PATH LINE COLUMN [--run RID]`、`recovery RID` | 查询定义、类型和引用，或只读核对中断文件 |
| `test-profiles`、`tests --profile NAME` | 查看可用预设，申请主工作区检查 |
| `pause RUN`、`isolation RUN`、`publish RUN`、`discard RUN --confirm` | 暂停、预览、单独申请回写、清理副本 |
| `show RUN`、`events RUN [--after N]`、`watch RUN [--after N]` | 快照、事件数组或逐行输出 SSE 中的事件 JSON。默认从 0 开始 |
| `decide RUN OP FINGERPRINT VOTE [--async]` | `VOTE` 取 `allow` 或 `deny`。`OP` 取本次待批的 `pending.id` |
| `resume RUN [--async] [--checkpoint-seq N] [--verify-receipt]`、`cancel RUN`、`close RUN NOTE` | 继续或核对、请求取消、人工核验并关闭未知运行 |
| `checkpoints [RUN]`、`pause RUN --after-step`、`pause RUN --clear-after-step` | 断点列表或单项历史、预约和撤销 |
| `compact SESSION`、`export SESSION OUTPUT [--jsonl]` | 压缩或导出。默认导出 Markdown，输出文件以 UTF-8 新建，已存在时拒绝覆盖 |
| `models`、`usage`、`tools`、`skills`、`mcp-reload` | 查询模型、用量、常规工具、技能或重载 MCP |
| `git-status`、`git-diff`、`changes`、`rollback CHANGE`、`tests` | 只读浏览或申请手动撤销、单测。再使用 `decide` 审批 |
| `jobs`、`job JOB`、`job-logs JOB [--stream STREAM] [--offset N]` | 作业记录、状态及本地日志。默认 `stdout`、偏移 0 |

### 1.10 离线状态快照

先退出使用该状态目录的 AgentFlow 和网关。在项目根目录运行下面的命令。源状态目录已存在，两个目标路径都必须尚不存在，位于工作区以外且不在各自源目录内。

```powershell
python scripts/state.py backup .runtime/state .runtime/backups/review-01
python scripts/state.py restore .runtime/backups/review-01 .runtime/recovered
```

- 备份会申请启动器的 `instance.lock`。独立启动的服务可能未持锁，仍须先停机。SQLite 备份包含 `flow.db` 和 `gateway.db` 已提交事务。另保存已知的本地作业状态与日志、`changes` 撤销清单及标记。源码工作区、凭据配置与远端进程需单独管理。
- 根清单 `manifest.json` 使用 `format=1`，记录 `schema` 和每个文件的 `sha256`。恢复在临时目录核对文件清单、摘要、SQLite 检查结果与版本后再发布目标。支持 AgentFlow `user_version` 0、1 和网关版本 0。快照明文含历史、工具输出和撤销镜像，仅使用受信副本。
- 恢复保留终态和历史序号。所有未结束的运行转为 `unknown`，追加 `uncertain` 与 `state` 事件，`failure.reason=restored_snapshot`。未决操作转为 `unknown`，清空原指纹与截止时间。网关账本中的 `running` 转为 `unknown`，保留已有费用及预留。恢复不会重启进程、改写工作区或复用旧审批。
- 使用原项目、原工作区和对应配置启动新状态目录，先核对外部结果再通过 `close` 记录结论。需要继续执行时提交新消息并重新审批。普通服务重启的恢复语义见第 1.4 节。完整步骤见[状态快照与恢复](STATE.md)。

### 1.11 并行编码与项目指标

| 方法和路径 | 输入与回执 |
|---|---|
| `POST /v1/parallel/plan` | `message_id/title`、可选规划 `model` 与组参数。返回可编辑 `tasks`、`evidence`、模型与用量，同 ID 复用回执。未创建工作树 |
| `POST /v1/parallel` | `message_id/title/tasks` 及可选的 `concurrency/max_reworks/max_retries/auto_retry/review_model/audit_model/test_profile`，每个成员可指定 `model`。见[并行手册](PARALLEL.md)。同 ID 同规格复用已有组，未知依赖、环、幂等冲突返回 409 |
| `POST /v1/parallel/{id}/revise` | `message_id/revision`、新增 `add` 数组或 `dependencies` 映射。一次性校验版本、环、节点状态和项目模型。详情返回 `revision/can_revise/amendments`，成员带 `can_rewire` |
| `POST /v1/parallel/{id}/repair` | `message_id/task/run_id` 与可选规划别名 `model`。仅生成建议，返回 `repair_id/revision/task/run_id/reason/analysis/text/depends_on/planner_model/usage`。不消耗成员重试次数 |
| `POST /v1/parallel/{id}/decompose` | `message_id/task/run_id` 与可选 `model`。返回 `decomposition_id/revision/analysis/previous_edits/reason/tasks/max_tasks/downstream/planner_model/usage`。仅生成预览 |
| `POST /v1/parallel/{id}/retry` | 单项重试传 `task` 与可选的 `run_id/text/depends_on/model`。确认修复用 `run_id/repair_id`。确认拆解用 `task/run_id/decomposition_id`，可附编辑过的 `tasks`。确认后更新图并扣一次额度。组详情包含 `decompositions` 和成员尝试历史 |
| `GET /v1/parallel` | 最近创建的 50 个组摘要，含各成员和整合运行 |
| `GET /v1/parallel/{id}` | 组详情再含成员 `quality`。每个任务给出 `id/text/depends_on` 和 `run_id/session/state/verdict/files/pending/error`。尚未调度时 `run_id` 为空。`integration` 为空或整合运行摘要 |
| `GET /v1/parallel/{id}/diff` | 已通过成员的 `files`、`conflicts`，逐文件返回 `path/agents/diff/conflict/variants`。冲突版本含 `agent/diff`。支持手动编辑的文件还返回 `base_text/base_sha256`、分块 `blocks` 与各版本的 `text/sha256`。创建整合后返回当次预览，清理后不可读取 |
| `POST /v1/parallel/{id}/integrate` | 无冲突传 `{}`，有冲突传 `{"resolutions":{"path":"member"}}`，短文件也可将成员 ID 替换为 `{text,base_sha256,variants_sha256}`，后者为成员到摘要的映射。键与冲突路径集必须完全一致。产生隔离整合运行，审批经现有 runs 接口完成 |
| `POST /v1/parallel/{id}/resume`、`cancel`、`discard` | 分别恢复可调度成员、停止组和清理已结束的工作树。返回组状态。单个成员不能独自发布或清理 |
| `GET /v1/quality/history?limit=30` | 先按可选 `model` 和 `test_profile` 筛选，再取最近 1 至 100 个结束的模型编码运行，按从旧到新排列。任一实际模型回执命中即入选，记录保留全部参与模型及计量。`truncated` 表明还有更早的匹配项。未测、未审或未知费用保留 `null` |
| `GET /v1/quality` | 项目级[指标和分母](QUALITY.md)，不读代码，不发起模型请求。无标注的误报、漏报及未计价金额为 `null` |

`parallel` 事件关联组和任务，`{"id":"组ID","task":"成员ID"}`。整合运行的任务值为 `null`，运行 ID 等于组 ID。`parallel_context` 记录前置任务、继承文件与截取差异。`merge_preview` 记录选择时的候选与来源。成员仍以原有审批和 SSE 事件为准，组概览从详情刷新。组状态包括 `running`、`paused`、`waiting`、`ready_to_merge`、`integrating`、`reviewed`、`published`、`blocked`、`cancelled`、`discarded`。成员已通过且没有净改动时可以直接进入 `reviewed`。回滚通过变更记录查询，历史 `published` 仍表明曾经回写。

隔离消息、建组和组计划可选 `review_model`。双审必须另传不同的 `audit_model`，均为项目内裸别名。独立隔离任务在 `review_models` 记录选路，组内每个运行在 `parallel` 事件中继承。主审完成产生一条 `review_vote`，聚合后 `review.votes` 含两个独立请求、证据摘要、模型、意见和结论，`disagreement` 表示结论不一致。任一方驳回都不得回写。详见[双审](MILESTONES.md)。

Reviewer 缺少独立结论行且未报告具体问题时，在原预算内允许一次只读重审，记 `review_format_error` 和两次模型计量。明确驳回、诊断错误和检查失败不会因此放行。再次缺失结论保持驳回。

## 2. Go MiaoGateway

默认回环端口 8721。此处 `request_id` 表示单次模型生成，一条 AgentFlow 运行可以有多个网关请求。示例客户端 `agent` 绑定项目 `demo`，仅开放 `fixture`。配置见 [config.example.json](../gateway/config.example.json)。客户端不提交上游 URL、上游密钥或任意 headers。

| 方法 | 路径 | 返回 |
|---|---|---|
| GET | `/healthz` | 进程存活，未探测付费模型 |
| GET | `/v1/models?project_id=demo` | 项目允许的模型对象，键为别名，值含 `tools`、`max_inflight`、`inflight`、`queued`。省略项目时按令牌推断 |
| GET | `/v1/usage` | 当前项目在本网关账本的累计计量与预算，含已移出路由的历史模型。账本不可用返回 `503 ledger_unavailable` |
| POST | `/v1/context` | 按推理请求体预检模型窗口和输入 Token。返回 JSON，不登记请求 ID、不占生成名额 |
| POST | `/v1/inference` | 请求体字段见下。成功返回 text/event-stream |
| GET | `/v1/requests/{id}` | 当前身份下的 `request_id`、`state`、`model`、`usage`、`result_available=false`。未知 ID 返回 404 |
| POST | `/v1/requests/{id}/cancel` | 202 与 cancel_requested 布尔值，表示当前是否找到可取消的调用 |

`request_id` 唯一范围为客户端加项目，格式与 message_id 相同。`role_or_model` 为 `role:main`、`role:code`、`role:fast` 或 `model:<alias>`。`max_output_tokens` 取 1 至 8192。`messages` 是非空数组，支持文本和[用户的多模态输入](GW_MEDIA.md)，角色包括 system、user、assistant、tool。`tools` 可省略。网关预检和生成请求上限 12 MiB。使用样例中的 `inference` 对象作为请求体，不能直接提交包含示例响应的整个文件。

- 预检与生成都须传 `project_id`，按同一身份与模型规则路由。配置 `"token_counter":"strata"` 时，预检返回 `model`、`count_method=strata`、`window_tokens`、`input_tokens`、`max_output_tokens`，计数服务不可用返回 502。`byte_estimate` 返回同形估算结果，配套 `window_tokens`。未配置时仅返回 `model` 和 `count_method=bytes`。
- AgentFlow 在 `context_budget` 事件中补充 `request_id`、`effective_tokens`、`before_tokens` 和 `fits`。按生效窗口预留 2,048 个输出 Token，压缩后再次分词。仍超限则以 `blocked` 结束，不发起推理。详见[上下文管理](CONTEXT.md)。
- 消息结构包括 `role`、`content`，assistant 可附 `tool_calls` 数组，元素为 `id`、`name` 和对象 `arguments`。tool 通过 `tool_call_id` 关联，content 是序列化后的工具结果。
- HTTP 阶段失败有 400、401、403、409、422、429、503。相同 ID 和内容返回 409 与已有状态，不同内容为 409 request_conflict。网关重启后，账本中原来的 `running` 转为 `unknown`。当前仅支持状态查询，不能用原请求 ID 取回已丢失正文。
- SSE 事件按 `event: kind` 和 `data: JSON` 加空行发送。数据封套包含 `request_id`、`seq`、`data`。网关的 `seq` 在单条推理流内从 1 连续递增，没有 `id` 行或续传端点。客户端续传使用 AgentFlow 的运行事件接口。`started` 指明实际模型。`text_delta` 和 `tool_delta` 是未确认内容。可选 `usage` 后跟唯一的 `completed`，或以 `error` 终止。连接提前关闭时不得提交内容。
- 当前 Chat 适配器要求上游发送单行 SSE data、单 choice、有效结束原因及 `[DONE]`。支持 stop 和 tool_calls，按 index 拼装并行参数，拒绝重复调用 ID、缺少结束标志、截断的工具 JSON、过大响应与无法识别的结束原因。实际模型范围应由接入测试确认。
- 网关同一项目只允许受信配置中的模型，未授权端点不能因失败而补位。示例离线配置同时处理 4 个请求，超过上限立即返回 429。总生成时限 90 秒，当前不自动重试，取消并不证明上游停止计费。
- 模型条目的 `temperature` 可选，显式 0 会原样传给 Chat 上游。Strata 配置只允许 1 路并发。满载时同 ID 优先按原账本返回 409，新 ID 返回 429。上游连接建立失败、400/401/403/404/413/422/429 对应 SSE error 的 `rejected`。缺少有效终止帧为 `interrupted`，无法确认受理情况的上游错误为 `unknown`。截止时间到达不视作用户主动取消。

### 2.1 模型选择与预检锁定

- 网关按客户端凭据绑定的项目过滤模型。显式 `model:<alias>` 只用指定别名。`role:<name>` 按配置顺序选择允许、满足工具要求且有余量的首个模型。全局和模型的 `max_inflight` 同时生效。同一别名跨项目共享并发。没有合格模型返回 `422 no_allowed_model`，名额已满时进入可选的 `max_queue` 等待队列，队满返回 `429 busy`，排队取消时返回 `429 queue_cancelled`。登记前的 `X-Miao-Priority` 支持 `review/interactive/background`。
- `/v1/context` 可在模型满载时预检，成功后网关在内存中保留 5 分钟的路由及内容指纹。预检不预占生成名额。AgentFlow 将预检选定的 `model` 作为 `model:<alias>` 用于同一请求的再次计量和生成。主模型、团队规划器与子任务都遵守这一约定。若指定模型在生成时满载，请求可能被拒绝。
- 生成登记后固定模型。流中断、取消、上游拒绝或受理情况未知时不会自动改投其他模型。同一个运行内不同的模型请求有独立 ID，可各自重新选路。AgentFlow 的 `selector` 保留原选择器，实际选用的别名见 `model` 或 `team_model` 事件。

### 2.2 用量、费用与限额

`GET /v1/usage` 顶层字段为 `project`、`budget_micros`、`spent_micros`、`reserved_micros` 和 `models`。`budget_micros=null` 表示未设置项目上限。每个模型统计项包含以下字段。

| 字段 | 含义 |
|---|---|
| `model`、`requests`、`completed` | 别名、登记量、完整成功响应数 |
| `metered`、`input_tokens`、`output_tokens` | 成功响应含有效的输入和输出计量时才累计。接受 `prompt_tokens` 与 `completion_tokens`，或 `input_tokens` 与 `output_tokens` |
| `unmetered`、`unknown` | 前者包括成功但用量缺失或不全的请求及未确认结果。后者统计未确认结果，包括中断和取消。只含 `total_tokens` 的回执无法拆分计量 |
| `cost_micros`、`reserved_micros` | 已计价金额与尚未结算的预留。没有可结算记录时 `cost_micros=null` |

金额单位为项目币种的百万分之一。单价以每百万 Token 的微单位配置，每次请求将输入和输出的费用相加，再向上取整到微单位。`spent_micros` 仅累计已确认费用，不能从零推断模型免费。

配置 `project_budget_micros` 要求项目所有候选模型都有 `strata` 实测或 `byte_estimate` 预估和双向价格。预检与生成须匹配项目、请求 ID、模型、消息、工具与输出上限。缺少有效预检返回 `422 context_required`。网关登记时按预检输入和最大输出预留费用，超过额度返回 `429 budget_exceeded`。不可定价且无预留的历史请求可能导致 `429 budget_unresolved`。上述拒绝发生在上游生成前。

完成且有完整用量时按实际结算。明确拒绝时释放预留，中断、取消、结果未知或缺少计量时保留预留，重启后继续生效。调价不追溯历史。字段示例与配置见[网关选路与用量](GATEWAY.md)。

## 3. Rust MiaoTools

启动参数依次为绝对工作区和可信 Python 解释器。私有子进程不监听网络。JSON-RPC 2.0 子集，一行一个对象，每条上限 1 MiB，整型 RPC id 仅用于管道配对。一个连接同一时刻只有一个准备中的操作。与 MCP 的发现、生命周期和授权仍然是不同的协议。

1. `initialize` 每个 Runner 只接受一次配置，返回 `protocol=miao.tools.v1` 和工具列表。Python 验证协议版本和完整工具集合后才继续。`params` 可含 `jobs_dir`、`changes_dir`、`git_path` 与 `profiles`。
2. `tools.prepare` 携带 `operation_id`、`name`、`arguments`。Rust 临时保留原参数，返回 `ticket` 和 `requires_approval`。只在上层策略允许之后调用此方法。
3. `tools.execute` 只接收操作 ID、ticket 和 approved。禁止客户端提供第二份参数。尝试消费会移除准备项，10 秒后失效。批准字段只能由可信 Daemon 填写。票据是请求指纹而非密钥，跨进程的操作去重由 AgentFlow 负责。
4. RPC 业务错误为 `error.code=-32000` 和简短错误标识，常见值包括 path_denied、link_denied、exists、conflict、ambiguous_edit、approval_required、profile_denied。执行器明确拒绝返回 failed，传输中断或超时按 unknown 处理。

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "initialize",
  "params": {
    "jobs_dir": "D:/MiaoState/jobs",
    "changes_dir": "D:/MiaoState/changes",
    "git_path": "D:/Git/cmd/git.exe",
    "profiles": {
      "python_info": {
        "command": "{python}",
        "args": ["-I", "-S", "--version"],
        "timeout_ms": 10000
      }
    }
  }
}
```

`jobs_dir` 为工作区外的绝对路径。AgentFlow 使用 `<state>/jobs`，直接传 `{}` 兼容临时目录模式。`profiles` 是启动时合并的命令和技能预设，不能覆盖内置名。`command` 取可执行文件绝对路径或 `{python}`，`args` 为可省略的固定字符串数组，`timeout_ms` 为正整数。审批与 Runner 使用同一份命令快照。

`changes_dir` 指向工作区外的撤销目录。AgentFlow 默认用 `<state>/changes`。独立管道客户端省略时，记录仅在该 Runner 存活期间有效。`git_path` 使用工作区外的受信绝对路径，未提供时 Git 查询返回 `git_unavailable`。`git_status` 和 `git_diff` 只接受 `{}`。`edit_files` 与 `rollback_changes` 的审批和回执见第 1.8 节，直接向 Runner 提交已有文件的编辑必须使用真实摘要。

工作区文件的相对路径统一用斜线。拒绝点开头的路径组件、父目录、绝对路径、冒号和反斜线。读文件 offset 从 0 开始，搜索结果行号从 1 开始。文件修改的 expected_sha256 对应原始完整 UTF-8 文件，包括换行。当前补丁仅支持旧片段唯一匹配，不能提交任意 diff。搜索 limit_reached 表示触及上限，不能据此推断实际匹配总数。

`bg_start` 只接收 `profile`，`bg_status` 与 `bg_kill` 只接收 `job_id`。本地详情另含 `pid`、`elapsed_ms`、`timeout_ms`、`stdout_bytes` 和 `stderr_bytes`。Runner 负责超时和取消，在作业目录保存 `status.json`、`stdout.log`、`stderr.log`。重启后保留终态和日志，失去监视的 `running` 记录在查询时转为 `interrupted`。不使用历史 PID 终止进程。详见[本机作业](JOBS.md)。

## 4. 接口演进

v0.11.0 继续沿用当前表和 schema 版本。执行断点从事件投影，失败拆分保存在组规格和规划记录，读取旧运行时不需要回填。旧程序不能解释已确认的拆解，回滚前应结束受影响的组并恢复配套备份。

v0.10.0 复用现有表，组规格内保存 `amendments` 和带版本的 `retries`。规划回执表以组 ID 隔离修复预览。独立审查采用每轮事件，不要求重建旧任务。上下文检索在无定义命中时可返回 `match_line` 指示库方法调用位置。

v0.9.0 增加 `parallel_plans(message_id,spec,request_id,result)`，子任务重试历史保存在组规格中。未确认的规划回执不自动重发。

v0.8.0 以 `IF NOT EXISTS` 增加 `parallel_groups(id,message_id,spec,state)` 表和 `group_members` 事件索引。保留 `user_version=1` 与现有运行、操作表。已有项目第一次打开自动补齐。升级前应停服，妥善保留原状态目录。[离线快照](STATE.md)只复制数据库和指定的作业、撤销文件，不含工作树。降级先处理待批、未知及未回写的组，再恢复升级前整套状态和二进制，旧版不能识别组约束。

v0.7.0 使用原 SQLite 表和 `user_version=1`，新增状态与事件。重启服务使用同一状态目录，避免在仍有隔离任务、待批回写或非默认测试预设的运行时降级。降级应停止服务并使用升级前的状态备份及成套旧二进制。旧版本无法区分隔离操作和主工作区操作。

v0.5.0 保留 HTTP v1、`miao.tools.v1`、默认单 Agent、同步提交和原有事件封套。增加编码模式、Git 只读查询、批量编辑、撤销、单元测试、取消、导出、模型容量和预算接口。旧运行未记录取消意图时 `cancel_requested=false`。客户端遇到新增事件应保留游标并以运行快照核对状态。工具集合需要 Python 与 Rust 配套更新。

AgentFlow 首次打开旧库时将 `user_version` 从 0 更新为 1，拒绝打开更高版本。网关账本为 `requests` 增加可空的 `reserved_micros` 和 `cost_micros`。回退前应停服并保留升级前的完整状态与工作区副本。旧版本无法处理新增操作与编码证据，也不会执行新版预算控制。

v0.4.0 沿用 HTTP v1 与 `miao.tools.v1`。新增工作区和会话索引、异步调度、可续传的运行事件流、文本预览和团队分工。未提供 `mode` 时按 `single` 处理，未指定异步时保留同步行为。AgentFlow SQLite 新增 `event_kinds` 索引，沿用原表和事件封套。回退前结束未完成的团队运行并备份状态库，旧版无法识别 `delegating` 和 `team_summary`，也无法复用团队证据。

v0.3.0 沿用 HTTP v1 与 `miao.tools.v1`。本版新增预检、技能、远端作业和本地日志，扩展 Runner 初始化参数。网关、AgentFlow 与 Runner 应同步升级，尤其是启用 Strata 计数时。未改动原有 AgentFlow SQLite 表结构。回退时需分别保存本地作业目录和远端登记库，旧版无法从原有事件重建这些文件。

v0.2.0 增加三个 Rust 工具并继续使用 `miao.tools.v1` 的 prepare/execute 封套。Python 会核对完整工具集合，须与 Rust 同步升级。未改变 SQLite 表结构。上下文检查点使用事件版本 1，旧版忽略该事件并重建原始历史。回退前应结束新版待批操作并备份状态库。

v0.1.1 保持参数名不变。grep 的 query 仅指正文，pattern 只过滤文件路径，省略时查整个工作区。`*.py` 只匹配根目录，`**/*.py` 包含根目录和子目录。长行预览围绕命中位置截取。补丁把重叠命中视为歧义。全 CRLF 原文可接受用 LF 表达的多行替换片段，原始摘要仍按完整文件计算。

新增可选字段前必须验证双方解码器。当前 Go 请求和 Rust 参数采用严格字段检查，应先升级接收方再升级发送方。若兼容性不能证明，保留 v1 并新增 v2。使用 `python scripts/verify_contracts.py` 校验工具目录与样例，使用 `python scripts/check.py` 进行行为回归。不得用前端展示摘要替代实际审批参数。
