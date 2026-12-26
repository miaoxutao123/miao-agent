# MiaoAgent · 开发手册与历次实测

**架构 v1.29 · 代码 v1.0.0 · 2026-12-26**

面向单用户受信项目。一个 Go 模型网关和一个 Python AgentFlow 服务，主工作区和每个隔离任务分别按需启动 Rust Runner。本机 Strata 提供 Qwen4 推理，离线演示使用确定性模拟模型。

| 现在要做什么 | 入口 |
|---|---|
| 了解当前结构和能力 | [项目导览](docs/CAPABILITIES.md) · [工作区与受监督 Auto](docs/WORKSPACE.md) |
| 大型开源仓库实测 | [验证与复跑](docs/PROJECT_STUDY.md) · [压缩](docs/CONTEXT.md) · [项目记忆](docs/MEMORY.md) · [拆解](docs/REPO_PLAN.md) |
| 通读设计与取舍 | [完整架构设计](docs/ARCHITECTURE.md) |
| 交给下一位编码 Agent | [交接说明与可复制的首个任务](AGENTS.md) |
| 并行理解各模块接口 | [协议说明](docs/CONTRACTS.md) · [请求样例](protocols/roundtrip.v1.json) · [工具定义](protocols/tools.v1.json) |
| 确定开发顺序 | [工作清单与验收场景](docs/BACKLOG.md) |
| 查看已验证范围 | [验收记录](docs/VERIFICATION.md) · [v0.20 实测与复跑](docs/PROJECT_020.md) · [Go 核心函数的 Rust 和 Blood 重写](docs/BLOOD.md) |
| 处理重复失败与长任务 | [重试与拆分](docs/PARALLEL.md) · [限时值守](docs/WATCH.md) · [断点与回执核验](docs/CHECKPOINTS.md) · [中断核对](docs/RECOVERY.md) |
| 选择模型与控制费用 | [模型分配预览](docs/ROUTING.md) · [Qwen4、Kimi、OpenAI 联调](docs/CLOUD.md) · [Responses](docs/RESPONSES.md) |
| 比较模型的真实修复能力 | [跨语言历史缺陷与盲测](docs/QUALITY.md) · [样本清单](scripts/snapshots/DISCOVERY.txt) |
| 管理长对话和进程 | [上下文压缩](docs/CONTEXT.md) · [后台作业](docs/JOBS.md) |
| 编写插件 | [Python 插件 SDK 1 预览与离线自测](docs/PLUGIN_SDK.md) · [1.0 准备清单](docs/BACKLOG.md) |
| 连接外部工具 | [SSH 与远端作业](docs/SSH.md) · [MCP stdio](docs/MCP.md) · [Blender 与 Skill](docs/SKILLS.md) |
| 使用客户端 | [桌面 App](docs/APP.md) · [终端 TUI](docs/TUI.md) · [双端协作](docs/CLIENTS.md) · [多 Agent 分工](docs/TEAM.md) |
| 分工编码 | [并行任务、隔离与冲突处理](docs/PARALLEL.md) · [自动化评估、基线与回归判定](docs/QUALITY.md) |
| 编码与验证 | [编码手册](docs/CODING.md) · [Rust 工具](docs/CODING_TOOLS.md) · [六种测试预设](docs/TEST_PROFILES.md) |
| 隔离开发 | [私有 Git 工作树](docs/ISOLATION.md) · [静态索引](docs/INDEX.md) · [LSP 项目理解](docs/LSP.md) · [Reviewer 返工与回写](docs/MILESTONES.md) · [中断对账](docs/RECOVERY.md) |
| 管理私有状态与模型 | [备份与恢复](docs/STATE.md) · [选路、并发与费用](docs/GATEWAY.md) |

## 历史迭代

首次使用请先看[当前指南](README.md)。以下各版本记录保留原有入口与测量条件。

## 1.0 RC1 · 自主跨应用与长期经验

[快速上手和真实盲测](docs/RC1.md) · [跨应用任务](docs/WORKBENCH_RC.md) · [原生应用适配](docs/RC_APPS.md) · [记忆迁移](docs/MEMORY_RC1.md) · [语音接续](docs/VOICE_RC1.md) · [安装更新](docs/INSTALL_RC.md)

在 `Miao.cmd` 选择「跨应用任务」。Visio、Blender 和浏览器按需启用，应用和外发范围均由用户选择。普通会话不会启动这些任务。

## 1.0 Beta 9 · 跨应用任务与长期记忆

[快速上手与实测](docs/BETA9.md) · [窗口接续](docs/DESKTOP_B9.md) · [记忆与学习](docs/MEMORY_B9.md) · [双方案创作](docs/CREATION_B9.md) · [语音](docs/VOICE_B9.md) · [插件](docs/PLUGIN_SDK.md)

