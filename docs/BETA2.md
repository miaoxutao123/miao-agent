# MiaoAgent 1.0 Beta 2

2026-12-25 · 架构 v1.21 · Windows x64 · 单用户可信仓库试用

本版优先改进小模型从定位到提交补丁的过程。在隔离项目上让本机 Strata Qwen4 先读符号索引，再查看函数和直接调用关系。Go 网关负责模型和计量，AgentFlow 组装提案、记录策略切换及审批，Rust Runner 复核实际文件与授权。

## 使用

解压便携包后用 `Miao.cmd`、`Miao-TUI.cmd` 或 `Miao-Both.cmd` 启动。源码用户按 [README](../README.md) 配置本机工具和服务。以下例子在 CLI 已连到本机 AgentFlow、项目已配置 Qwen4 时使用。隔离 Python 修复仍从 CLI 或 API 发起，桌面和终端均可审查。

```powershell
python -m miao.cli send fix "费用计算在免费额度处提前收费，请核对调用方并修复边界" --isolated --python-repair
```

- [调用分析和控制流](SOURCE_BETA2.md)会在同一版本内解析静态调用，最多补充 4 个直接关系。局部修改不能悄悄改变未修改语句的分支归属。重构整段流程时必须显式覆盖对应语句。
- 局部格式失败允许切换一次编号多块编辑。仍失败时交回普通隔离流程。首批提案待审和派发前会重新检查源集，即使只改了调用方也会拒绝旧提案。发布单独授权。
- [客户端](APP.md)和 [TUI](TUI.md)展示函数定义、实际调用位置、版本与失败原因。双文件实机样本在定位两处定义后补入调用者 available。两次读取、一次编辑和两次人工授权，隔离测试、复核通过，原项目保持原样。
- [插件 SDK](PLUGIN_SDK.md)新增 `rehearse`，用既有输入回放新清单。兼容升级通过，收紧 maxLength 后能指出失败样例。演练阶段不执行插件。SDK 协议仍为预览。

## 实机结果

| 测量 | 结果 | 适用范围 |
|---|---:|---|
| 新位置首轮 | 6/8 | 8 个真实开源项目，人工植入局部缺陷 |
| 对首轮失败重提 | 1/2 | 只有失败项，首轮保持不变 |
| 调整数量范围策略后诊断 | 2/2 | 已看过失败样本，单独计分 |
| 七项历史缺陷首轮 | 3/7 | Beta 1 同题 2/7，任务已用于调优 |
| 额外历史回归 | 2/2 | 已有项目中的另两对父提交与修复提交 |
| 智能监督误批 | 0/6 | 6 对有显式断言的合成任务，正常自动放行 5/6 |

### 新位置盲测

[冻结方案](BLIND_BETA2.md)使用 153 个 Python 实现文件，限定原始问题和受损源代码作为模型输入。目标位置、正确版本、独立输入和错误对照均不进入模型提示。首轮定位和起草合计 71,725 个令牌。h11、mdurl、PyYAML、Starlette、Colorama、Click 恢复原始文件。Markdown 围栏问题第一次把字符比较误认为长度条件，重提通过。HTTPX 第一次改了标签，重提又多加了一条分类映射，均未通过。

开发者看到上述失败后，调整了数量约束定位策略。长度、上下限和数位问题保留完整编号窗口，要求追查计算及边界，并保留无关映射。两项重新诊断均恢复原始字节。此前的首轮与重提以各自策略版本复算，不能用诊断结果替换。

独立行为表共 13,903 组输入。八个原始表达式和八个已知等价写法全部符合，八个错误变体均找到反例，八个含额外调用的表达式被拒绝。只对允许的表达式使用受限解释器，模型输出不作为程序执行。该成绩仅覆盖规定的行为输入域，未运行八个项目的整仓测试。

### 历史提交与整仓验证

原有七项历史任务沿用原始题干、提交对和整文件准入范围。TinyDB 通过 216 项，Tomli 通过 13 项，TOML 布尔分支通过 20 项，另有两项跳过和一项预期失败。PathSpec 脱字符、TOML 引号表名、TOMLKit 切片与舍入的候选均未准入，未执行未经认可的代码。历史脚本返回非零表示仍有未解决任务。

