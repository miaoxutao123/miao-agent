# AnySearch 联网检索

本版接入 [AnySearch 官方 MCP 服务](https://www.anysearch.com/docs/mcp-install)。搜索是可选功能。原来的启动入口不会默认连接外部搜索服务。

## 启动

Windows 用户在应用目录内双击 `Miao-Search-Key.cmd`，按提示输入密钥，输入时不显示字符。再双击 `Miao-Search.cmd`。也可以在命令行指定工作区或同时启动 TUI。

```powershell
.\Miao-Search.cmd --workspace E:\Projects\Example
.\Miao-Both.cmd --anysearch
.\Miao-TUI.cmd --anysearch
```

第一次配置之后，当前 Windows 账户可在本机同一安装目录复用密钥。轮换时先停掉旧服务，在 AnySearch 控制台撤销旧密钥，然后再次运行配置入口，重启服务。已有命令行环境变量优先于加密文件，若要使用新文件，请移除过期的环境变量。

若需匿名模式，显式选用 [公开配置](../agentflow/mcp.anysearch-public.json)。该配置不注入认证头，已有密钥也不会用于这条连接。

```powershell
.\Miao.cmd --mcp agentflow/mcp.anysearch-public.json
```

可以在普通会话或手动编码中试用下面的任务。

> 请用 AnySearch 搜索 Python pathlib 官方文档，最多两条，列出来源链接。

确认卡片中的目标站、查询原文、结果数量，再点“允许一次”。拒绝请求时不会派发搜索。查询是发送给外部网站的明文业务内容，请先去掉私有仓库名、路径、参数、客户资料和密钥。

## 调用边界

- 启动和重载时会通过 HTTPS 访问 `https://api.anysearch.com/mcp` 握手并列出工具。搜索本身另行审批。若不能访问服务，仍可用常规入口启动离线工作区。
- [认证配置](../agentflow/mcp.anysearch.json)使用 `mcpServers`、`type=http`、`Authorization: Bearer ${ANYSEARCH_API_KEY}` 和 `X-Anysearch-Client: mcp/1.0.0`。不用把密钥写入 JSON。不支持任意头展开或重定向。远程只开放 `search` 的 `query` 和可选的 `max_results`（1 到 10）。批量查询、抓取页面、反馈等均未开放。
- 启动器按顺序检查进程变量 `ANYSEARCH_API_KEY`、Windows 当前账户在 `.runtime/anysearch.dpapi` 保存的加密文件、应用根目录的 `.env`。不读取目标工作区的 dotenv。程序只把此凭据交给 MCP 宿主。自定义网关配置不能把同名变量指定为模型密钥。Windows DPAPI 不防范能以同一用户身份运行的本机程序。
- 未配置密钥的认证连接会终止，不自动回退到匿名模式。更新凭据后重启服务。重载 MCP 配置只更换服务连接，旧审批失效。不得自动重放超时或结果未知的搜索。
- 普通会话、手动编码以及手动隔离流程中的检索步骤可使用搜索。规划、复核、只允许编辑的步骤、受监督自动编辑与并行编码不开放这一远程工具。工具结果属于外部资料，不能继承任何授权。只有明确选择本地模型时，处理搜索结果的推理才在本地完成。
- 截至 2026-12-25，[官方用量说明](https://www.anysearch.com/docs/usage-and-rate-limits)列明匿名按 IP 每天 20 次，普通免费账户每天 1,000 次，已验证学生或开发者每天 2,000 次。同一账户的多个 Key 共享额度。实际套餐和可用次数以控制台为准，本机未读取账户余额，也没有强制每日封顶。

## 联调

`scripts/anysearch_check.py --output .runtime/new-search.json` 在空临时工作区发起固定的公开问题。可加 `--code` 检查手动编码模式。该脚本使用本机 Strata Qwen4，逐字核对工具名、查询、数量、目标地址及审批，最多授权一次并记录链接和回执摘要。授权模式会使用真实配额。`--public` 使用匿名连接。

离线测试 `test_anysearch.py` 用内存传输测试真实 MCP 协议，覆盖发现、凭据隔离、版本回显、参数、旧票失效和按轮工具范围。不会请求外部网站。
