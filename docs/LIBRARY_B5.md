# Beta 5 桌面知识库

桌面端选择自己导出的 JSON 或 ZIP。导入后可以按标题或正文搜索，切换分支，查看附件清单，勾选片段向本机 Qwen4 提问。留空查询会显示最近导入的会话。独立版 MiaoLibrary 和 [Beta 4 命令行阅读器](LIBRARY_B4.md) 保留原入口，两者的数据库不会被自动扫描或迁移。

## 数据范围

- 只接受本机所有者客户端提交的文件内容。服务端没有根据用户指定路径读取文件的入口。原始文件不进入模型请求、运行历史或项目记忆。
- 支持 Claude 的 `uuid/chat_messages` 和 ChatGPT 的 `id/mapping/current_node`。以父节点链接还原分支。Claude 无父节点字段时按列表顺序连接，缺省取最后一条消息。优先显示当前分支，去除内容和附件均相同的重复分支。
- 仅保留筛选后的用户与助手正文、标题、附件元数据和有限预览。忽略结构化工具调用、工具结果、系统消息、隐藏推理和可识别的授权文本。数据库记录保存在项目状态目录下的 `*.library-b5.sqlite3`，按来源和会话编号更新。重新导入后，内容已变化的旧分支编号失效。删除会话会一并删除其分支和预览，原导出文件保留。
- 标题、正文、文件名、文本预览、查询和回答应用变量识别规则。识别出的凭据会被替换为 `[已隐藏]`。同一会话内已识别值的重复出现也会遮盖。未知格式、跨消息拆分的凭据和自然语言提示注入仍可能漏检。数据库是明文，导入前请检查原始文件，续聊前请核对所选片段。
- 输入文件最大 32 MiB。ZIP 只读 `conversations.json` 或 `conversations-数字.json`，以及相同目录下明确引用的附件。会话 JSON 解压总量最多 64 MiB，分支展开后正文和附件 JSON 合计最多 96 MiB。拒绝路径穿越、符号链接、加密条目和断链或有环的会话。导入验证完成后才批量写库。
- 附件只提供安全文本预览。支持导出中已有的 `extracted_content` 或 ZIP 内相对名称匹配的 UTF-8 TXT、MD、CSV、LOG、JSON 文件。每份最多 64 KiB，最多展示 2048 字，ZIP 文本预览累计读取限 4 MiB。未匹配或非文本附件只显示清单，不下载外链，不渲染 HTML，不执行附件。

## 检索与续聊

普通搜索按不区分大小写的字面子串匹配标题和所有分支正文，每个会话只显示最相关的分支。启用语义扩展后，本机 Qwen4 只接收当前检索词，提出最多八个相关短语。库内结合原词和扩展词排序，优先原词命中。该方式不创建向量索引，不能保证所有近义表述均能命中。语义扩展和续聊都验证 Strata 本机路由。模型不可用时普通搜索仍可用。

续聊按会话、分支和片段号从本机数据库重新取出已选内容，最多八段，每段至多 1200 字，支持跨会话组合。历史以不可信 JSON 引文进入无工具请求，不重建旧角色、审批、运行或授权。最近三轮问答由客户端随本轮问题传入。不会自动把知识库内容带入普通工程运行。

## 所有者 API

统一使用 `POST /v1/library`。所有读写都要求 owner 身份。请求只接受各操作声明的字段。

| action | 其他字段 | 响应要点 |
| --- | --- | --- |
| import | filename 文件名，data 为 Base64 文件内容 | imported 和 skipped 数量 |
| search | 可选 q、semantic、offset、limit | items、total、mode，默认每页 20，最多 50 |
| read | id，可选 branch、offset、limit | branches、excerpts、attachments、total，每页最多 100 |
| attachment | id、branch、attachment 编号 | name、text、truncated |
| chat | picks 为 id、branch、index 组成的对象数组，另有 question 和可选 turns | model 和 answer |
| forget | id | deleted 数量 |

## 合成验收

```powershell
.\.venv\Scripts\python.exe -B -X utf8 scripts/library_b5_check.py
Push-Location agentflow
..\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -p test_library_b5.py -v
Pop-Location
```

默认使用临时项目、模拟网关和实际 ASGI 路由。另加 `--strata` 执行两次本机模型请求，分别验证查询扩展和跨会话代号提取。可用 `--output` 指定全新的回执文件。脚本不读取个人导出。
