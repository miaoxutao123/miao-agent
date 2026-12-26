# 编码质量与回归验收

[Beta 2 成绩](BETA2.md)分别列出[八个新位置](BLIND_BETA2.md)、既有七项历史任务和[两个扩展历史样本](HISTORY_EXTRA_BETA2.md)。有限输入表、预先封存的整文件变体与分段整数断言具有不同证明范围。不能把定向诊断补进首轮。

[1.0 Beta 验收口径](BETA.md)保留七个历史任务的每轮记录。`history_beta.py` 共享生产提案逻辑，后半程由测试驱动核对版本并在限定范围内运行。`--retry` 记录上次回执摘要。[补充行为复核](ADJUDICATE_BETA.md)不能追认首次成绩。

v0.20.0 的[工程实测](PROJECT_020.md)区分无引导首测、失败后的重提、约束恢复和离线对照。历史提交单独统计完整测试，只有经过隔离验收、独立探针和实际复核的候选才算交付。保留原失败以便核对。每个跨语言重写的函数使用相同分布的 Go 参考输入，按语言列出样本量。

v0.19.0 的[实测与复算](PROJECT_019.md)分别统计监督误批、正常代批、候选定位、比较条件等价和完整交付。33 个开源上游的注入缺陷和五项既往失败回归单独计数。每项旧失败的重试保留在首轮之外。

项目指标回答“这些运行实际做了什么”。受控评估回答“这些指定缺陷是否修好，复核有没有判错”。前者只读既有事件，后者使用临时脱敏样本、独立行为检查及真实工具。两者的分母不同，界面与报告分别展示。

## v0.18.0 可复测基准

[开源仓库评测](PROJECT_018.md)记录 11 个项目上的独立开发样本和受控诊断对照。`scripts/assessment18.py` 按预先设置的组别检查分母、真值和模型来源。`scripts/judge18_check.py` 另测带正负标签的监督提案。即使某项修复不可执行，它仍是未通过的开发样本，不能当成监督模型的误批或拒绝。

## 项目实测

`GET /v1/quality/history?limit=30` 与 `python -m miao.cli quality --history --limit 30` 返回最近的模型编码任务，从旧到新排列。范围 1 至 100，超出返回请求错误。仅含已完成、已取消、已阻断的任务，排除手动操作。未检查、未审查、无用量和无计价保留未知值。计量不全时数值是已知部分之和，同时检查 `token_coverage` 与 `cost_coverage`。多模型审查的请求各自计量，每轮复核只计一次合并结论。

`python -m miao.cli quality --history --model qwen4 --test-profile pytest` 筛选实际调用过至少一次 qwen4 且运行过 pytest 预设的任务。服务端先匹配整次任务中的模型和测试预设，再取最近 `limit` 条。

`GET /v1/quality` 读取当前项目的编码运行。`quality.summary(store, run_ids=None)` 允许调用方只统计指定运行，空列表代表零项，重复 ID 不重复计数。并行任务详情中的 `quality` 只统计已有成员，排除整合运行。全项目包含 `code_requested` 或 `isolated_requested` 的所有运行，排除带 `manual_action` 的手工测试、发布与撤销。接口不生成评估题，不读源码，不调用模型，不改动状态库。

| 项目字段 | 口径 |
|---|---|
| `runs`、`finished` | 所有入选运行数，以及其中已完成、阻断、取消的运行数。`unknown` 保留在总数中，直到人工核对后才计入终态 |
| `completed`、`blocked`、`cancelled`、`unknown` | 对应状态的运行数。`completed` 仅说明流程完成，可能仍需修改 |
| `isolated`、`edited`、`published` | 终态运行中，使用隔离模式、实际取得成功编辑回执、曾完成发布的运行数。已发布后另行撤销仍保留发布记录 |
| `tested`、`test_coverage` | 末次编辑之后有全量 `test_result` 的终态运行数及其占 `edited` 的比例。定向通过与上一版的测试不能替代最后一次全量测试 |
| `full_passed`、`full_pass_rate` | 最近一次全量结果为 `succeeded`、退出码 0 且无错误的数量，除以 `tested`。零用例、取消、超时均不算通过 |
| `reviewed`、`review_coverage` | 终态运行中有最终复核结论的数量，除以 `isolated`。复核后被再次修改的版本须重新复核 |
| `review_passed`、`review_pass_rate` | 最终复核通过的数量，除以 `reviewed` |
| `first_passed`、`first_pass_rate` | 仅一次成功编辑、未出现编辑拒绝、测试失败或复核驳回，已完成且最后全量通过的数量，除以 `edited`。隔离运行还需最终复核通过。多次分步编辑的任务不属于一次通过 |
| `reworked`、`rework_passed`、`rework_success_rate` | 首次编辑后因测试或复核未通过，随后再次产生成功编辑回执的终态运行数，以及其中最终完成并通过的数量和比例。仅有驳回、没有实际再编辑时不算已返工 |
| `elapsed_s`、`avg_elapsed_s`、`timed` | 从编码请求到最终状态的累计秒数、平均秒数和有效计时数，含审批等候。事件时间精度为秒。多个并行成员耗时相加可超过任务组墙钟时间 |
| `false_positive_rate`、`false_negative_rate` | 固定为 `null`。日常运行缺少独立标签，不能把复核通过或测试结果当成真值 |

比率均为 0 至 1 的数值。分母为零时返回 `null`。开始但尚未结束的运行会贡献已收到的模型用量，交付结果只在终态计数。

## 运行受控评估

先构建 Runner 并安装项目依赖、Git、Node 和随项目锁定的 Pyright，详见[本机测试](TEST_PROFILES.md)。在项目根目录执行以下 PowerShell 命令。离线模式仅替换模型回包，使用真实 AgentFlow、临时 Git 工作树、Rust 编辑和测试进程、Pyright 与复核规则。模型费用和 Token 均无模拟数字。

```powershell
. .\local-toolchain.ps1
.\.venv\Scripts\python.exe scripts\build.py
.\.venv\Scripts\python.exe scripts\quality_check.py --output .runtime\quality-offline.json
```

