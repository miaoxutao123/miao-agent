# Beta 8 · Windows 受监督的桌面操作

Miao 在选定窗口内按控件执行操作。用户可以让本机 Qwen4 排列步骤，也可手选。计划不具备执行权限。每次执行都要在 Windows 原生确认框核对目标与完整步骤。仅 Windows App 提供执行入口。

## 使用

1. 在「桌面感知」面板点击「选择窗口」。切换到目标应用，在 30 秒内按 **Ctrl + Alt + F8**。核对窗口信息再允许读取。需要单帧预览时选择前勾选相应选项，详见[单窗感知](PERCEPTION_B7.md)。
2. 从左侧选择标有「可操作」的控件，将其加入计划。也可输入目标并点击「本机规划」。自动规划最多接收 100 个候选，传给本机模型的是目标及合格控件的编号、名称、角色、状态和可用动作。窗口画面、句柄及执行票据留在本机宿主或显示层。控件名本身可能包含私人文字。
3. 核对步骤，必要时上移、移除或手工补充。一次最多 5 步，不能重复目标。切换标签页应放在最后。树节点展开后新出现的项目需重新读取。若要保留列表中已有的多选，请勿执行单项选择。
4. 点击「核对并执行」。Windows 原生弹窗按宿主保存的内容列出窗口、进程与步骤。核实无误再选择允许。默认拒绝。审批期间可选「否」。执行中移动鼠标、输入键盘、按 **Ctrl + Alt + F9** 或在工作台点击停止，可以阻止后续步骤。
5. 查看各步的执行结果。已派发的操作无法撤销。遇到内容变化、结果未知或中断，请在目标应用直接核对。重新操作必须先重新选窗。清除快照或关闭面板会撤销原票据。

## 能做什么

| UIA 控件 | 初始状态 | 可用操作 | 期望状态 |
|---|---|---|---|
| 复选框 | `off` / `on` | `check` / `uncheck` | `on` / `off` |
| 列表项、标签页、单选按钮 | `unselected` | `select` | `selected` |
| 树节点 | `collapsed` / `expanded` | `expand` / `collapse` | `expanded` / `collapsed` |

执行器只使用 UI Automation 的 Toggle、SelectionItem 和 ExpandCollapse 模式。无坐标点击、通用按钮调用、键盘输入、剪贴板、任意窗口句柄和后台监视入口。无法读取状态、三态复选框、没有名称或重名同类的控件都不会加入可执行候选。发现受保护字段或控件树不完整时，整张快照停用操作。名称筛查能排除部分敏感选项，无法理解第三方应用的所有联动行为。如界面涉及资金、账户、隐私、权限、删除或发送操作，请直接接管。

## 实现与回执

- [选窗和宿主 IPC](../desktop/src/perception.rs) 在内存中签发一次性票据，有效期 180 秒。一次保留一个窗口。正常执行、原生拒绝、计划格式错误或过期都会使对应票据失效。切换目标也会撤销旧票据。
- [规划服务](../agentflow/miao/desktop_plan.py) 通过所有者接口 `POST /v1/desktop/plan` 接收 `action=plan`、`goal` 和 `controls`。Qwen4 只能返回候选编号，服务按本次状态补全操作。使用固定的本地直连模型、无工具，并要求网关预检和生成均走本机。服务端不执行桌面动作。
- [原生执行器](../desktop/src/desktop_actions.rs) 通过 Tauri `execute_desktop` 接收 `ticket` 及 `steps`。每步仅允许编号与操作名两项，例如 `{"id":22,"action":"select"}`。审批前检查窗口。每次执行前重新遍历并核对窗口句柄、进程及创建时间、线程、标题、窗口类、位置、DPI、控件运行时标识、类型、名称、矩形、可用性和当前状态。UIA [运行时标识可能复用](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomationelement-getruntimeid)，因此需要同时核对这些条件。
- 每步派发一次，随后再次读取实际状态。切页后的标题只允许保持不变或含目标标签名，随后停止本计划的其他步骤。检查点之间如有人工输入就停下。操作系统与第三方应用可能在最后一次检查后变化，检查和操作没有事务保证。UIA 的[单项选择会清除先前的选择](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomationselectionitempattern-select)。
- 总状态 `completed` 表示每个控件状态均在执行后核验，`cancelled` 表示拒绝，`stopped` 表示用户接管或停止，`stale` 表示原始数据已不适用，`uncertain` 表示派发后无法确认。`results` 记录已尝试的步骤及核验结果。未尝试的后续步骤不会自动重发。这些回执仅证明当时的控件状态，不能证明后端业务已完成。

## 实机验收

测试使用本机已安装的第三方程序。进程、用户目录或输入文件为测试单独创建。只从匹配测试子进程的窗口读取元数据，核对随机标题与独立实例。命令中指定的可执行测试程序应来自本项目受信任的构建。

| 测试 | 实测结果 |
|---|---|
| WinRAR 7.23 | 在临时 ZIP 中的四个 TXT 条目里选择 `Miao-Report.txt`，从未选中变为已选中，重新读取一致，过期状态重放被阻止，未打开、解压文件 |
| Google Chrome for Testing 159.0.8154.6 原生标签 | 临时配置和三个本地页面。通过浏览器原生标签控件切换并核对标题和选中状态。反向切回时旧页的下一项被阻止 |
| 同一浏览器的离线表单 | 五个候选中按顺序勾选两项并选中一个单选项，三项均复核成功。在独立取消对照中，第一步完成后模拟接管，第二项保持不变。拒绝后票据无法复用 |

Chrome 冷启动时可能先暴露浏览器框架，随后才提供页面控件。初版测试曾因等待两类控件同时出现而超时。复测按场景分别等候，只有目标可核对才操作。两套应用均通过本机 Qwen4 规划联调。验证中使用独立测试许可，限定目标与操作，再走产品执行器，不自动点击用户弹窗。页面表单是离线合成内容，标签页和 WinRAR 列表属于实际第三方控件。未进行真实用户手动批准、实际按键接管、跨显示器缩放或第三方应用树节点的完整端到端验收。

## 复跑

在项目根目录先准备 Windows 原生开发依赖。第三方测试依赖已安装的 WinRAR、测试代码所列的本机 Chrome for Testing 版本，需交互桌面。单测不访问云端。

```powershell
cargo test --offline --locked --manifest-path desktop/Cargo.toml
cargo test --offline --locked --manifest-path desktop/Cargo.toml perception::native::actions::tests:: -- --ignored --nocapture --test-threads=1
node desktop/perception_check.mjs
node desktop/actions-test.mjs
```

[第三方测试夹具](../desktop/src/desktop_action_tests.rs)的 `MIAO_B8_PLAN_PIPE` 分支只编入单元测试。获取 Cargo 输出的测试二进制完整路径，将其传给[联调脚本](../scripts/desktop_check_b8.py)的 `--native-tests`，分别附加 `--case third_party`、`--case chrome_tabs` 或 `--case chrome_form`，并为每次运行指定新的 `--output` 路径。脚本在临时项目中调用本机规划服务，只读取固定测试候选。授权目标不匹配时不执行。两项 Edge 测试使用模拟 IPC，验证手工选择、规划与调整顺序、拒绝和中断、票据防重放、迟到回执与多个宽度下的布局。
