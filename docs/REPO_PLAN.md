# 仓库拆解与任务图

在评估移植、重构或陌生代码时，先从工作树生成一份本地只读计划，再按依赖选择需要送给模型的源文件。规划器不调用模型、不运行仓库代码或构建命令，也不创建任务和授权。

## 获取计划

在 AgentFlow 的已认证客户端调用 `GET /v1/project/plan`。默认分析当前项目，`GET /v1/project/plan?run_id=<id>` 分析指定运行的隔离工作树。使用错误的凭据返回 401，找不到指定工作树时返回 409。计划读取不改变运行状态，未决审批继续有效。

从 `miao-agent` 根目录也可直接生成报告。将第一条命令的目录换成目标源码目录，使用已安装 AgentFlow 依赖的 Python 环境。

```powershell
$source = '..\cmark-go\upstream\cmark-gfm-0.29.0.gfm.14'
.\.venv\Scripts\python.exe -X utf8 scripts\repo_plan_check.py $source --output ..\cmark-go\reports\plan.json
```

省略 `--output` 只打印统计。脚本重新计算源文件摘要，核对覆盖范围、任务依赖、批次顺序，并用编排器校验每批草案。命令行校验要求至少有一个可分析文件，不能使用 `python -O`。Python 内可直接调用 `miao.repo_plan.plan(root: Path)`，空工作树会返回空计划。

## 读懂计划

响应格式为 `miao.repo-plan.v1`。`snapshot` 由覆盖文件的相对路径和 SHA-256 以及参与分析的 Makefile 文本生成。源文件或生成规则变化后应重新规划，任务编号只在同一快照内比较。报告包含文件名、符号和引用，交给外部模型前需按项目的数据共享范围筛选。

| 字段 | 用途 |
| --- | --- |
| `summary` | 先看 `files`、`covered`、`omitted`、`unresolved` 和 `cycles`，再按语言和关系类型分配分析工作。 |
| `files` | 相对路径、源文件摘要、行数、字节数、语言和符号行号。`large` 标出至少 1,000 行或 64 KiB 的文件。`generated` 表示文件头有生成标记或命中 Make 目标，`rule` 给出匹配的规则位置。 |
| `edges` | `from` 依赖 `to`，`kind` 为 `include`、`call`、`macro`、`callback`、`import` 或 `generate`。`path` 与 `line` 指向证据，行号从 1 起。生成边指向 Makefile 的规则行，导入边可能只有文件级证据。 |
| `unresolved` | 定位不到的本地双引号头文件，以及存在多个候选实现的 C 系列调用。先查构建时生成的头文件和同名实现。 |
| `omitted` | 已进入分析阶段但读取、解码或解析失败的路径与错误类型。 |
| `tasks` | 每个文件归入一个任务，双向或多向可达的文件合并为强连通分量并标记 `cyclic`。`depends_on` 保留所有直接前置任务。 |
| `batches` | 按拓扑顺序分批，每批至多六项。`members` 为任务编号，`requires` 是该批所需的跨批前置任务，`external` 按当前任务列出跨批依赖。 |

执行前逐项核对 `requires` 对应的前序产物和测试结果，结合当前源码检查接口、输入范围与验收条件。`draft` 只有批内的 `depends_on`，并设有 `deferred: true`。直接取出草案会丢失跨批条件，消费方必须同时读取 `external`，并通过正常审批流程启动。整张图只有一个任务时 `draft` 为 `null`。大文件和较大的强连通组可先分片研读，再按接口划分实现工作。

## 供小模型逐片研读

当一个任务含有互相调用的多个大文件时，按 `tasks[].slices` 读源码。分片是只读的源码定位信息，保留在原任务内。分片不新增任务、审批、模型请求或并行写入权限，也不进入 `draft`。`summary.slices` 是分片总数，`summary.slice_limit` 为 12,288 字节，`summary.max_slice_bytes` 为实测最大值。字节上限并不保证满足任一模型的 token 预算，送入模型前还需预留系统提示、摘要与回复的空间。

| 字段 | 含义 |
| --- | --- |
| `path` | 工作树相对路径，关联 `files` 中的整文件摘要、语言与符号表。 |
| `offset`、`bytes` | 在原文件中的零基字节偏移与字节数，读取区间为 `[offset, offset + bytes)`。 |
| `start_line`、`end_line` | 从 1 开始的首尾行号，含两端。超长行的相邻分片可指向同一行，精确范围以字节偏移为准。 |
| `sha256` | 分片原始字节的 SHA-256。先用二进制模式读取指定区间，核对长度和摘要后再解码。若不一致，按当前工作树重新规划。 |

