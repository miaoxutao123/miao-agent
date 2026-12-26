# 并行任务值守

值守允许项目所有者在指定时段内，为一个[并行编码组](PARALLEL.md)的隔离成员代批编辑和测试。AgentFlow 服务负责调度，App、TUI 和 CLI 断开后无需保持客户端连接。服务停止期间不会推进，墙钟时间仍计入期限。

**只在信任项目及其测试代码时开启。** 限定可编辑路径只约束代批的文件修改。测试仍会运行项目代码，可以读取其他文件或启动子进程，实际权限取决于[测试预设与运行身份](TEST_PROFILES.md)。值守不会批准任意命令、创建新文件、SSH、MCP、撤销、整合或发布。组成员的编辑留在各自的[隔离工作树](ISOLATION.md)。

## 开始与停止

在 `agentflow` 目录运行 CLI。先连接已启动的服务，并在当前进程配置对应的 `MIAO_DAEMON_TOKEN`。默认地址为 `127.0.0.1:8722`，可用 `MIAO_PORT` 或 `python -m miao.cli --port 端口号 ...` 指定端口。

```powershell
python -m miao.cli parallel list
python -m miao.cli parallel show GROUP_ID
python -m miao.cli parallel watch GROUP_ID
```

将 `GROUP_ID` 换成组 ID。核对成员目标、共同基线、`revision`、`test_profile` 及当前等待的审批。可为 `running`、`waiting` 或尚无成员运行的延迟启动组发起值守，同组同一时间只允许一轮活动授权。

以下 `watch-start.json` 与[配额示例](PARALLEL.md)对应。假设三个文件均已存在，预期完整文件分别是 `NORTH = 300`、`SOUTH = 600`、`TOTAL = 900`，每个文件恰好一行，UTF-8 无 BOM，末尾有一个 LF。示例摘要已按这些字节计算。其他项目请替换路径、摘要、版本和预设。

```json
{
  "action": "start",
  "revision": 0,
  "test_profile": "python_unittest",
  "paths": ["north.py", "south.py", "total.py"],
  "outputs": {
    "north.py": "d32dea0048a7adeeda40e8ef79cf8e7fcbb01f78adbdaa36a4fb1a23f89c46b6",
    "south.py": "3d335f557a79928289d272ec43a8a0b39a40d0783e0530711a1dae30fc62d18f",
    "total.py": "8247dc6d1f9069c462441d3905da2f08f7e321bce0d45c49bc0b592c11f48d3a"
  },
  "minutes": 30,
  "max_approvals": 6,
  "delay_seconds": 0
}
```

```powershell
python -m miao.cli parallel watch GROUP_ID --file watch-start.json --confirm
python -m miao.cli parallel watch GROUP_ID
```

保存返回的 `id`，它是本轮授权 ID，与组 ID 和成员运行 ID 不同。若启动请求断线，先查询该组的最新值守状态。停止时把以下内容保存为 `watch-stop.json`，用当前轮次的 `id` 替换 `WATCH_ID`。

```json
{"action": "stop", "id": "WATCH_ID"}
```

```powershell
python -m miao.cli parallel watch GROUP_ID --file watch-stop.json --confirm
```

`parallel watch` 不带 `--file` 时只查询，提交启动或停止 JSON 都需要 `--confirm`。顶层 `python -m miao.cli watch RUN_ID --after 0` 只跟随单个运行的事件流，不改变授权。

## 预约跨夜任务

1. 建组时传 `"deferred": true`，让组停在 `paused`。此时没有成员运行，也不产生等待数小时的旧审批。已有活动组的排期只会延后代批，无法延长单次审批的五分钟有效期。
2. 在上述启动请求中省略 `delay_seconds`，增加 `start_at`（未来 24 小时内的 Unix 秒）和 `idle_minutes`，例如 30。`minutes` 从计划开始时刻起算，最久 24 小时。根据本机时区可用 `[DateTimeOffset]::Now.AddHours(8).ToUnixTimeSeconds()` 计算八小时后开始的时间。排期生效到首次派发之间有调度和模型等待延迟。
3. 需要自动调整计划时，按[失败拆解与接管](PARALLEL.md)固定模型和重试预算，再在本轮授权内指定 `autonomy`。未授权时，重复失败仍等待人工处理。新增成员受同一批文件、输出、时间和次数约束。
4. 查看 `next_start_at`、`last_progress_at`、`idle_until`、`next_check_at`。`idle_minutes` 取 0 至 1440，默认 0 关闭。计时只认成员状态变化、模型回执、修改、测试、复核和自动调整事件。读取进度不会给任务续期。长测试期间若没有这些事件，也可能触发停滞，请据测试上限留足时间。停滞进入 `attention`，到期进入 `expired`，均停止发放新许可。

需要在进程意外退出后恢复时，先按 [README](../README.md) 配好服务令牌，保持主机开机和推理服务在线，在项目安装目录运行以下命令。

```powershell
python scripts/local.py --strata --workspace E:\Projects\Sample --state E:\MiaoState\Sample --max-restarts 3
```

