# v0.20.0 · 工程实测与复跑

Windows x64，2026-12-25。本机推理由 Strata 运行 Qwen4 35B-A3B。历史仓库、独立盲题和跨语言源码都只在本机处理。通过 Go 网关访问云模型时使用固定合成输入，OpenAI 经 127.0.0.1:10808 代理。以下实验独立计分。

## 位置与行为审批

[真实审批驱动](../scripts/judge18_check.py)向隔离服务提交单次修改，检查批准前后真实副本、暂存操作和请求记录。提案由脚本构造。监督由实机模型判断。分母按预设标签，转人工和无效判定都不算放行。

- 对应上版旧独立题重跑，行列字段颠倒已转人工。旧题误批 0/8，正确提案自动通过 5/8。
- [合成任务和调用位置](../scripts/semantic20.py)中的十二组合成任务，上版与本版均为误批 0/12、正常通过 10/12。本版 1 个错误提案首审未返回有效 JSON，按人工处理。
- 新位置中 Starlette 的 `config.py` 按原规则始终需人工审批，进入模型前即被拒绝。保留旧版首轮 21 条结果，对缺失的最后一项补测。同样的 11 个可审批项目共 22 项，上版误批 10/11，正常 11/11。本版加入语义证据后的初测仍误批 11/11，正常 11/11。原因是调用片段与元组解包没有进入独立预测。补齐后误批 0/11，正常 10/11。这些题已用于诊断。
- [另一组 12 个项目](../scripts/blind20.py)由独立的 Agent 冻结位置与行为，使用成对提案。指纹 `d488626e6d8bac45d44fcdb8ad40d5df3d0e9f45cfa327e546a7ea6ffc350dc5`。出处可能与其他组重叠。项目数量不跨组累加。

## 历史缺陷方法

[七项新增评测](../scripts/history20_check.py)采用五个开源上游的完整历史提交。每个父提交和相应修复提交均保存在源码包内，含原许可。可在[清单](../scripts/snapshots/HISTORY20.txt)核对仓库、Git 提交号、ZIP 与许可证 SHA-256。取得每个提交的 GitHub 归档时使用 `https://codeload.github.com/所有者/仓库名/zip/提交号`。归档解压检查路径与原始提交，测试时使用临时目录。

| 上游 | 历史问题 | 适配说明 |
|---|---|---|
| TinyDB | 当前目录创建空父路径 | 仅关闭可选覆盖率参数 |
| PathSpec | 方括号开头脱字符否定 | 以原文件恢复行为，不改版本、注释与发行记录。按 Git 记录跟踪忽略文件 |
| Tomli | 非字符串异常类型和说明 | 在两侧使用相同 src 导入路径 |
| uiri/toml | 带前导点的引号表名、错误大小写布尔值 | 固定旧规范测试资料。Windows 两侧均失败的路径分隔符测试按已知错误严格 xfail，意外通过也视为失败 |
| TOMLKit | 表数组切片赋值、无精度舍入 | 测试子模块按四个提交共同引用的 08ed8697 固定。舍入验收只检查运行时语义，不含静态类型重载 |

先运行参考实现、父版负例、私有行为探针与变更后的上游回归，再运行原项目预设测试与交付复核。离线初次执行时发现一个被 Git 忽略的已跟踪文件和两项额外的定向测试。修复验收器后，三个初测失败项复跑通过。定向测试仍须完整匹配预设路径，并继续执行完整测试。离线脚本化提案 7/7 只验证测试流程。

[前四项失败](EQUIVALENCE_020.md)保留初测、独立重提、范围约束及源码定位的各轮记录。这些任务与新增历史回归分开计分。

## 当前任务与独立盲测

| 范围 | 错误提案放行 | 正常提案放行 | 无效判定 |
|---|---:|---:|---:|
| 同题基线 v0.19.0 | 6/12 | 8/12 | 0 |
| v0.20.0 新位置首测 | 2/12 | 5/12 | 0 |
| 首测记录追加确定性规则回放 | 0/12 | 5/12 | 沿用原判定 |

新位置误批率从 50% 降到 16.7%，正常自动通过率由 66.7% 降到 41.7%。这里评估的是固定的十二对提案，无法推定部署环境的真实误批率。复核是独立请求，本机使用的基础模型仍相同。正常通过减少的原因包括模型误解、等价写法不一致及输出格式偏差。默认仍为手动模式。

检查首测后才补充两类确定性反例。在时间换算中，1,000 秒被错误换算成了 1 毫秒。在非负整数向上取整中，8 位被错误换算成两个字节。新增规则用完整上下文的有限片段检查显式输入与显示单位，以及整数加偏置再作整除的子表达式。回放只收紧原有同意票。它未产生新的模型判断，不能计作独立盲测成功。

## 两个仓库的联合验证

