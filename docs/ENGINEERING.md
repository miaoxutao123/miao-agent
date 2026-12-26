# v0.18.0 自主工程

在一个可信的 Git 项目中，要把 `quote(price, *, rebate)` 改成 `quote(price, *, discount)`，还得同步两个调用方。开启「自主工程」后，AgentFlow 把这些修改放在同一份隔离副本中联合验收。漏改调用方时，模型可以根据文件和行号继续修复。全量检查和独立复核都通过后，所有者才能申请回写。

## 从工作区发起

- App 进入隔离编码，选择测试预设，开启「自主工程」。运行后展开同名面板查看证据。
- TUI 用 F6 进入隔离编码，F1 打开工作区，Alt+E 为下一轮开启自主工程。需要智能监督时用 Alt+S 指定文件，F7 处理待审操作。
- 工程检查和审批方式分别选择。默认手动审批。受监督 Auto 仅可代批单文件小改。智能监督额外由本机模型判断，指定清单后可在清单内代批小批量替换。代批范围、版本校验和期限见[工作区与审批](WORKSPACE.md)。测试会执行项目代码，隔离工作树不能限制进程访问系统资源。

## 请求与事件

向 AgentFlow 发送 `POST /v1/sessions/refactor/messages`，使用当前工作区所有者的 Bearer 令牌。以下示例针对验收脚本的合成仓库。

```json
{
  "message_id": "quote-change-1",
  "mode": "isolated",
  "engineering": true,
  "text": "将 pricing.py 中 quote 的关键字参数 rebate 改为 discount，同步 invoice.py 和 preview.py，保持价格减折扣的行为，不改测试。",
  "role_or_model": "model:qwen4",
  "test_profile": "python_unittest",
  "max_reworks": 1,
  "approval_mode": "smart",
  "approval_paths": ["pricing.py", "invoice.py", "preview.py"]
}
```

`engineering` 默认关闭，只能给独立隔离任务传布尔值 `true`。并行成员、整合和手动回写没有此开关。请求中删去两个 `approval_*` 字段即可使用手动审批。仅 `smart` 可选传 `approval_paths`，列出 1 至 3 个不同的普通文件相对路径。重试丢失的响应时沿用原会话、消息 ID 和完整参数。复用 ID 改换工程开关或审批范围会返回 409。

通过 `GET /v1/runs/{rid}` 读取最新快照。开启时，`run.engineering` 保存下表信息。查询 `GET /v1/runs/{rid}/events?after=0` 可回看历史，按 `run_id` 和 `seq` 去重，下一次从最后的 `seq` 继续。每条 `kind == "engineering"` 的 `body` 是当时的完整报告。修复成功后最新报告会清空问题，最初漏改的位置仍可在旧事件中查到。

| 字段 | 读法 |
|---|---|
| `state` | `planning` 规划、`editing` 编辑或等待检查、`repair` 局部修复、`passed` 验收通过、`blocked` 未通过。审批、暂停、中断等以顶层 `run.state` 为准 |
| `files`、`compiled` | 累计登记的修改路径，以及本轮静态编译成功的 Python 文件 |
| `interfaces` | 每项含 `path, symbol, before, after`。新增或移除的签名有一侧为空字符串。Python 方法名包含类名。Go 及 TypeScript 也记录可解析的顶层函数签名。最多展示 40 项 |
| `callers`、`tests` | 直接依赖文件、穿过 Python 转出链的使用方和 Go 同包调用方，最多展示 100 个。关联测试路径由调用链推断，实际运行范围见 `test_result.scope` 与 `targets` |
| `findings` | 最多 12 条 `path, line, source, message`。来源为 `compile`、`interface` 或 `test`。测试日志无法定位时路径为空，行号为 0 |
| `repairs` | 已给出的局部修复机会数，最多两次。实际提交次数看 `isolated_change` 事件 |
| `change_id`、`job_id`、`full_passed` | 当前已检查的编辑批次、全量成功作业和预设检查结果。两个 ID 在相应阶段才出现。后续编辑会清除旧的全量通过凭据 |

**运行结束和工程验收分开判断。** 即使 `run.state == "completed"`，也要检查 `engineering.state == "passed"`、`full_passed == true` 和 `review.verdict == "pass"`。若测试把已登记文件改回基线，即使测试成功，差异预览仍会标记 `skipped[].reason == "version_changed"`，阻断工程验收。

