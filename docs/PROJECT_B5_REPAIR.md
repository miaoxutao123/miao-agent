# Beta 5 用电报告工程返工

从 [首轮工程](PROJECT_B5.md) 的完整证据链和已人工核对的原版四文件摘要开始。返工只请求本机 Strata Qwen4。原版文件、四模型生成记录和验收标准保持不变。

## 生成独立候选

在源码根目录执行。每个返工批次使用新的名称。下面示例选择原始运行 `meter2` 和新批次 `r1`。

```powershell
$python = '.\.venv\Scripts\python.exe'
$approvedBase = Read-Host '输入已人工核对的原版四文件 SHA-256'
$runArgs = @('--run','meter2','--repair','r1','--base-sha256',$approvedBase)
& $python -B -X utf8 scripts/project_b5_repair.py generate @runArgs
```

默认依次重提 `meter.py`、`billing.py`、`alerts.py`。也可在首次生成时加 `--files billing.py alerts.py`，只处理指定模块。`report.py` 始终保留原始字节。

每次请求使用原始公开契约、当前文件的首版源码和两份 Terra 静态审查中明确标记该文件的原文。连续超额模块另附增量要求。程序不会发送验收输入、结果、内部诊断、其他模块源码或先前返工结果。若没有对应的 Terra 原文，停止生成该批次。服务工作区为空，禁止云端路由和模型工具调用。

生成阶段只做编译和公开入口签名检查，不执行返回源码。检查通过表示可以交给人工审阅，功能正确性仍需独立验收。

在 `.runtime/project-b5/meter2/repairs/r1/` 中查阅结果。

| 位置 | 内容 |
| --- | --- |
| `header.json` | 首版摘要、证据检查点、两份静态审查摘要和目标模块 |
| `steps/NN/` | 该步的请求、响应、检查点和可编译时保留的独立四文件候选 |
| `repo/` | 全部目标完成后的累计候选 |
| `candidate.json` | 各次尝试、最终检查点和整体 SHA-256 |

请求失败、回复无法编译或签名与公开入口不符时，不会自动重试。签名不符但可编译的源码仍保留在该步目录中。查看相关证据后，只有明确重试才会追加一次请求，失败记录保留。

```powershell
& $python -B -X utf8 scripts/project_b5_repair.py status @runArgs
$checkpoint = Read-Host '核对最后一个检查点'
& $python -B -X utf8 scripts/project_b5_repair.py generate @runArgs --resume $checkpoint --retry
```

## 独立验收

逐字核对返工版 `repo/` 下的全部模块与整包摘要后，再输入新版的 SHA-256。临时子进程仅提供运行环境隔离，无法代替安全审查。验收复用原 `project_b5_verify.py` 中的 26 项核心检查、10 项增量检查和评分函数。在独立临时目录中分别验证前三个模块和完整四模块。

```powershell
$approvedRepair = Read-Host '输入已人工核对的返工四文件 SHA-256'
& $python -B -X utf8 scripts/project_b5_repair.py verify @runArgs --reviewed-sha256 $approvedRepair
```

如明确允许比较两个已审版本的文件组合，给最后一条命令加 `--guard`。比较包含原版和返工版，每次只回退一整个模块，最多检查八棵不同文件树。每棵树均按原有两组标准重新检查。只有保留先前所有已通过项且新增通过项的树才会替换当前选择。平局保留先前结果，全部通过即停止。

回执保存为新的 `acceptance-*.json`。其中 `core`、`increment` 永远记录原样返工结果，任何一组未全部通过时退出码为 1。启用组合比较时，`guard`、`selected` 和独立 `selected-时间戳/` 另存比较轨迹及选中版本，不会回写候选或原版。

仅测路由、检查点、拒绝路径和组合选择，可在 `agentflow/` 运行 `..\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -p test_project_b5_repair.py -v`。该组测试使用模拟请求和模拟验收结果，不调用模型或执行候选。