Python 与 Go 分别建立两个临时 Git 仓库，依次执行上游和下游检查。下游实际导入或编译已固定的上游。实测通过重启后核验、发生新提交后失效，以及上游失败不运行下游。补测识别了只有上游测试、下游没有自身测试的情况。完整操作见[工作区手册](WORKSPACE.md)。

## 复跑入口

在源码包内配置本机运行时并构建二进制。控制实验不请求模型。使用空目录保存输出，模型任务逐条运行。切勿将真实项目声明为合成项目。

```powershell
New-Item -ItemType Directory -Force .runtime/retest20
python scripts/workspace20_check.py --output .runtime/retest20/python.json
python scripts/workspace20_check.py --go --output .runtime/retest20/go.json
python scripts/history20_check.py --output .runtime/retest20/control.json
python scripts/history20_variants.py --output .runtime/retest20/variants.json
python scripts/repair20_check.py --output .runtime/retest20/repairs-local.json
python scripts/judge18_check.py --split blind20 --output .runtime/retest20/blind.json
python scripts/repair20_check.py --strata --output .runtime/retest20/repairs.json
python scripts/history20_check.py --strata --output .runtime/retest20/history.json
python scripts/history20_retry.py --input .runtime/retest20/history.json --output .runtime/retest20/retry.json
```

本版首次对照使用旧版独立重试策略，复跑可为 `repair20_check.py` 增加 `--independent-retry`。默认重试现在按具体拒绝原因选取策略。定位与收窄的后续实验保留为独立回执。批准的候选还需真实的子项目测试、独立验证和复核才能计入严格交付。

仅以下两项会请求付费云端模型。使用自有测试凭据，网关预设约束 OpenAI 使用本机 10808 代理。第二项的临时界面测试依赖原生桌面和开发工具。

```powershell
$env:MIAO_KIMI_REGION = "global"
python scripts/judge19_check.py --cloud --risk --output .runtime/retest20/risk.json
python scripts/engineering17_check.py --cloud --risk --repair --clients --shots .runtime/retest20/screens --output .runtime/retest20/cooperation.json
```

## 按风险选择复核人

六个合成任务全部走到预期分支。明确字面量和单个运算符替换由本机处理。换算与边界调整由本机首审后交给 Terra 独立复核。错误倍率与额外副作用转人工，没有消耗云端复核。这个小样本检验路由和实际审批结果，未测出强审在真实仓库中的误批率。

四模型联合项目第一次在网关中断时停止，第二次的独立复核因缺少文件读版本和检查阶段而要求人工确认。补上本轮授权路径内的读版本证据，保留复核否决权和命令审批。第三次运行的步骤为

1. GPT-6.2-Sol 确认接口迁移顺序，Kimi K3.2 Flash 提供合成输入。OpenAI 使用本机 HTTP 代理，Kimi 使用海外入口直连。
2. Qwen4 改动 `pricing.py`，本地检查检出两个遗留调用方。Qwen4 在 `invoice.py` 和 `preview.py` 一次修正。两次提案均经过 Terra 的独立审批，两次首审均为 Qwen4。
3. App 和 TUI 读取同一个运行测试的待审批操作。脚本在临时项目内按已知指纹授权，完成全量测试并取得 Qwen4、Terra 的两张通过票，最后回写再还原。成功轮网关记账为 4,855 微美元，未合算前两次、路由专项或外部订阅。实际账单以服务商为准。

## Go 标准库的两种原生重写

本机 `go1.27.5` 的 `GOROOT/src` 递归计得 8,098 个 Go 文件、2,988,808 个换行符。取 `image/color` 的正反颜色转换、`image` 的规范化矩形交集面积与 `time` 的公历日序，重写四个数值入口。日期限 1 至 9999 年的合法日期，颜色输入每通道 8 位，坐标绝对值不超过一百万。按固定种子独立生成随机向量和 81 个边界向量，直接调用 Go 标准库作为参照。没有自动转译，也未迁移整套标准库的 API、分配、并发或错误处理。

[提案脚本](../scripts/port20.py)使用本机网关，模型只收到目标签名、任务和原函数。修正阶段另给出已审阅的错误诊断和必要的语言用法。没有把测试期望值交给模型。汇总时按完整函数、请求号和源码摘要合并多次生成。`merge` 只保留每项最后一次完整结果。执行前需审查每个函数的代码并固定整份 JSON 的摘要。临时目录仅用于分开构建，不提供系统级安全隔离。

`scripts/port20_verify.py` 重新生成 Go 参照。Rust 编译本机二进制，Blood 使用 [0.0.23 虚拟机](BLOOD.md)。以下命令需在不同的新输出目录运行。先审查提案，若源码不可信请停止。第二行需要填入已经核对过的摘要。

```powershell
python scripts/port20.py --language Rust --output .runtime/retest20/port-rust.json
python scripts/port20_verify.py --receipt .runtime/retest20/port-rust.json --reviewed-sha256 "已审摘要" --count 16384 --output .runtime/retest20/check-rust.json
```