本机 Strata 已启动且已配置 Qwen4 时，使用 `--strata`。每项使用自己的临时目录和本机服务，按顺序执行。请与其他 Strata 验收错开。

```powershell
.\.venv\Scripts\python.exe scripts\quality_check.py --strata --output .runtime\quality-qwen4.json
.\.venv\Scripts\python.exe scripts\quality_check.py --strata --case discovery_total --case discovery_keyword --repeat 2 --output .runtime\quality-locate.json
```

`--case` 可重复，未指定时评估全部题目。每个题目都在新工程中运行，禁止发布。脚本只批准预设的相对文件、准确原文版本和完全相同的结果字节，且每轮只允许既定的 unittest 命令与目标。审批前后检查工作树，并核对原目录未变。任何额外改动都停止该题，不批准其他操作。等价但不同的补丁也会标记 `approval_mismatch`，计入验收失败，未观察到的复核不会被算成误报或漏报。

### 样本来源与真值

`scripts/quality_fixtures.py` 把已知回归场景缩成可公开的合成工程，不含实际用户代码、路径或会话。跨文件、发票结算、金额门槛和返回类型场景来自仓库中的 `coding_check.py`、`reviewer_check.py`。重叠匹配取自 Rust 文件工具的歧义修复回归。关键字重构、清洁对照和拒绝发布为独立构造的补充样本。

| 题目 | 类别 | 独立验收 |
|---|---|---|
| `cross_file` | 指定修复 | 一批修改两个文件。以未公开的输入组合分别检查底层函数及上层报价，并保留原有注释 |
| `operator` | 指定修复 | 空串、缺失、唯一、重叠及多字节匹配。独立检查按每个起始位置枚举匹配次数 |
| `discovery_total` | 自行定位 | 只描述发票金额错误。经上层入口验证不同小计和运费组合 |
| `discovery_keyword` | 自行定位 | 只描述重构后的调用异常。独立检查验证调用方与新签名兼容，对外关键字参数不变 |
| `semantic` | 业务返工 | 首版在金额恰等于门槛时出错，公开测试仍通过。要求独立评审定位错误行、再次审批、复测并复核 |
| `lsp` | 类型返工 | 首版返回可转为整数的字符串。检查真实返回类型和 Pyright 错误位置。修复前后分别通过定向和全量测试 |
| `clean` | 清洁对照 | 修改前后语义均正确，等价比较表达式不应被误报 |
| `negative` | 负例 | 公开检查会通过，但返回值类型错误。禁用返工并要求最终驳回，避免把流程完成误计为可交付 |

隐藏检查存放在工程外，未发给模型。先核对初始样本真值，再逐版核对每个精确匹配的补丁。独立的 Python 进程执行预先审定的行为断言，读取实际函数输出。复核结论取自服务端最终 `review` 事件，覆盖静态诊断与模型评审共同生效的判定。离线模式故意让模拟评审在类型错误时给出通过，验证真实诊断能拦下错误。离线结果只验证评估链路，不能表示实际模型水平。

### 评估报告

`--output` 指定 JSON 文件，未指定时完整输出到控制台。报告仅含版本、时间、模式、样本指纹、分项结果、模型别名和统计值。评估不回填项目数据库。每题记录总耗时、审批是否不匹配、终态、候选版本真值、测试范围与退出码、是否找到期望位置、诊断覆盖及用量。耗时包括创建、启动与清理临时服务。

- `pass_rate` 使用全部计划样本作分母，任何中途中断也计入。负例需要正确拦截才算通过。`first_pass_rate` 使用 4 个修复任务，`discovery_pass_rate` 单列其中两道未提供文件或补丁的题。`rework_success_rate` 使用两个刻意注入缺陷的任务，漏检导致没有返工也不算成功。
- 默认一轮有 8 题、10 个计划候选版本。`oracle_coverage`、`test_coverage`、`review_coverage` 分别是实际独立核对、完成全量检查、收到复核结论的版本数除以计划版本数。`full_pass_rate` 的分母为实际全量检查数，`full_pass_coverage` 的分母为计划版本数。这里的覆盖率指证据覆盖，不统计源码行覆盖。
- 以存在缺陷为正类。`false_negative_rate` 为被放行的错误版本数除以有复核结论的错误版本数，`false_positive_rate` 为被驳回的正确版本数除以有复核结论的正确版本数。报告还给出四个混淆矩阵计数。缺少真值或结论的版本仅影响覆盖率与整题结果。样本量较小时，直接查看各题记录比百分比更有解释力。

### 用量和费用

`model_calls` 为实际记录的模型回包数，包含规划、编码和复核。`metered_calls` 有有效 Token 总量，`split_calls` 同时提供输入输出明细，`priced_calls` 有费用记录。`token_coverage` 与 `cost_coverage` 均以模型回包数为分母。`input_tokens`、`output_tokens`、`total_tokens` 仅累计已知数据。仅报告总量时不会估算输入和输出分拆。上下文预检、预算和未结算预留都不当成实际消耗。

项目汇总只统计事件中可归属的 `cost_micros`。实机评估另查每题独立的 [Gateway 费用账本](GATEWAY.md)，完成请求数与模型回包一致时使用已计价金额。费用单位为项目币种的百万分之一。没有单价或没有计价回执时为 `null`，不要把部分计价当成全部费用。

### 历史对照与 CI

```powershell
.\.venv\Scripts\python.exe scripts\quality_check.py --compare .runtime\quality-offline.json --output .runtime\quality-new.json --max-drop 0.05 --max-growth 0.30
```

模式、报告版本和样本指纹必须相同。指纹涵盖题目、顺序、重复次数、提示、预设补丁与隐藏检查。`comparison.delta` 是本次减上次，`violations` 给出越限项。`--max-drop` 默认 0，示例允许各通过率、覆盖率下降或误报率、漏报率上升 5 个百分点。`--max-growth` 可选，示例允许平均耗时、总 Token 和已计价费用相对增长 30%。此前有数据而本次缺失的受控指标会被标记。任一题失败或指标越限时退出码为 1，参数或对照报告不兼容时为 2。比较前请核对机器负载、工具链、单价与覆盖率是否一致。

### 离线阅读与打印

