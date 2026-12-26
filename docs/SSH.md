# SSH 远程执行

AgentFlow 通过 AsyncSSH 连接已配置的目标。短诊断命令直接执行。需要断线后继续运行时，在远端部署一个 Python 文件管理作业。启动、取消和短命令均需逐次审批，查询作业状态免审批。

## 配置与启动

1. 按 [README](../README.md) 安装依赖、构建程序并设置 `MIAO_DAEMON_TOKEN`。将 [配置模板](../agentflow/ssh.example.json) 复制到模型工作区之外的私有目录，例如 `.runtime/private/ssh.json`。
2. 将示例主机改为实际的受信主机，为只读账号配置专用私钥 `identity_file`。用已从可信渠道核验的服务器公钥填写 `known_hosts`。非默认端口使用 `[主机名]:端口` 格式。两个文件路径都相对于配置文件目录解析，也可使用绝对路径。连接不使用个人 SSH 配置或 SSH Agent，当前无交互式口令输入。
3. 目标的 `profiles` 存放固定短命令。可选的 `jobs` 存放长任务入口和预设，不需要长任务时删除该字段。只开放允许模型查看结果的命令。实际命令和参数会出现在审批信息中，输出会进入会话，避免包含密钥等敏感内容。配置更新后重启 AgentFlow。

在仓库根目录用本机 Strata 启动服务，示例工作区、状态库和私有配置互相独立。省略 `--ssh` 时不注册 SSH 工具。

```powershell
New-Item -ItemType Directory -Path .runtime/work -Force | Out-Null
python scripts/local.py --strata --workspace .runtime/work --state .runtime/strata-state --ssh .runtime/private/ssh.json
```

## 调用与审批

在使用同一 `MIAO_DAEMON_TOKEN` 的客户端终端进入 `agentflow` 目录。模型调用 `ssh_exec` 只可传入 `{"target":"ssh:gpu_102","profile":"hostname"}` 这样的两个字符串参数。未知目标、未知预设和额外参数均拒绝执行，目标不会回退到本机。

```powershell
python -m miao.cli send sshdemo "请使用 ssh_exec 对 ssh:gpu_102 调用 hostname 预设，返回主机名。"
python -m miao.cli show RUN_ID
python -m miao.cli decide RUN_ID OP_ID FINGERPRINT allow
python -m miao.cli resume RUN_ID
```

将占位符依次换成返回的 `id`、`pending.id` 和 `pending.fingerprint`。审批前核对目标主机、端口、账号、固定命令和有效期。拒绝时将 `allow` 改为 `deny`。拒绝或过期均不会发出命令。

## 如何处理结果

| 状态 | 含义与操作 |
| --- | --- |
| `ok` | 收到退出码 0。 |
| `failed` | 检查连接、主机密钥、身份认证等错误，或检查已返回的非零退出码和标准错误。 |
| `unknown` | 命令可能已发出，因超时或断线未确认退出。先在目标端核对实际状态。可用 `python -m miao.cli close RUN_ID "核验记录"` 关闭本次运行。不会自动重发。 |

连接限时 5 秒，单次 SSH 请求限时由目标的 `timeout` 指定，默认 15 秒。收到短命令退出回执后，结果包含 `exit_code`、`stdout`、`stderr` 和 `truncated`。每个流最多保留前 4096 字节。短命令断线后无法证明进程是否已终止，请人工核对。

## 远程后台作业

### 部署

1. 在受信目标上准备 Python 3.11+ 和专用 SSH 账号。把 [remote_jobs.py](../agentflow/miao/remote_jobs.py) 单独复制到示例中的 `/opt/miao/remote_jobs.py`。只用 Python 标准库。远端脚本和配置由管理员维护。
2. 参考 [SSH 模板](../agentflow/ssh.example.json) 设置 `jobs.command`。示例入口为 `python3 -I /opt/miao/remote_jobs.py /srv/miao/runner.json`。在目标上准备如下 `runner.json`，其中 `profiles` 应与客户端 `jobs.profiles` 一致。示例适用于配置了对应路径的 NVIDIA 主机，实际使用前请替换成本机核实的路径。

