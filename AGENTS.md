# MiaoAgent 编码交接

1.0.0 请从[发布检查](docs/RELEASE_1.md)和[开发手册](HANDBOOK.md)开始。保留桌面与终端的显式授权、无凭据首用、演示隔离及旧版事件数组兼容性。更新依赖后同步复核第三方声明。

RC1 阅读[实测与边界](docs/RC1.md)。盲测运行只接收公开材料，严禁把评分代码、约束答案、往次交付或人工步骤加入盲测输入。首次、复测、受控故障三类结果分开记录。

Beta 9 先看[多应用验证](docs/BETA9.md)与[桌面边界](docs/DESKTOP_B9.md)。跨窗口必须重新授权。记忆和插件建议不代表审批，旧版本引用不可当作当前证据。

Beta 8 参阅[安装与验收](docs/BETA8.md)。桌面集成仅用独立进程和自建临时资料。真实 GUI 许可和 Rust 单次授权不能从模型输出构造。资料引用需在继承、压缩和导出时核对本机边界。

Beta 7 优先阅读[验收范围](docs/BETA7.md)。窗口、录音测试仅用自建夹具。云端回执不明时不自动重发。发布包只收白名单源码与运行时，测试生成的图片只进入单独验证包。

Beta 6 阅读[接口和真实复测](docs/BETA6.md)、[云端授权](docs/GEMINI_B6.md)及[桌面调研](docs/DESKTOP_PERCEPTION_B6.md)。默认离线测试不外发。授权的云端复测只用合成样本，必须显式选择模型。不要把模型、密钥或项目向量打包。

Beta 5 先看[实测和限制](docs/BETA5.md)。真实模型只用合成或明确授权的资料。知识库和媒体保存于项目私有状态目录，发布前不要把凭据或私人导入打包。新候选先核对完整摘要与全部改动，再在临时目录执行预先审阅的验收。旧回执、后验新增检查与主代理修订分开计分。

Beta 4 先阅读 [变量范围与审批](docs/VARIABLES_B4.md)、[验收与复算](docs/BETA4.md)。普通测试一律采用合成凭据。不得把凭据、变量库、用户历史和原始模型回复打包发布。测试变量调用时只允许向已授权的固定服务提交经过核对的公开参数。

Beta 3 的入口见 [实测记录](docs/BETA3.md)、[搜索接入](docs/ANYSEARCH.md)和[会话控制](docs/SELF_MANAGEMENT.md)。搜索密钥仅用于官方 MCP，原始凭据、加密存档与真实会话均不得打包。四模型开发实验用新建的合成工程，验收前核对提交内容和摘要。原始草稿、模型返工和可用的独立会话库分别报告。

仓库根目录是包含本文件及 `gateway/`、`agentflow/`、`tools/` 的目录。以当前仓库中协议样例、测试和架构文档为准。原恢复包和旧架构草稿只作为历史设计背景，开发不依赖它们。

## 给接手 Agent 的第一条任务

> 从 README.md、docs/ARCHITECTURE.md、docs/WATCH.md、docs/PARALLEL.md 和 docs/VERIFICATION.md 开始。先复现重启中的临界操作，再读取 docs/QUALITY.md，按相同评测指纹比较盲测与带位置提示的失败样本。只从真实用户描述和工作树获取证据。不得把隐藏断言、参考解、事后诊断或历史成功操作传给被测模型。

## 模块边界

- Go 网关独立构建。供应商接口、凭据与模型路由留在网关。AgentFlow 不直连供应商。
- Python 层拥有对话、上下文、操作身份、审批和恢复。只从完整成功响应中生成工具计划。审批拒绝后只写工具结果，不能把原始调用数组再次交给执行器。
- Rust 工具进程只接收私有标准输入中的已选择操作，复核工具名、参数、路径与授权。不要直接把模型文本拼进 Shell。工具进程的 stdout 只放 JSON-RPC 帧。
- 桌面端位于 `desktop/`。Tauri 宿主持有 owner 令牌，渲染层只能经 IPC 调用受限 API。终端位于 `agentflow/miao/tui*.py`。两端共享服务端快照和事件，按运行 ID 与 seq 去重。只从快照读取当前审批，严禁把日志或模型文本解析为权限。
- `orchestration.py` 负责计划预览和失败证据。`parallel.py` 调度依赖和局部重试。`merge.py` 绑定共同基线及各成员版本，整合、测试、独立复核和回写分别验证。自动重试默认关闭，不能复用旧审批。
- 团队分工沿用 `team.py` 中的独立上下文、只读工具和预算。分支输出作为证据进入当轮主请求，所有变更交给主运行审批。
- 网关请求 ID 和工具操作 ID 分开。执行结果未知时先核对外部状态，不做自动重放。各进程独立管理数据库和连接，不跨进程直接读写表。
- 工具契约变更同时更新 `miao/clients.py`、Rust 处理器、`protocols/`、协议说明及回归样例。涉及持久化结构时提供旧库迁移和回滚方案。