`--max-restarts` 取 0 至 10，默认不重启。监督进程只处理当前服务对启动成功后的意外退出，以 1、2、4、8、10 秒封顶的间隔重启，沿用同一状态目录。主动关闭不重启。需要跨模型接管时，将 `--strata` 换成 [`--cloud`](CLOUD.md)。交互启动器 `--stay` 让关闭界面后服务保持在线，独立宿主崩溃重启选项只属于 `local.py`。系统休眠、重启或监督进程自身退出期间不会执行任务，不会补发已过期的授权。

## 授权范围与额度

| 字段 | 生效规则 |
| --- | --- |
| `revision`、`test_profile` | 必须与当前组一致。服务保存预设的命令、参数、时限等绑定，再核对每次实际测试请求 |
| `paths` | 1 至 32 个不同的、共同基线中已有的相对路径，按文件名精确匹配。整组共享这份清单，不按成员分配。编辑批次可以只触及其中一部分 |
| `outputs` | 可选。非空时键必须与 `paths` 完全一致，值为 64 位小写十六进制 SHA-256。每次编辑都要匹配所改文件的完整结果摘要，包含空白、换行和 BOM。省略或传 `{}` 时 `pinned=false`，授权范围内的替换不再限定最终内容 |
| `minutes`、`delay_seconds` | 时长为 1 至 1440 的整数分钟。可选延迟为 0 至 120 的整数秒，默认 0。延迟期间已显示 `active`，到 `started_at` 才开始代批。`started_at` 和 `expires_at` 均为 Unix 秒 |
| `max_approvals` | 全组共享 1 至 100 次。一次 `edit_files` 批次算一次，定向和全量 `bg_start` 各算一次。六次仅够示例中三个成员各改一次、各做一次全量测试。重试、返工和额外测试可能需要更多额度 |

代批前核对操作指纹、工作树基线与既有修改回执。对编辑还核对旧版本 SHA-256，固定输出时核对唯一替换结果。测试只接受原预设，或该预设支持的单文件定向检查。定向通过后安排全量测试，仍需单独审批。

各活动组分别推进，同一轮授权同时最多只有一个调度任务。同组中先恢复可继续的 `ready` 成员。等待审批的成员按进入 `waiting` 的事件先后处理，后续测试排在已等待的其他操作之后。授权有效性在异步核验后和执行器领取操作前重新检查。

## API 与审计

请求在本机 AgentFlow 的 `/v1` 接口上使用 `Authorization: Bearer <owner-token>`。请求正文与上述 JSON 文件相同。

| 方法和路径 | 返回内容 |
| --- | --- |
| `POST /v1/parallel/{gid}/watch` | 启动或停止后返回这一轮的值守详情。HTTP 200 只表示命令已处理 |
| `GET /v1/parallel/{gid}/watch` | 最新轮次的 `id`、状态、原因、时间、范围、版本、预设、`pinned`、`used`、`max_approvals` 和倒序 `history`。从未开启时只返回 `{"state":"off"}` |
| `GET /v1/parallel/{gid}`、`GET /v1/parallel` | 组详情中带 `watch`，列表省略代批历史 |
| `GET /v1/activity` | 有活动值守时，`watches` 列出组 ID，空时该字段可省略 |
| `GET /v1/runs/{rid}/events` | 按成员运行查审批、撤回、派发、工具回执、测试和复核证据 |

认证失败返回 401。参数格式错误或未知 ID 通常返回 400。已有活动授权、过期的组版本、路径不在基线、用旧轮次 ID 停止新授权等冲突返回 409。先刷新组和授权再决定下一步。

`history` 和 `used` 记录实际授出的自动审批，保留后来被撤回的记录。按 `operation_id` 关联成员的 `watch_approval`、`approval.actor=watch`、`watch_revoked`、`dispatched` 和 `tool_result`。已授权不代表已派发或成功。测试应另查 `test_result.scope`、退出码和独立复核结论。最新值守视图只显示最近一轮，旧轮次仍可从成员事件追溯。

## 到期、撤回与恢复

| 状态 | 含义与下一步 |
| --- | --- |
| `active` | 正在等待生效或在有效期内处理成员。代批依赖服务进程，定时检查及异步核验可能让界面状态稍晚变化 |
| `attention` | 需要人工核对。可能是超范围、摘要不符、成员暂停或结果未知、组阻断、授权绑定改变、单项审批过期或仍有待批操作但额度已用完。先读 `reason` 及原审批 |
| `expired` | 本轮已到期。剩余额度不会延长期限 |
| `stopped` | 所有者停止了本轮，或恢复离线快照时撤销了活动值守 |
| `finished` | 成员阶段已结束或组已取消、丢弃等。另看任务组状态判断是否可整合，不能据此认定通过或已发布 |

