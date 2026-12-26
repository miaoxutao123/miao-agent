# MiaoAgent v1.0.0 · 项目结构和能力

[1.0.0 快速开始](../README.md) · [模块响应与发布核对](RELEASE_1.md)


跨应用能力见 [RC1](RC1.md)。[Beta 9](BETA9.md) 提供固定任务样例。[Beta 8](BETA8.md) 建立了单窗口操作和记忆引用能力。[Beta 7](BETA7.md) 已完成多模态索引。桌面端已实现授权单窗读取。工作区可按来源更新向量，终端和桌面可以提交出图和处理本机语音。

适合一名开发者在自己的电脑上管理多个可信代码项目。日常任务可直接在 App 或 TUI 完成。追求可重复结论的迁移、盲修复与长时评测另有驱动脚本。

Beta 6 增加[多模态输入与检索](BETA6.md)，支持[显式云端嵌入](GEMINI_B6.md)。Beta 6 的原生桌面感知处于[调研](DESKTOP_PERCEPTION_B6.md)。

Beta 5 提供[项目能力目录和工程回归选择](BETA5.md)、[媒体工作台](MEDIA_B5.md)及[原生会话知识库](LIBRARY_B5.md)。需要操作授权的工具仍逐次确认。

Beta 4 增加[敏感值处理与变量](VARIABLES_B4.md)、[候选选择与实机核验](BETA4.md)、[研究计划](RESEARCH_B4.md)、[知识库续聊](LIBRARY_B4.md)和[异步媒体队列](MEDIA_B4.md)。

Beta 3 支持[单次授权的网页搜索](ANYSEARCH.md)、[可选会话控制](SELF_MANAGEMENT.md)与独立[对话整理器](../library/README.md)。[四模型实验](BETA3.md)保留初稿失败、局部返工回归和人工修订版本。

Beta 2 增强[调用关系推导与复杂补丁](SOURCE_BETA2.md)。检查候选代码的控制流、调用者版本漂移和明确的分段整数断言。新增[插件兼容演练](PLUGIN_SDK.md)与[旧版状态迁移验证](UPGRADE_BETA2.md)。当前实际成绩见[Beta 2 记录](BETA2.md)。

Beta 1 新增[小模型补丁组装与恢复](BETA.md)、[多文件原生移植与计时](NATIVE_BETA.md)和[插件升级检查](PLUGIN_SDK.md)。Python 编号修复需从 CLI 或 API 显式开启，桌面和终端共用原有审查入口。

v0.20 的[验证与复跑](PROJECT_020.md)包含显式跨项目联合验收、分风险强审、位置语义盲测、等价变体隔离检查及真实上游历史缺陷。工作区和工程状态由 Python 服务持久化。App 与 TUI 共用操作指纹和验证记录。

[上版实测](PROJECT_019.md)记录工作树、跨项目依赖、审批误批与正常代批、独立复核和受限表达式验证。在 App 或 TUI 审查工作台核对证据。新支持的整数比较只对操作数取值做判断，复杂业务仍要运行项目回归。

## 从一条消息到一次改动

```text
Miao.cmd / Miao-TUI.cmd / Miao-Both.cmd
   └─ scripts/studio.py    选择主目录，准备本次会话的服务与令牌
         ├─ desktop/       Tauri + React 桌面端
         ├─ tui*.py        Textual 终端
         └─ AgentFlow      所有者 API、SQLite 状态和事件、计划与审批
                ├─ Go 网关       模型选择、推理、并发和费用
                ├─ Rust Runner  带工作目录的本地工具和测试作业
                └─ 扩展与索引    LSP、SSH、MCP、技能、项目记忆
```

App 与 TUI 连接同一个 AgentFlow 时共享运行 ID 和待审操作。模型只提出工具请求。服务先确定操作范围，再请求人工审批或匹配本轮已授权的规则。执行完成后记录回执。隔离模式下，测试和独立复核通过后才可提出主工作区回写。

