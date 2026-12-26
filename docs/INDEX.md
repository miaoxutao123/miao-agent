# 项目代码索引

索引帮助定位定义、引用、调用关系和文件依赖。每个工作树维护独立的内存索引，主目录和隔离副本即使路径相同也各自取证。解析源码时不导入项目模块、不运行构建脚本，也无需请求模型。索引片段供定位使用，编辑前仍需读取原文件并核对版本。

## 复核时的内置方法参考

Python 源码中，若函数参数直接标注为 `str`、`bytes`、`list`、`tuple`、`dict`、`set`、`frozenset`、`int` 或 `float`，索引记录其调用的公开内置方法。只从本机解释器固定类型表查找文档。参数在函数内重新赋值后停止使用该提示。不加载待审模块，不执行项目表达式。Reviewer 从修改文件得到最多 8 条、每条最多 300 字符的 `python_builtin_docs`，用于核对方法语义。参数注解可能因别名、遮蔽或动态类型而与运行时不同，该提示不能代替测试。

## 从外部方法名定位到调用处

若用户只提到一个库方法，项目中往往没有这个方法的定义。检索仍先匹配符号与文件。无命中时按索引中记录的调用名找所属函数，按命中的不同调用名数量排序，返回以首次匹配行为中心的前后文。`line` 仍为所属符号定义位置，`match_line` 是调用位置。调用点属于检索线索，方法同名不代表类型已解析。该索引随文件增量刷新，忽略规则保持一致。

## 查询

通过 AgentFlow 使用同一 owner 令牌。路径都是相对当前工作树的路径，行号从 1 开始。查询参数按 UTF-8 编码。

| 请求 | 用途 |
|---|---|
| `GET /v1/project/index` | 增量刷新，返回文件数、符号数、增改量、删除量及跳过的入口数 |
| `GET /v1/project/symbols?q=price` | 按符号精确匹配，区分大小写。多个定义时 `ambiguous=true` |
| `GET /v1/project/symbols?q=Shop.total&path=src/shop/api.py` | 用类名、方法名和路径限定范围。Rust 的 `Type::method` 也可写成 `Type.method` |
| `GET /v1/project/symbols?q=price&run_id=RID` | 在对应的隔离工作树查询。刷新也可传 `run_id` |
| `GET /v1/project/lsp?path=src/shop/api.py&line=3&column=5` | 在具体位置查询定义、引用、类型与文件诊断。详见[语言服务](LSP.md) |

`definitions`、`callers`、`callees` 各项提供 `name`、`qualified`、`kind`、`path`、`line`、`end_line` 与起始源码片段。引用列表 `references` 按位置排列，包含调用所在的 `caller` 和 `kind`，区分 `import`、`reference` 与 `call`。`imports` 为依赖文件，`imported_by` 为反向依赖。默认每组返回 12 项，`truncated` 表示至少一组有省略。

### 影响范围

`impact` 从命中的定义出发，沿调用边向上广度优先搜索三层。每个上游符号仅保留一条最短路径，循环不会导致重复。每项的 `depth` 为跳数，`line` 指调用方定义，`call_line` 指该调用方第一次调用链中前一项的位置。`chain` 含起始定义到该调用方的路径和限定名称。`is_test` 根据测试目录、文件名、函数名及 Rust 测试属性推断，便于选取回归用例。是否实际执行仍以测试回执为准。符号重名时先限定文件和类，以免混合不同入口。

本仓库有一条可复现的跨文件调用链。在 `agentflow` 下运行以下代码，`test_isolated_flow.py` 中的 `import test_coding as base` 会将 `base.edits(...)` 关联到 `test_coding.py` 里的定义。检索结果包括 `edits ← IsolatedTests.run_edit ← IsolatedTests.test_missing_git_never_falls_back_to_source`。

```python
from miao.project_index import ProjectIndex

result = ProjectIndex("..").lookup("edits", "agentflow/tests/test_coding.py", limit=50)
for row in result["impact"]:
    if row["is_test"] and row["depth"] > 1:
        print(row["path"], row["call_line"], [s["qualified"] for s in row["chain"]])
```

在 `agentflow` 目录可直接使用 Python 组件。例如当前包的 `Engine._loop` 被 `Engine.advance` 调用。传空符号和具体路径可列出文件内的定义。