- 人工修订任务图、拆分、手工重试会使旧授权失效。已配置的自动重试沿用同轮授权边界和剩余额度。成员阶段完成后仍需用户单独决定整合与回写。
- 停止值守不会取消组，也不回滚已经发生的修改。结束授权时，仍处于 `approved` 且最后由本轮代批的操作退回 `waiting`，保留原操作 ID、指纹和原截止时间，追加 `watch_revoked`。人工批准不受影响。已进入 `dispatching` 的操作继续等待原回执，不再次执行。停止指令使用最新轮次 ID，重复停止已结束的同一轮不会改写其终态。
- 单次审批从进入等待起约 300 秒有效，独立于值守时长。延迟、重启和撤回都不会刷新该期限。过期的操作不能靠重新开启值守执行。审批仍在等待时可在成员详情核对后人工处理，过期同意按拒绝记账。
- 使用**原状态目录和原工作树**重启服务时，有效授权会重新核对组和隔离副本。此前已写入自动审批但尚未派发的操作不重复扣额。派发中断且回执未确认的运行会转为 `unknown`，需按[执行检查点](CHECKPOINTS.md)核对。恢复到新目录的[离线快照](STATE.md)会撤销活动授权，不能用于续跑。

## 验收范围

`python scripts/overnight_check.py --delay-seconds 18 --output .runtime/overnight.json` 在临时工程中预约启动，在首个模型请求前终止测试服务，验证监督进程重启和原排期。用 `28800` 可实等八小时再开始执行。报告分别记录实际耗时、预约后首个成员事件延迟和重启次数。等待八小时与模型连续工作八小时是两种不同的负载。

从项目根目录使用正常 Python 解释器。准备已构建的网关与 Rust 工具、Git、AgentFlow 依赖和本机 Strata 的 `qwen4`，按本机配置启动推理服务。此脚本实际调用模型。

```powershell
python scripts/watch_check.py --groups 3 --rounds 2 --output .runtime/watch-results.json
```

`--rounds N` 接受 1 至 100，`--groups N` 接受 1 至 3，默认均为 1。每轮新建临时 Git 工程，随机生成南北两个整数及合计的目标文件。每组的前两个成员都到达编辑审批后，脚本为三个文件固定结果摘要，逐组按 60 分钟、六次代批、延迟六秒开启值守。随后关闭并重启同一临时项目的网关和 AgentFlow，重启后只轮询读取，直到所有组停止。单轮超时按组数乘以 300 秒计算。多组共享原始工程，每个成员单独隔离。

脚本检查原两个成员 ID 保持不变、六个代批操作互异、每个成员一次编辑和一次全量测试、模型记录为 `qwen4`、复核通过、文件摘要符合预期、原工程文件未改且尚未整合发布。最后显式丢弃临时副本。可加 `--app`、`--tui` 和 `--shots 目录`，只在首轮完成后检查相应客户端的展示。

`--output` 每轮结束后写入进度，失败轮记录异常类型并中止后续轮次。`restored=true` 指同一状态目录重启。多轮成功只说明这些短流程重复通过，不能证明连续运行了相同小时数、突然断电恢复、任意项目测试安全或离线快照可续跑。审批撤销、并发顺序、变更任务图与冷启动边界另见 [test_watch.py](../agentflow/tests/test_watch.py)。

## 多批次跨夜实测

`scripts/night_watch_check.py` 使用临时仓库和本机 Strata Qwen4，每批包含两个区域任务和一个下游汇总。命令在仓库根目录运行，便携版可用 `.\runtime\python.exe` 代替 `python`。

```powershell
python scripts/night_watch_check.py --batches 2 --interval-seconds 65 --delay-seconds 8 --restart-after 1 --output .runtime/smoke.json
python scripts/night_watch_check.py --batches 9 --interval-seconds 3600 --delay-seconds 20 --restart-after 4 --keep-awake --output .runtime/night.json
```

选择新的报告名。第二条在 Windows 下临时请求保持系统运行，屏幕可以关闭，退出后释放。不会改变电源计划，不能阻止手动休眠、关机或人为停止 Strata。保持登录并留出本机模型容量。需要中止时，在报告旁创建同名 `.stop` 文件，例如 `New-Item -ItemType File .runtime/night.stop`。检查周期最长约 30 秒。

- 启动时一次创建全部延迟组和有限授权。每组最长 20 分钟，8 分钟没有进展请人工核对，绑定 3 个文件版本和 6 次审批。从排期完成到最后验收只读观察，计划重启只涉及验收的私有进程。完成后丢弃隔离副本，全程不发布。
- 报告每次以临时文件替换。`updated` 表示上次轮询，`heartbeats` 与 `max_gap_s` 反映观察连续性，`restarts` 区分计划重启和意外退出。检查各组首次事件未抢跑、模型任务结果、三个全量测试、六份唯一审批、工作树内容和原始文件。每批到点才允许执行，空闲期间不会持续推理。
- 长时验收需要同时核对 `status=passed`、`crossed_midnight=true`、首尾排期间隔至少八小时、9 批通过、54 个唯一审批、最长观察间隔不超过 90 秒和计划重启记录。请求的重启未发生或晚于下一批的首次事件时，报告为 `missed_restart`。两批短测只能证明排期和恢复流程。主验收脚本自身被强制结束时，使用最后心跳识别中断。
- 工作台按授权的事件范围展示最近 32 条审批、修改、测试、复核和调整回执。服务端保留完整事件，客户端冻结视图不暂停服务。
