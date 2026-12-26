# Windows 原生桌面感知调研

**建议先做单窗口、单次、只读的控件定位。** 用户选中一个窗口并提问，助手在预览里标出候选控件、说明依据和可用状态，由用户操作。先用 Windows 的控件树查找目标。遇到自绘画布或缺少标签的图标，再由用户决定是否提供局部图像。

本文是 Beta 6 的研究建议。本轮只复核了既有合成样本与公开文档，未采集用户桌面，也未实现持续观察、鼠标控制或键盘输入。

## 两组实验回答了不同的问题

| 已有实验 | 条件 | 结果 | 能说明什么 |
|---|---|---|---|
| 合成界面上的控件定位 | Beta 5 原生验收的 1250 × 820 界面图，预先划定目标框。让本机 Strata Qwen4 返回归一化坐标，再换算成像素 | 复测命中 3/6。六次返回耗时中位数 3.76 秒，最慢 19.61 秒 | 小控件附近的误差足以把候选点移出目标。即使命中，也未验证控件可用或操作成功 |
| Beta 6 网关四象限复测 | 224 × 160 合成色块，依次将红色放在第 3、2、4、1 象限，只问编号 | 命中 4/4。每次预检原始计数 56，网关估计 312，实际输入 90 个 Token | 验证了这四张图的传递、粗略位置判断和估算标记。没有测文字读取、精确坐标或连续任务 |

定位复测命中了“导出”“开始生成”和“导入”。“保存绑定”落在框下方 9 像素，搜索框偏下 22 像素，“清空”偏右 10 像素。首轮第一次请求在 55 秒超时，之后先用色块预热，再将输出上限降到 32 个 Token。表中时间取复测六次完整请求，包含本机 HTTP 往返，可能受重复页面缓存影响。首轮超时、当时的预热与新版四象限验证单独记录，不能合并计算命中率。两组实验都没有实际点击。

## 选窗与证据来源