规划器按路径与文件内偏移排列分片，优先在后半段的符号定义起始行切分，其次选择完整行边界。特别长的单行会按 UTF-8 字符边界拆开。原始 BOM 与换行字节计入校验，CRLF 不拆开。空文件保留一个零字节记录，行号记作 1。单个文件的分片首尾相接，拼回后与原文件逐字节一致。

建议每次只读一片，提取导出符号、输入与输出、依赖、可验证行为和未解决问题，附上 `path`、行号与摘要。以同一文件为单位汇总，随后在强连通分量内交叉核对相互调用的约束，最后把接口约定与验收项交给下游任务。若一个函数跨片，保留上一片的函数名和未完条件供下一片衔接。

## 递归拆解与恢复

命令行可生成 `miao.recursive-plan.v1`。以下命令在 `miao-agent` 根目录运行。`--resume` 接受完整的递归报告或其中的 `checkpoint` 对象，`--feedback` 接受执行器保存的结果数组。首次运行可只执行第一、二条命令。

```powershell
$source = '..\go-front-py\build\source'
.\.venv\Scripts\python.exe -X utf8 scripts\repo_plan_check.py $source --recursive --budget 4096 --output tree.json
.\.venv\Scripts\python.exe -X utf8 scripts\repo_plan_check.py $source --resume tree.json --feedback feedback.json --output next.json
```

规划器先按目录归类，再按强连通分量保留原任务。`subsystems[].tasks` 引用原任务 ID，跨目录循环组归入共同父目录，`requires` 列出外部任务。目录之间可能互相引用，应以 `tasks[].depends_on` 驱动调度。每个任务的 `sources[].groups` 对应一个文件的静态分片，保留符号、行范围、摘要及 `root` 节点 ID。

沿 `root` 查 `splits` 或 `leaves`。超过字节预算时，在中间区域优先选符号起始行，其次选行边界，最后用完整 UTF-8 字符边界二分。`splits[].reason` 区分初始的 `budget` 与失败后追加的 `feedback`，`children` 给出左右子片。`leaves[].depth` 从静态分片根的 0 开始计数，`retry_depth` 只统计失败后的拆分层数。叶的 `depends_on` 指向上游任务，所有前置任务的有效叶都完成后才进入 `ready`。

| 选项 | 默认 | 可选范围 | 作用 |
| --- | ---: | ---: | --- |
| `budget` | 4096 | 256 至 12288 | 单叶源码字节数，不含模型消息和结果。 |
| `max_depth` | 3 | 0 至 6 | 单条分支允许的失败拆分深度。 |
| `max_splits` | 256 | 0 至 4096 | 整张图允许的失败拆分总次数，不包含初始预算切分。 |

成功反馈使用 `{"id":"实际叶ID","status":"ok","result":"证据摘要"}`。失败时使用 `status: "failed"`，可将实际诊断放入 `result`。只有就绪叶能提交结果。单次失败仅替换该片段，并将诊断传给两个子片。每个子片至少 64 字节，无法有效切分或达到策略上限后，原叶保留为 `failed`，`stop` 指出原因。独立任务可以继续，下游仍为 `blocked`。检查 `summary.failed`、`summary.blocked` 和 `summary.completed`，仅凭 `ready` 为空无法判断成功。

本地执行器示例只验证读取证据。真实编码任务要在对应的验收命令和审查通过后再提交成功。模型、工具和执行审批均由调用方管理。`read_leaf` 仅用于可信本地计划中的叶，不将任意请求中的路径交给它。

```python
from hashlib import sha256
from pathlib import Path
from miao import recursive_plan, repo_plan

root = Path("../go-front-py/build/source")
static = repo_plan.plan(root)
tree = recursive_plan.plan(root, {"budget": 4096}, report=static)
feedback = []
for leaf in tree["leaves"]:
    if leaf["status"] != "ready":
        continue
    data = recursive_plan.read_leaf(root, leaf).encode("utf8")
    feedback.append({"id": leaf["id"], "status": "ok", "result": sha256(data).hexdigest()})
tree = recursive_plan.plan(root, {"checkpoint": tree["checkpoint"], "feedback": feedback}, report=static)
```

