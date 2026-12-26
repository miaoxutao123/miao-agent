# Beta 4 受监督的公开资料研究

使用可信安装目录里的 [research_b4.py](../scripts/research_b4.py) 单独运行。它通过 [AnySearch 官方 MCP](https://www.anysearch.com/docs/mcp-install) 查询公开资料，在本地核对页面原文。脚本不调用模型，不读取工作区、对话或历史授权。[常规搜索](ANYSEARCH.md) 保持逐次手动审批。普通 MCP 入口拒绝加载 [研究配置](../agentflow/mcp.research.json)。

## 先预览，再授权

从安装目录打开 PowerShell。下面是公开的合成样本。第一条命令只预览查询、网址和开销，不联网，不读取搜索凭据。

```powershell
$plan = @(
  '--query', 'Python pathlib',
  '--domain', 'docs.python.org', '--domain', 'realpython.com',
  '--extract', 'https://docs.python.org/3/library/pathlib.html',
  '--extract', 'https://realpython.com/python-pathlib/',
  '--check', 'Path.cwd', '--budget', '4'
)
.\.venv\Scripts\python.exe scripts/research_b4.py @plan
```

确认每一条明文都能公开后，按需要选一种方式。运行任一命令都会消耗服务配额，重复执行会重新计费。输出文件必须是新路径。省略 `--output` 时回执写入标准输出。

```powershell
# 只自动检索两个站点。两个页面保持 withheld。
.\.venv\Scripts\python.exe scripts/research_b4.py @plan --approve-search --output .runtime/search-only.json

# 同时授权提取计划中的两个确切网址，并在原文中核对 Path.cwd。
.\.venv\Scripts\python.exe scripts/research_b4.py @plan --approve-search --approve-extract --output .runtime/research-b4.json
```

默认沿用 [搜索密钥配置](ANYSEARCH.md)，认证失败时不会切换到匿名模式。加 `--public` 可明确选择匿名连接。宿主只将凭据发往 `https://api.anysearch.com/mcp`，不把凭据写进计划、环境变量或回执。独立变量工具可在获批后使用 `await miao.anysearch.call_search(key, query, max_results)`，只绑定这次连接，结果数限 1–10。

## 授权和预算

- 对每个 `--query` 和每个 `--domain` 的组合构造一条 `site:主机名 公开检索词`，每条请求最多三项结果。一个组合用 `search`，两个到五个组合用 `batch_search`。站点限定是给搜索引擎的提示，回执只收录符合指定主机名及网址格式的候选链接。
- `--approve-extract` 仅随 `--approve-search` 使用，且必须有明确的 `--extract`。最多五个网址，只接受精确主机名的简单 HTTPS 路径。拒绝端口、用户信息、查询参数、片段和相对路径段。只向 AnySearch 提交这些网址，无需它们出现在搜索结果中。返回的网址必须与提交值完全一致。网页文字、外链或工具响应都不能新增请求。
- 每个查询组合和每个提取网址各占一个本地预算单位。完整计划含未批准的页面也必须在 `--budget` 内，最多 10 单位。握手与工具发现不计入此数。每次派发前扣减，遇到调用错误或超时就停止，不自动重试或返还。预算仅适用于本次进程，实际计费和账户余额以服务商为准。
- 仅输入自己核过的公开词、公开主机和公开网址。格式和常见敏感字段过滤无法识别所有内部名称、客户资料或密钥。命令行参数可能留在本机历史中。请勿把网页内容、模型文本或工作区文件直接当作命令参数。

## 阅读结果

回执 `calls` 列出请求、预算和状态。`unknown` 表示请求可能已发出，重试前先核对远端记录。`stopped` 表示遇错停止，已获得的页面仍可核对。`no_matching_links` 表示没有通过筛选的搜索链接。脚本在这两种情形下返回非零退出码。

`pages` 保留原文规范空白后的 SHA-256、前 4096 个字符、标题、网址及匹配处摘录。所有内容均为不可信资料。`--check` 只在本地对提取的正文作忽略大小写的字面匹配，省略时使用第一个查询词。网页链接和搜索摘要不能单独作为匹配证据。

`comparison.status` 为 `multiple_text_matches` 时，至少两个不同站点的不同正文出现了这段文字。其余情况均为 `insufficient_evidence`。按主机名最后两段合并来源会保守地合并部分多级公共后缀下的站点。请对照摘录和原文复核语境、日期、否定表述和转载关系。重复出现某个词不能证明观点成立或来源独立。

## 离线复测

```powershell
Push-Location agentflow
..\.venv\Scripts\python.exe -m unittest discover -s tests -p test_research_b4.py -v
..\.venv\Scripts\python.exe -m unittest discover -s tests -p test_anysearch.py -v
Pop-Location
```

测试使用内存 HTTP 传输、合成凭据和真实 MCP SDK，覆盖预览、分离授权、预算、超时、越界网址、凭据回显、重复来源及手动审批回归。实机联测需要单独执行上面的授权命令。
