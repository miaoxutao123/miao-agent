# 本机后台作业

AgentFlow 审核启动意图，Rust Runner 负责进程树、超时和本地日志。启动后可在同一会话继续工作。`bg_start` 成功表示作业已启动，进程结果取 `bg_status` 的 `state`。

| 工具 | 输入示例 | 行为 |
|---|---|---|
| `bg_start` | `{"profile":"python_info"}` | 单次审批。返回的 `job_id` 等于本次启动的 `operation_id` |
| `bg_status` | `{"job_id":"…"}` | 直接查询状态、已用时间和输出尾部 |
| `bg_kill` | `{"job_id":"…"}` | 单独审批。终止所在进程组并等待主进程退出。已结束的任务保持原终态 |

## 配置常用命令

三个内置预设无需配置。要增加自己的命令，将[示例配置](../agentflow/jobs.example.json)复制到工作区以外的受信目录，替换或增加 `profiles` 中的条目。

```json
{
  "profiles": {
    "python_info": {
      "command": "{python}",
      "args": ["-I", "-S", "--version"],
      "timeout_ms": 10000
    }
  }
}
```

- `command` 是可执行文件的绝对路径。特殊值 `{python}` 采用启动 AgentFlow 时使用的解释器。
- `args` 为固定字符串数组，省略时为空。程序直接接收参数，Rust 不拼接 Shell 命令。`timeout_ms` 为正整数，单位为毫秒。不要覆盖内置或技能提供的预设名。
- 目标程序在工作区根目录运行，标准输入关闭。自定义命令使用精简的环境变量，Windows 保留 `SystemRoot`。应用依赖的路径宜显式传入。配置、脚本和目标程序应可信。审批时核对工作区、命令、所有参数和超时，避免在参数和输出中写入密钥。
- 模型只提交预设名。配置文件由 AgentFlow 在启动时读入，审批指纹和 Rust `initialize` 共用同一份命令定义。文件变化后重启才会生效。配置固定的是命令和参数，外部可执行文件及参数指向的脚本仍由操作系统在启动时加载。

按 [README](../README.md) 准备 Python 环境、原生程序和 `MIAO_DAEMON_TOKEN`。在仓库根目录启动实例。

```powershell
New-Item -ItemType Directory -Path .runtime/work -Force | Out-Null
python scripts/local.py --strata --workspace .runtime/work --state .runtime/strata-state --jobs agentflow/jobs.example.json
```

在持有同一令牌的客户端终端进入 `agentflow`。逐条执行，先核对收到的审批信息，将返回的 `id`、`pending.id`、`pending.fingerprint` 分别代入 `RUN_ID`、`JOB_ID`、`FINGERPRINT`。

```powershell
python -m miao.cli send jobs "请用 bg_start 启动 python_info，返回 job_id。"
python -m miao.cli decide RUN_ID JOB_ID FINGERPRINT allow
python -m miao.cli jobs
python -m miao.cli job JOB_ID
python -m miao.cli job-logs JOB_ID --stream stdout --offset 0
```

若要测试取消，换用 `demo_long` 启动一次，随后执行下列命令。终止操作会产生独立的审批 ID。

```powershell
python -m miao.cli send jobs "请调用 bg_kill 终止本机作业 JOB_ID。"
python -m miao.cli decide KILL_RUN_ID KILL_OP_ID KILL_FINGERPRINT allow
python -m miao.cli job JOB_ID
```

## 内置预设

| 名称 | 行为 | 超时 |
|---|---|---|
| `demo_count` | 约 1 秒打印 5 次计数，正常结束时输出 `done` | 5 秒 |
| `demo_long` | 每秒打印一次，共 60 次，适合验证取消 | 120 秒 |
| `python_syntax` | 仅解析根目录中的普通 `*.py`，跳过链接和点开头的文件。遇到语法错误或文件超过 2 MiB 时失败，不执行项目代码 | 10 秒 |

## 日志与恢复

1. 每个本地作业在 `<state>/jobs/<job_id>/` 下保存 `stdout.log`、`stderr.log` 和 `status.json`。前两项由子进程直接写入，实际可见时间取决于程序的输出缓冲。作业结束时原子替换状态文件，不要求客户端轮询。保留完整日志会占用磁盘空间，归档后可按需清理历史作业目录。
2. `bg_status` 返回 `state`、`profile`、`pid`、`exit_code`、`elapsed_ms`、`timeout_ms`、两路输出总字节数 `stdout_bytes`、`stderr_bytes` 及各自最近 4096 字节的文本 `stdout_tail`、`stderr_tail`。UTF-8 解码会替换不完整或非法字符。`GET /v1/jobs/{job_id}/logs?stream=stdout&offset=0` 每次最多读取 32 KiB，下一页使用返回的 `next_offset` 字节游标，可改用 `stream=stderr`。需要保留原始字节时直接读取日志文件。
3. 作业从 `running` 进入 `succeeded`、`failed`、`cancelled` 或 `timed_out`。超时自动终止。正常关闭 Runner 会取消仍运行的任务。重启后可查先前终态和日志。若上次退出前没有保存终态，查询会显示 `interrupted`。此时应核对外部副作用，不会用历史 PID 杀进程，也不会自动重发命令。
4. 同一状态目录只运行一个实例。旧版没有持久化日志的作业无法补回历史输出。私有 RPC 不传 `jobs_dir` 时使用进程级临时目录，以兼容原有测试。

## 平台和验证

Windows 为每个作业创建独立 Job Object，主线程在加入 Job Object 后恢复，关闭句柄会终止其余成员。Unix 使用独立进程组，主动取消、超时和正常关闭时清理同组进程。Unix 上自行脱离进程组的后代和 Runner 被强制中断后的清理仍有局限。当前未实测 Unix。

在仓库根目录执行 `cargo test --manifest-path tools/Cargo.toml --locked --offline`。本机 Windows 测试覆盖自定义命令、参数限制、日志尾部、重启、超时、过期 PID 和进程树取消。额外通过真实 AgentFlow Runner 和 Windows 进程句柄核验了主动取消、关闭管道和强制结束 Runner，三种情况下测试主进程和孙进程都在 2 秒内退出。