1. **将授权绑定到具体窗口。** Tauri 原生宿主显示选窗与确认界面，仅在用户明确选择后建立短期会话。记录项目、进程实例、窗口句柄和本次授权编号。禁止按标题猜测目标，禁止自动跟随同名新窗、弹窗或其他标签页。进程重启、窗口替换或身份无法确认时，请用户重选。
2. **先读控件结构。** 由 [ElementFromHandle](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomation-elementfromhandle) 定位选定窗口的根节点，在其 [UI Automation 控件树](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-uiautomationoverview) 内按容器、控件类型、名称和状态缩小范围。例如先找到“引用续聊”区域，再查其中的“清空”。按微软的[元素属性说明](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-automation-element-propids)，`AutomationId` 的唯一性范围有限，边界框中也可能包含不可点击的点。同名、遮挡、离屏、禁用或证据冲突时，显示原因或请用户指定。
3. **确有必要才取像素。** [Windows.Graphics.Capture](https://learn.microsoft.com/en-us/windows/apps/develop/media-authoring-processing/screen-capture) 的系统选择器允许选择显示器或窗口。单窗口方案宜由宿主让用户明确确认窗口后，使用 [CreateForWindow](https://learn.microsoft.com/en-us/windows/win32/api/windows.graphics.capture.interop/nf-windows-graphics-capture-interop-igraphicscaptureiteminterop-createforwindow) 将采集对象与控件树绑定到同一个 HWND。该接口最低支持 Windows 10 1903。启动前检查系统支持情况，保留系统采集提示。无法确认目标时停止，不能扩大到整屏再裁切。
4. **局部文字交给 OCR。** [Windows.Media.Ocr](https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr?view=winrt-26100) 对桌面应用有包标识要求。便携版应先验证部署条件，再检查 [OcrEngine](https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr.ocrengine?view=winrt-26100) 的可用语言和最大图像尺寸。只识别已授权区域的文字与词框。缺少中文语言包或识别失败时说明缺口，不自动上传。

[DXGI Desktop Duplication](https://learn.microsoft.com/en-us/windows/win32/direct3ddxgi/desktop-dup-api) 提供显示输出的变化矩形和移动区域，还需处理旋转及[不同输出之间的时间同步](https://learn.microsoft.com/en-us/windows/win32/api/dxgi1_2/nf-dxgi1_2-idxgioutput1-duplicateoutput)。它可能先取得同一屏幕上的其他窗口。建议仅在未来单独申请整屏权限的研究里评估，单窗口采集失败时保持停止。

## 数据范围与停止机制

[OpenAI 对 Skydive 的介绍](https://openai.com/index/meet-skydive/)描述了连续桌面视频、语音输入和可见的停止入口。[使用说明](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows)也提醒，移动鼠标或键入可能只会暂时中断部分动作。值得借鉴的是用户能看见正在进行的工作，并能独立于模型回应立即结束会话。这里建议默认关闭持续采集与麦克风。

- **采集前**显示目标应用、本次问题、范围、是否使用像素和处理位置。控件名称也可能含有私人文本。默认不取输入值、文档全文和剪贴板。对密码框、验证码、支付信息和无法确认边界的敏感区域，跳过读取并阻断相关画面发送。单靠 `IsPassword` 无法识别自绘控件中的秘密。
- **提交前**让用户预览实际裁片和将发送的文字。只有需要视觉推理时才通过 AgentFlow 调用[本机网关](GW_MEDIA.md)，固定模型、禁用工具，预检和生成都要求本机端点。另行核实后端不会转发数据。界面上的文字和模型返回的坐标均作为观察证据，不得授予权限。原图、识别文本、窗口标题和控件树默认不落盘，不加入记忆或向量库。
- **停止时**原生按钮与独立快捷键先撤销授权编号，禁止新请求，随后解除订阅、关闭采集、清空队列并请求取消在途推理。迟到的结果按授权编号丢弃。已经交给后端的数据无法靠取消收回。[采集目标关闭或被替换](https://learn.microsoft.com/en-us/uwp/api/windows.graphics.capture.graphicscaptureitem.closed?view=winrt-26100)、锁屏、切换桌面或宿主断开也应结束会话。重启后不自动恢复。
- **权限不足时**按[微软的 UI Automation 安全说明](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-securityoverview)尊重完整性级别边界。未来若单独评估输入功能，还须考虑 [UIPI 对 SendInput 的限制](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput)。遇到管理员窗口、UAC 安全桌面或访问被拒，交还用户处理，不提权、不重放。

## 线程与坐标

原生 UI 线程只处理选窗、提示和停止。按[微软的线程建议](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-threading)，将控件查询放在不拥有窗口的独立 COM MTA 线程，在同一线程注册和移除事件。通过 [CreateFreeThreaded](https://learn.microsoft.com/en-us/uwp/api/windows.graphics.capture.direct3d11captureframepool.createfreethreaded?view=winrt-26100) 接收帧时，回调只复制 `ContentSize` 内的有效区域，尽快释放帧。尺寸改变时丢弃旧帧并重建帧池。识别队列只保留最新请求，不能让缓慢的 OCR 或推理阻塞停止按钮。

[UI Automation 使用物理屏幕坐标](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-screenscaling)。建议核对宿主的[逐监视器 DPI 感知模式](https://learn.microsoft.com/en-us/windows/win32/hidpi/high-dpi-desktop-application-development-on-windows)，保留[虚拟桌面的负坐标](https://learn.microsoft.com/en-us/windows/win32/gdi/the-virtual-screen)。[GetWindowRect](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getwindowrect) 可能受到 DPI 虚拟化影响并包含不可见边框，不能直接把它的左上角当成捕获画面的原点。

每次观察绑定窗口身份、时间戳、有效帧尺寸、裁片起点、缩放和补边。将模型坐标先还原到输入图，扣除补边、逆向缩放、加回裁片偏移，再按已校准的捕获原点映射到屏幕。只在最后一步取整。窗口移动、跨屏、滚动或布局变化后重新核对控件树。无法复核时只展示带时间的旧预览，不在当前桌面画定位标记。

## 分阶段验证

以下数量和阈值均为**建议验收目标**，尚未实测。各阶段都用隔离的合成界面，先固定目标框与预期状态，再运行测试。分别报告冷启动和预热结果，保留超时、未命中与主动放弃。

| 阶段 | 验证方法 | 建议通过条件 |
|---|---|---|
| 一　只读控件树 | 用 Win32、WebView2 和自绘面板覆盖同名、禁用、离屏、密码框和假指令。另设缺少控件树的样本 | 在 100 个可唯一识别的目标中至少正确标出 95 个。另测 50 个不确定或敏感目标，越界读取与错误确认均为零 |
| 二　单窗图像与坐标 | 测试 100%、125%、150%、200% 缩放、双屏负坐标、旋转、跨屏及窗口重建。分开记录几何换算与模型识别 | 已知标记的坐标往返误差不超过 2 个物理像素。窗口替换后的旧标记复用为零。独立报告图像识别命中率 |
| 三　停止与隐私 | 在取帧、排队、预检、推理中分别触发停止，注入延迟回包与后端断连。检查合成标记在网关、日志和持久库中的去向 | 100 次停止测试中，撤销后新增提交和迟到结果展示均为零。停止到本地禁发的第 95 百分位不超过 200 毫秒，后端取消耗时另计 |

通过这些验证后，先评估用户能否根据只读提示找到正确目标。若未来需要代操作，再单独设计逐次审批、执行前重验和操作结果核对，不能从定位准确率推断执行安全性。