`Miao.cmd` 保持本机模式，`Miao-Google.cmd` 启用 Google 官方接入，向量别名为 `embed-google`。外发逐次确认，窗口切换需要新授权。

## 1.0 Beta 8 · 受监督的桌面操作与项目记忆

[快速启动和实测](docs/BETA8.md) · [单窗口操作](docs/ACTIONS_B8.md) · [项目记忆](docs/MEMORY_B8.md) · [本机语音](docs/VOICE_B8.md) · [SDK](docs/PLUGIN_SDK.md)

双击 `Miao.cmd`，在「桌面感知」中选窗，或在「项目记忆」启用本机跨会话引用。两项操作均需明确授权。配置离线语音模型后可用 `Miao-Voice.cmd`。

## 1.0 Beta 7 · 原生感知与项目知识库

[快速上手与实测](docs/BETA7.md) · [知识库](docs/KNOWLEDGE_B7.md) · [单窗口感知](docs/PERCEPTION_B7.md) · [图片与本机验收](docs/IMAGE_B7.md) · [语音](docs/TUI_VOICE_B7.md) · [插件 SDK](docs/PLUGIN_SDK.md)

`Miao.cmd` 保持普通启动。已配置 CPU 模型时选 `Miao-Local-KB.cmd`，外部服务选 `Miao-Pie.cmd`。云端图片生成与提交向量都需要逐次授权。图片生成成功只表示文件已返回。实测两张图片均未通过内容复核，请检查后再使用。

## 1.0 Beta 6 · 多模态网关和项目检索

[安装、实测和限制](docs/BETA6.md) · [Gemini 嵌入](docs/GEMINI_B6.md) · [媒体输入](docs/GW_MEDIA.md) · [向量与重排](docs/GW_RETRIEVAL.md) · [项目索引](docs/VECTOR_B6.md) · [桌面感知调研](docs/DESKTOP_PERCEPTION_B6.md)

双击 `Miao.cmd` 仍走本地会话。新检索服务经 API 和命令行启动，可选 Gemini 3072 维联合嵌入、本机 768 维联合嵌入或 512 维中文嵌入。本机文本重排可与三者配合。安装包不含模型权重或 API 凭据。

## 1.0 Beta 5 · 能力、媒体和会话知识库

解压后双击 `Miao.cmd`，在侧栏打开「能力管理」「媒体工作台」或「会话知识库」。需要终端时运行 `Miao-TUI.cmd`。默认本机模型仍为 Strata 的 Qwen4。

- [实测与快速上手](docs/BETA5.md) · [桌面工作台](docs/APP.md) · [终端](docs/TUI.md)
- [本机图片与 Blender](docs/MEDIA_B5.md) · [会话导入和跨分支续聊](docs/LIBRARY_B5.md)
- [陌生工程测试](docs/PROJECT_B5.md) · [修订后的能耗示例](examples/energy/README.md)

## 1.0 Beta 4 · 聊天变量与工程回归

在桌面和终端聊天框发送前检查敏感值。默认保存为项目级变量，也可选择 Agent 级、临时或二次确认后直接发送。[变量指南](docs/VARIABLES_B4.md)说明存储、服务绑定和撤销。

- [Beta 4 实测](docs/BETA4.md) · [受控资料研究](docs/RESEARCH_B4.md) · [导出会话续聊](docs/LIBRARY_B4.md) · [媒体 SDK 和作业](docs/MEDIA_B4.md)

## 1.0 Beta 3 · 联网搜索与会话管理

- [AnySearch](docs/ANYSEARCH.md)　配置密钥后双击 `Miao-Search.cmd`。普通启动仍不联网搜索。桌面和终端在发送前展示目标站与查询正文。
- [会话管理](docs/SELF_MANAGEMENT.md)　在 CLI 加 `--self-manage` 才会开放本轮状态、压缩、预算和派生会话。
- [会话库](library/README.md)　独立整理导出的 Claude 和 ChatGPT 对话。仅在本机保存，不将历史作为 Agent 指令。
- [Beta 3 验收](docs/BETA3.md)　查看实测范围、四模型开发结果和复算步骤。

## 1.0 Beta 2 · 本地试用

[本版说明与实测](docs/BETA2.md)收录开源项目盲测、历史缺陷、监督误批及四模型计费协作。Python 修复新增跨函数定位、控制流归属检查、受限提案失败后切换编号编辑，以及审批期间依赖变化检查。

- [调用关系与策略切换](docs/SOURCE_BETA2.md) · [八仓盲测](docs/BLIND_BETA2.md) · [新增历史回归](docs/HISTORY_EXTRA_BETA2.md)
- [升级演练](docs/UPGRADE_BETA2.md) · [插件输入兼容性](docs/PLUGIN_SDK.md)