| 目录 | 职责 | 推荐阅读 |
|---|---|---|
| `gateway/cmd`、`gateway/internal/service` | Go 模型网关。连接本机或配置的云模型，管理鉴权、流式响应、路由、并发和计量 | [网关](GATEWAY.md) · [路由](ROUTING.md) |
| `agentflow/miao` | Python 服务。`server.py` 接口，`store.py` 状态，`dispatch.py` 调度，`engine.py` 消息和工具循环，`auto_approval.py` 本轮规则 | [架构](ARCHITECTURE.md) · [审批](WORKSPACE.md) |
| `agentflow/miao` 的编码模块 | `workspaces.py` 绑定执行目录，`isolation.py` 创建私有副本，`reviewer.py` 复核，`parallel.py` 管依赖，`merge.py` 负责整合 | [隔离](ISOLATION.md) · [并行](PARALLEL.md) |
| `tools/src` | Rust 进程。文件操作、版本核对、Git 查询、变更和回滚、本机作业 | [工具说明](CODING_TOOLS.md) |
| `desktop/src`、`agentflow/miao/tui*.py` | 桌面和终端。工作区、对话、审批、差异、任务图和回执 | [双端操作](CLIENTS.md) |
| `lsp`、`protocols`、`scripts`、`agentflow/tests` | 锁定语言服务依赖，保存接口样例、测试、评测、构建和发布脚本 | [契约](CONTRACTS.md) · [验收](VERIFICATION.md) |
| `bin`、`dist`、`.runtime` | 本机构建输出、可分发包、私有运行数据。安装包按白名单生成，不携带工作区或令牌 | [备份与恢复](STATE.md) |

## 已经能完成什么

- **项目工作台**　主工作区可切换本地分支，管理项目约定和查看运行环境。支持并排查看修改、跟随作业输出、查看模型用量和交接待审任务。
- **受控评估**　[11 项目实测](PROJECT_018.md)单列历史缺陷、注入缺陷、跨语言接口演进和静态诊断。监督的[误批率](SUPERVISION_018.md)只在独立标注的候选补丁上计算。

- **项目和审批**　`workspace_hub.py` 管理项目默认设置、最近项目、收藏和待处理运行。`approval_judge.py` 用独立本机 Qwen4 请求核对补丁与原始需求。默认手动，授权限本轮的隔离编辑。见[工作区](WORKSPACE.md)。
- **跨文件交付**　`engineering.py` 编译修改过的 Python 文件，检查部分方法、跨包接口和直接调用点。`engineering_arity.py` 检查 Go 和 TypeScript 直接调用的参数数量，向编码 Agent 反馈遗漏，绑定全量测试和当前变更后再做独立复核。参见[四模型实测](PROJECT_017.md)。

- **阅读项目**　使用项目文件、符号和调用关系检索，结合可用的语言服务查看定义、引用与诊断。上下文支持压缩，项目记忆带来源，已核验产物可形成依赖关联的记录。文件变化会使相关自动记录失效。参见[项目分析](PROJECT_015.md)和[记忆](MEMORY.md)。
- **改代码并验证**　可按步骤读取、修改一批文件、执行定向或全量测试、根据失败回执修复，提交独立复核。内置 Python unittest、pytest、Go、Cargo、npm 和 TypeScript 预设，可用性取决于项目与本机工具链。可以审查隔离差异、拒绝发布或回滚已登记变更。
- **多 Agent**　只读分工适合并行调研。并行编码可分配依赖、在不同工作树开发、处理失败和冲突、比较候选补丁并单独批准整合。值守和任务断点可跨进程恢复。回执未知时先核对现场，避免重复执行。
- **扩展和多模型**　本机默认 Qwen4。Kimi 与 OpenAI 需要显式配置，原有四模型协作见[网关联调](CLOUD.md)。SSH、MCP、后台作业与技能均需相应的可信配置和本机依赖。
- **研究与评测**　[移植案例](PROJECT_016.md)在配套项目 `go-front-py` 中通过受信驱动器将选定的 Go 行为重写为 Python 函数，执行差分、修复和 Git 合并。App 和 TUI 可以查看回执。项目级质量趋势、受控盲测和实验性递归移植分别统计。

## 仍然需要人做的决定

主目录应是可信的。Git 副本能把改动留在副本中，但运行测试仍可能访问主机资源。代批仅限小范围隔离编辑。评测中的函数定义、参考程序和保留用例由人准备，已有成绩不能外推为任意大型仓库的自动迁移能力。当前按项目启动独立服务，不提供多租户共享、跨项目统一记忆或永久的通用执行权限。
