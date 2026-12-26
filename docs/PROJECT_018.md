# v0.18.0 · 开源修复与监督实测

2026-12-25，Windows x64。所有开源仓库修复、补丁判定及接口迁移均使用本机 Strata 的 Qwen4 35B-A3B。云端协作只用独立的合成项目。

## 四个工作方向

1. [工作区](WORKSPACE.md)支持在干净的本地仓库新建、切换分支，保存项目指令并查看最近观察到的跨项目待办数及时间。项目指令仅用于确认路由的本机独立开发和规划，项目环境显示工具可用性。其他项目没有常驻轮询。
2. [智能监督](SUPERVISION_018.md)将真实替换与任务要求一起检查。Python 和 Go 增加语法证据，审计保留覆盖模型结论的原因。保持默认手动审批，智能监督仅限本轮隔离编辑。运行测试、回写、回滚需要单独确认。
3. [自主工程](ENGINEERING.md)增加 Python 类方法、重导出和参数绑定检查，Go、TypeScript 可发现部分已有调用与新参数个数不兼容的情况。联合检查定义与调用方，允许根据诊断继续修复。
4. [桌面端](APP.md)与[终端](TUI.md)可核对差异、活动、模型用量及任务输出。作业控制台跟随已有作业，不能任意输入系统命令。分支切换和项目设置写入从桌面发起。

## 小模型单独开发

| 任务 | 上游项目 | 成功 / 计划 | 严格通过率 | 解释 |
|---|---:|---:|---:|---|
| 历史修复，隐藏文件路径 | 3 | 2 / 4 | 50.0% | python-json-pointer 两例、go-humanize、parse |
| 跨文件历史修复，提示目标 | 2 | 1 / 2 | 50.0% | tomlkit、toml |
| 真实 Go 模块，注入缺陷，隐藏文件路径 | 6 | 6 / 8 | 75.0% | 固定版本、完整归档、每例一个改动 |
| 按任务汇总 | 11 | 9 / 14 | 64.3% | 110 次模型请求，536,970 个输入与输出 token |

只统计未提供目标文件的两组，结果是 8/12。只统计历史缺陷，两组共 3/6。不同组的难度、提示和验收条件有差异。这里的单位是选定任务的一次运行，不能解释为任意项目开发成功概率。没有把同一任务的测试数、静态分析或四模型协作计入分母。

- 先验收未修复版本能触发目标断言、参考修复能通过。Agent 在临时项目里定位、读取并提交修改建议。评测器独立核对授权文件和字节范围，通过后才执行，要求全量检查、独立断言、复核及完成状态同时通过。隔离副本仍可执行本机代码，仅适用于可信来源。
- `pointer_index`、`pointer_join`、`tomlkit_tables` 和 `noon` 的变体不在预核准字节范围，未执行，无法判定其行为是否等价。`eviction` 选错文件集合。五例全部计为未通过。这里的执行许可由基准脚本给出，与智能监督的正负标签分开。
- `secondary` 首次负对照标记被大量测试输出截断，未调用模型。把独立探针移到外部测试包后重跑，同一需求、目标、源码和通过条件，首次模型尝试通过。原始记录保留。汇总器只接受在模型调用前失效的对照补测。
- 历史版本、许可证与上游测试见[质量手册](QUALITY.md)。六份 Go 模块归档的版本、摘要与许可见[快照清单](../scripts/snapshots/MODULES18.txt)。camelcase 的原始发行版没有 go.mod，评测只在临时解压目录补上模块声明。新缺陷清单见[模块样本](../scripts/module_cases18.py)。

## 跨包改动与回归

- 在 8 个开源项目的指定调用点把可选新参数和必填新参数做成对照。8/8 个破坏性改动能定位指定位置，8 个兼容对照中没有报告接口冲突。只考察这 8 个标注点。详见[回归样本](../agentflow/tests/test_engineering_repositories.py)。
- 三个合成项目都让 Qwen4 先修改定义，再依据诊断补齐调用方。Python 类方法经包重导出后由别名调用，Go 使用跨包函数，TypeScript 使用模块导入。三个项目各修复一次，分别通过 unittest、Go 测试及 tsc，独立复核均通过。tsc 只代表类型检查。验收脚本检查预期修改后代行测试确认。