## 1.0 Beta 1 · 本地试用

从[本版实测与使用说明](docs/BETA.md)开始。普通编码会跟踪重复读取，处理整行缩进与换行差异。Python 项目可显式选用 `--isolated --python-repair`，由本机 Qwen4 从函数索引定位，再按编号生成一个多处修改的提案。审批和测试沿用原有隔离流程。

- [恢复与重提](docs/RECOVERY_BETA.md) · [历史缺陷的后验复核](docs/ADJUDICATE_BETA.md)
- [Go、Rust 与 Blood 多模块原生测试](docs/NATIVE_BETA.md) · [SDK 升级兼容检查](docs/PLUGIN_SDK.md)

## v0.20.0 联合验证和语义监督

- 在[工作区](docs/WORKSPACE.md)固定上游。先查看依赖状态，再从命令行制定双仓测试计划，确认后由 Rust Runner 分阶段验证两个独立副本。结果可在重启后核对。
- [语义审批](docs/SUPERVISION_020.md)引入字段和单位反例、实参绑定及独立预测。合成任务显式开启风险分流后，只有符合策略的变更会发给强模型。默认手动审批。
- [工程实测](docs/PROJECT_020.md)将同题回归、独立盲测、旧失败和完整历史项目分开计分。受限等价验证见[执行范围与反例](docs/EQUIVALENCE_020.md)。
- [桌面](docs/APP.md)与[终端](docs/TUI.md)可核对当前操作和双审证据、任务图、候选及费用。实验工具支持 [Blood](docs/BLOOD.md) 本机检查与 VM 测试。

## v0.19.0 独立监督与开源评测

- 在[工作区](docs/WORKSPACE.md)创建独立 Git 工作树，固定另一个项目的上游提交。App 审查工作台与 TUI 的 F1 → R 展示进度、复核、行为反例与用量。
- [智能监督](docs/SUPERVISION_019.md)可以核验任务中的简单 Python 等式。没有行为凭据的部分短编辑另作独立预测。保留默认手动审批。
- [实机报告](docs/PROJECT_019.md)区分 33 个开源项目的[比较条件修复](docs/CORPUS_019.md)、真实仓库任务交付与合成四模型联调。源码可直接复测，旧版与首次失败记录单独统计。

## v0.18.0 工作区与工程验收

1. 打开可信 Git 项目。点击左上角项目名，在「分支」核对当前提交，新建或切换本地分支。「项目设置」可查看工具可用性，单独保存本机开发约定。
2. 选择「隔离编码 → 自主工程」。本版检查 Python 跨包重导出与常见方法、Go 与 TypeScript 直接调用的参数数量。运行测试前仍需确认。可另选「智能监督」检查隔离编辑的意图和副作用。
3. 在运行详情查看活动和费用，审查并排差异，或者在 App 与 TUI 查看后台作业的只读输出。工作区收件箱继续支持跨端交接。

[11 个开源项目的独立修复与监督评测](docs/PROJECT_018.md) · [监督记录和误批分母](docs/SUPERVISION_018.md) · [跨语言工程检查](docs/ENGINEERING.md) · [工作区](docs/WORKSPACE.md)

## v0.17.0 从接口改造到人工验收

1. 打开可信 Git 项目，进入「隔离编码」。用回形针选中要同步修改的文件，写明接口变更和需要保留的行为。
2. 开启「自主工程」检查 Python 接口、调用方和编译诊断。需要代批时另选「智能监督」，勾选「仅代批已引用文件」可明确限定 1 至 3 个文件。每轮默认手动。
3. 在「工作区 → 任务收件箱」或 TUI 的 F1、I 找回待处理任务。核对改动，再分别决定是否运行测试和回写。项目设置可以保存默认模式、测试和返工次数，不能保存代批权限。

[四模型实测与复跑](docs/PROJECT_017.md) · [智能监督与工作区](docs/WORKSPACE.md) · [工程交付机制](docs/ENGINEERING.md)

## v0.16.1 工作区与受监督 Auto

- **打开项目**　桌面左上角点击项目名，在独立窗口选择可信目录。侧栏可以折叠，历史消息可以在同一条对话中阅读。右上角按需展开运行详情。
- **减少重复审批**　新会话选「隔离编码」，开启「受监督 Auto」。本轮 15 分钟内，最多 3 次符合规则的隔离副本单文件小改可自动批准。默认关闭，运行测试和回写原项目仍需人工确认。点运行条查看记录或停用。
- **终端接手**　F6 切到隔离，F1 打开工作区，Alt+A 控制下一轮，S 停止当前代批，F7 审批操作。详见[工作区与权限说明](docs/WORKSPACE.md)。

