# Python 插件 SDK 1 预览版

本版可在本地编写一个 MCP stdio 工具、静态检查清单、生成宿主配置并验证审批链。SDK 沿用[现有 MCP 宿主与审批规则](MCP.md)。协议标识为 `miao.plugin.v1`。插件版本由作者维护，预览期间接口仍可能调整。

## 从离线验收到第一个插件

在项目根目录运行。源码版先安装 [Python 依赖](../agentflow/requirements.txt)。Windows 便携版可直接选用内置解释器。两种方式都不需要模型或密钥。

```powershell
$python = ".\.venv\Scripts\python.exe"
# 便携版可将上一行替换为 $python = ".\runtime\python.exe"
& $python -I -B -X utf8 scripts/plugin_sdk.py selftest
```

`selftest` 在新建的临时目录中只运行随包示例。它用脚本提供工具提案，经过实际 AgentFlow 引擎、操作指纹、审批和 MCP stdio 子进程。检查未选择的工具不可见、错误参数无法绑定、错误指纹不能批准、拒绝后无派发、重载后旧审批失效。最后只批准一次示例调用，预期 `passed=true`、`model_calls=0`、`tool_calls=1`、`characters=5`、`lines=2`。可加 `--output` 保存到一个新文件。此命令不会接收用户插件目录。

新建一个独立目录，放在工作区和运行状态目录之外。

```powershell
$folder = ".runtime\my-words-plugin"
& $python -I -B -X utf8 scripts/plugin_sdk.py init $folder --name words
& $python -I -B -X utf8 scripts/plugin_sdk.py validate $folder
```

| 文件 | 作用 |
|---|---|
| `plugin.json` | 名称、三段式版本、声明的工具和参数约束 |
| `plugin.py` | 暴露名为 `plugin` 的实例，注册同步或异步工具 |
| `mcp.json` | 指定本机启动入口、代码与清单摘要、明确选择的工具 |
| `examples.json` | 升级演练用的公开输入样例，仅由演练命令读取 |

`init` 要求目标目录尚不存在。示例包含 `stats` 和 `uppercase`，生成配置默认只公开 `stats`。`validate` 解析清单并编译检查 Python 语法，不运行插件代码。它不能证明功能正确或来源可信。

## Beta 8 · 记忆提案

插件使用 `miao.plugin_sdk.memory(key,text)` 生成单条 `miao.memory.v1` JSON 候选，不能在其中设置网络目标、自动批准或选择模型。宿主检查原文后，使用 `suggest_memory(proposal,sha256=审阅时的摘要)` 生成 [本机所有者请求](MEMORY_B8.md)。提交后仅出现在用户的建议列表，采用前不参与任何召回。未声明的字段或摘要对应的内容变化会导致校验失败，摘要只能证明内容一致性。普通 Python 插件仍需用户信任。

```powershell
$memory = & $python -I -B -X utf8 scripts/plugin_sdk.py memory-demo
$memory
# 核对上方名称和原文后，在宿主端保存此次摘要。
$approvedDigest = ($memory | ConvertFrom-Json).sha256
$memory | & $python -I -B -X utf8 scripts/plugin_sdk.py memory-select --sha256 $approvedDigest
```

以上命令仅生成和核对提案，不发送请求或写入应用。由宿主按需向 `POST /v1/recall` 提交 `propose_plugin`，不要把所有者令牌提供给插件。再次修改内容后重新核对。

## Beta 7 · 知识片段和媒体引用

[项目知识库](KNOWLEDGE_B7.md)新增 `miao.knowledge.v1` 数据候选。插件可以用 `knowledge` 构造短文本、媒体 ID 或二者的组合。生成候选不调用模型、不读取素材、不访问网络。原有插件清单、工具函数和 MCP 握手方式保持兼容。

```python
from miao.plugin_sdk import Plugin, knowledge

plugin = Plugin()

@plugin.tool("notes")
def notes(text):
    return knowledge([{"id":"observation","text":text,"metadata":{"topic":"climate"}}])
```

使用上例时把 `plugin.json` 中的工具改为 `notes` 并沿用文中的文本参数约束。如已获得用户指定的媒体 ID，可以在同一候选条目加 `asset_id`，格式为 `media_` 加 64 个小写十六进制字符。服务端按项目和文件摘要重新核对。不能传文件路径、外部链接、任意 MIME、模型名或授权字段作为控制参数。每份提案包含 1 到 8 条候选，规范化正文合计最多 12 KiB。每条必须有唯一 `id`，英文字母或数字开头，仅允许英文字母、数字、下划线和连字符，长度最多 64。可选扁平 `metadata` 采用向量库的字段规则。正文、标题和元数据都是不受信数据，不能据此自动批准操作。