## 按语言定位漏改

`engineering.inspect_batch` 先比较基线和当前副本。只有签名实际发生变化，才会对这些符号的调用点检查参数。调用文件、行号和不匹配的签名写入 `findings`，供原有修复流程消费。未解决的诊断会暂缓测试。用户需要核对最终的测试、复核和回写证据。

| 语言 | 可以定位的漏改 | 刻意留给编译器、测试和复核的场景 |
|---|---|---|
| Python | 追踪顶层显式导入、包级别名转出和简单的单次赋值转出。校验模块函数、构造函数、实例方法、`classmethod` 与 `staticmethod` 的位置和关键字参数。识别直接实例、简单赋值、带明确类型的形参、`self` 和 `cls` | 星号解包、任意装饰器、动态派发、继承、多次赋值和局部导入 |
| Go | 用 Tree-sitter 对比普通函数参数个数，处理分组参数和可变参数，检查同包调用、按包别名调用及根模块引用 | 方法接收者、基于构建标签的多套实现、参数展开和单个嵌套调用可能产生的多返回值 |
| TypeScript / TSX | 解析顶层函数、直接声明的箭头函数与函数表达式，检查相对路径下的具名、默认及命名空间导入。处理可选、默认、剩余参数和 `this` | 重载、路径映射、类型变化、显式变量函数类型、参数展开和动态属性 |

例如，`price/core.py` 中的 `Rate.total(cls, *, value)` 由 `price/__init__.py` 以 `Bill` 名义转出。若改成 `amount`，`shop.py` 中保留的 `Bill.total(value=x)` 会触发修复。Go 中 `Quote(x int)` 改为 `Quote(x, y int)` 或 TypeScript 中 `quote(x: number)` 增加第二个必填参数，也会提示仍然只传了一个值的调用位置。

Go 和 TypeScript 在本阶段只做静态参数个数检查。`compiled` 只列出通过 Python 内存编译的文件。请分别选择 `go`、`tsc` 等实际检查预设，核对作业的命令、状态和退出码。

## 开源仓库对照

`test_engineering_repositories.py` 读取随包锁定的源代码快照，为每个项目建立两份临时目录。基线保留原文，另一份仅改变一个声明。第一种变更新增必填参数，检查能否准确报出预先标注的原始调用位置。第二种变更从原文重新开始，改成有默认值的关键字参数或 Go 可变参数，要求没有诊断。整个过程只解析源码，不执行上游代码或模型推理。

| 仓库 | 快照 | 修改的声明 | 已核对的真实调用点 |
|---|---|---|---|
| structtag | v1.2.0 | `Parse` | `tags_test.go:180` |
| camelcase | v1.0.0 | `Split` | `camelcase_test.go:26` |
| uritemplate | v3.0.2 | `New` | `match_test.go:38` |
| go-humanize | 40736da3 | `Comma` | `comma_test.go:11` |
| python-json-pointer | 49a0b58f | `resolve_pointer` | `tests.py:29` |
| parse | 73844771 | `parse` | `tests/test_bugs.py:14` |
| tomlkit | 5bc89eda | `parse` | `tests/test_api.py:66` |
| toml | 06f54ed2 | `loads` | `tests/test_api.py:23` |

初次检查时，toml 在包入口以 `loads = decoder.loads` 赋值转出，导致检查只定位了定义模块内的调用。补充简单赋值解析后，8 个必填参数变更都命中标注位置，8 个兼容变更均无告警。这里统计的是每个项目的一个调用点。结果不代表所有调用点的召回率，也不计入模型自主开发或监督审批指标。另一个回归修正了 Go 和 TypeScript 中因某个函数参数同名而漏掉其他作用域真实调用的情况。

## 开发与复核流程