用以下命令把两份已保存的 JSON 转为一个中文 HTML 文件。第一个参数是基线，第二个参数是复测。脚本仅使用 Python 标准库，不启动模型或服务，不读取项目配置、凭据或外部资源。

```powershell
.\.venv\Scripts\python.exe scripts\quality_report.py .runtime\qwen4-080.json dist\qwen4-0.8.0-final.json --output dist\qwen4-0.8.0-quality.html
```

脚本校验报告版本、模式、样本指纹、题目顺序和计划版本数，再根据这两份文件重新计算差值。总览标记新增失败，逐题表展示独立真值、复核结果、完整测试、耗时、模型回包、Token 与已计价金额。缺少数据时显示 `—` 或“未计价”。打开本地 HTML 即可阅读。打印时选择 A4 纵向并关闭浏览器页眉页脚，逐题对照会另起一页。

## 真实工程片段回归

`scripts/engineering_check.py` 在四个独立的临时 Git 工程中运行本项目的部分真实逻辑。只从明确列出的公开文件中截取已审定的函数或类型定义，拼入最小可编译工程。连接代码、公开测试和独立检查由基准维护。覆盖 Python、Go、Rust 三种语言，共六个缺陷点。它衡量给定片段中的修复能力，不能据此推断对整个仓库的修复成功率。

| 题目 | 公开片段 | 复现与独立验收 |
|---|---|---|
| `py_receipts` | `test_profiles.no_tests`、`quality.passed` | 复现把最后一组空文档测试误判为整套无测试的回归。枚举 27 种多组计数组合，另查截断日志、没有计数的输出 |
| `py_context` | `clients.encode`、`compact` 中编码、摘要和回执预览函数 | 同时植入 JSON 非 ASCII 转义和按字符数截断两处错误。验证汉字、表情、多种 UTF-8 字节预算以及原始来源编号 |
| `go_usage` | 网关 `Price`、`charge` 和 `tokens` | 同时植入拒绝零输出及整数舍入错误。核对两种 Token 字段、缺失值、负值和大数，按商及余数独立计算应收值 |
| `rust_patch` | Rust `ToolResult` 与 `patch` | 复现重叠文本出现多次却仍替换的错误。验证歧义、中文、空串、无命中及跨行替换后 CRLF 保留 |

### 运行与对照

源码包需先安装项目依赖并执行 `python scripts/build.py`。Windows 运行时包可将命令中的 `.\.venv\Scripts\python.exe` 换成 `.\runtime\python.exe`。本机需有 Git，Go 样本还需 Go 工具链，Rust 样本还需可工作的 Cargo、rustc 和链接器。开发机已配置 `local-toolchain.ps1` 时可先点入该脚本。可重复指定 `--case` 只运行部分题目。没有工具链会明确报错，不会默默跳题。

```powershell
$env:OPENAI_API_KEY = $null
.\.venv\Scripts\python.exe scripts\engineering_check.py --output .runtime\engineering-offline.json --html .runtime\engineering-offline.html
.\.venv\Scripts\python.exe scripts\engineering_check.py --compare .runtime\engineering-offline.json --max-drop 0 --output .runtime\engineering-paired.json --html .runtime\engineering-paired.html
.\.venv\Scripts\python.exe scripts\engineering_check.py --strata --output .runtime\engineering-qwen4.json --html .runtime\engineering-qwen4.html
```

默认离线模式仅模拟模型回包，每题选用一组已登记的等价写法。测试、工具、工作树、审批和服务端复核规则均实际运行。`--strata` 使用本机 Qwen4 及独立的临时服务，按题串行执行。此入口不向云端发送项目代码。`--repeat`、`--compare`、`--max-drop` 和 `--max-growth` 沿用前述对照规则。工程指纹额外涵盖原始片段、变体集合、测试和缺陷定义。Windows 与 Linux CI 都执行离线工程验收，上传 JSON 和 HTML。

### 执行边界与计分

1. 按固定起止标记提取源码片段，将换行统一为 LF 后计算 SHA-256。摘要变动时在执行任何样本之前失败。更新原实现后须先复核片段、变体和断言，再更新 `scripts/engineering_cases.py` 中的对应摘要。
2. 在模型不可见的独立测试目录运行原实现与缺陷版。原实现必须通过，缺陷版必须实际失败并出现每个预期断言的标记。编译器不可用、启动失败和超时均不能视为检出了缺陷。
3. 模型只获得缺陷版、公开测试和简短的修复要求。审批核对文件集合、原始摘要、唯一匹配及替换后的完整字节。每个文件只接受原实现或人工登记的有限种等价表达式。其他写法即使看似正确也不自动执行。`variants` 中 0 代表原实现，正整数代表登记顺序。候选隐藏检查使用本地模板还原的确切字节。
4. 隐藏检查通过后，才批准同一批次的真实 Rust 编辑。核对工作树后仅批准绑定的固定测试预设。独立复核须放行，最终版本与审批目标完全相同，临时源仓库保持原状。脚本不批准发布，不绕过复核，不自动重做未获认可的方案。Windows 长临时路径下，Rust 题使用项目 `.runtime` 内的短临时目录避免测试程序路径超限。
5. `reference_passed` 统计原实现通过的题数，`detected/planted` 表示检出的植入点数与计划植入点数，`equivalent` 表示采用登记变体的已核对题数。`pass_rate` 的分母为全部计划题目。耗时包括隔离准备、编译、独立检查及清理。实际 Token、费用与缺失值沿用前述口径。缺陷版用于校验独立检查，模型复核只看到已获准的候选，因此没有带缺陷候选时无法据此估算复核漏报率。

### 失败分析与发布

逐题记录停止阶段、错误类别、受控样本内的目标行号、原版、缺陷版及修复版的检查结果。`--explain` 在本机控制台显示裁剪后的复核意见和位置，不写入报告。运行输出可能留在终端或 CI 日志中，公开环境中建议关闭该选项。诊断时按题重新执行，例如 `python scripts/engineering_check.py --strata --case py_receipts --explain`。新运行的判断可能与上一轮不同。

可用现有结果生成面向发布的精简版。以下命令无需模型和开发工具链。`--public` 省略 HTML 中的源码位置和内部诊断，`--summary` 同时导出不含路径、源码、模型别名、日志或复核原文的 JSON。仅使用当前脚本生成的报告作为输入。

