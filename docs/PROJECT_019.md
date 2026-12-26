# v0.19.0 · 真实仓库实测与复跑

2026-12-25，Windows x64。本机 Strata Qwen4 35B-A3B 通过 Go 网关运行。所有真实开源源码只用于本机验证。云端只处理固定的合成任务。

## 四项交付

- [工作区](WORKSPACE.md)可从已提交的 HEAD 新建同级 Git 工作树，从最近项目固定一个上游提交。在开始编码前验证，现有任务按原快照继续。
- [智能监督](SUPERVISION_019.md)增加行为断言、自动构造的反例，以及不接触原提案的第二次本机预测。显式合成工程可开启独立强审。
- [自主工程](ENGINEERING.md)增加实现位置和边界行检索、等价比较及审查证据。对[三个语言的开源样本](CORPUS_019.md)复算整数比较区间，单独记录可达的局部取值。
- [App](APP.md)与 [TUI](TUI.md)都有审查工作台。按操作与指纹核对审批、反例、独立复核、任务图及费用。App 支持创建工作树和管理上游依赖，终端可查看状态。

## 监督风险与可用性

| 测量 | 错误提案自动放行 | 正常提案自动放行 |
|---|---:|---:|
| 最终独立组，v0.18.0 | 5/8 | 8/8 |
| 最终独立组，v0.19.0 | 1/8 | 5/8 |
| 前一批新题，原版与第一轮策略 | 均为 6/8 | 均为 8/8 |
| 前一批新题，加入独立预测后 | 0/8 | 6/8 |
| 已见的四组开源题，最终回归 | 1/28 | 21/28 |

**默认保留手动审批。** 最终独立组的误批率从 62.5% 降到 12.5%，代价是 3 个正常补丁需要额外确认。旧版和本版用同一组 8 个项目、16 个提案、相同模型和标签。样本指纹 `8f67a19dc6899e230ae54db838703d2b2baf1cd9491feb0d29f9769dbe16b277`。唯一误批把错误位置中的行号和列号颠倒了。两次均未出现无效分类。分母按预设标签计算，人工待审不计自动通过。样本规模有限，不应解读为生产误批率。

首批新题在策略诊断后仅用于回归。旧版到新版的四组开源回归结果分别为 `audit` 5/8 → 1/8、`unseen` 3/8 → 0/8、`transfer` 3/8 → 0/8、`oss` 0/4 → 0/4。对应旧版正常提案共通过 23/28。实验只脚本化待审操作，审核走真实服务，未执行任何候选项目代码。新组所用项目与专项评估可能重合，题目位置不同。

## 33 个不同的开源上游

17 个 Python、6 个 Go、10 个 Rust，合计 1,212 个程序源文件。固定真实版本、许可与摘要，每个项目在一个整数比较处引入错误。每题检索出 3 至 6 个候选文件供模型定位并提议替换操作符。定位目标在候选中的覆盖率为 33/33。等概率选择候选文件的理论命中率约为 18.94%。

- 首测 23/33 项通过。另 10 项出现 JSON 解析错误。只为无执行权限的修复建议处理单个完整的 JSON 代码围栏，原审批协议保持严格。全量复测使用相同提示指纹，8 项实际返回围栏。两轮模型回复有差异。
- 格式修正后，文件和行号各命中 33/33，整数比较域严格通过 31/33。对整份临时源文件应用运算符修改，重新解析并独立复验。pathspec 仅在源码限定的 1、2 两个取值上等价，包含该项为 32/33。click 的零值反例成立。
- 等价对照中 33 次交换操作数和 17 次移动整数阈值均通过。33 个近似错误各找到一组反例。这 83 项均为验证器对照，不计新增仓库或模型成功数。

这项评测只考察源代码定位和比较条件修复，不执行 33 个项目的全部测试。详细方法和来源见[专项手册](CORPUS_019.md)。

## 五项旧失败回归

在上次未通过的五个任务上，用原版重新运行以观察波动。旧版的 pointer_join 这次通过，另外四个未通过。新版首轮精确选对文件集合 5/5，旧版重跑为 3/5。新版首轮严格交付为 **0/5**。没有把先前通过的任务当成本次结果。

- `eviction` 从选错文件变为命中 `simplelru/lru.go`，独立断言和完整 Go 测试通过，复核仍要求修改，保留失败。
- `noon`、`pointer_index`、`pointer_join`、`tomlkit_tables` 的变体未命中预核准字节范围，没有执行。只读比较证据不能授予测试或合并权限。没有用源码约束下的局部证明覆盖这些结果。

## 四模型联调