1. `agentflow/miao/milestones.py` 将涉及修改的计划合为**一个编辑项**，后接独立复核。默认同批提交接口与调用方，用户明确指定时可分批编辑。所有批次都走原有审批。只读分析没有可回写的改动。
2. `engine.py` 比对最近的 `isolated_change.change_id` 与工程报告，发现新批次后调用 `engineering.after_edit`，对累计登记文件做**静态检查**。检查以运行开始时的副本为基线。Python 源码在内存中编译，解析 AST，按 `project_index.py` 的导入关系检查直接调用和别名。参数绑定只使用占位值，不执行项目函数、注解或默认表达式。
3. 若 `invoice.py` 仍以 `rebate=amount` 调用新的 `quote`，系统先记录 `interface` 诊断并转入**局部修复**，暂不安排测试。模型重读问题位置、提出修复，获批后重新检查。真实预设返回 `tests_failed` 且作业状态为 `failed` 时也可触发修复。两种来源共用两次额度。拒绝操作、空测试或额度用尽都会阻断验收。
4. 静态检查通过后，系统在同一事务中记录报告并排队申请检查。若 unittest 或 pytest 找到唯一相关且可定向运行的测试文件，且还有其他测试，可先申请定向检查。**定向通过后仍要申请全量预设**。每次查看实际命令、目录和文件差异再批准。检查范围和空套件识别见[测试预设](TEST_PROFILES.md)。
5. **独立复核**时，`reviewer.py` 将最新批次、全量作业 ID、成功状态、退出码 0、未解决诊断及已登记差异的可回写性纳入 `review_context.engineering_passed`。复核还会参考关联代码、测试片段和可用的 LSP 新增错误。模型给出 PASS 无法覆盖失败的检查。可指定 `review_model` 和另一个不同别名 `audit_model`，两票须基于相同证据且都通过。带定位的复核意见可触发独立返工，`max_reworks` 默认为 1，取值 0 至 2，返工后重新验收。
6. **回写前**用 `GET /v1/runs/{rid}/isolation` 核对差异、跳过项和截断标记。向 `POST /v1/runs/{rid}/publish` 提交空对象创建独立回写运行，原代批授权不随之转移。按[隔离工作树](ISOLATION.md)的规则重新核对文件版本和批次上限。需要撤销时用 `POST /v1/changes/{change_id}/rollback` 申请，传入主工作区回写产生的变更 ID。

每次手动审批均从对应运行的当前 `pending` 获取操作 ID、参数和指纹。向 `POST /v1/runs/{rid}/approvals/{op}` 传入当前 `fingerprint` 和布尔值 `allow`。不要从事件日志、模型描述或上一轮运行重建审批。恢复时可重复尚未记录的只读工程检查，结果未知的写操作按[中断核对](RECOVERY.md)处理。

## 复测

按[项目说明](../README.md)准备虚拟环境、Git 与 `bin/` 下的 Go 网关和 Rust 工具。在仓库根目录使用 PowerShell。第一组采用脚本化模型回复、临时 Git 仓库和真实 Rust 操作，不调用推理服务。

```powershell
Push-Location agentflow
..\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_engineering*.py'
Pop-Location
```

`test_engineering_repositories.py` 的 8 个开源项目作为同一项测试下的独立子用例运行。`test_engineering_interfaces.py` 的三个临时 Git 样例按顺序提交定义和调用方，每项都先核对首批诊断和二次修复，再检查全量预设与独立复核。脚本化模型不会调用在线推理。缺少本机 Go 或 TypeScript 时相应的编译器回归会跳过，静态用例仍会运行。

三种语言的 Qwen4 实测使用 [interfaces18_check.py](../scripts/interfaces18_check.py)。脚本向模型提供接口变更目标，并要求先修改定义。测试代码、目标替换文本和预检诊断均不随任务发送。运行中的工程诊断会提供实际遗漏位置。脚本只批准匹配已知安全字节版本的隔离编辑，再核对完整工作树和测试预设后批准检查。格式差异超出允许集合时也会停止此样本，不能据此直接推断语义错误。单批完成和分批修复均可通过。每个样例使用独立临时工程，`batches`、`findings` 和 `engineering.repairs` 用于区分实际路径。预检发现的问题单列在 `preflight_findings`，不要计入模型运行。脚本不发起回写。

```powershell
.\.venv\Scripts\python.exe scripts\interfaces18_check.py --offline
.\.venv\Scripts\python.exe scripts\interfaces18_check.py --output .runtime\interfaces.json
.\.venv\Scripts\python.exe scripts\interfaces18_check.py --case go --case ts --output .runtime\interfaces-subset.json
```

