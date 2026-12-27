# MiaoAgent

**个人项目的本地工作台**　·　Windows x64　·　1.1.0　·　[@miaoxutao123](https://github.com/miaoxutao123)

在同一个工作区里与模型对话、检索资料、拆分开发任务，查看每次工具调用的结果。桌面和终端可以接续同一次运行。首次打开为离线演示，连接服务后使用你选择的默认模型。

[首次使用](START_HERE.txt) · [本版更新](RELEASE.md) · [安装与回滚](docs/INSTALL_RC.md) · [开发手册](HANDBOOK.md) · [CI 与发行](docs/CI_CD.md) · [非商业许可](LICENSE)

![桌面首页示例，使用合成项目](docs/images/home.png)

## 连接自己的模型

双击 `Miao.exe`，打开「模型与 API」，填入 API Base、可选代理和密钥。点击「拉取模型列表」，勾选模型，保存并重启。本机与云端共用同一入口。终端按 Ctrl+P 搜索「模型与 API」，也可以双击 `Miao-API.cmd`。

[模型与协议](docs/MODEL_SETUP.md) · [MCP、Skills 和插件页面](docs/EXTENSIONS.md) · [高级路由](docs/GATEWAY.md)

## 第一次运行

1.1.0 新增 Windows 图形安装器和无控制台启动器。安装前请看[安装与签名说明](docs/WINDOWS_APP.md)。本次本地预览采用开发证书，Windows 可能提示未知发布者。

1. 选择 Windows x64 便携包。对照可信来源确认 SHA-256，完整解压到有写权限的本地短路径。不要在 ZIP 预览里运行，也不要直接点击 `bin` 里的程序。
2. 双击 `Miao.exe`。没有默认模型时会打开独立的离线演示。可先发送 `demo` 查看工具审批，演示使用固定回复。
3. 从「设置 → 模型与 API」连接自己的服务。选择协议和模型、测试后保存，首选模型可设为默认。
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
- 默认启动只读取已保存的连接，不再自动选择某个模型服务。旧版环境变量不会自动迁移。`--offline`、`--config`、`--cloud` 等显式配置仍保留。使用云端服务前请核对要发送的材料。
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