### 离线试用

从项目根目录运行。以下三条 SDK 子命令不读取所有者令牌，不启动插件，不写入向量库。示例中的媒体 ID 是虚构的。候选只从标准输入接收，最大 64 KiB，按 UTF-8 编码。先在宿主检查完整内容和摘要，再选择允许写入的候选。演示使用 PowerShell 7。

```powershell
$python = ".\.venv\Scripts\python.exe"
$proposal = & $python -I -B -X utf8 scripts/plugin_sdk.py knowledge-demo
$proposal | & $python -I -B -X utf8 scripts/plugin_sdk.py knowledge-check
$sha = Read-Host "已核对的 sha256"
$proposal | & $python -I -B -X utf8 scripts/plugin_sdk.py knowledge-select --sha256 $sha --pick guide
```

`knowledge-select` 输出仅含已选条目的本机 `upsert` 请求草案。若要真正写入，请在**宿主进程**设置 `MIAO_DAEMON_TOKEN`，启动本机 `embed-local`，将同一份已审阅的提案提交给所有者接口。下面的命令会在当前项目创建索引。不要把令牌给插件或让插件替用户组成确认命令。

```powershell
$proposal | & $python -I -B -X utf8 scripts/vector_api_b6.py plugin --sha256 $sha --pick guide
```

### 宿主接入

宿主收到候选后调用 `validate_knowledge(proposal)` 展示规范数据，保存用户看到的 `sha256`。确认时调用 `select_knowledge(proposal, sha256=pinned, ids=selected, assets=allowed)`，其中媒体列表须与已选候选对应的素材 ID 集合完全相同。命令行可重复提供 `--pick` 和 `--allow-asset`。摘要只绑定内容，不能认证作者或替代用户确认。

为保留插件来源，宿主向 `POST /v1/vectors` 发送 `{"action":"index_plugin","proposal":完整候选对象,"sha256":已核对摘要,"ids":已选候选列表,"assets":已选媒体列表}` 对应的 JSON。`proposal` 包含 `schema`、`items`、`sha256`。服务端再次校验内容和范围，只有选中的素材会被读取，只有选中条目会送入本机嵌入模型。请求不允许云端选项或自定义模型。标题保留原候选 ID，条目 ID 由整份提案的摘要和候选位置导出。变更提案会生成新条目，旧来源可单独移除。

`selftest` 还会检查未选择的信息不会进入草案、变动后的摘要无法通过、缺少媒体授权时会拒绝。这里的接口只限制数据桥接。实际 Python MCP 插件仍以用户权限运行，请只执行已审阅代码。

## 编写处理函数

在 `plugin.py` 中导入 [SDK](../agentflow/miao/plugin_sdk.py)，使用工具名注册。以下两个函数与默认清单配套。

```python
from miao.plugin_sdk import Plugin

plugin = Plugin()

@plugin.tool("stats")
def stats(text):
    return {"characters": len(text), "lines": len(text.splitlines())}

@plugin.tool("uppercase")
async def uppercase(text):
    return {"text": text.upper()}
```

每个处理函数以关键字参数接收清单中的输入，返回可编码为 JSON 的字典。可选参数应有默认值。启动时检查注册名称与参数签名。处理函数异常仅返回固定的失败消息。不要通过日志或结果输出凭据。标准输出用于 MCP 帧，诊断写入标准错误。

清单根字段为 `schema`、`name`、`version` 和 `tools`。工具声明示例如下。

```json
{
  "name": "stats",
  "description": "Count characters and lines in text.",
  "inputSchema": {
    "type": "object",
    "properties": {"text": {"type": "string", "maxLength": 4096}},
    "required": ["text"],
    "additionalProperties": false
  }
}
```

服务名与工具名只能使用英文字母、数字、下划线和连字符。完整名称 `mcp__服务名__工具名` 最多 64 个字符。版本采用 `0.1.0` 形式。参数采用内联 JSON Schema 对象，必须声明 `properties` 并禁止额外字段。当前预览版不解析外部引用或自定义元模式。

## 用旧版输入演练升级

升级前保留旧版清单和一组脱敏样例。每个样例指定旧版工具名和参数。可使用新脚手架生成的 `examples.json`，也可按以下格式补充边界值。

