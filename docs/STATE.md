# 离线状态快照与恢复

并行组的任务图、审批与整合事件保存在数据库。快照不复制成员副本，恢复后历史数据可查，需要续作时保留原状态目录和工作树。不要用缺少副本的历史快照继续整合。

快照保留本机 AgentFlow 历史、网关请求账本、本机作业日志和文件撤销记录。工作区源码、Git 仓库和远端任务环境须另行管理。恢复命令不会改动工作区文件，不会启动服务或重新派发模型与工具请求。

## 备份

先正常退出占用该状态目录的启动器，确认 AgentFlow 和网关都已退出。在项目根目录使用当前 Python 环境执行以下命令。示例中的 `.runtime/state` 为已有状态目录，快照目标是一个尚不存在的目录。

```powershell
python scripts/state.py backup .runtime/state .runtime/backups/review-01
```

备份复用启动器的 `instance.lock` 独占锁。正在运行的本地启动器持有锁时，备份立即退出。直接启动的独立进程可能不持有该锁，操作前仍需先停机。先让进行中的写入或作业正常收尾，可减少恢复后需要手动核对的记录。

| 内容 | 快照处理 |
|---|---|
| `flow.db`、`gateway.db` | 使用 SQLite backup API 读取已提交事务，包含已提交到 WAL 的更新。`flow.db` 含任务图、`parallel_watches` 授权记录及成员审批事件。两个备份库各自独立，无须复制 `-wal` 和 `-shm` |
| `jobs/<id>/` | 只复制 `status.json`、`stdout.log`、`stderr.log` |
| `changes/<id>/` | 只复制 `manifest.json`、`applied` 与 `rolled_back`，用于[文件撤销](CODING_TOOLS.md) |
| 快照根目录 `manifest.json` | `format=1`、`schema` 两库版本、`sha256` 各内容文件的相对路径与摘要 |
| `isolations/`、`build/` | 不复制工作树、私有日志、编译缓存或临时目录。快照只保留数据库中的计划、检查摘要、操作和复核记录。需要续作时请保留原状态目录 |
| 其他文件 | 不复制外部授权配置文件、凭据文件、启动器 `launch.json` 或 `instance.lock`。内容目录中的链接和重解析点会被拒绝 |

状态目录和快照须在绑定的工作区之外，目标不能位于源目录中。快照是明文，历史消息、工具输出、日志和撤销镜像可能含有敏感内容。摘要用于发现文件损坏，不能证明快照来源，恢复时只使用自己信任的副本。

## 恢复到新目录

```powershell
python scripts/state.py restore .runtime/backups/review-01 .runtime/recovered
```

服务会使用新的状态目录，原状态和快照保留。恢复程序检查文件清单、SHA-256、SQLite 完整性和版本，完成后才发布目标目录。目标已存在时直接退出。支持 AgentFlow 数据库 `user_version` 为 0 或 1、网关账本为 0。旧版 AgentFlow 库由服务首次打开时迁移到 1。新版本快照不能直接降级恢复。

1. 启动前重新指定原工作区、原项目和受信配置，继续使用原来选择的模型配置。例如原来使用离线 demo 时，可以运行 `python scripts/local.py --workspace .runtime/work --state .runtime/recovered`。原来使用 Strata 时也要传 `--strata`。配置令牌的方法见 [README](../README.md)。不要让两套状态同时操作同一个工作区。
2. 已结束运行的历史和事件序号保留。未结束的运行及其未决操作转为 `unknown`，原审批指纹与截止时间失效。查看快照的 `failure.reason=restored_snapshot` 及原有 `dispatched`、`tool_result`、模型请求与作业记录，核对文件实际版本和外部结果。网关原 `running` 请求也转为 `unknown`，保留原有用量和未结算预留。
3. 确认外部状态后，通过 [AgentFlow 接口](CONTRACTS.md) 提交 `POST /v1/runs/{rid}/close`，填写实际核验说明。也可在 `agentflow` 目录用 `python -m miao.cli close RUN_ID "已核验工作区文件和作业状态"`。该操作记录核验结论并解除会话占用。需要继续工作时发送新消息并重新审批。

本机作业进程不随快照迁移。Runner 首次查询失去监视的 `running` 作业时会标为 `interrupted`。撤销记录保存原始文件内容，但恢复状态不会恢复文件本身。只有工作区仍匹配写入后版本时，才可另行审批撤销。

## 值守与迁移

先区分需要继续原工作，还是仅需保留可查询的历史。下表中的操作不会撤销已经写入的文件。

| 操作 | 值守与未决审批 |
| --- | --- |
| 关闭客户端 | AgentFlow 仍在运行时，活动值守仍能代批。可用 `GET /v1/activity` 查看正在值守的组 ID |
| 原目录停机、备份并原地重启 | 备份不改变原库的授权。保留原路径、状态目录、全部 `isolations/` 和匹配的测试环境时，服务会检查原授权、期限和副本。停机时间不延长有效期。仍有效的值守可能继续执行 |
| 在原服务显式停止本轮值守 | 未派发且由本轮自动批准的操作回到 `waiting`，保留原指纹与到期时间。已派发的操作继续等待回执，人工审批不撤回。`watch_revoked` 标记已撤回的自动审批，`used` 和历史保留 |
| 用 `restore` 恢复到新目录 | 仅在恢复出的库内把每条 `active` 授权改为 `stopped`，原因是“离线快照已撤销值守”。保留各轮次、额度、历史和其他终态。未决操作统一转为 `unknown`，清空审批指纹并移除截止时间，不能沿用旧审批 |

如果原服务重启后也不应继续代批，先在仍运行的服务中用 `python -m miao.cli parallel watch GROUP_ID` 查询当前轮次，按[停止值守](WATCH.md#开始与停止)提交带当前 `id` 的 `stop`，核对成员事件和已派发作业，再停机备份。停止代批不等于取消任务组。

恢复过程批量撤销活动值守，不为每项旧审批补发在线的 `watch_revoked` 事件。查看 `GET /v1/parallel/{gid}/watch` 的 `state` 与 `reason`，结合成员的 `watch_approval`、`dispatched`、`tool_result` 和 `restored_snapshot` 原因判断中断位置。旧版快照可能没有 `parallel_watches` 表，恢复程序会跳过该表，AgentFlow 首次打开时会创建缺失表。恢复后需要继续工作时，核验旧任务，再从当前可信工作区新建并行组，重新授予范围和额度。

## 验证

运行 `python scripts/state_check.py`。测试只使用临时目录，覆盖 CLI 往返、带 WAL 的旧库、较新版本拒绝、运行锁、文件校验、工作区隔离、活动值守停用与旧审批失效。[值守实机验收](WATCH.md#验收范围)针对同一状态目录内的服务重启。