## v0.16.0 使用入口

在 App 选择「代码工作台 → 项目分析 → 递归编码」。TUI 按 Ctrl+P 进入「项目分析」，按 Alt+D 查看各次尝试和合并记录。两个入口均为只读，详见[双端说明](docs/CLIENTS.md)。

- [递归编码与行为验证](docs/PROJECT_016.md)覆盖依赖展开、局部失败拆解、隔离 Git 分支、Python 编译、差分、修复与合并。实机样本及可复查的 Git 历史由同级工程 `go-front-py` 提供。
- [项目记忆](docs/MEMORY.md)从已核验产物提炼结构化事实。文件变更后，依赖该文件的旧记录同时失效。
- [自适应选路](docs/ROUTING.md)纳入用量和同类任务的验证历史。云端仅在授权的合成任务启用。Kimi 国内、海外端点和模型专用代理配置见[网关联调](docs/CLOUD.md)。

## v0.15.0 使用入口

- **分析仓库**　App 的代码工作台打开「项目分析」，TUI 从命令面板选择同名入口。查看[任务依赖和断点](docs/REPO_PLAN.md)、分层记忆及语义回执。页面只查询当前工作区。
- **推进和恢复**　[接入示例](docs/PROJECT_015.md)演示逐轮读取、失败重拆、容量限制和重启复用。手动提交反馈须带当前修订号。
- **跨语言核对**　配套独立样本 `go-front-py` 用 Python 手写 Go 前端核心模块。493 个真实源文件和 52 组目标配置各自保留结果。验收区分本地任务读取、程序语义差分、模型生成样例三类工作。
- **分层检索和路由**　[项目记忆](docs/MEMORY.md)按文件与所属目录补充上下文。源码分析使用本机 Qwen4。合成样例可按角色显式启用云端，见[验收范围](docs/PROJECT_015.md)。

## v0.14.0 使用入口

- **跨夜验证**　[值守演练](docs/WATCH.md)一次授权多个独立时段，隔一小时实际执行一组。报告记录心跳间隔、首次事件、唯一审批、测试和中途重启。短时冒烟与跨夜记录分开。
- **确认根因**　[追踪失败输入](docs/PARALLEL.md)从失败测试追到符号和已完成前置版本。接手任务继承文件后，调度器依据测试和复核结果更新核验状态。
- **限制候选成本**　[盲修复脚本](docs/QUALITY.md)增加 `--adaptive`、单题与全程预算。公开证据通过即停，冻结排序后才进行隐藏回归和行为差分。工作台可对比差异与剩余额度，追加建议需要用户决定。
- **预检选路**　在云端配置显式选择 `role:resilient`，预检可从 Terra 切换到 Qwen4。固定模型仍按指定别名运行。见[网关说明](docs/GATEWAY.md)。

- **定时值守**　创建暂不启动的组，按[开始时间、审批额度和停滞时限](docs/WATCH.md)启动。无人值守主机建议使用 `scripts/local.py --max-restarts 3`，服务与 Strata 需要保持可用。
- **重复失败**　为成员固定模型，单独授权[补充依赖、拆解和接管](docs/PARALLEL.md)。任务组保留已通过的工作树。自动推进止于待整合，发布仍需用户决定。
- **比较修复**　对同一需求、预设和基线创建多份独立隔离任务，在质量页选取 2 至 6 份比较。可复现实验见[候选评测](docs/QUALITY.md)。排名不触发模型调用或发布。
- **四模型**　显式使用 `--cloud` 时，OpenAI 经过本机 `127.0.0.1:10808` 的 HTTP 代理，Qwen4 与 Kimi 保持直连。详见[云端配置与用量](docs/CLOUD.md)。

## Windows x64 快速开始

把 Windows 包完整解压到可写目录，保留 `bin`、`runtime` 和 `lsp`。先启动本机 Strata 并加载 `qwen4-35b-a3b`。包内已含 Python 3.14.6、Node.js 24.18.0、Pyright 和 TypeScript 语言服务。桌面端需要 Microsoft Edge WebView2 Runtime，隔离开发需要 Git。

| 入口 | 打开内容 |
|---|---|
| `Miao.cmd` | Tauri 桌面端 |
| `Miao-TUI.cmd` | Textual 终端，F10 发送，F6 切换单人、团队、编码和隔离模式，F7 审批，F12 取消本轮 |
| `Miao-Both.cmd` | 两端共用本次启动的 AgentFlow，可在另一端审批或查看结果 |

默认使用独立的 `.runtime/work` 空工作区。可在根目录执行 `.\Miao-Both.cmd --workspace "E:\Projects\示例"` 指定已存在的工作区，或用 `.\Miao.cmd --offline` 验证模拟模型的单人流程。项目、工作区路径决定默认状态目录。启动器生成临时令牌并选择本地端口，同一状态目录同时只开一个启动器。请勿直接双击 `bin/miao-app.exe`。

