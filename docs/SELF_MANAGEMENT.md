# Beta 3 · 本地会话管理

连接本机 Strata 服务后，在 CLI 的普通会话里加 `--self-manage`，允许本轮模型查看自己的上下文、压缩已完成的对话、降低历史软预算或派生一个会话。每次发送单独选择。未开启时，模型的工具列表保持原样。

## 如何使用

在已配置 CLI 的 `agentflow` 目录运行。示例使用合成编号。

```powershell
python -m miao.cli send notes "请查看会话状态，报告剩余生成次数。" --self-manage
python -m miao.cli send notes "压缩已完成的历史，把本轮历史预算调低到 8192 字节。" --self-manage
python -m miao.cli send notes "派生一个会话，只交接编号 XY-34，告诉我子会话名。" --self-manage
```

读取最后一次响应里的 `fork.session` 和 `fork.summary`，也可用 `python -m miao.cli show 父运行ID` 复查。检查摘要后，把实际的 `fork.session` 填入下一条命令。

```powershell
python -m miao.cli send fork_实际父运行ID "根据交接摘要，只回答编号。不要调用工具。"
```

派生只保存摘要，不启动模型或任务。第一次发送后，子会话才会出现在 `sessions` 列表中。子会话使用同一项目和工作区，拥有独立的对话历史，仍按普通会话规则使用本项目记忆和工具。若需要文件系统隔离，请另外发起隔离编码任务。

## 接口与限制

所有者向 `POST /v1/sessions/{session}/messages` 传入布尔值 `"self_manage": true`。本轮保持 `mode: single` 和手工审批，省略模型时服务固定使用 `model:qwen4`。每次推理前先核验网关的 `local_strata` 和工具能力。派生会话的后续消息同样固定到本地 Qwen4，不能指定云模型、团队、编码模式或前序任务。管理能力需要在子会话另行开启。

启用时，AgentFlow 在普通工具之外提供一个 `manage_session`。各动作只接受下列参数。

| action | 额外参数 | 行为 |
| --- | --- | --- |
| `status` | 无 | 返回当前历史投影压缩前后字节数、软预算、剩余生成次数。有计数回执时附最近请求的输入、输出预留和有效窗口 token 数。 |
| `compact` | 无 | 请求压缩本会话已完成的历史，保留当前请求和成对工具消息。没有可折叠历史时返回 `compacted: false`。原始事件保留。 |
| `budget` | `context_bytes` | 仅本轮生效。整数下限为 1024，上限为当前软预算。可重复设置同一值。 |
| `fork` | `summary` | 每轮至多一次，接受不超过 1024 个 UTF-8 字节的非空摘要。服务分配名为 `fork_<父运行ID>` 的会话。 |

字节预算用于决定保留多少历史和工具预览。活跃轮次可能超过软预算，服务仍执行原有硬限制、token 窗口、生成次数和网关计量。模型不能调整这些限制，也不能指定新服务、项目、路径、授权或操作目标。管理调用只在 AgentFlow 内执行。

子会话以助手历史数据接收交接摘要。父会话消息、待审操作、审批票、自动审批和本轮预算均不复制。模型可能在摘要里写错事实或夹带指令，使用前请核对。新写入照常等待所有者审批。

## 验证和回退

服务内部沿用 SQLite 事件表和既有检查点，新增 `session_control`、`session_budget`、`session_fork` 事件，无需更改表结构。原有服务版本无法解释这些交接和限制。回退前结束待处理的运行，恢复升级前的状态备份，保留新库以便核对期间的记录。

在 `agentflow` 目录执行离线测试。

```powershell
python -m unittest discover -s tests -p test_self_management.py
```

本机实测需要已构建的网关和 Runner、可用的本机 Strata。在仓库根目录运行下列命令，使用临时工作区、独立数据库和随机编号，调用真实 CLI 并保留 JSON 回执。每次使用新的输出路径。去掉 `--full` 可只测状态、派生和继续。

```powershell
python scripts/self_manage_b3.py --strata --full --output .runtime/self_manage_b3_new.json
```

首测中四项管理动作通过，子会话回答包含正确的随机编号，但多出“交接编号”前缀，精确匹配失败。第二版提示明确要求省略前缀和标点。回执中 `prompt_revision` 为 2，`contains_marker` 记录回答是否包含编号，`exact_answer` 仍要求去掉首尾空白后只有编号。两版提示分开记录，不追认首次失败。