`--offline` 只预检夹具和静态诊断，不启动模型或测试。实测前启动本机 Strata 的 Qwen4，Go 需要在 PATH 中，TypeScript 需要可用的 tsc 预设。`--case` 允许选择 `python`、`go`、`ts`，省略时运行全部三项。一个样例失败会继续其余样例，最终返回非零退出码。三种语言的实测均为合成项目。

三文件联合交付与四模型实测使用 [engineering17_check.py](../scripts/engineering17_check.py)。先启动本机 Strata 的 Qwen4，确认启动器可读本机凭据。以下命令各自创建临时合成仓库，可选择执行。保留 Python 断言，不使用 `-O`。

```powershell
New-Item -ItemType Directory -Force .runtime
.\.venv\Scripts\python.exe scripts\engineering17_check.py --output .runtime\engineering.json
.\.venv\Scripts\python.exe scripts\engineering17_check.py --discover --output .runtime\engineering-discover.json
.\.venv\Scripts\python.exe scripts\engineering17_check.py --repair --output .runtime\engineering-repair.json
.\.venv\Scripts\python.exe scripts\engineering17_check.py --clients --shots .runtime\engineering-shots
```

- 默认要求三个文件同批迁移。`--repair` 要求先改定义，历史中必须出现接口诊断和修复机会。脚本在测试审批前逐字节核对副本与原仓库，仅在合成样本符合预期时继续，并确认回写和回滚。复测报告应同时检查进程退出码、`delivery.state`、`published` 和 `restored`。失败时也可能写出部分报告。
- `--discover` 单独考察本机模型能否根据项目上下文找到调用方。任务文本只点名定义文件，所有者仍预先给出三个文件的代批范围。此模式不能与 `--repair` 或 `--cloud` 合用。
- `--clients` 在待审测试处核对原生 App 与 Textual 终端。需要已构建的桌面端和 Node 测试依赖，`--shots` 可选。
- 用户明确授权云端调用后才使用下列命令。配置 `MIAO_OPENAI_KEY`、`MIAO_KIMI_KEY`，OpenAI 代理为本机 `127.0.0.1:10808`。脚本使用合成数据，Sol 提议检查顺序和行为约束，Kimi 给出测试输入，脚本计算预期值，Qwen4 编辑并参与本机监督和首轮复核，Terra 独立复核。脚本检查两票模型与证据摘要。费用参考报告中的 `spent_micros`，实际账单以供应商记录为准。

```powershell
.\.venv\Scripts\python.exe scripts\engineering17_check.py --cloud --repair --output .runtime\engineering-cloud.json
```

## 覆盖边界与扩展

- 参数绑定成功无法证明返回值或业务行为等价。Go、TypeScript 仅在原接口接受且新接口无法接受当前参数个数时报告回归。模糊绑定、已解析失败的源码等仍需语言服务、测试和复核。
- 改动类型、移除接口、改变默认值或可见性时，仍应检查调用方的运行结果。后续可引入可靠的接收者类型信息和模块解析结果。新增可执行检查时须经过预设与审批。
- 合成样本验证跨文件流程。评估真实工程质量时还应单独统计未提示调用方的发现率、漏报和误报、修复后回归结果以及每次通过的推理成本。

## v0.19.0 定位与边界证据

未直接命中符号时，项目索引补充标识符、数字、条件、被其他模块引用的次数和常用中文开发词汇。相同实现文件只保留该轮最高分候选，展示匹配行附近的代码。模型仍需独立读取文件。自动排序无法保证文件或版本正确。

联合复核中的 `comparisons` 最多展示八个可识别的单行比较变更。比较器把整数轴按阈值划分，取各区间最靠近零的点。二元变量按数学差值比较，生成两项可表示的输入。反例表示新旧条件的结果不同。旧结果可能就是待修复的问题，需结合原始需求判断。两种等价条件也不能证明操作数没有副作用，或整个函数行为相同。

显式启用 `--cloud --strong --repair` 的合成联调通过本人授权的云端配置运行。Go 网关对每个单独请求先测量与预留预算，使用同一别名、请求 ID、消息和工具列表生成。复核意见写入审批回执，最终交付仍需独立复核和所有者确认。