默认关闭最后一个客户端时，若有活动运行或近期仍在运行的本机作业，交互终端会列出 ID 供选择。使用 `.\Miao-Both.cmd --stay` 可在窗口退出后继续托管服务，按 A / T / B 重开界面或 Q 停止服务和本机作业。非交互调用在客户端退出后停止服务。TUI 和桌面均可申请取消本轮，已完成的写入仍然保留。

升级前停止服务，按[状态快照说明](docs/STATE.md)备份，保持工作区原绝对路径。用 `--state` 指向对应的状态目录。恢复快照会作废旧审批，保留历史；普通重启沿用原审批。状态、日志和文件撤销镜像可能含敏感内容，请放在工作区以外的私有目录。

## 从需求到多 Agent 交付

1. 在 App 的「并行编码」或 TUI 的新建组界面输入目标，生成仅供预览的计划。核对引用的文件、任务与依赖，按需分配模型。确认建组后才创建工作树。
2. 在任务图里补充成员或调整尚未启动的依赖。遇到失败，可先查看错误、复核意见和失败差异，再选择单项修复或拆成 2 至 4 个子任务。确认后保留成功分支，接入新依赖。原操作审批不会移交给新任务。
3. 长任务可选择在当前交付项通过后暂停。重启时打开「任务断点」，核对进度并继续。若写入或测试的结果未知，先核验原始回执。
4. 查看拆解历史、各成员的检查结果，按模型及测试预设查质量趋势。整合时可逐块选择并编辑，另跑全量测试、复核和回写审批。需要双审时指定两个不同模型，两票通过才可继续。

多模型接入见[网关配置](docs/GATEWAY.md)和[只读分工](docs/TEAM.md)。默认启动只使用本机 Strata。云端示例必须显式启用。切换模型会携带会话上下文，请先确认内容允许发送给所选服务。

## 多 Agent 并行开发

用 `.\Miao-Both.cmd --workspace "E:\Projects\示例"` 打开一个受信 Git 项目。桌面左栏选「并行编码」，或在终端按 Ctrl+P 搜「新建并行编码组」。例如先各自修改计费和折扣，再让结算任务依赖两者。每个成员有自己的工作树、测试、复核和审批记录。Ctrl+G 打开任务组。所有成员通过后，核对合并候选、审批整合、运行全套预设并复核，最后选择是否回写原目录。详见[并行手册](docs/PARALLEL.md)。

运行 `python scripts/quality_check.py --output .runtime/quality.json` 做离线回归。实机评估加 `--strata`，用另一份输出文件保存结果。两种模式分开比较。桌面「质量看板」和终端「项目质量指标」汇总项目记录，只有带独立断言的[评测样本](docs/QUALITY.md)能度量误报和漏报。

## 在隔离工作树里完成一次修复

1. 确认 Git 可用。打开 `.\Miao-Both.cmd --workspace "E:\Projects\示例" --stay`，指定受信仓库根目录。默认空工作区可用于一般问答，隔离模式需要 Git 仓库。
2. 桌面选「编码」并开启「隔离开发」，终端从单人模式按三次 F6。选择检查预设。运行包带 unittest、pytest 和 tsc，Cargo、Go、npm 依赖本机工具链。可用 `MIAO_TSC_JS` 指定可信 TypeScript 入口的绝对路径。
3. 发送「沿 invoice 调用链定位运费被减掉的原因，只改实现并验证」。可查看符号的定义、引用和三层上游影响。任务会生成一到三个交付项。默认每次写入和执行检查分开审批。终端 F11 请求暂停，F9 续作。
4. 独立 Reviewer 会检查版本差异、新增类型错误、关联测试和回执。默认最多返工一轮。定向测试和全量检查逐次审批。拒绝全量检查时无法回写。
5. 复核通过后选择「申请回写」。核对新审批中的目标和全部差异，再决定是否写回主目录。回写可整批撤销。确认不再需要后单独清理副本。

**适用边界**　仅用于受信工程。每个工作树有独立的构建、临时与作业目录。默认测试以当前账号执行。Windows 可显式设置 `MIAO_TEST_IDENTITY=low` 限制写入，仍可读取外部文件和访问网络。可用 `MIAO_OFFLINE_CACHE` 指向受信依赖目录。详见[隔离说明](docs/ISOLATION.md)。

## 从代码位置跟到复核意见

在代码面板或 TUI 查询符号后打开源码位置，即可查看推断类型、跨文件定义、引用和文件诊断。缺少语言服务时会标记静态回退。CLI 也能查询副本，以下示例在 `agentflow` 下、已连接的终端中执行。