```python
from pathlib import Path
from miao.project_index import ProjectIndex

idx = ProjectIndex(Path("miao"))
print(idx.lookup("Engine._loop", path="engine.py")["callers"])
print(idx.lookup("", path="coding.py")["imports"])
print(idx.context("检查 Engine._loop 调用的 prepare", limit=4)["items"])
```

`GET /v1/project/context?q=TASK` 使用相同的上下文查询。`related_tests(paths)` 从直接引用和调用方出发，按距离查找相关测试，遇到循环按符号去重。复核最多提供四段关联测试源码。这里可以穿过三层以上的封装，界面的 `impact` 仍只展示三跳。直接引用顶层常量的用例也能被定位。定向回归和回写条件见[分步验收](MILESTONES.md)。

`context` 按任务中出现的限定名称、符号、路径和相邻调用排序，默认给出 6 个片段，每段最多 12 行、540 字符。没有命中时返回空数组。它采用词法匹配，不调用向量模型。模型使用这些片段时应将注释、字符串和其他仓库内容视为数据。

## 范围与限制

- Python 使用标准库 AST，识别类、函数、方法、顶层变量、相对导入和别名。TypeScript、TSX、JavaScript、Go、Rust 使用随依赖安装的 Tree-sitter 本地语法库。支持常见 ES 导入、字面量 require、Go 包导入、Rust 模块及 use 别名等写法。
- Python 支持导入自 `importlib` 的 `import_module('pkg.name').method()` 及常见别名，只解析常量模块名。运行时拼接、动态分派、复杂重导出、包映射、宏和条件编译仍可能漏报。名称无法唯一定位时不会强行关联。不要据此断言函数一定未被使用。
- 处理 UTF-8 且不超过 512 KiB 的源码，支持中文目录、文件名和符号，例如 `中文/计价.py#总价`。跳过隐藏入口、链接、Windows 重解析点、多硬链接、常见依赖和构建目录、压缩脚本、二进制和语法无效的 Python 文件。
- 遇到内部包含 `.git` 目录或指向外部的 `.git` 文件时，跳过整个嵌套仓库。读取根目录内普通的 `.git/info/exclude`，并按层级应用 `.gitignore` 与 `.ignore`，支持否定规则。索引独立于 Git 暂存状态，不读取用户全局忽略配置。
- 复用隔离工作树的私有路径和依赖目录名单，额外排除 `private/`、`credentials.py`、`secrets.local.ts`、`local_credentials.py` 等明显含凭据的文件与路径。名称匹配无法识别普通源码里硬编码的秘密。对不希望出现在模型上下文中的文件，请在项目根目录的 `.ignore` 中明确列出。索引过滤仅影响检索，其他工具仍遵循各自的访问范围。
- 每次查询按路径、文件身份、纳秒修改时间和大小核对缓存。只重解析新增和发生变化的文件。增加、删除文件或定义、引用、导入等发生变化时重连关系。只改常量或注释且关系和位置不变时，复用已有连接。若外部程序原地改写并保留时间和大小，需重建实例。
- 静态索引只驻留内存。`documents(paths)` 一次扫描生成所需语言族的只读快照，供语言服务按需同步到临时目录。通过路径和大小筛选的语法错误文件可参与语言诊断，不纳入静态定义和调用图。
- `documents(paths, manifests=...)` 同步提供工作树根目录中通过文件筛选的 `go.mod`、`pyrightconfig.json`、`pyproject.toml`、`tsconfig.json`、`tsconfig.base.json`、`jsconfig.json`。这些文件不计入符号图，也不作为自动任务片段。语言服务从中提取本地模块名和路径映射，多包根目录与外部类型声明的适用范围见[工程配置](LSP.md)。
- `refresh()` 及查询中的 `stats` 返回 `files`、`symbols`、`changed`、`removed`、`skipped`。跳过的目录只算一个入口。实例用同一把锁串行刷新和查询，异步调用可交给 `asyncio.to_thread`。

在 `agentflow` 下执行 `..\.venv\Scripts\python.exe -m unittest discover -s tests -p test_project_index.py -v`。根目录运行 `python scripts/index_scale_check.py` 可在 1,008 个临时 Python 文件和 200 条调用链上复测静态召回与真实 Pyright，含冷启动、热查、单文件变更、同名区分和诊断恢复。单元测试包含多语言导入和别名、跨文件同名消歧、增删与忽略规则、硬链接、并发和工作树分离。