持久化每轮返回的 `checkpoint`，它保存快照、策略和已接受的结果，不保存文件正文。恢复时重放事件，`summary.reused` 统计从断点复用的成功叶。同一事件重发不会重复计数，冲突反馈、变更的策略、失效快照和错误的分片会被拒绝。传入本地可信的 `report` 可省去重新解析，每轮仍核对当前文件清单、内容和生成规则。没有静态报告时自动重新分析。源码变更后重新规划，新快照不会继承旧成功结果。断点记录由调用方提供，不证明审批或执行权限。

在本机 Go 工具链的 `go` 与 `cmd/go` 源码样本上，去除 `testdata` 后共 493 个文件、169,303 行。静态图包含 402 项任务、16 个循环组。以 4,096 字节预算和 `max_splits=2048` 生成 1,886 个初始叶。固定 3,072 字节缓冲区在 540 次读取时容量不足，拆分后共完成 2,426 个叶。首轮断点由新进程恢复，复用了 167 个成功叶。67 轮依赖调度后，全部文件重组所得 5,100,370 字节与原文件一致。此处验证了读取、前置条件、故障恢复与完整性，模型输出和代码行为需另行验收。

## 覆盖边界

仅仓库规划器允许受限扫描 Go 标准库的 `go/build`、`go/build/constraint` 与 `go/token`。要求识别相邻的 `ast`、`scanner` 源文件和包声明，仅接受匹配包名的 Go 文件及对应测试。普通项目的同名私有目录与构建输出仍被过滤。Go 的导入目标排除外部包的 `*_test.go` 文件，避免引入测试对产品代码的反向依赖。

扫描沿用项目索引的忽略、敏感文件名和文件大小规则，跳过隐藏项、依赖与构建目录、链接、嵌套仓库、受忽略规则排除的路径及超过 512 KiB 的文件。`summary.skipped_entries` 按扫描器跳过的条目计数，整个目录可能只记一次。未支持的文件类型不计入源文件覆盖率。Makefile 仅提供生成证据。

C/C++ 采用词法扫描，按相对路径、仓库路径或唯一后缀匹配头文件，并关联同名 `.h.in` 模板。跨文件调用仅链接可唯一确定且未标为 `static` 的实现，记录同一调用名在文件中的第一处行号。直接引用的头文件或本文件中，若函数式宏只有一个可见定义，扫描器对该宏实际调用的函数和传递的函数地址标记 `macro`，对显式取址、带类型转换的回调候选标记 `callback`。这两类边表示引用，不保证运行时调用。扫描不求值预处理条件，不展开嵌套宏，不模拟编译器搜索路径、间接函数分派或 C++ 重载。Make 只解析简单变量和显式目标。Python、JavaScript、TypeScript、Go 与 Rust 复用项目索引的符号和引用解析。静态证据可能漏掉运行时依赖或引入误报，行为验收需要另跑构建和测试。

## 实例与回归

在 `cmark-gfm-0.29.0.gfm.14` 的未构建源码树上，计划覆盖 90 个已分析文件，共 38,692 行，包含 7 个大文件和 4 个生成文件。734 条关系由 225 条包含、460 条调用、37 条宏引用、2 条显式回调、7 条导入与 3 条生成边构成。89 项任务共 15 批，包含 157 个只读分片，最大 12,286 字节。此处的覆盖率分母只含已分析的源文件。

- `src/inlines.c` 调用 `cmark_reference_create`，`src/references.c` 反向依赖 `cmark_clean_url` 和 `cmark_clean_title`。两者归入同一任务，避免制造互相等待的前置条件。
- 三处未解引用都指向 `cmark-gfm_export.h`。`src/CMakeLists.txt` 的 `generate_export_header` 在构建时生成该文件。报告保留三条原始证据，便于移植时确认导出接口。
- 本次没有源文件读取或解析失败。扫描阶段另有 4 个被排除的条目。

专项测试覆盖循环依赖、长链、重复符号、生成规则、跨批依赖、路径排除、只读 HTTP 访问和工作树隔离。分片回归还检查符号边界、带 BOM 的 UTF-8 长行、CRLF、空文件和 136 个文件互相调用的强连通组。

```powershell
$env:PYTHONPATH = (Resolve-Path agentflow).Path
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s agentflow/tests -p "test_repo_plan*.py" -v
```