## 每次交付

1. 把编译输出留在 `bin/` 和 `tools/target/`。原生代码修改后执行 `python scripts/build.py`，避免 Python 调用陈旧二进制。
2. 运行 `python scripts/check.py`。按修改范围另跑 `gofmt` 与 `cargo fmt --check`。服务默认只接受回环访问，使用临时测试数据和独立项目凭据。
3. 在 docs/BACKLOG.md 标记进度，区分实际与未验证的平台、模型、远端主机。用本机 Strata 时依次执行 `python scripts/strata_check.py`、`python scripts/capabilities_check.py`。有 Blender 时再跑 `python scripts/workflow_check.py`，使用回环 SSH、隔离的后台 Blender 和随机样本。
4. 桌面改动后另跑 `python desktop/build.py`、`cargo test --release --locked --manifest-path desktop/Cargo.toml`、`node desktop/test.mjs` 和 `node desktop/test.mjs --native`。本机真实客户端验收使用 `python scripts/clients_check.py --desktop`。可选参数 `--shots 目录` 保存临时样本截图。Strata 一次只跑一套脚本。
5. 编码、状态或网关变更后，串行跑 `python scripts/coding_check.py`、`python scripts/lifecycle_check.py` 和 `python scripts/coding_clients_check.py --desktop`。自动化验收只能执行脚本逐字核对过的合成样本。变更 Rust 内置能力时同步 `clients.py` 的 `ALL_TOOLS` 和模型实际可见的工具子集。
6. 项目索引与隔离运行共用 `Workspaces`，每个运行的工具、构建和作业必须绑定同一副本。同步维护 `protocols/coding.v1.json`。运行 `scripts/multilang_check.py --require-all` 和 `scripts/isolated_check.py`、`scripts/isolated_clients_check.py`、`scripts/isolated_app_check.py`，最后一项需 Windows 桌面开发依赖。
7. LSP 改动后用 `npm ci --prefix lsp --ignore-scripts` 安装锁定版本，运行 `python scripts/lsp_check.py`。Reviewer 和客户端改动另跑 `python scripts/reviewer_check.py` 、`python scripts/reviewer_app_check.py` 和 `python scripts/reviewer_tui_check.py`，用合成样本核对两轮审批、重启恢复和前序交接。Windows 宿主可加 `scripts/multilang_check.py --require-all --restricted` 验证低完整性身份。
8. 并行编码改动后串行运行 `python scripts/parallel_check.py --app --tui` 和 `python scripts/parallel_conflict_check.py`。质量改动后运行 `python scripts/quality_check.py`，实机另加 `--strata`。保留首轮基线与所有复测回退，不把断言或预期结果提供给模型。Go / Rust 语义服务就绪后用 `python scripts/lsp_check.py --native` 和 `python scripts/native_lsp_check.py` 验证。
9. 规划及重试回归用 `python scripts/autonomous_check.py`，另加 `--auto-retry` 验证失败后自动重开。三方编辑使用 `python scripts/parallel_conflict_check.py --manual`。实际工程回归用 `python scripts/engineering_check.py --strata --output .runtime/engineering.json`。多轮对照见 docs/QUALITY.md。使用合成样本验证模型切换的命令见 docs/GATEWAY.md。
10. 用 `python scripts/dynamic_check.py --app --tui` 核对动态任务、修复审批、历史和客户端。完整仓库用 `python scripts/repository_check.py --output .runtime/repository.json`，加 `--strata` 才会调用模型。所有快照须保留来源、许可及摘要。双审必须显式选择主审和不同的复核别名，云测试仅在明确授权后运行。
11. 运行 `python scripts/checkpoint_crash_check.py` 在测试子进程中模拟异常退出。实机串行运行 `python scripts/decompose_check.py --app --tui`、`python scripts/checkpoint_check.py --app --tui`、`python scripts/checkpoint_crash_check.py --strata`。多模块样本见 docs/QUALITY.md。保留每次实机失败和基线结果。
12. 实机串行跑 `python scripts/adaptive_check.py --app --tui` 和 `python scripts/watch_check.py --rounds 2 --app --tui`，确认重启前后审批 ID、工作树、证据和剩余额度。跑 `python scripts/discovery_check.py --paired --strata --output .runtime/discovery.json`，保留未提交和越界提案。
13. 在临时目录中运行 `python scripts/overnight_check.py --delay-seconds 18` 核对进程退出和延迟启动。用 `python scripts/autonomy_check.py --app --tui` 核对失败后改图和授权耗用。用 `python scripts/competition_check.py --app --tui` 核对只读排名。前两项加入真实长时间等待时以墙钟记录为准，区分模拟时钟、缩短窗口和真实跨夜。
14. 运行 `python scripts/candidate_check.py --count 4 --output .runtime/contest.json --html .runtime/contest.html`。另加 `--strata` 才是实机盲测，必须另存报告。先看公开证据排序再看隐藏检查，禁止针对某次答案临时放宽执行范围。
15. 默认使用本机模型。`--cloud` 和 `--kimi` 验收需要用户明确授权，只能用合成样本。禁止回显、复制、打包 `.env` 或把密钥传给模型。避免自动读取用户的历史会话、SSH 配置和其他仓库。演示和 CI 不依赖个人机器路径、云模型密钥和付费调用。