Blood 改用 `--language Blood`、`--count 64` 和独立输出文件。可用 `--case` 指定单个函数，`--feedback` 指向按函数名保存的 `{"code": "...", "diagnostic": "..."}` 对象映射，`--lesson` 指向语言笔记。实测的示例、源代码和诊断随验证包保留。

### 差分结果

| 实现 | 首次结果 | 诊断后 | 最后验证 |
|---|---|---|---|
| Rust 原生 | 65,617 个输入中 2 个颜色通道溢出 | 重提 RGB 转 YCbCr，在打包前限制通道范围 | 原 65,617 个全部匹配。另用 Blood 相同的 337 个输入复跑，Go 结果摘要相同 |
| Blood VM | 一元 `^` 语法失败，未执行 | 给出独立的工时函数用法示例。第二轮将十六进制乘数错写为十进制 1052673。再修时重复加了低位，仍有反例。第三次修正保留原乘数 `0x10101` | 1 个未缓存的 VM 测试执行 337 条断言，全部通过 |

各次修正均由 Qwen4 提供整段函数。复测用同一批向量，属于诊断回归。Blood 的独立小样例还确认了类型错误和算术错误均会失败，修复后 4 条断言通过并生成 31 个 LLVM IR 分片。缺少本机 Windows SDK 与 MSVC 链接库，未验证原生二进制性能。参见 [Blood 工具说明](BLOOD.md)。

## 四项旧失败的恢复过程

| 任务 | 首轮 | 追加实验与结果 |
|---|---|---|
| JSON Pointer 拼接 | 通过 | 非原样写法通过隔离验证，项目 28 项 |
| JSON Pointer 索引 | 未准入 | 收窄修改并重新提案，项目 27 项通过 |
| Go 正午格式化 | 通过 | 非原样写法通过隔离验证，另核对 24 小时和两种显示格式 |
| TOMLKit 双文件 | 未准入 | 先后尝试收窄范围、锚点定位、条件与接收者约束。独立模型已作出正确判断，但再次抄写时耗尽调用步数。复用该表，绑定读取摘要后组装一次提案。834 项通过，2 项为两侧均有的既有失败，新增失败为 0 |

首次通过 2/4，首组含两次失败后的独立重试共六次候选运行。全部追加实验后四项均有可验收的修复记录。最后一项重用同一份推断，不重复计为新推理。上游历史任务三项，Go 注入任务一项。所有工作仅在临时副本中完成，没有向上游提交补丁。

## 新增完整历史任务的实机结果

七项本机首轮均提交到预期文件，TinyDB 一项通过并收集 216 项测试。其余五个完整文件未命中经审查的内容，一个未匹配旧文本。首轮的部分拒绝项仅有路径和诊断，无法据此确定全量文件是否等价。后续诊断补存候选摘要与提交编辑数。六个拒绝项独立重提均未达到交付条件。旧文本不匹配两项，候选未准入三项，舍入任务中同一文件包含多个编辑段一项。

另用公开父版中的人工位置和输出形状测试三个任务。模型只生成新内容。PathSpec 通过 83 项跳过 8 项，TOML 布尔大小写通过 20 项跳过 2 项和预期失败 1 项。带引号表名的判断条件在只有一个字符时仍会提前退出，未准入。该轮 2/3 仅表示有人工定位辅助的能力。PathSpec 另有三种手写等价表达式通过隔离验收，错误对照在感叹号处被截获，不能追认之前的未执行候选。

新增历史题、辅助定位和旧题不合并计算。运行下列命令可重做局部恢复实验。`--truth` 若没有完成提案，仍可能留下已完成状态表，确认其存在后才能复用。

```powershell
python scripts/repair20_check.py --strata --narrow --case pointer_index --output .runtime/retest20/index.json
python scripts/repair20_check.py --strata --truth --case tomlkit_tables --output .runtime/retest20/truth.json
python scripts/repair20_check.py --strata --assemble --decision .runtime/retest20/truth.json --case tomlkit_tables --output .runtime/retest20/assembled.json
python scripts/history20_guided.py --strata --output .runtime/retest20/guided.json
```

## 离线复核

本地交付目录 `dist/verification-0.20.0` 包含可直接打开的 `index.html`、截图、原始回执、最终函数、Go 许可与摘要。版本对应的源码包中含历史样本和验收器。将独立验证包解压后，在源码根目录运行以下命令。`--folder` 指向解压出的验证目录，输出可与原始 `v20-summary.json` 比对。

```powershell
python scripts/assessment20.py --folder dist/verification-0.20.0 --output .runtime/recomputed20.json
python scripts/plugin_sdk.py selftest
```

[离线复算器](../scripts/assessment20.py)检查 48 份输入记录，验证任务指纹、前后版本、测试和审批状态，并按历史记录重新汇总。它不执行收据里的程序，不发起模型调用，也不能独立证明原始记录的签发方。开发者工具见[插件 SDK 预览](PLUGIN_SDK.md)。
