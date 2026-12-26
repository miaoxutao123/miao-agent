# v0.15.0 项目分析与跨语言验证

从 App 的代码工作台或 TUI 的 Ctrl+P 打开「项目分析」。任务编号指向归并依赖环后的工作单元，行数按物理源码统计。每个任务可含多个文件。界面能查看前后置任务、建议模型、分层记忆计数和最近验证。界面截图采自第一轮完成后服务刚重启的时刻，最终统计另存。见[客户端](CLIENTS.md)。

## 操作一个项目

在已连接本机 AgentFlow 的进程调用，使用该项目自己的服务端口和凭据。下例第一步只预览。第二步会创建或推进项目的只读分析断点。它对源码运行清单、范围和摘要校验，不触发模型推理或构建。

```python
import os
import httpx

url = "http://127.0.0.1:" + os.environ["MIAO_PORT"] + "/v1/project/"
headers = {"Authorization": "Bearer " + os.environ["MIAO_DAEMON_TOKEN"]}
with httpx.Client(base_url=url, headers=headers, timeout=180) as client:
    view = client.get("study").raise_for_status().json()
    print(view["memory"], view["semantic"])
    result = client.post("advance", json={
        "revision": view["revision"], "snapshot": view["snapshot"],
        "capacity": 3072, "rounds": 1,
    }).raise_for_status().json()
    print(result["waves"], result["summary"])
```

再次执行从最新断点继续。若已有计划，省略预算等选项就会沿用原策略。建立新计划时示例参数为 `{"budget":4096,"max_splits":2048,"capacity":3072,"rounds":1}`。按波次持久化，下一轮只读新就绪的叶。停止后看 `failed`、`blocked` 和 `completed`，再决定是否扩大容量。达到失败深度、次数或最小片段边界的叶会停止。要丢弃进度并变更策略，显式发送 `reset:true`。每个工作区保留最近一个计划。

接自定义分析器时用 `POST /v1/project/recursive` 获取完整树，按 `ready` 领本批叶。由本机分析器计算反馈，再提交 `{"revision":1,"feedback":[{"id":"实际叶 ID","status":"failed","result":"诊断"}]}`。不可在同一批反馈中提交刚解锁的下游。单次请求最多 64 KiB，分批时使用最新修订号。重启后服务校验清单，按记录顺序恢复。源码版本或修订冲突时重新读取，勿复用旧反馈。约束见[递归规划](REPO_PLAN.md)和[接口](CONTRACTS.md)。

## 如何验证语义

在独立的受信测试进程运行参考实现与候选实现。两端使用同一输入，转换成相同的 JSON 结构。对象键顺序不影响结果，数组顺序、数值和布尔值类型会影响结果。每组内用例 ID 唯一。对比失败记录首个差异路径，可另行调用 `minimize(text, reproduces)` 在限定尝试数内缩短仍复现同一错误的输入。

```python
from miao.semantic import Suite

def compare(snapshot, pairs):
    suite = Suite("parser", {"snapshot": snapshot})
    for case_id, source, reference, candidate in pairs:
        suite.check("expressions", case_id, source, reference, candidate)
    return suite.report()
```

用 `POST /v1/project/semantic` 写入报告。输入快照必须取自实际受测清单。服务检查分组计数、示例和当前源码版本，保存来源为所有者的结果摘要。服务没有完整样例，无法独立重算所有者的指纹。新快照不会显示旧摘要。报告不改变测试、审批、发布或回滚状态。要检查实现是否修改，应按候选代码和参考代码摘要复跑。

## 固定样本与测量口径

配套工程 `go-front-py` 与本包平级解压。其 README、`GO-LICENSE`、`reports/source.json` 和 `build/source` 一同提供本机 Go 1.27.5 发行版中 `src/go`、`src/cmd/go` 两个子树的 Go 源码。排除 testdata。包含扫描、解析、类型系统、构建约束、模块管理和 Go 命令等独立部分。统计含测试和生成代码，排除 `_test.go` 仍有 127,079 行。Python 实现通过手写规则和优先级解析器完成，Go 仅提供独立参考和样本。

| 测量 | 结果 | 解释 |
|---|---:|---|
| 清单 | 493 文件，169,303 行 | 5,100,370 字节，8,809 个符号，11,890 条静态边。静态边未做完整类型解析 |
| 递归 | 402 任务，16 个循环组 | 目录归组 70 个。初始 1,886 叶，4,096 字节预算。读取上限 3,072 字节 |
| 失败与恢复 | 540 次拆分，67 轮 | 首轮通过 167 叶，重启后复用。最终 2,426 叶全通过，独立逐文件重组一致。只统计读取工作 |
| 词元交接 | 1,430 次重拆，3,316 叶 | 独立一轮实验。先整文件扫描，按起始偏移分派，每叶至多 384 个词元。91 轮后 799,864 个词元逐项重组一致 |
| 结构和属性 | 47,192 项 | 493 个文件逐词法序列和导入对比，43,188 个真实表达式树、构建约束、生成样例和 1,401 个性质检查等。词法序列含 799,864 个词元 |
| 反例 | 4 个故障全部检出 | 改变优先级、版本顺序、否定、分号行为，保留缩小后的复现例 |
| 常量行为 | 2,082 项 | 单列。独立对比 Go 的 `go/types.Eval`。999 个整数、1,013 个布尔结果和 70 个无效输入一致，无效输入只比较是否拒绝 |
| 包选择 | 52 组 | 13 组目标配置、含测试与不含测试、真实目录与小型样本。独立于结构检查。未构建各目标操作系统 |

未实现完整 Go 编译器。语法差分排除了值表达式子集之外的 3,775 个外层节点，其可解析子表达式仍可单独计入。结果只对当前样本、种子及覆盖的行为成立。

## 模型与验收分工

Qwen4 在本机读取数字扫描片段，确认三类前缀对应进制。项目重启后还从已保存的文件引用中独立答出 `16 8 2`。平台侧 `study.assign` 只做选择。云端验收在显式授权的 `models.py --cloud` 启用，候选的上下文窗口、冷却状态、代理和预算参与筛选。Sol 排定合成用例类型，Kimi 给出四个表达式，Terra 补四个，独立参考决定对错。本次三个云端模型只接收合成任务。OpenAI 两个别名都使用回环 10808 代理。网关报告的本次估价为 2,592 微美元，订阅额度另计。没有模型凭据时可直接用随包八个样例离线复测。

在 `agentflow` 目录执行以下命令。完整实机流程由配套工程的 README 给出。

```powershell
$env:PYTHONPATH = (Resolve-Path tests).Path
python -X utf8 -m unittest test_study test_tui_study test_repo_plan test_repo_plan_recursive test_project_memory_api test_project_memory
```
