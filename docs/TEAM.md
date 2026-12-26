# 只读子任务与主运行汇总

需要为各成员分配独立文件写入、测试和复核时，见[多 Agent 并行编码](PARALLEL.md)。

在一次请求中明确选择 `team` 模式。适合核对不同文件、并行查证问题或分别评估两种方案。默认 `single` 保留普通运行流程。已启用的 SSH、MCP、Skill 和后台作业仍由主运行单独决定是否使用、是否提交审批。

## 多模型协作

多个别名可用时，在桌面端切换到「多 Agent」后展开「团队模型」，或在 TUI 的命令面板查找「团队模型」。可以选择规划者并按顺序添加成员模型。普通输入区的模型负责最后汇总。

CLI 的 `--model model:qwen4` 指定汇总模型，`--planner qwen4` 指定规划模型，按任务顺序重复 `--worker` 可循环分配成员。采用[混合示例](GATEWAY.md)时可在已连接 daemon 的客户端终端执行下面的合成任务。

```powershell
python -m miao.cli send sample "分两项，第一项把 lemon 转大写，第二项计算 31 乘以 7。只汇总两项结果。" --team --model model:qwen4 --planner qwen4 --worker mini54 --worker mini5
```

只有操作者提交的 `team_models` 可改变分工。明确指定的规划模型应支持工具。只支持文本的成员会收到不含文件工具的独立任务，适合分析已提供的数据。规划、分支、汇总均走项目白名单与用量登记。切换到其他供应商前核对任务与历史可披露范围。时间线的 `team_model` 记录实际选中模型，不能从目标别名推断已完成。

## 使用

按 [README](../README.md) 启动本机 Strata 与 AgentFlow，准备两个含不同编号的临时文件 `left.txt`、`right.txt`。在带有相同 `MIAO_DAEMON_TOKEN` 的客户端终端进入 `agentflow`，使用项目虚拟环境执行以下命令。用返回的运行 ID 替换 `RUN_ID`。

```powershell
python -m miao.cli send review "请分两个独立子任务分别读取 left.txt 与 right.txt 的编号，再合并报告两个编号。只读。" --team --async
python -m miao.cli watch RUN_ID --after 0
python -m miao.cli show RUN_ID
```

HTTP 客户端在 `POST /v1/sessions/review/messages?async=1` 的 JSON 中指定模式。

```json
{
  "message_id": "review-001",
  "text": "分两个独立子任务分别读取 left.txt 和 right.txt 的编号，汇总时给出两个编号。",
  "mode": "team",
  "role_or_model": "role:main"
}
```

`message_id` 在会话内唯一，同一请求重复发出时返回原运行。切换模式或修改正文要使用新消息 ID。任务完成或需要审批时，按[接口契约](CONTRACTS.md)查看快照。主运行申请写入时，请核对文件、版本与差异，再决定是否批准。

## 调度与边界

1. 主运行进入 `delegating`。规划器收到当前请求原文，调用 `assign_tasks` 提交 2 至 4 个独立任务。该调用只定义计划，无法访问文件。无法生成有效计划时停止，运行状态为 `blocked`。请在本轮写明任务目标与文件路径，规划器不会读取过去的对话。
2. 分支 A1 至 A4 分别维护消息列表。每个分支只看到自己的任务、工具调用和回执。只允许 `read_file`、`glob`、`grep`，每批先检查所有工具和参数。遇到写入、执行命令或其他越权调用就拒绝整批。所有分支只读访问同一工作区，其他进程仍可能改写文件。文件哈希用于核对版本。
3. 分支异步推进。规划器、分支及主回答经同一个 Go 网关，默认沿用主运行的模型选择器，可分别指定别名。启动器按生成槽位和队列容量分配许可。Strata 当前只允许一次生成，分支在等待工具和分词时可以交叉执行。私有 Rust 管道一次处理一个工具请求。
4. 每个分支最多 3 次生成，前两次可查询，最后一次只允许给出结论。累计最多 4 次文件工具调用。团队阶段最多生成 13 次、派发 16 次读取。启用分词时逐次校验模型窗口，按输入及输出预留累计，团队阶段上限 65,536 Token。该预算按请求预留量计算，实际用量从 `team_model.usage` 查阅。父运行另用普通的生成步数和窗口预算。
5. 每个分支返回结论、来源、已知文件摘要或失败原因。至少一个成功时按计划顺序合并，主模型据此回答。部分失败保留标记。主运行只在本轮及其审批续跑时收到团队汇总，后续对话保留原问题和最终回答。原始子任务输出仍可在本次运行的事件中核对。

## 持久化和恢复

团队与主运行共享一个 `run_id` 和 SQLite 事件游标。按 [AgentFlow API](CONTRACTS.md) 读取 `GET /v1/runs/{id}/events?after=N` 或订阅 `/stream`。序号使用原始 `seq`，允许跳号。

| 事件 | 用途 |
|---|---|
| `team_requested` | 当前运行使用团队模式 |
| `team_request`、`team_model` | 模型请求 ID、分支、分词预算、模型名及用量，规划阶段分支名为 `planner` |
| `team_plan` | `tasks` 按计划顺序列出 `agent` 和 `task` |
| `team_agent` | 用 `agent` 识别同一分支，`state` 为 `running`、`completed`、`failed` 或 `unknown`，终态包括 `answer` 或 `error`、`sources` |
| `team_dispatch`、`team_tool` | 按 `operation_id` 对应只读调用及其回执 |
| `team_summary` | 交给主运行的证据文本，后续审批直接复用 |

在分工期间发生进程中断，重启后标为 `unknown`，不会自动再派发。核对最后的 `team_request`、`team_model`、`team_dispatch` 和 `team_tool` 后由操作者决定如何收尾。已完成汇总、正在等待审批的运行重启后复用同一审批与证据。

## 开发回归

在 `agentflow` 目录运行 `python -m unittest discover -s tests -p test_team.py -v`。脚本化模型覆盖许可排队、分支上下文隔离、越权整批拒绝、Token 与轮次上限、取消、部分失败、审批恢复以及分工中断后不重发。实机范围见[验收记录](VERIFICATION.md)。
