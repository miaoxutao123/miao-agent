# MiaoAgent

**个人项目的本地工作台**　·　Windows x64　·　1.0.0　·　[@miaoxutao123](https://github.com/miaoxutao123)

在同一个工作区里与模型对话、检索资料、拆分开发任务，查看每次工具调用的结果。桌面和终端可以接续同一次运行。默认在本机推理，云端模型与网络工具需单独配置。

[首次使用](START_HERE.txt) · [本版更新](RELEASE.md) · [安装与回滚](docs/INSTALL_RC.md) · [开发手册](HANDBOOK.md) · [CI 与发行](docs/CI_CD.md) · [非商业许可](LICENSE)

![桌面首页示例，使用合成项目](docs/images/home.png)

## 第一次运行

1. 选择 `miao-agent-1.0.0-windows-x64.zip`。对照可信来源确认 SHA-256，完整解压到有写权限的本地短路径。不要在 ZIP 预览里运行，也不要直接点击 `bin` 里的程序。
2. 双击 `Miao.cmd`。未配置 Strata 时会打开**离线演示**。按引导填入 `demo`，确认后手动发送。查看读取和写入差异，试着拒绝写入。此模式使用固定回复，不需要 API 密钥。
3. 要使用本机推理，请启动 Strata，在 `127.0.0.1:17893` 加载 `qwen4-35b-a3b`。程序优先使用进程环境的 `MIAO_STRATA_KEY`，其次读取 `%LOCALAPPDATA%\Qwen4Api\api-key.txt`。关闭并重新启动 Miao，核对当前工作区与模型。
4. 在侧栏点击工作区名称，打开一个可信项目。可先问「只读查看这个项目的入口、关键模块和测试命令，列出依据」。再试隔离编码，核对差异与测试结果后决定是否回写。

便携版内含 Python、Node.js 和语言服务，模型权重需另备。需要 [WebView2 运行时](https://developer.microsoft.com/en-us/microsoft-edge/webview2/) 和 [Visual C++ x64 运行库](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist)。隔离编码需要 Git。源码包请从[源码构建](HANDBOOK.md#从源码构建)开始。

| 我想做什么 | 从这里开始 |
|---|---|
| 找会话、工具或后台作业 | 桌面按 Ctrl+K。侧栏「更多工具」按用途分组 |
| 重看指引、查版本与许可 | 桌面按 F1 或打开「设置」。终端 Ctrl+K 看指南，Ctrl+P 搜索「关于 Miao」 |
| 换到终端、双端接续 | `Miao-TUI.cmd` 打开终端，`Miao-Both.cmd` 同时打开两端。F10 发送，F7 审批，F12 取消本轮 |
| 接入已有项目 | `.\Miao.cmd --workspace "E:\Projects\demo"`，请换成已存在的目录 |
| 排查问题 | [客户端](docs/CLIENTS.md) · [本机服务与终端](docs/PERFORMANCE_SERVICE.md) · [升级备份](docs/STATE.md) |

## 模型、项目和审批

- 默认真实项目是 `.runtime/work`，缺配置时使用独立的 `.runtime/demo`，托管安装的真实项目见[目录说明](docs/INSTALL_RC.md)。显式指定 `--offline --workspace` 会对所选文件夹执行演示操作。只希望试用时，请单独使用 `--offline`。
- 已配置密钥但本地模型未运行时，请检查 Strata 地址和加载状态。不会自动切换到收费模型。临时进程环境中的凭据不会转交桌面，新开项目需要可重新读取的本机配置，或由原终端指定工作区启动。
- 工作区、历史、索引和撤销记录可能包含私有内容。升级前先停机备份。只连接受信插件、SSH、MCP 与测试脚本。审查发送给远端的材料和每个更改请求。请勿把密钥直接发到对话里。
- 网关拒绝能识别的 Anthropic 端点、模型标识和专用密钥配置。保留离线读取已有 Claude 对话的能力。第三方代理隐藏的上游无法通过模型名核实。

## 了解工程

| 方向 | 文档 |
|---|---|
| Go 网关、Python AgentFlow、Rust 工具与 Tauri | [架构](docs/ARCHITECTURE.md) · [模块能力](docs/CAPABILITIES.md) · [接口](docs/CONTRACTS.md) |
| 自主开发与监督 | [工作区](docs/WORKSPACE.md) · [并行任务](docs/PARALLEL.md) · [质量评估](docs/QUALITY.md) |
| 应用、知识与长期记忆 | [跨应用](docs/WORKBENCH_RC.md) · [多模态检索](docs/VECTOR_B6.md) · [经验迁移](docs/MEMORY_RC1.md) |
| 外部能力 | [模型配置](docs/CLOUD.md) · [插件 SDK](docs/PLUGIN_SDK.md) · [MCP](docs/MCP.md) · [SSH](docs/SSH.md) |
| 核验与维护 | [性能与复测](docs/RELEASE_1.md) · [开发手册](HANDBOOK.md) · [交接](AGENTS.md) · [第三方声明](docs/THIRD_PARTY.md) |

## 授权

原创部分以源码可见、仅限非商业用途的方式提供。Anthropic, PBC 及其直接或间接控制的实体不获授权。请阅读 [LICENSE](LICENSE)。第三方代码、运行时和样本分别适用[原许可](third_party/THIRD_PARTY_NOTICES.txt)。
