# Beta 2 开源仓库盲修复

[运行脚本](../scripts/blind_beta2.py)从本机已固定的 [Corpus 19](CORPUS_019.md) 公开发行快照中选择 8 个 Python 项目、各 1 个新位置。源码来自真实项目，缺陷由本轮人工植入，**与历史提交修复分开统计**。仓库可能在以往评测中出现过，不能由本组结果推断模型对这些项目毫无先验知识。

## 先冻结再推理

冻结指纹为 `4e35c68c97995f6c33adffe34c4ba4025bd525b22e3c35828e8d0e770eeed858`。它绑定来源清单、每项的自然语言问题、变异后整组实现文件、目标位置、原始完整文件、独立输入输出表及正负对照。脚本启动时重算指纹，不一致即停止。每次启动也会先检查对照。

模型入口只有 `miao.source_patch.propose`。首轮输入是自然语言问题和该快照的 Python 实现文件。定位请求只列源码中抽取的符号索引，拟稿请求读取选中函数及依据源码解析的上下文。隐藏位置、原始版本、行为判分、反例和测试文件均不送入模型。首轮与第二轮的提示摘要可通过同版定位和拟稿代码从受损源码重新构造。复算之前请保留相同版本的 `source_patch` 与依赖分析器。

第二轮只处理原回执中的失败任务，附加统一的重新定位和最小修改提醒，采用行号编辑。脚本将原回执摘要写入第二轮的 `prior` 字段。第二轮条件成功率的分母只含首轮失败项，不能加到首轮成绩中。

## 受限行为验证

每份草稿必须绑定唯一旧文本和行号，只能改变指定表达式。脚本重建完整新文件，核对表达式前后所有字节并进行语法解析。表达式只支持受限的整数、已绑定名称、比较、负号、逻辑非、加减乘和整数除法。点分名称作为输入表的键处理。函数调用、额外语句、注释、未登记变量及其他运算符都不会进入解释器。**模型生成的文件不会导入、执行或写回仓库。**

判分器按事先独立构造的输入表逐项比较结果与类型。`original` 表示整个文件恢复到原始字节，`equivalent` 表示另一种写法在该输入表上完全匹配。通过只能说明有限输入域内的局部表达式行为相同，无法证明无限域等价、仓库全量测试通过或自主合并成功。

本轮离线覆盖 13,903 组输入。8 个原始版本和 8 个不同写法均通过，8 个植入缺陷及 8 个额外错误变体各自找到反例，另有 8 个调用表达式被拒绝。

| 项目 | 版本 | 实现文件 | 输入组数 |
| --- | --- | ---: | ---: |
| h11 | 0.16.0 | 11 | 65 |
| mdurl | 0.1.2 | 6 | 256 |
| mdit-py-plugins | 0.8.0 | 40 | 129 |
| PyYAML | 6.0.3 | 18 | 256 |
| Starlette | 1.3.1 | 33 | 4,225 |
| Colorama | 0.4.6 | 6 | 6,600 |
| Click | 8.5.1 | 16 | 1,872 |
| HTTPX | 0.28.1 | 23 | 500 |

## 运行与复算

从项目根目录运行。使用全新的回执文件名。下面两条命令只需本机快照与项目 Python 环境，不调用模型。

```powershell
python scripts/blind_beta2.py --output .runtime/beta2-blind-controls.json
python -m unittest discover -s agentflow/tests -p test_blind_beta2.py -v
```

实测需要本机 Strata 的 Qwen4 和已构建的 Go 网关，脚本启动临时回环网关。以下两组命令分别测量首轮和失败重试，`--verify` 只从磁盘复算。

```powershell
python scripts/blind_beta2.py --strata --output .runtime/beta2-blind.json
python scripts/blind_beta2.py --verify .runtime/beta2-blind.json

python scripts/blind_beta2.py --strata --retry .runtime/beta2-blind.json --output .runtime/beta2-blind-retry.json
python scripts/blind_beta2.py --verify .runtime/beta2-blind-retry.json --retry .runtime/beta2-blind.json
```

回执 `miao.blind.beta2` 保存 `manifest`、`iteration`、`planned`、`samples`、`complete` 与 `passed`。每个样本记录仓库、版本、调用摘要、用量、判分结论及必要的反例。只有 `complete=true` 的完整队列可以复算。脚本退出成功表示评测流程完成，命中数读取 `passed`。本机对应的 `.drafts` 目录保存未经执行的提案，请保留在本机。提案缺失或摘要不符时不能独立复算。发布时可以分发离线对照回执、脚本与本文。

## 断点与策略版本

每项完成后原子写入回执。若遇外部中断，保留原输出参数并加 `--resume`。只能从连续、未完成且通过全部已测样本复核的前缀继续。已有草稿但无对应已提交记录时停止，避免覆盖未经核对的调用。首轮及首次重提使用原策略，后续数量约束诊断用 `draft_policy=2` 复算，另列成绩。