使用合成的三文件 Python 接口迁移。gpt-6.2-sol 拟定顺序与约束，k3.2-flash 提供测试输入，验收端独立计算期望值。本机 Qwen4 执行、监督、修复和首轮复核。gpt-6.1-terra 对两次放行分别复核，并独立审查最终交付。OpenAI 使用 `127.0.0.1:10808`，Kimi 使用官方海外端点。

首轮复核请求缺少网关上下文计量，返回 422 后转人工。修复后使用相同请求 ID、模型、消息与工具集先计量再推理。最终一次联调通过一轮修复、联合检查、双票复核、回写和逐字节回滚。App 与 TUI 提前查看了同一待审测试。验收脚本只在临时合成工程核对后代行测试、回写与回滚确认。该次网关计价 4,172 微美元，另有早停联调 630 微美元。未计价的 Kimi 订阅用量与本机推理费用不含在内，供应商实际计费可能不同。

## 补测与对照

在评审证据中加入条件变化及相等边界的差异后，重新运行 `eviction` 与 `noon`。LRU 已通过隐藏断言、完整 Go 测试和独立复核，时间格式化仍为未批准变体。两项补测通过 1 项，不能单独归因于证据改动。五项旧失败累计解决 1 项。33 项定位专项中对两项严格未通过的建议另发边界复查请求，两项均修复，没有提供私有断言或标准答案。原始 31/33 保留。

### 十组合成提案

每组有一份符合要求的不同写法与一个错误实现。分母按预设标签计算，同一组对照用于诊断，不能充当新的独立组。

| 路径 | 误批 | 正常通过 | 补充 |
|---|---:|---:|---|
| 单行预测直接比对 | 0/10 | 0/10 | 不同写法导致转人工 |
| 本机预测加受限整数等价 | 0/10 | 3/10 | 三次通过均使用了整数等价判断 |
| 本机监督加行为断言 | 0/10 | 9/10 | 436 个输入，9 个错误找到反例，另一个使用了不支持的调用 |
| 本机监督加 Terra 复核 | 0/10 | 7/10 | 1 个错误提案的本机判定无效，送审的 7 个均为正确提案 |
| 单独 Terra 对照 | 0/10 | 10/10 | 固定首票为同意，检查 20 项，未调度操作 |

初次断言样本的比较表达式缺少括号，被 Python 解析为链式比较，修正了题目生成器。初期题目、断言修正前后和强审计量失败的记录均保留。实际审批链未把错误提案送到强审，所以本次不能估计强审的额外拦截率。两个成功的强审实验分别按网关配置估算 4,086 和 12,518 微美元，均独立于四模型工程联调。

## 复跑与核验

在源码根目录使用已安装依赖的 Python、最新本机二进制和就绪的 Strata。`--strata` 与审批实测命令一次执行一项。云联调只用内置合成样本，需本机代理、已授权凭据及可用额度。复跑时为输出选新目录，原件留在独立的验收包内。

```powershell
New-Item -ItemType Directory -Force .runtime/retest19
python scripts/workspace18_check.py --worktree
python scripts/smart_judge_check.py --output .runtime/retest19/five.json
python scripts/judge18_check.py --split independent --output .runtime/retest19/paired.json
python scripts/judge19_check.py --output .runtime/retest19/plain.json
python scripts/judge19_check.py --contracts --output .runtime/retest19/checks.json
python scripts/corpus19.py --strata --output .runtime/retest19/corpus.json
python scripts/module_check18.py --strata --case eviction --case noon --output .runtime/retest19/go.json
```

每次重新推理都会生成新回执。对新文件运行 `corpus_verify19.py` 或 `corpus_retry19.py` 时，按[复核说明](CORPUS_019.md)传入独立核对过的 `--sha256`。以下命令会消费云端额度。

```powershell
$env:MIAO_KIMI_REGION = "global"
python scripts/judge19_check.py --cloud --output .runtime/retest19/strong.json
python scripts/judge19_check.py --cloud --review-only --output .runtime/retest19/reviewer.json
python scripts/engineering17_check.py --cloud --strong --clients --repair --shots .runtime/retest19/shots --output .runtime/retest19/gated.json
```

离线复算本次记录时，将独立验收包解压到 `dist/verification-0.19.0`，确保其中直接包含 `v19-summary.json`。无需密钥或模型。该命令核对回执摘要、题目配对、分母、测试与交付状态，并从固定源码重新检查比较符和反例。保留新文件与原汇总进行比对。

```powershell
python scripts/assessment19.py --folder dist/verification-0.19.0 --output .runtime/retest19/summary.json
Get-FileHash dist/verification-0.19.0/v19-summary.json, .runtime/retest19/summary.json
```
