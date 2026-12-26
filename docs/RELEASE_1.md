# 1.0.0 · 从首次打开到完成一次任务

本轮优先减少重复工作、等待中的误操作和首次使用的阻碍。测试使用本机 Windows x64。界面截图来自合成项目，未使用真实对话。

![首次进入，可直接跳过或填入示例](images/guide.png)

## 模块检查

| 操作 | 瓶颈或容易误解的地方 | 1.0.0 处理与边界 |
|---|---|---|
| 安装、启动 | 先要求配置模型，用户看不到界面 | 默认缺配置时打开独立练习目录，显示固定回复。明确指定供应商时仍按所选配置启动。安装器只做本地校验、切换和回滚 |
| 工作区与标签 | 一个项目的索引锁拖住其他窗口，切窗后临时凭据失效 | 共享目录忙时仍能查看当前项目。托管版新窗口只需重新取本机模型配置。演示模式提示重启，避免切到真实项目 |
| 桌面导航、输入 | 常驻入口过多，快捷键切换时焦点回跳，窄窗口工具被遮住 | 三个常用入口与分组工具。Ctrl+K 搜索，F1 回看，方向键切换工作台，窄窗口分行。示例只填入输入框，保留草稿 |
| 对话、审批与模型网关 | 并发读取同一资源，旧请求晚到，运行记录与状态分两次读取 | 仅合并未完成的同路径读请求，提交更新时清空等待表。一次请求取状态和增量，保留旧格式。没有合并写入或放宽审批 |
| 知识、记忆、媒体和语音 | 跳走后继续请求或播放，素材列表逐件查来源 | 关闭预览释放播放资源。非活动工具停止部分轮询，显存探测合并，素材来源批量读取。检索、确认引用和外发授权仍各自独立 |
| AgentFlow、工作流与文件 | 重复解析历史，计算摘要时占用事件循环 | 未变化时复用最多 50 份公开摘要，保留文件变化和任务状态检查。下载核对实际读取的字节。首次仍需读记录 |
| TUI、作业、SSH 与插件 | 大量小片段触发重复构造文本，慢服务影响帮助 | 终端合并增量绘制，本地命令先显示。用真实模型执行后台作业、技能、MCP、回环 SSH、断线接续和取消。未知执行结果不自动重放 |
| Rust 工具、隔离编码与导出 | 重复执行写入和下载时文件变化会影响结果 | 保留逐项审批、重启对账、工作树复核和文件验证。测试修补、拒绝、恢复、发布与撤销。未测所有第三方 IDE 或大型工程的最坏耗时 |

## 运行测量

同一台设备上分别运行旧实现和新实现。每行指标单独比较。以下没有统计模型的端到端生成延迟。

| 负载 | 原实现 | 1.0.0 |
|---|---:|---:|
| 50 份工作流历史，约 10.1 MB，首次读取 | 83.74 ms | 84.37 ms |
| 同批历史再查 7 次，中位耗时 | 100.64 ms | 13.82 ms |
| 7 次重复读取完整 JSON 的总次数 | 350 | 0 |
| 600 个素材和 600 份配方，单次查询数 | 3005 | 7 |
| 同一媒体快照 7 次中位耗时 | 104.8 ms | 15.9 ms |
| 同时探测显存的 8 个请求，子进程数 | 8 | 1 |
| 512 个连续文本片段，请求绘制次数 | 512 | 2 |

[服务探针和限制](PERFORMANCE_SERVICE.md)。首次读取速度没有显著提升。取消的重复读取仅适用于未变化的记录。界面脚本中 10 个并发读只有一次 IPC，后续读重新请求，两次写入均执行。两个运行快照各一次请求。切换会话后的旧应答没有覆盖新会话。

[页面可见性事件](https://developer.mozilla.org/en-US/docs/Web/API/Page_Visibility_API)用于降低后台非关键轮询频率，回到前台主动刷新。无头 Edge 测试采样 60 次，从输入事件到下一次微任务，中位 1.0 ms、P95 1.3 ms。该指标没有覆盖浏览器绘制与系统调度，不能作为[交互到下次绘制指标](https://web.dev/articles/inp)。在 390 至 1250 CSS 像素间检查不同布局，桌面实际窗口还受最小尺寸限制。

## 复测

在已构建的源码根目录和配置好的 Python 环境中运行。前三行不需要真实模型，后面几行客户端检查需要本机 Edge、WebView2 与桌面依赖。

```powershell
python scripts/check.py
python scripts/first_launch_check.py
python scripts/check_responsiveness.py --output .runtime/measurement-new.json
npm run build --prefix desktop
node desktop/polling-test.mjs
node desktop/release-test.mjs
node desktop/test.mjs
node desktop/test.mjs --native
```

- 全量回归中 AgentFlow 947 项，另有 4 项状态测试、29 项 Rust 工具测试与 Go 测试、vet。桌面 Rust 常规测试通过 16 项，另将 7 项原生测试串行执行并全部通过，涉及独立 Chrome 配置、WinRAR 合成归档、临时 Win32 控件与单窗口捕获。追加的专项测试单独复跑，未计入上述数字。
- 本机 Strata Qwen4 实测 `scripts/strata_check.py` 12/12、`scripts/capabilities_check.py` 16/16、`scripts/workflow_check.py` 13/13。样本均为受控项目，包含真实回环服务和 Blender。另以 `scripts/clients_check.py --desktop` 验证窗口交接、算术和终端双工作者。未据此推断任意用户项目的成功率。
- [复核第三方说明](THIRD_PARTY.md)，对照两份最终 ZIP 核实清单。用 `scripts/install_rc_check.py` 在临时安装目录测试真实包与合成升级。普通试用无需运行这些命令。
- 本轮未进行第三方云模型付费基准、跨夜负载、全新虚拟机安装或 Windows 代码签名。正式对外分发前建议单独复核[签名流程](https://v2.tauri.app/distribute/sign/windows/)和原作者授权。

## 关于与授权

![深色模式的关于页](images/about.png)

作者入口只指向 [@miaoxutao123](https://github.com/miaoxutao123)。本项目的[非商业许可](../LICENSE)限制用途和部分主体，因此不称作符合 [Open Source Definition](https://opensource.org/osd) 的开源许可。如公开托管，还需考虑 [GitHub 对公开仓库查看和派生的说明](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository)。网关的可识别路由检查无法验证所有第三方代理的实际服务商。