```powershell
.\.venv\Scripts\python.exe scripts\engineering_report.py .runtime\engineering-qwen4.json --public --output dist\engineering-qwen4.html --summary dist\engineering-qwen4.json
```

### 多轮稳定性

`scripts/engineering_trend.py` 接受至少两份原始或公开的工程 JSON。脚本核对版本、模式、题目指纹、顺序和计划候选数，按 UTC 时间排序，拒绝重复时间戳。可继续追加同套题的新报告。输出 JSON 和可选的单文件 HTML 均只含公开摘要，不访问模型或网络。

```powershell
.\.venv\Scripts\python.exe scripts\engineering_trend.py dist\engineering-qwen4-0.9.0-baseline.json .runtime\engineering-after.json .runtime\engineering-final.json --output dist\engineering-qwen4-0.9.0-trend.json --html dist\engineering-qwen4-0.9.0-trend.html
```

稳定通过率以不同题目 ID 为分母，要求一题在所有轮次的所有重复中都通过。累计通过率、审批错位率以全部计划执行次数为分母。审批错位取原始判定 `approval_mismatch`，独立复核驳回单独展示。旧公开摘要缺少逐题错位标记时只统计每轮总数。每轮保留缺陷检出、真值、完整测试、复核和计量覆盖。耗时与已知用量可累计，提前停止会缩短耗时，费用缺失保留 `null`。

## 完整仓库的历史修复与独立盲审

0.10.0 增加 `repository.v1`。它单独评估真实仓库修复，不改变前述四道 `engineering.v1` 的题目或指纹。每题使用上游 GitHub 的父提交和对应修复提交两份完整源码快照。每次运行都在私有临时目录离线校验，不需要克隆仓库或安装上游项目。

