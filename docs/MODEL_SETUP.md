# 模型与 API

![一次选择多个模型，示例服务](images/gateway.png)

## 连接一个服务

1. 在「首次使用」或「设置 → 模型与 API」打开配置。API Base 是服务的基础地址，可以填 `https://example.com/v1`，也支持带路径前缀的地址。使用本机模型时，填该服务实际监听的回环地址。
2. 如果需要代理，填写本机 HTTP 或 SOCKS5 代理地址，包含端口，例如 `http://127.0.0.1:10808`。留空直连。填写 API Key 时不需要 Bearer 前缀，密钥不能放进网址。未启用鉴权的回环服务可不填。
3. 协议默认「自动识别」。点击「拉取模型列表」，按名称搜索、勾选多个模型或全选匹配项。先选的模型可以设为默认。服务不提供列表时，手动指定协议并输入模型 ID。
4. 检查「高级设置」里的工具调用、图片输入、上下文大小和并发，关闭模型不支持的功能。「测试连接」只向所填服务发送一条固定短提示，最多请求 128 个输出 token，不附带会话历史或项目文件。外部服务可能收费。
5. 点击「添加模型」，确认后重启。当前窗口和正在进行的任务不会因保存自动切换。重启后可在输入框旁切换已添加的模型。已有连接可用「继续添加」，无需反复输入密钥。

没有默认连接时，普通启动会打开独立的离线演示。现在不再扫描本机模型服务的密钥文件来决定默认模型。曾使用旧版内置入口的用户也请按以上步骤配置。终端按 Ctrl+P 搜索「模型与 API」；单独打开 `Miao-API.cmd` 可按编号一次选择多个模型。

## 协议与地址

| 协议 | 常用地址形式 | 说明 |
|---|---|---|
| Chat Completions | `https://example.com/v1` | 使用流式 Chat 接口，兼容常见中转与自托管服务 |
| Responses | `https://api.openai.com/v1` | 支持 Responses 接口；使用 OpenAI 需要代理时填写 `http://127.0.0.1:10808` |
| Messages 兼容 | `https://api.kimi.com/coding/v1` | 使用 Messages 请求格式，适用于提供兼容接口的服务 |
| Gemini GenerateContent | `https://generativelanguage.googleapis.com/v1beta` | 自动处理模型前缀与生成路径 |
| Ollama Chat | `http://127.0.0.1:11434/api` | 从 tags 目录列出可用模型 |
| 自定义 HTTP JSON | 用户指定 HTTPS 或回环服务 | 可调整相对路径、认证头、JSON 请求和结果映射，仅用于文本 |

自动识别使用地址特征和只读目录。OpenAI 官方共用目录默认使用 Responses，完整接口路径和手动选择优先。共享的模型目录不能证明所有模型支持同一种协议，服务不匹配时请显式选择。远程地址要求 HTTPS，回环地址支持 HTTP。仅无密钥、无代理的回环根地址会尝试其他只读目录。网关不会通过重定向转送凭据。保留项目对 Anthropic 直连与明确 Claude 模型的限制。模型选择器配置的是对话生成服务，不能把只提供嵌入或图像生成的模型作为对话模型。其他模态、重排和费用上限仍见[高级网关](GATEWAY.md)。

### 自定义 HTTP JSON

假设服务定义了 POST /ask，返回 `{"output":{"text":"你好"}}`。填写服务的 API Base 和请求路径 `/ask`。若密钥由 `X-API-Key` 发送，则把认证头设为 `X-API-Key`，认证前缀留空。以下请求模板中的变量必须是完整 JSON 值。

```json
{
  "engine": "$model",
  "history": "$messages",
  "limit": "$max_tokens"
}
```

回复字段路径填 `output.text`。若目录为 GET /catalog，返回 `{"items":[{"name":"alpha"}]}`，模型列表路径和字段分别填 `/catalog` 与 `items.*.name`。只需当前问题时可用 `"$prompt"`。模板不执行代码，不支持自定义流式传输、专有签名、任意工具调用或二进制格式。

## 变更与隐私

- 同一地址、代理和协议下，可沿用已保存的密钥。更换目标、代理或请求映射时请重新输入或明确清除。删除默认连接后不会切换到其他收费模型。
- 批量添加会生成独立的模型配置。协议与授权相同的重复模型会跳过。保存后重新启动的窗口加载新配置。已有会话历史可能会作为上下文发送给新选择的模型。
- 本机专用的记忆、桌面感知和素材复核按真实回环端点、直连和能力核验，不能用云端模型冒充。部分快捷模式不开放旧配置的特权审批或自管理操作。高级启动参数保留原有行为。
- 密钥不发送给 AgentFlow 和聊天。Windows 在 `%LOCALAPPDATA%\MiaoAgent\gateway\profiles.dat` 以当前用户 DPAPI 加密保存。其他系统默认使用用户配置目录下的 `MiaoAgent/gateway/profiles.dat`，文件仅所有者可读，内容未加密。同一账号的其他程序可能访问用户配置，勿分发该目录。
- 使用 `Miao-API.cmd list`、`test 别名`、`activate 别名`、`disable` 和 `delete 别名` 管理配置。MCP 服务、Skills 和插件页面在[扩展](EXTENSIONS.md)中管理。

## 独立运行 Go 网关

已设置默认连接时可不启动 App、TUI 或 AgentFlow，直接运行 Go 程序。`MIAO_GATEWAY_TOKEN` 是下游客户端访问本地网关用的独立令牌，至少 24 个字符，不得使用供应商密钥。下例在当前 PowerShell 随机生成一次，账本在本机用户目录中。

```powershell
$env:MIAO_GATEWAY_TOKEN = [guid]::NewGuid().ToString("N")
.\bin\miao-gateway.exe -profiles default -listen 127.0.0.1:8721 -db "$env:LOCALAPPDATA\MiaoAgent\gateway\standalone.db"
```

调用方通过受信方式获得同一令牌，使用 `Authorization: Bearer <本机网关令牌>`。`GET /v1/models` 返回别名和能力，`POST /v1/inference` 用 Miao 的 [SSE 契约](CONTRACTS.md)返回结果。配置面板选择的协议是上游对接方式。下面是独立模式推理请求体。

```json
{
  "request_id": "example_001",
  "project_id": "gateway",
  "role_or_model": "role:main",
  "messages": [{"role":"user","content":"只回复 OK"}],
  "max_output_tokens": 128
}
```

每次请求使用新的 `request_id`。下游也可显式指定 `model:mymodel`。服务启动时读取配置，改动后重启这个独立服务。高级用户可用 `miao-gateway -setup` 通过标准输入提交一个 JSON 对象，例如 `{"action":"list"}`，或用 `-profiles` 指定独立配置文件。不要把真实密钥写入命令行、聊天、脚本或 Git。

## 排查

- 鉴权失败时核对密钥所属服务与模型权限。404 请核对前缀、协议和模型 ID。超时时先检查本机模型是否已加载以及代理是否在监听。
- 只有模型列表失败时可以手填模型。测试要求上游支持流式回答。使用旧版本安装包时需先更新到含有本设置功能的版本。
- 开发环境构建后运行 `python scripts/gateway_profiles_check.py`，仅使用本机合成测试服务，覆盖模型发现、探测、重启切换以及密钥隔离。