```powershell
python -m miao.cli lsp src/billing.py 12 8 --run RUN_ID
python -m miao.cli send fix "修正订单总价，保留已有接口" --isolated --max-reworks 1
python -m miao.cli send verify "请列出调用方" --code --depends-on RUN_ID
python -m miao.cli recovery RUN_ID
```

接续任务使用前序摘要和当前目录。前序隔离变更须已经复核通过并回写。最后一条命令仅供写入回执未知时逐文件核对，不重放。

## 直接在主工作区修改

1. 安装 Git 并确保 `git --version` 可用。打开 `.\Miao-Both.cmd --workspace "E:\Projects\示例" --stay`，把示例路径换成受信仓库根目录。
2. 在 App 选择「编码」，或在 TUI 从单人模式按两次 F6。可要求模型先查看现有 Git 改动、定位错误，再把相关文件作为一批提交审查。
3. 核对路径和差异后允许本批。出现独立的测试审批后，确认允许执行工作区中的 Python 代码再批准。默认运行 `unittest discover`，超时 60 秒。失败回执交回模型，修正仍要再次审批。无测试时明确报告 `no_tests`。
4. 在 App「代码」或 TUI 的 Ctrl+P 菜单查看改动、测试、回滚。任一文件偏离本批写入后的版本时，整批回滚停止。具体机制见[编码手册](docs/CODING.md)。

默认的本地 Strata 保留一个生成槽位。用 `--config` 指定[独立的多模型配置](gateway/config.routing.example.json)可启用按容量选路和预算。示例价格仅用于演示。

要试团队模式，在工作区放入各含一个不同编号的 `left.txt`、`right.txt`。点击「多 Agent」或按 F6，发送「请分两个子任务分别读取 left.txt 和 right.txt，再汇总两个编号」。分支只读，所有变更都由主运行单独申请。Strata 配置只有一个生成槽位。

## Windows 快速验证

下面的复现命令适用于源码开发目录，请先完成源码构建。使用发行包时可跳过创建虚拟环境和安装依赖，并将 `.\.venv\Scripts\python.exe` 替换为 `.\runtime\python.exe -X utf8`。后文的 `python` 均指相应解释器。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r agentflow/requirements.txt
.\.venv\Scripts\python.exe scripts/strata_check.py
.\.venv\Scripts\python.exe scripts/capabilities_check.py
# 安装了 Blender 时，再运行以下工作流
.\.venv\Scripts\python.exe scripts/workflow_check.py
.\.venv\Scripts\python.exe scripts/clients_check.py
# 安装 desktop 的开发依赖后，连同原生 WebView2 进行双端回归
.\.venv\Scripts\python.exe scripts/clients_check.py --desktop
.\.venv\Scripts\python.exe scripts/coding_check.py
.\.venv\Scripts\python.exe scripts/lifecycle_check.py
.\.venv\Scripts\python.exe scripts/coding_clients_check.py --desktop
.\.venv\Scripts\python.exe scripts/multilang_check.py
.\.venv\Scripts\python.exe scripts/lsp_check.py
.\.venv\Scripts\python.exe scripts/isolated_check.py --typescript
.\.venv\Scripts\python.exe scripts/reviewer_check.py
.\.venv\Scripts\python.exe scripts/reviewer_app_check.py
.\.venv\Scripts\python.exe scripts/reviewer_tui_check.py
.\.venv\Scripts\python.exe scripts/parallel_check.py --app --tui
.\.venv\Scripts\python.exe scripts/parallel_conflict_check.py
.\.venv\Scripts\python.exe scripts/quality_check.py --strata --output .runtime/qwen4.json
# 可选，按 docs/LSP.md 配置本机 gopls 和 rust-analyzer 后再运行
.\.venv\Scripts\python.exe scripts/native_lsp_check.py
.\.venv\Scripts\python.exe scripts/index_scale_check.py
.\.venv\Scripts\python.exe scripts/isolated_clients_check.py
.\.venv\Scripts\python.exe scripts/isolated_app_check.py
```

基础、扩展、跨模块工作流和双端脚本合计 44 个场景。编码验收另建临时 Git 仓库，检查两文件修改、审批重启、真实测试与修正、用户改动保护及代码回滚。生命周期脚本在合成单价下核验用量、预算、恢复和流式取消。双端编码脚本由原生 App 发起，终端接手编辑、测试与回滚。所有脚本串行运行，使用本机服务和合成样本。

Strata 自动按模型实际窗口计算输入，`--context-tokens 4096` 可模拟更小窗口，`--context-bytes 65536` 可附加历史字节软阈值。按需指定 `--jobs agentflow/jobs.example.json`、`--skills agentflow/skills`、`--mcp agentflow/mcp.blender.json` 和 `--ssh 私有配置路径`。这些扩展默认关闭。

在 `agentflow` 目录执行 `python -m miao.cli tools` 查看工具。`skills` 列出技能，`compact 会话名` 手动压缩，`jobs` 列出最近 50 条启动记录，`job 作业ID` 查询本地或远端作业，`job-logs 作业ID --offset 0` 分页读取本地输出，`mcp-reload` 重载工具。

## 实机验证自主编排和工程质量

在完成下面的环境配置后，从根目录依次运行。每次实测使用独立的临时项目。脚本发现不在允许范围内的修改会停下并记录失败。

```powershell
python scripts/autonomous_check.py
python scripts/autonomous_check.py --auto-retry
python scripts/parallel_conflict_check.py --manual
python scripts/dynamic_check.py --app --tui --shots .runtime/dynamic
python scripts/decompose_check.py --app --tui --shots .runtime/decompose
python scripts/checkpoint_check.py --app --tui --shots .runtime/checkpoint
python scripts/checkpoint_crash_check.py --strata
python scripts/multifile_check.py --case tomlkit_tables --strata --output .runtime/tables.json --html .runtime/tables.html
python scripts/multifile_check.py --case toml_codec --strata --output .runtime/codec.json --html .runtime/codec.html
python scripts/repository_check.py --strata --output .runtime/history.json --html .runtime/history.html
python scripts/engineering_check.py --strata --output .runtime/eng-1.json
python scripts/engineering_check.py --strata --output .runtime/eng-2.json --compare .runtime/eng-1.json --html .runtime/eng-2.html
```

[工程样本](docs/QUALITY.md)分别度量基础八题、本项目 Python、Go、Rust 片段、上游完整历史仓库和跨模块缺陷。跨模块题还要分别只修一个文件，证明只修一处仍会留下另一个可触发的错误。保留原项目在当前环境中的既有失败记录。离线模式只验证流程。

## 先用本机 Strata 验收

在仓库根目录运行 `python scripts/strata_check.py`。脚本使用 [Strata 配置](gateway/config.strata.json)，调用本机 `http://127.0.0.1:17893/v1/chat/completions`，模型 ID 为 `qwen4-35b-a3b`。网关、AgentFlow 和 Rust Runner 都参与。需已启动本机 Strata。