```json
{
  "profiles": {
    "gpu_sample": {
      "argv": ["/usr/bin/nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv"],
      "timeout": 60
    }
  }
}
```

3. 为账号准备可写的私有状态目录 `/srv/miao/runner.jobs/`。若账号有权限，程序可在配置文件旁自行创建同名目录。工作命令固定使用 `argv` 数组，在远端配置文件的父目录启动，`timeout` 按秒限制实际作业时长。入口仅从标准输入接收 JSON。远端会核对预设名称和完整参数，配置不一致时返回 `remote_profile_mismatch`，不会执行命令。

### 操作

| 模型工具 | 参数 | 行为 |
|---|---|---|
| `ssh_job_start` | `target`、`profile` | 审批界面展示目标、入口、实际 argv 和超时。使用启动操作 ID 作为 `job_id` |
| `ssh_job_status` | `target`、`job_id` | 重新建立 SSH 连接，读取远端登记、退出码和输出尾部 |
| `ssh_job_kill` | `target`、`job_id` | 单独审批。登记取消请求，由监视进程终止作业。重复请求不重新启动任务 |

在带有同一令牌的客户端终端中进入 `agentflow`。启动快照的 `pending.id` 即作业 ID。确认实际参数后批准。取消时使用新一次审批的运行 ID、操作 ID 和指纹。

```powershell
python -m miao.cli send gpu "用 ssh_job_start 在 ssh:gpu_102 启动 gpu_sample 并返回作业编号"
python -m miao.cli decide RUN_ID JOB_ID FINGERPRINT allow
python -m miao.cli jobs
python -m miao.cli job JOB_ID
python -m miao.cli send gpu "用 ssh_job_kill 取消 ssh:gpu_102 上的 JOB_ID"
python -m miao.cli decide CANCEL_RUN_ID CANCEL_OP_ID CANCEL_FINGERPRINT allow
```

`GET /v1/jobs` 可查已登记的作业，`GET /v1/jobs/{job_id}` 查询作业详情。启动回执仅代表远端已登记。`queued`、`running` 表示排队与运行。`succeeded`、`failed`、`cancelled`、`timed_out` 均为终态。`cancel_requested=true` 只说明已收到取消请求，仍需查看实际终态。`stdout_tail` 和 `stderr_tail` 各返回最近 4096 字节。完整流保存在远端状态目录的 `JOB_ID.stdout` 与 `JOB_ID.stderr`，由管理员按容量和保留期清理。

### 断线恢复与边界

- 远端先在 `jobs.db` 用唯一操作 ID 提交登记，再启动独立监视进程。相同 ID 和参数只返回已有记录，同 ID 不同参数返回 `job_conflict`。进程启动与登记之间发生崩溃时不会补发启动命令。监视心跳超过 20 秒未更新的活动记录标记为 `unknown`，请人工核对。
- 启动或取消回执丢失时，客户端只重新连接查询一次。成功核对的回执带有 `reconciled=true`。若仍无法确认，本地运行保留为 `unknown`。恢复连接后用 `python -m miao.cli resume RUN_ID` 查询原作业。目标或命令绑定发生变化时停止恢复。结果不明时不要新建另一条启动消息。
- 监视进程和任务独立于客户端与单次 SSH 请求。远端系统重启后不会重建进程。部分远端主机会在用户会话关闭时清理子进程，接入前需验证实际主机策略。POSIX 下取消发送给作业进程组，Windows 只结束直接子进程。此版未接入集群调度器。

## 回环验证

在 `agentflow` 目录运行以下命令。测试在 `127.0.0.1` 随机端口启动临时 SSH 服务，用临时密钥验证固定命令、拒绝审批、错误的主机和客户端密钥、非零退出、大输出、超时与断线。无需外部服务器、用户 SSH 配置或模型。

```powershell
python -m unittest discover -s tests -p test_ssh.py -v
python -m unittest discover -s tests -p test_remote_jobs.py -v
```

第二组测试通过真实回环 SSH 调用独立入口进程，验证并发重复提交、批准参数与远端配置一致性、断线重连、AgentFlow 重启恢复、超时与取消。测试只在临时目录创建身份和作业。尚未在独立 Linux 主机或真实 GPU 工作负载上验收。
