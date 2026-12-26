# Beta 5 合成设备用电报告工程

从空目录生成四个标准库 Python 模块。CSV 解析、设备去重与冲突检测、跨日计费和汇总构成首轮任务。首次静态复核完成后才揭示连续超额天数的增量要求，只新增一个模块。全部提交内容均为合成需求和模型自己生成的建议或候选，验收输入、预期结果和诊断不进入模型上下文。

| 阶段 | 模型 | 交付 |
| --- | --- | --- |
| 规划 | Sol | 模块边界和实现计划 |
| 测试设计 | Kimi | 四个边界测试方向，首轮长请求失败后改用短问题 |
| 实现 | 本机 Qwen4 | meter.py、billing.py、report.py |
| 首轮复核 | Terra | 前三文件静态评语 |
| 增量实现 | 本机 Qwen4 | alerts.py |
| 增量复核 | Terra | 四文件静态评语 |

## 生成和检查证据

云端调用需已获得合成实验授权。OpenAI 和 Kimi 都须使用本机 10808 代理，网关目录和实际模型回执都要匹配。先完成本机构建，串行启动。每次新实验使用新的小写名称。

```powershell
$python = '.\.venv\Scripts\python.exe'
& $python -B -X utf8 scripts/project_b5.py --run meter1 --cloud --kimi-proxy
& $python -B -X utf8 scripts/project_b5.py --run meter1 --status
```

实验目录是 `.runtime/project-b5/meter1/`。生成阶段仅做语法与入口检查，不加载候选模块。逐步保存请求、响应和前一条证据的 SHA-256。出现失败时先检查 `events/`，已核对上次结果后，在生成命令后追加 `--resume 已核对的检查点 --retry`。不会自动重放未知结果。模型建议和评语是未验证文本，不作为运行批准。

## 独立验收

逐字审阅 `repo/` 下的四个模块，核对文件集合、完整字节和 `candidate.json` 的整包摘要。只有认可全部源码且确认可以运行时才手工输入已审摘要。子进程使用独立临时目录和精简环境，Python 隔离模式不能替代操作系统安全沙箱。

```powershell
$approved = Read-Host '输入已审四文件 SHA-256'
& $python -B -X utf8 scripts/project_b5_verify.py --run meter1 --reviewed-sha256 $approved
```

验收程序重放请求链，核对批准摘要和磁盘文件，从已核对的内存字节创建两份临时目录。首轮只放前三个模块，共 26 项，覆盖格式校验、去重与区间、跨闰日、整数精度、合计后舍入和汇总。增量放四个模块，共 10 项，覆盖严格门槛、连续日期、缺日、多设备、单日排除和错误透传。每组分别输出通过数和未通过的检查名称，任一未通过时退出码为 1。证据以新文件 `acceptance-*.json` 保存。功能检查不能证明任意输入都正确，静态评语和独立得分分开报告。

仅测证据链与拒绝路径时，在 `agentflow/` 下运行 `..\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -p test_project_b5.py -v`。该测试不会执行生成程序或访问模型。