认证优先从当前进程的 `MIAO_STRATA_KEY` 读取，否则使用 `%LOCALAPPDATA%\Qwen4Api\api-key.txt`。只有 Go 网关子进程需要该凭据。无需填写全局 OpenAI 地址，不自动回退云端。脚本每轮使用独立临时目录和随机端口，检查工具记录、数据库中的可见结果和实际文件差异。编码验收在审批前比对样本和预期字节，只运行核对过的测试工程。

常驻调试时，可在下方启动命令中加入 `--strata`，使用单独的状态目录，例如 `python scripts/local.py --strata --workspace .runtime/work --state .runtime/strata-state`。客户端用 `python -m miao.cli send q4 "请搜索工程中包含 TODO 的文件"` 发送任务。只把明确允许本机模型读取的项目设为工作区。离线配置和 Strata 项目标识不同，不能复用同一数据库。

## 无模型离线演示

源码构建后在仓库根目录执行以下两条命令。发行包可直接使用内置解释器。

```powershell
python scripts/demo.py
python scripts/demo.py --approve-demo-write
```

首次演示默认拒绝写文件，派发列表只有 `read_file`。第二次只批准临时工作区的 `结果.txt`，派发列表增加一次 `write_file`。两次都应出现 `PASS`。测试将使用本机随机端口，刻意重启 AgentFlow，再关闭网关验证历史可读，退出时清理测试目录。

## 从源码构建

