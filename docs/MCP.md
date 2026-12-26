# MCP 工具接入

Beta 3 支持 [AnySearch 托管搜索](ANYSEARCH.md)。下文的 stdio 方式继续支持本地工具。网络和本地调用都需要按实际参数审批。

## 使用本地 MCP 工具

AgentFlow 通过 MCP Python SDK 启动 stdio 服务。默认关闭。以下示例只在本机启动一个带两条样品记录的查询服务。示例配置仅发布 `lookup`，服务端的 `count` 不会出现在模型目录中。

也可使用 [Blender MCP 与 Skill](SKILLS.md) 检查真实 .blend 工程。配置中的独立参数 `{workspace}` 展开为当前工作区根目录。

## 快速试用

按 [README](../README.md) 安装 Python 依赖，设置 `MIAO_DAEMON_TOKEN`，准备独立工作区和状态目录。在项目根目录运行下列命令。

```powershell
python scripts/local.py --strata --workspace .runtime/work --state .runtime/strata-state --mcp agentflow/mcp.example.json
```

使用相同令牌，在另一个终端进入 `agentflow`。`tools` 展示网关推理请求可见的完整工具目录。提交后先检查 `pending.body` 中的服务、原始名称、连接、schema 指纹和参数。把返回的 `id`、`pending.id`、`pending.fingerprint` 填到审批命令。

```powershell
python -m miao.cli tools
python -m miao.cli send samples "用 MCP 工具查询样品 A17 的库位"
python -m miao.cli decide RUN_ID OP_ID FINGERPRINT allow
python -m miao.cli mcp-reload
```

批准时应收到 `RACK-283`。改用 `deny` 可拒绝本次操作。样例见[服务实现](../agentflow/examples/catalog.py)及[配置](../agentflow/mcp.example.json)。

## 换成自己的服务

- 配置文件位于工作区外。`servers` 按别名组织。每个服务设置 `command`、参数数组 `args` 和允许模型调用的工具名数组 `tools`。`{python}` 代表 AgentFlow 当前解释器。工作目录为配置文件父目录，复制配置时记得调整服务脚本路径。
- 启动器会直接运行配置指定的程序，加载和重载服务均发生在模型调用之前。只使用可信程序、依赖和配置。程序继承当前用户的系统权限。避免把秘密写入参数、工具描述或输出。工作区、可执行程序与配置应分开存放。
- 调用名格式为 `mcp__服务别名__工具名`，本版只发布由字母、数字、下划线和短横线构成且总长不超过 64 的名称。每个服务初始化和发现限时 15 秒。未发现配置指定的工具会使该次加载失败。
- 模型调用必须符合服务公布的 JSON Schema，并经 owner 单次批准。优先取结构化结果，其次取文本列表。超过 16 KiB 的序列化结果只回传截断预览。暂未接入图片、资源与提示模板。网络传输目前只接入经过审核的 AnySearch 官方端点。
- `mcp-reload` 只重读启动时指定的文件，不接收新的路径或命令。新连接验证通过后启用。发现失败保留旧目录。重载和守护进程重启都会更换连接标识，旧审批失效。推理期间更换的同名工具也须重新发起调用。
- 正在执行的操作在旧连接上等待回执，单次调用限时 30 秒。服务明确返回 `isError` 时记为失败。派发后断线或超时则保留 `unknown`，先到服务端核对再关闭，避免重复产生副作用。

可在 `agentflow` 目录运行 `python -m unittest discover -s tests -p test_mcp.py -v`，离线检查发现、错误、重载失败回退，以及推理中、待审批和执行中的重载。
