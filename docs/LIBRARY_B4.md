# Beta 4 会话库接入

可以在命令行检索 Claude、ChatGPT 导出文件，选几段给本机 Qwen4 续聊，或把用户偏好逐条写入当前项目记忆。独立版 MiaoLibrary 仍可离线查阅原始内容，原来的三个源码文件、打包白名单和验收摘要都保持不变。下面的接入命令依赖 MiaoAgent 源码环境，独立 ZIP 中没有这些命令。

## 查找与选择

在源码根目录运行。把文件路径换成自己选定的 `library.sqlite3`、UTF-8 JSON 数组或带 `conversations.json` 的 ZIP。建议将私人导出和数据库放在项目工作区之外。

```powershell
$python = '.\.venv\Scripts\python.exe'
$file = 'D:\Private\library.sqlite3'
& $python -B -X utf8 scripts/library_b4.py $file search '北岸'
$key = Read-Host '粘贴搜索结果第一列的十六位编号'
& $python -B -X utf8 scripts/library_b4.py $file read $key
& $python -B -X utf8 scripts/library_b4.py $file read $key --pick 1 3
```

空查询列出前 20 条，可加 `--limit 50`。检索按标题和正文做字面匹配。正文每段至多 1200 字，引用编号末尾的数字是片段号。编号绑定来源、会话 ID 和筛选后的文本。数据更新后请重新搜索。

只读路径不会创建数据库，也不会写收藏、改原文或自动访问外链。SQLite 连接启用只读模式并重新解析原会话对象。ChatGPT 仅取当前分支，Claude 仅取文本。工具消息、系统消息、可识别的授权或工具调用等片段会被略过，所以结果可能少于独立阅读器。原始导出和独立版数据库仍可能保留明文凭据，妥善保管。

## 本机续聊与项目记忆

使用已经配置好 `MIAO_DAEMON_TOKEN` 的 owner 终端，确认当前项目是要使用的本机 Strata 项目。服务默认在回环地址 8722，可通过 `MIAO_PORT` 或在子命令前加 `--port` 指定其他端口。令牌无需写进命令参数。

```powershell
& $python -B -X utf8 scripts/library_b4.py $file chat $key --pick 1 3
& $python -B -X utf8 scripts/library_b4.py $file remember $key
```

- **续聊** 必须选 1 至 8 段。核对终端预览后输入问题，空行退出。每轮将选中引文、最近三轮问答和当前问题发到 `POST /v1/library/chat`。问题和每条历史问答各保留至多 1200 字。服务逐轮核验项目和 `qwen4.local_strata`，固定选择 `model:qwen4`，关闭工具，拒绝附带调用的答复。历史内容作为 JSON 引文传递，不能恢复工具、权限或审批。不会创建 AgentFlow 会话或运行记录。后续问答只保存在当前命令进程内。
- **记忆** 可以加 `--pick 1 3` 缩小范围。仅从用户发言中按常见中英文偏好、项目约定的句式提取候选，不推断助手内容。直接回车跳过，输入屏幕给出的完整 `SAVE` 和该条摘要才会通过 owner 接口 `POST /v1/memory` 写入。再次确认同一候选会更新同名条目。已保存的引文会进入当前项目的记忆召回。通过 `POST /v1/memory/forget` 提交相应的 `{"key":"library/来源/摘要"}` 可删除。删除导出文件不会联动删除已确认的记忆。
- 预览、续聊请求和回答复用变量检测规则，隐藏已识别的密钥以及同一会话中检测到的重复值。规则可能漏掉没有标签或特别格式的凭据，也无法判定所有自然语言指令。选择片段、输入问题和保存记忆前请检查文本，避免粘贴凭据或把引用中的命令当成授权。终端回显和滚动历史也可能保留输入。

## 合成数据复测

```powershell
& .\.venv\Scripts\python.exe -B -X utf8 scripts/library_check_b4.py
Push-Location agentflow
..\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -p test_library_b4.py -v
Pop-Location
```

默认联测在临时目录使用实际 ASGI 路由和模拟网关。覆盖 JSON 与 SQLite 对照、身份检查、审批字段拒绝、只读续聊、记忆保存检索与删除。单测另覆盖 ZIP、分支选择、密钥遮盖、历史角色、空确认、逐条确认、受限上下文和非本机模型拒绝。若需独立核验本机模型，可在原生构建就绪后串行执行 `scripts/library_check_b4.py --strata`。该选项会用临时项目提交一个随机合成代号问题，可加 `--output` 指定全新的收据文件。