需要 Go 1.24+、近期稳定版 Rust、Cargo、平台原生链接工具以及 Python 3.11+。Windows 可选 MSVC 与 Windows SDK，或匹配的 GNU 工具链与 MinGW-w64 GCC。请使用完整工具链，只有 rustc 无法保证能链接。首次下载依赖需要联网。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r agentflow/requirements.txt
# 从源码使用 Pyright 和 TS 时需要 Node 22.22.2+ 与 npm
npm ci --prefix lsp --ignore-scripts
.\.venv\Scripts\python.exe scripts/build.py
.\.venv\Scripts\python.exe scripts/check.py
# 构建 Windows 桌面端另需 Node.js 与 npm
.\.venv\Scripts\python.exe desktop/build.py
```

Linux 或 macOS 把 Python 路径换为 `.venv/bin/python`。构建器使用 `go.mod`、`go.sum`、`Cargo.lock`，将产物写入 `bin/`。本机开发目录若有 `local-toolchain.ps1`，可先执行 `. .\local-toolchain.ps1` 在当前 PowerShell 会话加载临时编译器。该脚本随本机缓存失效，未打入通用交付包。

## 制作交付包

`python scripts/package.py` 按白名单生成源码包，排除本地配置、模型密钥、日志、运行数据和工具链缓存。Windows 便携版需先构建三个原生程序，以下命令采用已验证的 Windows x64 GNU 产物。使用 Windows x64 CPython 3.14 下载锁定的 wheel。把 Python 官方的 `python-3.14.6-embed-amd64.zip` 放在同一缓存根目录中。打包器会校验两份官方 ZIP 与各 wheel 的 SHA-256，并按 `lsp/package-lock.json` 核验 npm 归档 SHA-512。

```powershell
python -m pip download --only-binary=:all: --no-deps -r agentflow/windows-py314.lock -d .runtime/cache/wheels314
Invoke-WebRequest https://nodejs.org/dist/v24.18.0/node-v24.18.0-win-x64.zip -OutFile .runtime/cache/node-v24.18.0-win-x64.zip
npm pack pyright@1.1.414 typescript@5.9.3 typescript-language-server@6.1.0 --pack-destination .runtime/cache --ignore-scripts
python scripts/package.py --runtime-cache .runtime/cache
Get-Content dist/SHA256SUMS-1.0.0.txt
```

## 本机常驻调试

示例使用回环端口 8721、8722。请用新的空测试目录，确保状态库和二进制在工作区以外。启动器从环境中取得客户端令牌，每次启动另生成独立的网关令牌。使用 PowerShell 执行，已配置虚拟环境时先激活或替换 `python` 路径。

```powershell
$env:PYTHONUTF8 = '1'
$env:MIAO_DAEMON_TOKEN = python -c "import secrets; print(secrets.token_hex(32))"
New-Item -ItemType Directory -Path .runtime/work -Force | Out-Null
if (-not (Test-Path -LiteralPath .runtime/work/说明.txt)) {
    [IO.File]::WriteAllText((Join-Path (Get-Location) '.runtime/work/说明.txt'), '离线演示工作区')
}
Start-Process -FilePath (Get-Command python).Source -ArgumentList 'scripts/local.py','--workspace','.runtime/work','--state','.runtime/state' -WorkingDirectory (Get-Location).Path -PassThru
```

该命令在独立终端以前台方式运行服务，便于查看状态和按 Ctrl+C 停止。等出现 `AgentFlow ready` 后，在保留该令牌的原终端运行：

```powershell
Push-Location agentflow
python -m miao.cli send example demo --id msg01
python -m miao.cli sessions
python -m miao.cli history example
python -m miao.cli watch RUN_ID --after 0
python -m miao.cli show RUN_ID
python -m miao.cli events RUN_ID
python -m miao.cli decide RUN_ID OP_ID FINGERPRINT deny
python -m miao.cli resume RUN_ID
Pop-Location
```

把 RUN_ID、OP_ID 和 FINGERPRINT 依次替换为返回 JSON 的 `id`、`pending.id`、`pending.fingerprint`。先检查目标、完整参数与有效期。允许时将 `deny` 改为 `allow`。相同消息 ID 只返回已有运行，再发新消息请换 ID。运行结果未知时先查事件与实际文件，核验后可用 `python -m miao.cli close RUN_ID "核验记录"` 将其关闭为 `blocked`，不会补写成功结果或重发请求。

## 连接受信模型

默认配置只允许 `fixture`。真实适配器目前实现 Chat Completions 的流式文本和客户端工具子集。要测试自托管端点，复制 `gateway/config.example.json` 到 `.runtime/gateway.json`，将 `projects.demo` 以及需要的 `roles.main/code/fast` 改成 `["local"]`，在服务端设置 `MIAO_CHAT_URL` 为完整的 `/v1/chat/completions` URL，设置 `MIAO_CHAT_MODEL`、`MIAO_CHAT_KEY`。无鉴权的回环测试端点在受信配置中移除 `key_env`。让启动器增加 `--config .runtime/gateway.json`。跨机端点必须使用 HTTPS。先用无敏感资料的新工作区、独立状态目录和新项目身份做联调。**切换模型端点前核查历史内容的外发范围**，允许发送到该端点后再接入。演示脚本仍使用原始 mock 配置。

## 适用范围

面向单用户受信工作区。本机 Runner 管理进程树并保留日志，跨守护进程继续运行的长任务可使用 SSH 独立执行器。普通 SSH 短命令仅限设定的命令。自定义预设、MCP 服务和技能脚本具有当前执行账号的系统权限。请保持受信配置在工作区外，避免把服务暴露到公网或把密钥及状态库提交到版本库。
