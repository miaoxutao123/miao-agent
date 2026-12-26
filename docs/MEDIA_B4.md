# Beta 4 本地媒体目录和异步队列

[Python SDK](../agentflow/miao/media.py) 和 [命令行工具](../scripts/media_b4.py) 只使用 Python 标准库。当前提供本地媒体导入、导出、来源追踪和波形预览。本轮未接入桌面、TUI、模型或云端媒体服务。

## 离线体验

在应用安装目录运行以下命令。演示在临时目录生成一秒合成测试脉冲，重复导入同一份 WAV，提交两项作业，取消其中一项，另一项转为 320 × 96 的 PNG 波形图。JSON 回执包含作业状态、去重结果、输入和输出摘要与来源。演示结束后临时目录自动清理。

```powershell
.\.venv\Scripts\python.exe -S scripts/media_b4.py demo
```

要查看生成的 PNG，可指定一个新的空目录。导出不会覆盖现有文件。

```powershell
$root = Join-Path $env:TEMP ("miao-media-" + [guid]::NewGuid())
$cmd = @('-S', 'scripts/media_b4.py', '--root', $root)
$report = .\.venv\Scripts\python.exe @cmd demo | ConvertFrom-Json
.\.venv\Scripts\python.exe @cmd export $report.output.id (Join-Path $root 'wave.png')
.\.venv\Scripts\python.exe @cmd list
```

## 手动操作

以下命令可沿用上面的目录。每条命令只读取指定文件或目录。作业提交后由 `run` 显式处理当前目录的队列，可在另一个终端用相同目录查询进度或取消。

```powershell
$job = .\.venv\Scripts\python.exe @cmd submit $report.input.id | ConvertFrom-Json
.\.venv\Scripts\python.exe @cmd status $job.id
.\.venv\Scripts\python.exe @cmd --parallel 2 --vram-mib 0 run
.\.venv\Scripts\python.exe @cmd status $job.id
```

使用 `add 文件路径` 导入自己的可信样本，用返回值里的 `id` 提交作业。`cancel 作业ID` 可撤销尚未完成的任务。已完成、失败、取消和未知的记录均保留，必要时核对外部状态后重新提交新任务。

## 数据与作业约定

- 为每个项目选择独立的可信本地目录。`media.sqlite` 存储原始字节、SHA-256、MIME、大小、预览元数据及作业记录。相同字节共享 `media_摘要` 标识，每次生成保留独立作业，输出的 `sources` 中列出父资产、生成作业和适配器版本。读取原始字节和导出时会复核摘要。
- 单件上限 32 MiB。WAV 记录采样率、声道、位深与时长，PNG 和 GIF 记录宽高。JPEG、部分 MP4 仅识别签名和媒体类别。元数据用于预览提示，不提供完整解码校验。目录是本地明文存储，请使用受控目录，勿将其打包。
- 默认 `waveform.v1` 接收 16 位单声道 PCM WAV，CPU 上运行，声明显存为零。自定义适配器由可信 Python 宿主注册，传入输入字节与进度函数，返回媒体字节。进度范围 0–99 且单调递增，输出和来源同事务提交后变为 100。失败仅保存固定错误码。CLI 不从配置、用户文本或文件动态加载代码。
- `MediaQueue.drain()` 按声明的 MiB 预留量和并发上限调度。超出总量的任务在提交时拒绝，暂时放不下的任务继续排队，允许后续可容纳的任务先执行。已取消的任务在协程退出前仍占用容量。适配器必须主动让出事件循环并配合取消。预算按目录内单个工作进程核算，不探测或限制驱动层实际显存。
- 工作进程持有 `worker.lock` 的独占 SQLite 锁，避免另一个进程误判正在执行的作业。异常退出后，下一次 `run` 将遗留的 `running` 标记为 `unknown`，保留最后进度，不自动重放。`queued` 任务仍可执行。更换适配器实现时请使用新的版本名，旧任务缺失适配器或资源声明改变时会失败。

## 离线测试

```powershell
Push-Location agentflow
..\.venv\Scripts\python.exe -S -m unittest discover -s tests -p test_media_b4.py -v
Pop-Location
```

测试使用临时目录，涵盖真实子进程中断、进度恢复、并发和模拟显存配额、取消与重复生成、损坏输入、无效输出及 CLI 导出防覆盖。未在真实 GPU 上测试。