16. v0.14.0 先运行 `scripts/autonomy_check.py --blind --app --tui` 和 `scripts/candidate_check.py --adaptive --count 4 --output .runtime/adaptive.json`。真实模型预算和隐藏差分见 [质量说明](docs/QUALITY.md)。长时验证按[跨夜值守](docs/WATCH.md)独立记录首尾时间和最长心跳间隔，切勿把短测计为跨夜。

17. v0.15.0 的专项验证见 [项目分析](docs/PROJECT_015.md)。优先跑递归、项目记忆、Study 和 TUI 测试。配套移植样本单独交付，核对源码快照、负对照与失败重拆。只读叶完成数与编码成功数分别报告。

18. v0.16.0 的递归编码参考 [编码闭环](docs/PROJECT_016.md)。使用临时目录验证依赖变化、失败拆分、产物摘要、记忆冲突和 Git 双亲提交。真实源码仅走本机模型，显式授权的云端只处理合成任务。记录哪些请求来自断点，区分开发、诊断、保留集和仓库指标。

19. v0.16.1 的工作区与审批见 [边界与复测](docs/WORKSPACE.md)。先跑 `scripts/workspace_check.py`，桌面构建后用 `scripts/supervised_check.py` 验证 App 与 TUI 交接。仅从本轮所有者请求建立代批范围，不能从模型、历史或日志恢复授权。

20. v0.17.0 的[实测与分工](docs/PROJECT_017.md)和[工程交付](docs/ENGINEERING.md)包含复测命令。重点检查错误意图、额外副作用、撤权、版本漂移、漏改调用方和过期测试。每轮核对当前审批和原始差异，保留失败样本。真实仓库不用于云端联调。

21. v0.18.0 见[开源评测](docs/PROJECT_018.md)。运行 `scripts/workspace18_check.py`、`scripts/interfaces18_check.py`、`scripts/module_check18.py` 和 `scripts/judge18_check.py`。保留首次结果、策略变更和所有复测。候选未命中可信字节范围时禁止执行，统计为严格未通过。只在模型尚未调用且对照失效时补测，保留原始记录。项目约定仅用于已核验的本机独立开发请求。

22. v0.19.0 参考[复测入口](docs/PROJECT_019.md)、[监督机制](docs/SUPERVISION_019.md)和[开源专项](docs/CORPUS_019.md)。新旧版误批比较必须用相同指纹的带标签提案，分别保留正常通过和人工转交。独立预测使用修改前的内容和原始任务，不得用候选、首票或验证真值构造答案。核对工作树、上游变化、计量和断点恢复。筛选匹配位置、比较运算符修复、整仓测试及独立复核分别记分。

23. v0.20.0 参考[实测记录](docs/PROJECT_020.md)、[变体隔离验证](docs/EQUIVALENCE_020.md)和[插件 SDK](docs/PLUGIN_SDK.md)。判定路由、独立盲测、规则回放和约束恢复分别复算。`scripts/port20.py` 生成提案，`scripts/port20_verify.py` 会编译并运行收据里的程序，复测前先审查完整代码，按审过的版本固定摘要。

24. 1.0 Beta 参考[本版实测](docs/BETA.md)。优先复现 test_edit_recovery、test_source_patch 和 test_python_repair。首轮、失败重提、规则回放和事后审查分开计数。先读 docs/NATIVE_BETA.md 再运行固定源码的原生对照。回执复算使用 scripts/assessment_beta.py。

25. 1.0 Beta 2 先看[本版记录](docs/BETA2.md)。复核 test_source_patch_beta2、test_beta2_behavior 与 test_blind_beta2。不得按首轮错误改写盲测原始回执，保留同名 .drafts 目录供离线复算。新增历史样本与人工变异分开。重跑验收前指定新的输出路径。
