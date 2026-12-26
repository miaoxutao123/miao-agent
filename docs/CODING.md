# 编码模式 · 从工作区到测试回执

在 Windows 运行包目录执行 `.\Miao-Both.cmd --workspace "E:\Projects\示例" --stay`，替换为受信仓库根目录。Git 查询需要可从 PATH 定位的 Git。默认使用本机 Strata Qwen4。App 点输入框下方的「编码」，TUI 从单人模式按两次 F6。每条消息选择一种工作模式。

| 模式 | 适用任务 | 权限范围 |
|---|---|---|
| 单人 | 日常问答、文件操作、受信命令、MCP 和 SSH | 按配置提供工具，副作用按次审批 |
| 多 Agent | 分头核对文件、整理依据 | 2 至 4 个只读分支，主运行汇总和申请操作 |
| 编码 | 在原工作区修改、验证、撤销 | 八种[编码工具](../protocols/coding.v1.json)。测试和撤销由宿主单独发起 |
| 隔离开发 | 在私有工作树定位、分步修改和验证，审阅后申请回写 | 工具和作业绑定副本，回写需单独批准。见[分步交付](MILESTONES.md) |

## 第一次尝试

准备一个包含 `test*.py` 的 Python 项目，最好先用「代码 → 运行测试」确认原有结果。输入自然语言任务，例如「订单总额扣除了配送费。定位 total 函数，修正这一个计算错误，保留现有接口和已有改动，运行单元测试并报告结果」。也可要求只读检查 Git，不修改文件。

1. 模型通过搜索与读取定位代码。AgentFlow 从当轮真实读取回执提取文件摘要。`expected_sha256=read` 会在形成审批时替换为对应版本。新文件使用 `new`。
2. 一批含 1 至 16 个文件。每个路径一次唯一片段替换或新建。检查全部路径和差异，确认后允许一次。审批过期、重复决定、源文件变化或旧文不唯一都不会强制覆盖。
3. 文件写入后，AgentFlow 在同一次事务登记变更和下一张测试审批卡。拒绝测试会保留编辑。未实际运行、测试发现为零或进程超时不能据此声称通过。两端都能从作业查看标准输出和错误日志。
4. 测试失败后，模型收到真实的退出状态和日志尾部。它可以重新读取源码，提出另一批修改，每次仍需审查修改和测试。普通编码模式的主运行最多生成 8 次，隔离任务按交付项数量分配总预算。达到上限时已获批的写入保留，可按批撤销。

### 测试具体执行什么

批准后由受管 Rust 进程启动当前 AgentFlow 使用的 Python。命令在工作区根目录运行，参数固定如下。

```text
python -I -B -X utf8 -m unittest discover -s . -p test*.py
```

默认 60 秒超时。也可选 pytest、Cargo、Go、npm 或 TypeScript，详见[测试预设](TEST_PROFILES.md)。运行包内置 pytest，项目依赖另行准备。`unittest` 发现范围受 Python 包结构影响，请核对发现数量。测试默认具有当前账号权限，Windows 可选择低完整性测试身份。只在可信项目中执行。隔离模式还支持[定向测试、独立复核与返工](MILESTONES.md)，编辑和每次检查分别审批。

### 撤销一批变更

App 进入「代码」选申请回滚。TUI 按 Ctrl+P 搜索「回滚变更」，选择变更后按 F7。仅在每个文件仍与该批写入结果匹配时，恢复原有字节或移除本批新建文件。对同一个文件连续修改时，按时间从新到旧逐批撤销。暂存区和本来就有的改动保留，不调用 Git 重置、检出或储藏。

文件系统缺少跨多个路径的单一提交点。Rust 先保存变更镜像，预检所有文件，再逐项替换。中途失败会尝试按逆序恢复已写入的文件。恢复也遇到冲突或进程突然中断时，必须核对实际文件和 `changes/<ID>/manifest.json`，不能默认整批成功或失败。测试脚本自行产生的文件和外部副作用不在撤销范围内。详见 [Rust 契约](CODING_TOOLS.md)。

## CLI 与复现

独立运行服务的方式见 [README](../README.md)。以下命令在 `agentflow` 目录和已设置 owner 令牌的终端中执行。替换大写占位符。

```powershell
python -m miao.cli git-status
python -m miao.cli git-diff
python -m miao.cli send review "定位并修复订单价格计算，保留已有修改" --code --async
python -m miao.cli watch RUN_ID
python -m miao.cli show RUN_ID
python -m miao.cli decide RUN_ID OP_ID FINGERPRINT allow --async
python -m miao.cli changes
python -m miao.cli rollback CHANGE_ID
python -m miao.cli tests
python -m miao.cli cancel RUN_ID
python -m miao.cli models
python -m miao.cli usage
python -m miao.cli export review report.md
python -m miao.cli export review report.jsonl --jsonl
```

`tests` 与 `rollback` 都只新建待审运行，不调用模型。CLI 导出到新文件，避免覆盖已有内容。取消运行保留已经完成的操作。普通后台任务可通过原作业工具独立管理。

`python scripts/coding_check.py` 在临时 Git 仓库验证真实版本保护和测试修正。`python scripts/coding_clients_check.py --desktop` 由 App 提交、TUI 接手，以实际回执和磁盘字节验收。两套脚本都使用合成样本。
