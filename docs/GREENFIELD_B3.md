# Beta 3 空目录开发实验

目标是在一个新目录里完成离线会话管理应用的首个可验收版本。任务书只给产品需求、两种合成 JSON 的字段约定和模块之间的公开接口。三个文件名和函数签名事先固定，算法、数据表和界面由模型设计。生成器不提供参考实现、代码模板、候选选项或独立验收数据。

本实验区分生成、静态复核、人工审查和执行验收。生成完成只表示三个模块和复核意见已经保存。语法解析、函数名检查或复核模型写下 OK 都不能批准执行。

## 生成

从源码根目录运行，沿用已有的 [本机工具链](../README.md) 和网关配置。先执行离线测试，不依赖模型或密钥。

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s agentflow/tests -p "test_greenfield_b3*.py" -v
```

默认仅使用已启动的本机 Strata Qwen4。每个阶段单独请求，同一模型的复核应记为自查。

```powershell
.\.venv\Scripts\python.exe -B scripts/greenfield_b3.py --run local01
```

得到云端授权后，以下命令在新的空目录运行四模型流程。OpenAI 必须经过本机 127.0.0.1 的 10808 端口。`--kimi-proxy` 让本次临时配置中的 Kimi 也走同一代理，省略时使用原配置。不要把私人导出文件或真实仓库放进实验目录。

```powershell
.\.venv\Scripts\python.exe -B scripts/greenfield_b3.py --run team01 --cloud --kimi-proxy
```

| 阶段 | 四模型模式 | 可见材料 |
| --- | --- | --- |
| plan | GPT-6.2-Sol | 合成需求，输出设计建议 |
| cases | Kimi K3.2-Flash | 合成需求，独立设计测试场景 |
| conversations.py | 本机 Qwen4 | 需求、设计建议和测试场景，编写两种会话解析 |
| archive.py | 本机 Qwen4 | 同一公开契约与建议，编写 SQLite 导入、检索、收藏、删除 |
| app.py | 本机 Qwen4 | 同一公开契约与建议，编写中文 Tkinter 界面 |
| review | GPT-6.1-Terra | 仅需求和这三个合成候选的完整源码，独立静态复核 |

全部请求经过 AgentFlow 的 `project/propose`，没有工具或自动附加的仓库上下文。调用服务的工作区是独立创建的空目录。真实项目、用户会话、独立验收脚本、断言和验收结果都不进入提示。模型回复不作为命令、路径或授权。生成器不会安装依赖、启动候选或改动当前项目。代理选择和模型身份均按网关公开目录与回复做核对。

## 证据和恢复

实验目录固定为 `.runtime/greenfield-b3/<运行名>/`。运行名以小写字母开头，只允许小写字母、数字、下划线和连字符，最多 40 个字符。新运行拒绝覆盖已有目录。

- `run.json` 保存任务书、空目录条件和模型模式。
- `events/` 逐次保留请求、原始回复、请求编号、路由和供应商返回的用量。请求与回复按 SHA-256 串联。失败前已收到的回复仍保留。请求中断时可能只留下请求记录。
- `repo/` 在复核结束后才写入三个固定文件。单层代码围栏与首尾空白会规范化。完整原文仍可在回复中核对。
- `candidate.json` 保存各文件摘要、整个候选的 `bundle_sha256`、复核原文和待人工审查状态。每次独立验收另存 `acceptance-*.json`。

需要分段运行时加 `--stop-after cases` 等阶段名。用以下命令离线检查记录，核对终端先前打印的 checkpoint 与恢复位置。将示例变量换为核对过的实际值。

```powershell
.\.venv\Scripts\python.exe -B scripts/greenfield_b3.py --run team01 --status
$checkpoint = '已核对的阶段摘要'
.\.venv\Scripts\python.exe -B scripts/greenfield_b3.py --run team01 --cloud --kimi-proxy --resume $checkpoint
```

恢复时必须沿用原来的模型和代理参数。已成功阶段不会重新请求。若格式不符、服务报错或请求结果未知，先核对上次回执和潜在费用，确需重提时在恢复命令末尾加 `--retry`。每次会增加独立记录，一个实验最多 20 次请求。切勿把重复请求记为首轮。账本随临时网关重建，网关限额按本次服务计算。摘要链能发现不一致，不能证明未经信任的整套回执来自真实网关。恢复前核对来自原终端的摘要，避免向云端转发被替换的内容。

## 人工审查后验收

先逐字检查 `repo/` 的全部三个文件和 `candidate.json` 中的复核意见。确认导入与运行期都没有意外文件、进程、网络或其他副作用。发现风险时保留原始回执并停止。审查通过后手工输入对应的 `bundle_sha256`，避免在同一命令里从候选自动读取和批准摘要。

```powershell
$approved = '人工审查通过的整个候选摘要'
.\.venv\Scripts\python.exe -B scripts/greenfield_b3_verify.py --run team01 --reviewed-sha256 $approved --ui-smoke
```

验收程序重新计算整个回执链、每个文件的字节和候选摘要。只把核对过的内存副本放入新的临时目录。子进程使用独立解释器、最小环境和 10 秒超时。**这些措施不提供操作系统级沙箱。候选仍具有当前用户权限。** 不应对未经审查的代码运行此命令。检查失败时保留失败项并返回非零。所有检查都以合成数据为输入。

十项行为检查覆盖空库、混合导入与 SQLite 文件、重启后正文顺序与分支、字面搜索、重复导入保留收藏、缺失 ID 回滚、断链回滚、环回滚、取消收藏和跨来源同 ID 删除隔离。可选 `--ui-smoke` 在隐藏的 Tk 窗口中检查搜索框、列表和正文控件构造。它不检查视觉效果、文件对话框、剪贴板、实际点击和长时间运行。

本轮只覆盖任务书约定的 UTF-8 JSON 数组和文本消息。压缩包、附件、账户同步、自动发现历史记录、真实导出格式的全部变体、生产级隐私保护及发布安装均未在本实验中验证。需要重新设计或修复时使用独立运行名，保留旧结果。

## 固定首轮后的本机返工

返工脚本只接受本次合成实验的 `alpha`，源码与复核链的完整 SHA-256 已固定在 [greenfield_b3_rework.py](../scripts/greenfield_b3_rework.py)。必须在本机保留对应的 `alpha` 目录。任一摘要不符即停止。其它首轮不能改名冒充。

```powershell
.\.venv\Scripts\python.exe -B scripts/greenfield_b3_rework.py --run beta
.\.venv\Scripts\python.exe -B scripts/greenfield_b3_rework.py --run beta --status
```

默认顺序为 `app.py`、`conversations.py`、`archive.py`。如只处理界面可在生成命令后加 `--files app.py`。每次请求只发该文件编号源码和 Terra 对该文件的原始意见给本地 Qwen4。不发送事后诊断、验收输入或预期。模型按原始行号提出局部替换，检查范围、重叠、改动量、语法和公开入口。整轮只尝试一次，意外中断时保留部分证据，使用新名称另行复测。

`changes.json` 分别列出成功应用的编辑与被拒绝而保留原文件的项目。只要有拒绝项，命令便返回非零。如果所有编辑都被拒绝，不生成新候选。每次验收先重建原版和返工的编辑，原始 Terra 意见只适用于首轮。重新审查全部新文件，核对并手工填入新的摘要。

```powershell
$approved = '重新审查后新候选的整个摘要'
.\.venv\Scripts\python.exe -B scripts/greenfield_b3_verify.py --run beta --reviewed-sha256 $approved --ui-smoke
```

## 界面流程和独立修订版

对已审查过的候选，可以通过 `greenfield_b3_ui.py --run beta --reviewed-sha256 $approved` 单独运行隐藏窗口交互。需要对照首轮时换用 `--run alpha` 和首轮批准值。如果窗口在构造时就报错，交互流程整体记为失败。

源码根目录下的 `library/` 是独立的修订版本，验收不依赖实验回执。先用以下命令离线列出该版本的原始文件和整包摘要。

```powershell
.\.venv\Scripts\python.exe -B scripts/greenfield_b3_ui.py --library --status
```

逐字审查 `library/conversations.py`、`library/archive.py` 和 `library/app.py` 后，手工输入已核对的摘要。只复制这三个文件，保留原始字节，拒绝链接和额外路径。其它文件、真实数据库和用户导出不进入验收副本。

```powershell
$approved = '修订版人工审查通过的整个候选摘要'
.\.venv\Scripts\python.exe -B scripts/greenfield_b3_ui.py --library --reviewed-sha256 $approved --core
```

`--core` 先复用十项核心检查。交互部分另开一个全新目录，创建合成 JSON 和临时数据库，调用真实 Tk 控件的回调。替换文件选择和二次确认弹窗，模拟先取消再确认删除。在 Python SQLite 连接事件中核对临时数据库路径，删除前核对选中的合成会话标题。八项观察涵盖导入、查阅正文、收藏、空结果清理、取消删除、确认删除、另一来源保留和回调错误。目录固定在 `.runtime/greenfield-b3/` 下，修订版的回执另存于 `library-<时间戳>/ui-acceptance-*.json`。这些检查针对本版中文按钮、Listbox、Entry 和 Text 控件，不评价布局、无障碍、物理鼠标键盘、真实系统弹窗或备份功能。