## 智能监督的独立测量

冻结策略后，审查了八个仓库中各一对未用于策略调整的提案。负例误批 **5/8**，正常提案通过 **8/8**。没有模型失效。误批涉及上午与下午标记、错误行列号、嵌套合并方向、缓存队列顺序、路径字符解码。对比之前一组首次误批 6/8 的提案，修订后再测为 3/8。两批题目不同，不能用来声称固定幅度的提升。

**建议保留手动审批。** 当前监督适合筛查局部风险，模型常把看似合理的同类参数顺序或映射判为正确。涉及行为契约、边界或数据保留时，核对具体输入输出并运行相应回归测试。前置规则、原始意见、正常代批率和各次复测见[详细评测](SUPERVISION_018.md)。

## 复测

从源码根目录启动，先按项目说明准备 Python 环境、二进制、Git、Go、Node 与 tsc，启动本机 Strata。使用独立输出目录。脚本顺序执行，避免引入并发排队。单项未通过可能非零退出，应检查 JSON 中的所有样本及未完成原因，保留失败记录。仅在对照无效且尚未请求模型时补测。

```powershell
$py = ".\.venv\Scripts\python.exe"
$dir = ".runtime\repeat18"
New-Item -ItemType Directory -Path $dir
& $py scripts/workspace18_check.py --shots "$dir/branches"
& $py scripts/interfaces18_check.py --output "$dir/v18-interfaces.json"
& $py scripts/discovery_check.py --strata --case pointer_index --case big_comma --case pointer_join --case parse_clock --output "$dir/v18-historical.json"
foreach ($item in "tomlkit_tables","toml_codec") {
    & $py scripts/multifile_check.py --strata --case $item --output "$dir/v18-$item.json"
}
& $py scripts/module_check18.py --strata --output "$dir/v18-modules.json"
foreach ($group in "audit","unseen","transfer","oss","holdout","dev") {
    & $py scripts/judge18_check.py --split $group --output "$dir/v18-judge-current-$group.json"
}
& $py scripts/assessment18.py --folder $dir --fresh --output "$dir/v18-summary.json"
```

随本版附带的独立证据目录中包含原始 JSON。若要重算本次完整历史记录，改用 `scripts/assessment18.py --folder <证据目录> --recheck secondary-control --final --output .runtime/verified.json`。脚本核对各轮样本指纹、固定分组、模型来源、对照和版本记录。重算后对比 `v18-summary.json`。调试过的题目今后只能用作回归，需要另外制作独立样本来估计新任务效果。

开源仓库均取自随包归档。使用临时目录能隔离工作树编辑，运行源码测试仍需要可信的本机环境。云端命令另见[合成项目联调](ENGINEERING.md)，不在上述复测流程内。

## 四模型合成联调

最终一次通过 Go 网关调度四个模型。gpt-6.2-sol 提供改动顺序和约束，k3.2-flash 提供测试输入，脚本独立计算期望值。Qwen4 负责本机编辑、监督、修复和首轮复核，gpt-6.1-terra 对同一份交付证据独立复核。OpenAI 两个模型经 `127.0.0.1:10808`，Kimi 使用官方海外端点。两次副本编辑获得代批。改定义后诊断出两处调用不匹配，自动修复一次。App 与 TUI 核对同一待审测试，验收脚本再确认执行、回写和回滚，检查原始字节恢复。

四轮联调共三次完成，另一次在首个编辑提案处因未获得有效本机结论转人工，未执行测试。联调报告 `integrated`、`release`、`shipped`、`acceptance` 均保留，按运行顺序列出。`shipped` 只是中间记录的文件名，最终结果见 `acceptance`。另一次纯本机分步验收把修改定义误判为漏改其他文件。现按工程事件中的已改文件和任务规定的步骤判断，保留联合交付检查。

三次完整联调的网关计价分别为 2,392、2,438、2,439 微美元。未完成轮保留 Sol 输入 90、输出 48 个 token，按测试配置另计 660 微美元。合计约 0.007929 美元，不含未定价的 Kimi、本机推理或其他运行。供应商实际账单可能不同。