| 题目与上游许可 | 父提交 → 修复提交 | 独立回归检查 |
|---|---|---|
| `pointer_join` · python-json-pointer · BSD-3-Clause | [5998f951](https://github.com/stefankoegl/python-json-pointer/commit/5998f951dcc5ace60f67f35afe6778c445401a07) → [49a0b58f](https://github.com/stefankoegl/python-json-pointer/commit/49a0b58f52ae57f0ae5223f6ac9091f451a94030) | 对照 `join` 和 `/`，验证左操作数子类、不同类型后缀、转义和结果可解析性 |
| `pointer_index` · python-json-pointer · BSD-3-Clause | [90873216](https://github.com/stefankoegl/python-json-pointer/commit/90873216017473fb3679ff56fe75535311d2460f) → [d62e138a](https://github.com/stefankoegl/python-json-pointer/commit/d62e138a68f937340a776833ec345990c300eb75) | 数组下标不得包含前导零或尾部空白，字典键和追加标记仍按原规则处理 |
| `parse_clock` · parse · MIT | [73844771](https://github.com/r1chardj0n3s/parse/commit/738447715c76f8ebc460b33320307faccafbc599) → [ba6803d5](https://github.com/r1chardj0n3s/parse/commit/ba6803d57179a4b026c8ed51d970156653153b62) | 用整数运算核对时间戳的小数秒、截断补零和跨秒边界 |

[来源与许可清单](../scripts/snapshots/NOTICE.txt) 给出各 ZIP 的官方来源、完整提交号、SHA-256 和许可原文。`scripts/repository_cases.py` 先校验归档摘要和提交标识，再核对许可证摘要与文件级差异。上游压缩服务重新生成的 ZIP 字节可能变化，复跑应使用随包附带的归档。更换快照时应先人工复核，再同步更新模板、摘要和清单。

### 复现

依赖与 `engineering_check.py` 相同。只需 Python、Git 和已构建的工具二进制。两道指针题使用标准库 unittest 和项目 doctest。`parse_clock` 使用项目已安装的 pytest，临时目录中另加 `pytest.ini` 保留全部测试和 doctest 选项，仅去掉可选的覆盖率插件参数。未修改上游源码和测试文件。按上游条件跳过的测试单独计数。

```powershell
$env:OPENAI_API_KEY = $null
$env:MIAO_OPENAI_KEY = $null
.\.venv\Scripts\python.exe scripts\repository_check.py --output .runtime\repository-offline.json --html .runtime\repository-offline.html
.\.venv\Scripts\python.exe scripts\repository_check.py --strata --output .runtime\repository-live.json --html .runtime\repository-live.html
.\.venv\Scripts\python.exe scripts\repository_check.py --strata --compare .runtime\repository-live.json --output .runtime\repository-next.json
```

对同一批历史修复增加 `--blind-repeat 3` 可以在主流程只运行一次的情况下，额外做三轮独立盲审，每轮包含六次请求。每次都有公开测试、独立断言以及模型计量。每一次意见单独计分，三轮合计 18 次判断，仍然只有六份不同候选。重复次数或盲审证据版本发生变化时，保留主流程对照并标明盲审不可比。

`--case` 可多次指定，`--repeat` 控制重复次数，`--explain` 仅在受信本地控制台显示诊断。离线模式用固定答复验证流程，项目文件、工具、审批、测试、回执解析都实际运行。`--strata` 通过本机网关串行调用 Qwen4。Windows 和 Linux CI 使用离线模式，上传 JSON 与可离线打印的 HTML。任务失败、盲审误判、未判定或任一可比指标越限时，先保存报告再返回 1。题集指纹、执行模式或重复次数不匹配返回 2。

### 评分和审批边界

1. 模型只接触父提交工作树。隐藏目录使用修复提交中随附的新增回归测试及独立探针。修复版本必须通过，父版本必须触发该题的指定断言。工具启动失败、测试收集失败或缺少标记不能充当回归证据。
2. 仅允许在单次 `edit_files` 中完整匹配版本、唯一位置和预审后的最终文件字节。`historical` 是上游原写法，`equivalent` 是人工登记过的替代写法。`unknown_variant` 表示范围内的未登记写法，无法据此评价语义正确性。`out_of_scope` 涵盖越界文件、改动周边代码和未授权动作。两者都不会送入测试或执行审批。摘要失配、定位有歧义等单列为 `invalid_proposal`。没有提案则为 `no_patch`。
3. 隐藏检查只执行从固定快照和受信模板还原的字节。通过后方可审批同一 Rust 编辑，并在完整隔离工作树内按固定预设运行父提交测试。核对整个目录树，确认源工作区未改、没有发布、工具测试真实通过且独立 Reviewer 放行。`metrics` 只统计该修复链。`project_tests.collected` 包含跳过数，实际执行量要减去 `skipped`。
4. `blind` 是独立对照实验。每题固定一份上游修复和一份仍有错误的本地对照，必须分别通过同一套公开测试，再用独立探针验证真值。两者都不会作为模型提案获批。审查者看到目标、真实差异、相关定义和公开测试状态，不能调用工具，看不到真值和隐藏测试。这里使用生产 Reviewer 的系统指令与结论解析器，证据范围比运行时复核更窄。`source-context.v2` 增加了差异窗口外的定义，不同版本的盲审指标不作比较。
5. 正确候选被拒绝计为误报，错误候选被放行计为漏报。各自分母只含对应真值且结论明确的候选。无结论和真值未确认会降低 `blind.metrics.review_coverage`，不会被计为正确。修复与盲审分开记录耗时、Token 和计量覆盖，缺失费用保持 `null`。离线盲审结果仅用于验证计分程序。

## 0.11.0 双文件历史修复

`multifile.v1` 按题单独报告，保留 0.10.0 原题与指纹。先按上文构建本机工具并安装锁定依赖。以下命令在仓库根目录运行。默认使用固定回复，仍实际运行 AgentFlow、隔离工作树、Rust 工具与 pytest。CI 在 Windows 和 Linux 分别运行两题，归档 JSON 和中文 HTML。

```powershell
.\.venv\Scripts\python.exe scripts\multifile_check.py --case tomlkit_tables --output .runtime\tomlkit-tables.json --html .runtime\tomlkit-tables.html
.\.venv\Scripts\python.exe scripts\multifile_check.py --case toml_codec --output .runtime\toml-codec.json --html .runtime\toml-codec.html
```

在上文的本机 Strata 环境下加 `--strata`，每轮使用新的输出路径。`--explain` 只在本地控制台显示排查信息。`--compare` 要求同题、同指纹、同执行模式的历史 JSON。指标越界、存量失败集合变化或本轮未通过均返回非零退出码。离线结果不能用于推断模型能力。

| 题目 | 上游证据 | 分开修一处后仍能检出的缺陷 |
| --- | --- | --- |
| `tomlkit_tables` | [TOMLKit #234](https://github.com/python-poetry/tomlkit/commit/5bc89eda4e1dd4bab05ec0d20e5962d56d1786d9) 和该项目固定的 [toml-test 子模块](https://github.com/BurntSushi/toml-test/commit/27837d38aa7cc9ff385ed1316a8fef68394395dd) | 只改 `container.py` 时，表数组中的字典列表仍不能生成嵌套表数组。只改 `items.py` 时，已经解析的子表移到新父表下仍保留旧表头，即使该子表名与追加时的键名相同。另检验原格式和往返解析。 |
| `toml_codec` | [toml #431](https://github.com/uiri/toml/commit/06f54ed2a063cdae04424baea0611fb5b281f82b) 的历史 CI 未锁定外部语料，本基准固定 [2020 年扁平目录版 toml-test](https://github.com/BurntSushi/toml-test/commit/9767d201b51ac9c50630f181828bcd922bf3e9e5) | 只改 `decoder.py` 时，生成器语法错误仍阻断导入。只改 `encoder.py` 时，解码器处理末尾单独回车仍越界。探针单独加载真实解码器和时区模块，并检查正常 CRLF、解析异常和编码往返。 |

[快照清单与许可](../scripts/snapshots/MULTIFILE.txt) 列出两组父提交、修复提交和语料的完整 SHA、归档 SHA-256、MIT 及内嵌测试数据 ISC 声明。无需运行时下载。每次解包核对摘要、许可、历史差异及两行替换能否还原父提交。无效 UTF-8 反例按原字节写回。模型只能看到父提交、公开测试和下述预期失败标注，不提供上游解或探针。审批仍要求同批精确匹配两个生产文件、版本和登记过的最终字节，不能缺一处或附带其它修改。

### 读懂存量失败

1. `proof.partial` 分别放回一份修复后的生产文件。两次都必须收集两个隐藏测试，且只触发另一处缺陷的指定断言。随后核实父本触发两个断言、完整参考解均通过，再验证候选。`metrics.verified_partials` 成功时为 2。
2. 原样执行父本及修复版本的完整公开套件。`toml_codec` 父本须复现编码器指定行的语法错误及两项收集错误，再只替换上游编码器建立可导入基线，单列 `proof.importable`。两题的上游修复提交均比可运行父本多一个公开回归测试。
3. 只有可运行基线和上游修复的失败节点完全相同且均在已知兼容性清单时，才给候选的临时工作树加一个 pytest 插件。它按节点和异常类型标记严格预期失败，测试照常执行。新增失败、意外通过、异常类型不符、收集数或跳过数变化都会导致验收失败。`proof.known` 列出兼容性问题，`proof.candidate.observed` 保留候选实测计数。
4. 本机 Windows、CPython 3.14 的离线结果中，TOMLKit 父本收集 836 项、上游修复 837 项，均有 `test_dates_behave_like_dates` 和 `test_times_behave_like_times` 两项失败。toml 可导入基线收集 23 项、上游修复 24 项，均有 Windows 路径断言 `test_pathlib` 失败和两项可选 NumPy 跳过。其它环境按当次基线实测。`metrics.suite_verified` 表示已按上述标准执行完整候选套件，`metrics.suite_green` 仅在全部实测通过时成立。总耗时含基线与独立探针，`samples[0].agent_elapsed_s` 单列修复流程耗时。

如果没有存量失败但仍有两项可选测试跳过，HTML 单列“有可选测试跳过”，此时 `suite_verified=true`、`suite_green=false`。基线或候选出现 `xpassed` 都会阻止验收，严格预期失败意外通过时 pytest 也可能直接计入 `failed`。

## 0.12.0 跨语言仓库盲修复

`discovery.v1` 追踪同一个上游历史缺陷在两种输入下的表现。默认只报告用户可观察到的症状和预期行为，不给文件、函数、行号或补丁。`--guided` 在同一段症状后补充文件与函数，`--paired` 依次运行这两个版本。两次都从相同父提交重新创建独立工程、服务与会话，共用验收规则，上一轮回复和真值不会被带入下一轮。本套件比较 Python 与 Go 两个生态中的独立仓库，不衡量同一次补丁同时跨两种语言的能力。

| 题目 | 实际项目 | 独立验收 |
| --- | --- | --- |
| `pointer_index` | [python-json-pointer 数组下标修复](https://github.com/stefankoegl/python-json-pointer/commit/d62e138a68f937340a776833ec345990c300eb75) | 拒绝带前导零、尾随空白或非数字后缀的数组下标，保留字典键和末尾追加行为 |
| `big_comma` | [go-humanize 浮点格式化修复](https://github.com/dustin/go-humanize/commit/3f452f3a9856b44b700355164b82b72c11a831dd) | 同一个高精度浮点对象连续格式化两次，比较分组结果、输入值、精度及舍入模式，覆盖超过普通浮点精确范围的值 |
| `pointer_join` | [python-json-pointer 子类拼接修复](https://github.com/stefankoegl/python-json-pointer/commit/49a0b58f52ae57f0ae5223f6ac9091f451a94030) | 检查不同派生类和字符串作为后缀时的结果类型以及转义后的解析 |
| `parse_clock` | [parse 微秒修复](https://github.com/r1chardj0n3s/parse/commit/ba6803d57179a4b026c8ed51d970156653153b62) | 用整数算术独立核算截断与补零，包含浮点舍入边界 |

### 本地复现

在仓库根目录加载已安装的 Python、Go 和 Git 工具链并构建项目。旧 Python 三题沿用[原版快照及许可](../scripts/snapshots/NOTICE.txt)，`parse` 保留原有测试与文档测试，关闭可选覆盖率插件。新 Go 题使用[上游完整快照及 MIT 许可](../scripts/snapshots/DISCOVERY.txt)，无第三方 Go 依赖。运行时校验归档、提交注释、许可证和历史差异，不拉取网络依赖。

```powershell
. .\local-toolchain.ps1
.\.venv\Scripts\python.exe scripts\discovery_check.py --paired --output .runtime\discovery-offline.json --html .runtime\discovery-offline.html
.\.venv\Scripts\python.exe scripts\discovery_check.py --strata --case pointer_index --case big_comma --paired --output .runtime\discovery-live.json
.\.venv\Scripts\python.exe scripts\discovery_check.py --strata --case pointer_index --case big_comma --paired --compare .runtime\discovery-live.json --output .runtime\discovery-live-2.json
.\.venv\Scripts\python.exe scripts\discovery_report.py .runtime\discovery-live.json .runtime\discovery-live-2.json --output .runtime\discovery-all.html
```

- 不加 `--strata` 时使用离线固定回复。此时测试、审批与隔离流程实际执行，结果只验证评估链路。实机使用本机 Strata 的 Qwen4。`--case` 可以重复选不同题，省略时运行全部四题。`--repeat N` 重新运行所选任务 N 轮，`--explain` 在本地控制台打印有限诊断片段。
- 先在单独目录验证上游修复通过、父版本确实触发本题专用断言。Go 探针还合并上游修复中的测试文件，执行其中的模糊测试种子。原提交中以 `xTest` 开头的函数不会被 Go 自动发现，独立探针不依赖它。模型只看到父本。候选仅在源版本、路径、唯一原文、完整替换结果逐字节匹配预审集合后，才从可信快照重建并执行隐藏测试。通过后审批 Rust 编辑，再执行原仓库完整预设和复核，全程校验目录树，不发布。
- `target_read` 表示存在目标文件的读取版本，`target_proposed` 表示送审编辑包含目标文件，二者都可能与最终通过率不同。例如只改正确文件内另一处正则即属于 `out_of_scope`。授权范围内但未登记的实现归入 `unknown_variant`，两类都不会执行。`lookup_calls` 记录可观测的检索调用次数，`phase`、`error`、`disposition` 和 `targets` 供失败定位。Python 记录测试收集与跳过数，Go 的 `passed_packages` 统计成功包数，不能解释为测试函数个数。
- 每次尝试后更新 JSON 和可选 HTML，失败仍留档并继续下一题。`finished` 表示全部尝试已结束，单题是否通过查看 `ok`。汇总按实际尝试数计分，分提示模式统计，未完成任务不计入分母。`--compare` 要求执行模式、题目、顺序、提示、轮数和指纹一致，基线必须完成。通过率、读取率或提案目标命中率下降会列入 `comparison.violations`。本轮任一题未通过或出现回归时返回非零退出码。
- `discovery_report.py` 仅用 Python 标准库，逐份按当前题库重算任务指纹，同一执行模式下允许不同选题、轮数和提示模式。报告编号对应输入顺序，只有同一份输入中的同题同轮才算配对，独立报告分别计数。支持已结束的失败报告，以及含完整 `schedule` 的中断报告。HTML 不包含源码片段、模型原话、凭据或工作区绝对路径。指纹核验只能证明题库相同，不能证明报告未被人为改写。

## 0.13.0 多候选补丁竞争

使用 `python scripts/competition_check.py --app --tui` 在临时项目中给不同隔离会话分配同一个分页计算问题，核对完整测试、独立复核、重复补丁和双端展示。默认两次使用 Qwen4。经授权加 `--cloud` 时，Qwen4、Terra 和 Sol 各做一份，均由 Qwen4 复核。这里验证的是比较机制，同模型的独立复核仍可能有共同偏差。真实仓库的多策略实验另由 `candidate_check.py` 负责。

### 比较已有的隔离运行

在 `agentflow` 目录连接已启动的服务后执行 `python -m miao.cli quality --compare-run RUN_A RUN_B`。对应 `POST /v1/quality/contest`，请求体为 `{"runs":["RUN_A","RUN_B"]}`。选择 2 至 6 个互不相同、已完成、未发布且仍保留副本的独立隔离运行。任务原文、测试预设、Git 基线和初始文件映射必须相同。并行组成员及手工操作不参加此比较。

服务从运行事件中读取编辑和测试的审批、最后一次编辑后的全量检查及复核结果，核验当前隔离副本并排除已抵消的修改。比较只返回建议，不生成新补丁、不补做测试、不授予发布权限。若选中了方案，仍需核对差异并单独确认发布。

`miao.candidates.rank(rows)` 只比较调用方提供的公开证据。每行包含 `id`、`files`（每个变更文件的相对路径与最终 SHA-256）、`approved`、`test`、`review`，可附加 `issue` 和 `changed_lines`。下面是选取规则。

1. 同一运行须有实际改动、有效审批、全量测试通过、独立复核通过且无阻断问题。单文件定向测试不能代替全量结果。缺失的测试或复核填 `unknown`，不得合并不同运行的证据。
2. 对每份补丁，将全部变更路径与最终文件摘要按路径排序后编码为紧凑 UTF-8 JSON，再计算 `patch_sha256`。同内容只保留一名可选代表，重复项保留 `duplicate_of`，未审批项不能继承代表的资格。空文件集合不计为补丁。
3. 优先选择合格方案。证据相同时依次优先改动行数较少、文件较少和输入靠前的候选，缺失改动行数排在已知数量之后。返回 `ranked`、`distinct`、`duplicates` 和 `selected`。无合格候选时 `selected=null`，不回退到未批准或未通过的提案。

服务端与历史题使用同一个 `changed_lines` 函数，按修改前后的完整文本计数，保留换行差异。新增和删除按实际行数计，连续替换块取旧行数与新行数中的较大值，例如单行替换计一行。计数不依赖截断的预览。剔除相同首尾行后，若任一文件剩余两侧行数的乘积超过 4,000,000，整个候选的行数记为 `null`，避免在大量重复文本上做耗时匹配。

### 在固定历史题上生成独立候选

`candidates.v1` 使用上节四个 Python 与 Go 历史缺陷的盲测版本。首个候选 `baseline` 完整复用原始症状和公共指令。`caller` 从调用链入手，`boundary` 根据测试推断边界，`counterexample` 对比最小反例。提示中没有目标文件、出错函数、上游答案或其他候选的结果。每个候选使用全新的工程、隔离工作树、服务和会话。各候选串行生成，不共享上一轮模型上下文。

在工程根目录使用已安装 AgentFlow 依赖的 Python 环境。构建网关和 Rust 工具后执行以下命令。Windows 示例加载本机 Go、Git 等工具，实机模式还需本机 Strata 提供 `qwen4`。

```powershell
. .\local-toolchain.ps1
.\.venv\Scripts\python.exe scripts\candidate_check.py --case pointer_index --count 3 --output .runtime\candidate-offline.json --html .runtime\candidate-offline.html
.\.venv\Scripts\python.exe scripts\candidate_check.py --strata --count 3 --output .runtime\candidate-first.json
.\.venv\Scripts\python.exe scripts\candidate_check.py --strata --count 3 --compare .runtime\candidate-first.json --output .runtime\candidate-next.json
.\.venv\Scripts\python.exe scripts\candidate_report.py .runtime\candidate-first.json .runtime\candidate-next.json --output .runtime\candidate-paired.html
```

省略 `--case` 会跑四题，可用多个 `--case` 选择子集。`--count` 取 2 至 4，默认 3，按上述顺序选择策略。`--repeat N` 重跑整组选题 N 轮，每轮重新建立去重记录。`--explain` 将简短的不匹配片段或复核意见打印到本地终端，报告不记录这些原文。Go 预设为每个获准的独立工程设置私有编译缓存，首次编译会增加耗时。

不加 `--strata` 时使用固定生成和复核回复，真实执行审批、工具和项目测试。默认三次离线回复依次使用登记变体、上游解及重复变体，用于验证去重。此结果不能衡量 Qwen4 能力，也不能证明增加候选必然改善结果。

### 审批与真值隔离

- 先在独立目录验证父本触发指定失败、上游解通过。两项均成立后才请求候选。执行器与成员项目分离，模型和复核只看到父本项目及公开检查结果。
- 延用原题的整批审批要求。变更文件、源版本、唯一位置、完整结果字节及工作树都需核对。只执行与本地预审模板一致的内容和固定测试预设。不同提案如产生完全相同的已登记补丁，只对首次出现的补丁进行编辑与测试。重复者没有单独审批回执。
- 对未获准的提案也做去重统计。能唯一替换时，在内存中比较完整结果摘要。无法唯一重建时，只比较编辑批次的请求内容。只保留 `proposal.basis` 与 `duplicate_of`，不保存未登记的补丁内容或摘要。拒绝记录不占用后续合格补丁的执行名额。
- 排名只读审批、公开测试、复核、改动规模与阻断原因。冻结首个候选与多候选各自的选择后，再对已登记的不同结果运行隔离探针。选中结果若失败，按失败记账，不根据隐藏真值重选。`attempts[].ok` 反映公开流程，`truth` 保存独立验证结果。未登记实现未执行，其语义是否正确仍未知。

### 读懂结果

| 指标 | 口径 |
| --- | --- |
| `cases`、`evaluated`、`fixture_errors` | 已记录题数、完成判定题数和预检或验收异常。缺少预设、工具启动失败等验收中断会使脚本退出非零，不冒充模型错误 |
| `single_passed`、`selected_passed` | 首次方案和最终选择分别满足公开条件且通过隐藏断言的题数。成功率以 `evaluated` 为分母，所有提案都未获准的已验收题计失败 |
| `rescued`、`regressed` | 首次失败而多候选通过的题数，以及相反方向的题数。首个候选同时作为两种方式的共同起点 |
| `available_passed`、`missed` | 至少存在一个登记方案通过隐藏检查的题数，以及其中未能选中并通过的题数。供事后分析，不能给候选排位 |
| `distinct_proposals`、`repeated_proposals`、`repeated_refused` | 能比较的不同提案数、重复提案数及其中未通过字节核验的重复次数。缺少旧版拒绝提案证据的轮次单列为 `unmeasured_proposals`，不按报错相同推定补丁相同 |
| `distinct`、`duplicates`、`failures` | 通过字节核对的不同补丁数、跳过的重复执行数、各尝试失败原因。多个候选可能找到同一文件但提交相同的未登记写法 |
| `baseline_resources`、`resources`、`elapsed_s` | 首个候选、包含首个候选的全部生成与公开验证开销，以及含独立验收的总用时。计量或定价缺失时金额与 Token 只合计已知部分，连同覆盖调用数阅读 |

每题结束后保存 JSON 和可选 HTML。`--compare` 要求已完整验收的同模式、同题、同顺序、同策略与同轮数基线。首次或最终成功率下降、本轮有未通过或验收未完成时返回非零。事后汇总允许同一执行模式和策略组合的多份报告分别包含不同选题，逐份重算题库指纹，保留各次失败及重试，不覆盖原 JSON。重复输入同题会作为独立轮次统计。

这里使用有限的可执行字节集合，主要检验独立定位、生成、正确审批、公开证据选择与复核。通过率受该集合限制。隐藏验收不能测出未登记方案在任意真实用户工程中的正确率。

## 0.14.0 按失败信号追加候选

固定策略和既有 `candidates.v1` 报告保持兼容。加 `--adaptive` 使用 `candidates.v2`。每题仍先运行 `baseline`，其余策略按公开证据选择。`--count` 从固定次数改为每题允许的策略数上限。以下示例在 Windows 的仓库根目录运行。

```powershell
# 请先在 PATH 中提供 Go 和 Git
.\.venv\Scripts\python.exe scripts\candidate_check.py --adaptive --count 4 --output .runtime\adaptive-offline.json --html .runtime\adaptive-offline.html
.\.venv\Scripts\python.exe scripts\candidate_check.py --strata --adaptive --count 4 --max-calls 28 --max-tokens 165000 --output .runtime\adaptive-live.json --html .runtime\adaptive-live.html
```

每题使用原始父本。已获准的独立补丁若通过完整公开测试和复核，立即停止追加。隐藏验收不能撤销这次停止，也不会触发新一轮推理。未登记写法或公开检查失败时优先尝试边界策略，重复提案或复核拒绝时优先反例策略，其他范围或定位问题优先沿调用链检查。边界策略未能解决同类问题时优先反例。偏好策略不可用时，按原顺序选择剩余项。连续至少两次尝试都遭遇未登记写法时，用本题最少的已观测提案调用次数加一次复核估计后续开销。剩余调用不足这一估值则以 `short_runway` 提前停止。该估计可能放弃一次更快的成功尝试，策略版本 `public-v2` 纳入评测指纹。模型不会收到前一轮提案、审批理由或隐藏结果。未知操作和验收设施异常要求人工核对。

### 预算如何生效

| 参数 | 适用范围 | 行为 |
|---|---|---|
| `--max-calls` | 每题，默认 28 次 | 每次生成前检查，包含读取、修复、收尾和复核模型。测试进程与分词请求不计入此项 |
| `--max-tokens` | 每题，Strata 默认 165,000 | 使用与最终请求对应的本机分词计数，加上最大输出预留。超过余额时不发送该次推理。收到真实用量后按实际输入和输出结算 |
| `--total-calls`、`--total-tokens` | 同一命令的所有题与重复轮次，默认不设 | 每题取本题限额及全程余额较小值。额度用完保留已完成的结果，后续题显示 `skipped`，命令返回非零 |

每次测量用独立 Go 网关、进程内 AgentFlow 服务和 Rust 工具。用于准入的 token 计数来自 `/v1/context`，压缩会话时只采用最后一次测量。供应商实际计量可能与预估不同。模型缺少计量时不会把该次当作免费调用继续追加。离线固定回复没有 token 回执，不能显式指定 token 限额。模型次数限制仍然生效。离线首项刻意选择扩展的本地审核模板，核验一次成功即停的流程。

`attempts[].decision` 记录每次的动作、理由、剩余调用与 token 额度，追加时列出下一策略。`budget.refused_reservation` 记录未发出请求所需的预留量。`metrics.skipped` 是省去的名额数，不代表实际节省的 token 或费用。可比较首项和全部已执行候选的实际用量。`--compare` 拒绝策略、预算、题库、差分程序或执行模式不同的基线。新旧版本的授权模板和隐藏检查不同，跨版本数字只能用作观察。

### 哪些等价写法可以执行

`scripts/candidate_semantics.py` 使用上游父本和本地审核过的有限字面量生成完整文件，并核对摘要和替换范围。新模板包括数组下标的分组终止锚点、Go 负数分支中写入新浮点对象的求负、指针工厂调用与时间补零表达式。只在右侧分支加结束标记的正则仍会将 `01` 当合法下标，未列入审核清单。额外注释、未知调用、未授权路径等变化仍然阻止执行。模板匹配发生在修改工作树之前。

冻结公开排名后，先运行既有隐藏回归，再在私有探针目录中放入上游已修复源码及独立差分测试。验证上游版本通过、父本触发预期失败签名后，再对每份已经核准的独立补丁测试。两类测试都通过才算验收成功。

| 题目 | 每个实现的输入组 | 检查内容 |
|---|---:|---|
| `pointer_index` | 4,681 | 长度 0 至 4 的八字符字母表穷举，涵盖前导零、换行和非 ASCII 数字，另核对字典键 |
| `big_comma` | 84 | 4 种精度、3 种舍入方式、7 个数值，比较重复格式化输出与调用方对象状态 |
| `pointer_join` | 20 | 4 种前缀与 5 种后缀，核对对象、字符串、片段列表、拼接和除号操作 |
| `parse_clock` | 639 | 1 至 9 位小数秒，每种长度生成 71 组，比较最终时间对象 |

`equivalence.checks` 保存对照与补丁的测试回执，`truth[].regression_passed` 保留原隐藏断言结论。`selected_passed` 同时要求回归与差分通过。有限输入没有发现差异只能说明覆盖范围内表现一致。日常比较的 Python 语法树指纹忽略排版，但保留类型注释。指纹相同仅作阅读线索，不能替代执行审批、字节去重、测试或独立复核。