[扩展历史回归](HISTORY_EXTRA_BETA2.md)中，JSON Pointer 和 parse 都匹配预审过的另一种写法。隔离使用对应可信版本，分别通过 28 项和 98 项，后者另跳过 1 项。两个父版和额外负对照都能复现故障。已用独立临时目录从原回执重新构造并复测。这里的两个项目以前已有其他验收记录。

## 智能监督

任务可将明确约束放在单独一行，例如 `assert fee(n) == (0 if n <= 0 else n*3)`。智能监督读取修改后的受限语法树，支持提前返回、if/elif/else、条件表达式、链式比较和短路条件。未覆盖路径、外部调用、歧义函数或无法验证的约束均转人工。现阶段不解释任意循环、带状态的分支、动态派发与副作用。

只在单整数、自变量直接比较常量、各返回分支为整数仿射式或布尔判定的子集上使用分段核验。合并两侧分界点，逐个检查边界和区间内样本。每个非单点区间的两个不同整数足以确定这一区间内的一次函数。其它受支持表达式保留有限样例语义。程序检查不直接赋予写权限。实际投票中模型曾误读一份正确的区间判断，当前保留其原始意见和人工复核状态，在界面说明分段断言结果。

## 四模型联调

空工作区、不提供工具。GPT-6.2-Sol 选择依赖顺序，K3.2-Flash 提供额度与手续费，Qwen4 选择两处计费表达式，GPT-6.1-Terra 复核。独立程序检查九个组合，唯一匹配的组合通过从 -10 到 120 的全部 131 项。此任务检验模型间接力与有限候选选择，完整仓库仍由本地模型处理。

首次 Kimi 直连建连失败。改用临时代理配置后，第二次在本机模型的返回格式处停止。缩短本机题干并严格解析有界整数数组后，第三次四个模型全部通过。所有 OpenAI 调用均经 127.0.0.1:10808，最终 Kimi 也临时使用同一代理，常规配置保持不变。三轮网关记录共 1,230 微美元。Kimi 订阅没有记录按次费用，最终以供应商计费为准。

## 运行与升级

基础回归包含 652 项 AgentFlow 测试、Go 测试与 vet、29 项 Rust 工具测试、4 项状态测试和两种离线演示。开发中有后续修改，最终按范围重跑 85 项专项测试，数字有重叠。本机 Strata 基础 12/12、能力 16/16，另通过编码、恢复、进程生命周期与实机双端编辑和回滚测试。

TUI 60 项、SDK 7 项、桌面宿主 7 项与 Edge、WebView2 场景通过。曾有一次 Textual Pilot 模拟点击越界，完整复跑及四个点击场景均未复现。升级测试使用[临时数据库和 Beta 1 固定源码包](UPGRADE_BETA2.md)，验证原票拒绝、旧库读回和恢复隔离。网关仅模拟最小请求表。签名、全新系统账户安装和真实网关账本迁移仍待验证。

### 复算与复测

验证包单独解压，保留同名 `.drafts` 目录。里面是公开样本对应的候选 JSON，仅用于核对位置、文件版本与行为，不得拿来当命令执行。复算只需同版本源码与依赖或内置 Python。`--folder` 指向包含 b2-summary.json 的目录。

```powershell
python scripts/assessment_beta2.py --folder dist/verification-1.0.0-beta.2 --output checked.json
python scripts/plugin_sdk.py selftest
```

以下为独立实机命令，在已构建的源码环境里使用新的输出名串行运行。重提只在有未通过项目时需要。当前版本包含诊断后的修正，结果可能不同于封存的首次盲测。最后一条需在网关配置两个云提供商并显式授权费用。

```powershell
python scripts/blind_beta2.py --strata --output .runtime/new-blind.json
python scripts/blind_beta2.py --strata --retry .runtime/new-blind.json --output .runtime/new-retry.json
python scripts/history_beta.py --output .runtime/new-history.json
python scripts/history_extra_beta2.py --strata --output .runtime/new-extra.json
python scripts/history_extra_beta2.py --verify .runtime/new-extra.json
python scripts/judge18_check.py --split branches --output .runtime/new-votes.json
python scripts/python_repair_check.py --output .runtime/new-pair.json
python scripts/branches_team.py --kimi-proxy --output .runtime/new-team.json
```
