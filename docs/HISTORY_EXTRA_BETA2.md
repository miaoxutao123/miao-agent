# Beta 2 历史缺陷回归

[附加运行器](../scripts/history_extra_beta2.py)复用 [repository_cases.py](../scripts/repository_cases.py) 中两对已审查的完整上游提交。它们来自旧版已使用的回归夹具，未纳入原来的七项历史队列。这里报告独立的历史回归成绩，与七项历史基线及八项合成变异分别统计。

| 问题 | 项目与许可 | 父提交 | 修复提交 |
| --- | --- | --- | --- |
| 拼接 JSON 指针后丢失左操作数的子类 | stefankoegl/python-json-pointer，BSD-3-Clause | `5998f951dcc5ace60f67f35afe6778c445401a07` | `49a0b58f52ae57f0ae5223f6ac9091f451a94030` |
| 带小数秒的时间戳转换丢失微秒 | r1chardj0n3s/parse，MIT | `738447715c76f8ebc460b33320307faccafbc599` | `ba6803d57179a4b026c8ed51d970156653153b62` |

固定清单指纹为 `1bc63e206e2e3bbb9bc87577bd3b9ddeb97ca4ce690ff30769116ca51c2b7b55`。读取本机 `scripts/snapshots` 时校验归档 SHA-256、提交、路径和许可文件，检查真实上游差异。沿用 parse 的既有夹具，在临时副本中关闭可选覆盖率写入，保留 pytest、模块和 README 文档测试。未新增或下载上游源码。

## 定位、准入与验证

1. 本机模型模式调用 `miao.source_patch.propose`。用户输入仅含自然语言问题及父版实现源码。两个项目各有一个实现模块，分别包含 24 和 45 个可定位符号。这里主要测量函数定位与拟稿能力。测试文件、目标行号、参考版本、变体及私有探针不进入提示。
2. 对草稿检查路径、唯一原文和行号。重建后的整个文件须命中既有白名单，指针拼接允许 3 个已审查版本，微秒转换允许 6 个。未知写法按未准入计，不据此判定其一定有语义缺陷。草稿原文只用于比较。
3. 命中后由脚本重新选择可信常量，在隔离副本运行 AgentFlow 编辑和测试。父版及负例必须触发各自的失败标记，参考版和候选必须通过上游新增测试及独立探针，之后还要通过原仓库公开全量测试。评审使用脚本化流程，模型只负责定位和拟稿。没有自动发布或写回。
4. 两项分别计分。`variant=0` 表示字节完全匹配历史修复，正整数为已核准的其他写法。`ok=true` 需要通过实际测试。只汇总 `complete=true` 的回执，`passed` 的分母为本组 2 项。

## 复现命令

在项目根目录使用已配置的 Python 环境与本机 `bin/miao-tools`。选择新文件名以保留旧回执。首先用固定历史修复离线验收。

```powershell
python scripts/history_extra_beta2.py --output .runtime/beta2-extra-offline.json
python scripts/history_extra_beta2.py --verify .runtime/beta2-extra-offline.json
```

离线验收两项通过。两个父版和两个额外负例均触发对应探针。JSON Pointer 公开全量测试 28 项全部通过，parse 收集 99 项，其中 98 项通过、1 项跳过。这些数字衡量夹具能否复现缺陷和识别已知修复，不计作模型成绩。

本机 Strata 模式需要额外准备 Qwen4 与 Go 网关。复算时关闭模型服务也可运行。`--verify` 复核任务、来源指纹、提案绑定、提示摘要及评分，并在新隔离目录重跑已准入版本的完整测试。

```powershell
python scripts/history_extra_beta2.py --strata --output .runtime/beta2-extra.json
python scripts/history_extra_beta2.py --verify .runtime/beta2-extra.json
```

回执格式是 `miao.history.extra.beta2`，包含 `mode`、`manifest`、`records`、`planned`、`samples`、`complete` 和 `passed`。运行时保留相同版本的提示生成代码。本机 `.drafts` 私有目录存放原始提案，模型模式复算需要对应目录，请勿随公开结果分发。