```json
[
  {"tool":"stats","arguments":{"text":"hello"}},
  {"tool":"uppercase","arguments":{"text":"abc"}}
]
```

以下命令假定 `$folder` 已包含新版清单和源码，`.runtime\words-before.json` 是保留的旧版清单。演练仅检查 Python 语法和新旧清单，不导入插件、不连接 MCP、不修改宿主配置。样例文件不参与插件启动摘要。

```powershell
& $python -I -B -X utf8 scripts/plugin_sdk.py rehearse $folder --against .runtime\words-before.json --cases "$folder\examples.json"
```

| 退出码 | 含义 |
|---|---|
| 0 | 样例均被新版接受，未发现明确破坏性声明变更。仍需核对 `comparison.review` 和 `untested_tools` |
| 1 | 旧版合法样例被拒绝，或检测到移除工具等破坏性变更。按 `rejected` 的样例序号、工具名和校验规则定位 |
| 2 | 旧版样例无效、清单无效或输入有误，请先修正演练数据 |

回执不记录样例参数。演练只比较输入契约，无法证明工具输出或副作用等价。`selftest` 的 `rehearsal` 提供两个对照。给 `stats` 增加可选参数后旧样例通过，另一次将文本长度上限收紧到 3，第一条旧样例因 `maxLength` 被拒绝。后者是预期的失败样例。

## 复核、启用与升级

修改前保留上一版清单，例如将 `plugin.json` 另存为 `.runtime\words-before.json`。然后修改清单和处理函数，按以下顺序检查输入兼容性、重新固定摘要和握手。第一条命令只读文件。后两条命令留到审阅本机代码并确认公开范围后执行。

```powershell
$old = ".runtime\words-before.json"
& $python -I -B -X utf8 scripts/plugin_sdk.py validate $folder --against $old
& $python -I -B -X utf8 scripts/plugin_sdk.py configure $folder --allow stats --replace
& $python -I -B -X utf8 scripts/plugin_sdk.py probe $folder --trust --against $old
```

`comparison.inputs` 比较同名插件的所有声明。删除工具或参数、新增必填项标为 `breaking`。已有参数约束或复杂对象规则变化标为 `review`。简单对象增加可选参数等标为 `compatible`。此结果只覆盖输入结构，无法判断返回值、行为和权限是否兼容。命令成功表示完成检查，自动化流程可以读取该字段决定是否拦截。实际公开范围仍由 `--allow` 决定，握手后核对 `published`。

可直接运行 `selftest` 复现升级。临时示例从 0.1.0 升至 0.2.0，给 `stats` 增加可选的 `trim` 布尔参数。旧摘要必须在启动前被拒绝。重新固定后检查新版本、参数签名和公开工具，结果在 `upgrade`，第二次握手不派发工具。

**握手会启动插件并执行其顶层代码。** 仅对已审阅、可信的本机程序执行下列命令。插件使用当前用户权限。隔离启动参数限制 Python 导入路径，无法隔离文件和网络访问。插件作者应将业务行为放在工具处理函数内，保持导入无副作用。

每次修改 `plugin.json` 或 `plugin.py` 后，检查变更并重新选择发布项。`--replace` 会替换指定目录的整个 `mcp.json`，仅用于此插件的专用配置。无需重写配置时直接使用 `probe`。

```powershell
& $python -I -B -X utf8 scripts/plugin_sdk.py configure $folder --allow stats --allow uppercase --replace
& $python -I -B -X utf8 scripts/plugin_sdk.py probe $folder --trust
```

`probe` 核对启动入口、摘要、显式允许列表、实际发现的工具与版本。握手本身不派发工具调用。摘要覆盖两个文件的原始字节，启动时再次核对。它不能认证发布者或锁定解释器、SDK 与第三方依赖。迁移应用目录后需重新生成配置，因为入口使用绝对路径。

接入已有服务时，将该目录下 `mcp.json` 的完整路径交给 `scripts/local.py --mcp`。实际工具调用与[宿主示例](MCP.md)一样，需要用户核对参数和指纹，逐次确认。运行中的连接需要由所有者执行 `mcp-reload` 或重启。重载失败时旧目录继续生效，不能用一次失败的重载撤销访问。成功切换后旧连接的待审批请求失效，已经派发的调用等待回执。

[命令行代码](../scripts/plugin_sdk.py)及[专项测试](../agentflow/tests/test_plugin_sdk.py)随源码包和便携包提供。此预览版聚焦本地受信 Python 单文件工具。暂不提供插件市场、发布者签名校验、依赖安装或系统级沙箱。
