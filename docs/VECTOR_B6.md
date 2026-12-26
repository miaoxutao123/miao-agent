# 项目多模态向量库

向 AgentFlow 的 `POST /v1/vectors` 发送 JSON，使用当前项目的所有者令牌。该入口只接受本机客户端，不接受浏览器 Origin、路径、远程媒体地址、项目切换或自定义上游。普通对话和导入不会自动建立向量，也不会把搜索命中加入上下文或批准工具调用。

## 先检查模型

查看 Go 网关的 `GET /v1/models`。AgentFlow 的同名接口为对话选择器保留，只列生成模型。向量服务默认使用 `embed-local` 和 `rerank-local`，本机模型要求 `local_endpoint=true`、不走代理、`operation` 分别为 `embedding` 和 `rerank`，且 `input_modalities` 包含本次输入类型。模型不可用时返回错误，不会自动切换云端或改用关键词。

图片、音频、视频和文本必须由一个支持相应模态的联合嵌入模型映射到同一空间。网关的 `miao_embeddings` 协议要求上游接收字符串或内容分段数组组成的 `input` 批次，返回具有 `index` 和 `embedding` 的 `data` 数组。仅支持文本的端点仍可用于文本库。模型质量、编码格式和组合输入支持取决于本机服务。此功能不提供或下载模型权重。

## 在终端使用自己的文件

在已经为当前项目配置好 `MIAO_DAEMON_TOKEN` 的终端运行。脚本连接 `127.0.0.1` 上的 AgentFlow，端口取 `MIAO_PORT`，默认 8722，也可在命令前加 `--port 8722`。脚本不读取凭据文件，不接受命令行令牌。请使用与服务端一致的所有者令牌，勿把它写进示例命令或对话。若使用便携版，将示例中的 `python` 换成 `.\runtime\python.exe`。

先运行 `stats` 核对连接。把示例路径换成明确选择的本机文件，每个 `add` 单独提交一个条目。相同 ID 重新提交时会替换该空间中的旧内容。

```powershell
python scripts/vector_api_b6.py stats
python scripts/vector_api_b6.py add notes --file ".\样本\记录.md"
python scripts/vector_api_b6.py add cover --text "雨后远山" --file ".\样本\封面.png" --meta "topic=自然"
python scripts/vector_api_b6.py add music --file ".\样本\鸟鸣.wav"
python scripts/vector_api_b6.py add scene --file ".\样本\山谷.mp4"
python scripts/vector_api_b6.py search --text "雨后的山谷" --modality image --modality video --limit 5
python scripts/vector_api_b6.py search --file ".\样本\参考.jpg" --text "相似的构图" --modality image
python scripts/vector_api_b6.py search --file ".\样本\鸟鸣.wav" --modality text --vector-only
python scripts/vector_api_b6.py search --text "远山" --rerank
```

`--file` 可以重复，每种模态最多一个。一个命令中的文件和文字合并为一项。文本文件支持 UTF-8 的 TXT、MD、RST、CSV、JSON 和 JSONL，作为纯文本处理，与附加文字合计不超过 8192 字符。图片、音频和视频的格式与大小见下节。脚本不遍历目录，不接受通配符、网络路径、链接或路径中的 Windows 重解析点。文件名和路径不会自动写入索引。终端可能保存命令历史，敏感文字建议从选定文本文件读取。

也可以用 `--asset-id` 引用当前项目的媒体资产，或用 `library` 选择已经导入的会话片段。下面的文档和分支 ID 需换成实际值。最后一条仅删除列出的向量引用，磁盘原文件和会话原文保留。省略 `--model` 时，删除会覆盖指定 ID 在本项目下的所有模型和版本。

```powershell
python scripts/vector_api_b6.py library 0123456789abcdef fedcba9876543210 1 3
python scripts/vector_api_b6.py delete notes cover --model embed-local
```

正常结果和错误均向标准输出写一行 UTF-8 JSON。退出码 0 表示成功，1 表示请求或服务失败，2 表示本地输入错误。脚本不跟随重定向、不自动重试。遇到超时，请先用 `stats` 和 `search` 核对写入状态。命令帮助见 `python scripts/vector_api_b6.py search --help`。

## 可选的外部 Gemini 嵌入

**以下命令会把本次选择的素材或查询发送到外部 pie-xian 服务，可能产生费用。** 只对有权外发的内容使用。认证信息和上游地址由本机 Go 网关管理。项目目录中必须已配置固定别名 `embed-gemini`，操作为 `embedding`，空间为 `gemini-embedding-2`，版本非空。实际可用模态以该别名的 `input_modalities` 为准。

每次执行 `add`、`search` 或 `library` 都需同时明确指定 `--model embed-gemini --allow-cloud`。缺少其中一个会拒绝请求。授权只对本次请求有效，不接受角色路由或其他别名。以下两条都使用合成文字。

```powershell
python scripts/vector_api_b6.py add demo-red --text "A red square" --model embed-gemini --allow-cloud
python scripts/vector_api_b6.py search --text "红色方块" --model embed-gemini --allow-cloud
```

直接调用所有者接口时，给 `upsert`、`search` 或 `index_library` 请求添加顶层字段 `"model":"embed-gemini"` 和 `"allow_cloud":true`。仅接受 JSON 布尔值。写入时只发送需要计算嵌入的选定文字和媒体，知识库只发送明确选择的片段文字。查询时仅发送查询内容。文件名、条目 ID、元数据和检索命中不会作为额外字段送给外部模型。媒体字节可能含有文字、位置等敏感信息，提交前请自行核对。

重排仍限定本机。外部与本机模型的索引分开，默认查询不会检索外部模型空间。统计与删除都在本地执行，不接受 `--allow-cloud`。例如 `python scripts/vector_api_b6.py delete demo-red --model embed-gemini` 仅清理本地索引，不会撤回已提交给外部服务的内容。

## 写入与查询

以下请求逐条发送。文本最多 8192 字符，每批 1 至 64 项。ID 在同一空间内唯一，使用英文字母或数字开头，其余还可用 `_ . : -`，总长不超过 128。`lib:` 为知识库保留。可选 `metadata` 是扁平对象，最多 24 个短字段，支持字符串、数字和布尔值。

```json
{"action":"upsert","items":[{"id":"red","text":"红色方块","metadata":{"topic":"颜色"}},{"id":"blue","text":"蓝色圆形"}]}
{"action":"search","query":"红色","limit":5,"hybrid":true}
{"action":"stats"}
```

写入回包中的 `indexed` 为来源条数，`embedded` 为新计算的向量数，`reused` 包括批内重复与已有缓存。相同内容共用一条向量，修改 ID 对应的内容会替换原引用。只修改 metadata 会复用向量。响应校验失败时整批不提交。

把下面的占位符换成有效值。媒体工作台 ID 取自 `GET /v1/media` 的 `assets[].id`。已有资产按摘要核对，支持 PNG、JPEG、WAV、MP4。工作台可导入的格式仍受其自身限制。也能直接提交内联数据，支持 PNG、JPEG、WebP、WAV、MP3、MP4 和 WebM。每项每种模态至多一个，文本与各媒体一起编码为一个向量。单次请求最多 8 件媒体，解码后合计不超过 8 MiB，HTTP 请求体最多 12 MiB。

```json
{"action":"upsert","items":[{"id":"cover","asset_id":"media_<64位摘要>","text":"封面"},{"id":"clip","video_url":"data:video/mp4;base64,<视频>"}]}
{"action":"search","query":"山谷","modalities":["image","video"]}
{"action":"search","query":{"audio_url":"data:audio/wav;base64,<音频>"},"modalities":["text"]}
{"action":"search","query":{"image_url":"data:image/png;base64,<图片>","text":"色彩相近"}}
{"action":"search","query":"红色","rerank":true,"rerank_model":"rerank-local"}
```

`hits` 按相关度排序，默认 10 项，最多 50 项。模态过滤为任一匹配，组合项同时属于多种模态。相同内容仅显示一项，以 `references` 标明引用数，优先显示词面匹配较好的来源。每项返回 ID、来源、文本、元数据、摘要、余弦相似度和词面得分。纯向量查询设 `hybrid=false`。默认有可用文本时，`score` 为 75% 余弦加 25% 关键词覆盖率，连续汉字用相邻二字切分。开启重排后最多取 64 个候选，以 `rerank_score` 对带文字说明的条目重新排序，无文字的媒体保留原位置。重排模型须支持查询模态与文本。重排失败会报错。

## 已导入知识库与删除

用 `POST /v1/library` 的 `search`、`read` 取得文档 ID、分支 ID 和片段编号，然后明确选择 1 至 8 个片段。编号从 1 开始。每个命中的 `source.doc`、`source.branch` 和 `source.index` 可用于回看原文。重新导入后失效的分支和被遗忘的文档会在同一 SQLite 事务中清除相关向量引用。手工写入的独立副本需单独删除。

```json
{"action":"index_library","picks":[{"id":"0123456789abcdef","branch":"fedcba9876543210","index":1}]}
{"action":"delete","ids":["lib:fedcba9876543210:1","red"],"model":"embed-local"}
```

删除只作用于当前项目的指定 ID，默认覆盖其所有模型与版本。可用 `model`、`version`、`space`、`dimensions` 缩小范围，删除最后一个引用时回收向量。统计和删除不需要模型在线。

## 隔离、备份与复测

索引按项目、模型别名、模型版本、嵌入空间和实际维度分开。可在写入与查询时用上述四个可选字段指定或核对目标。版本与空间来自网关的 `model_version` 和 `embedding_space`。同名端点原地替换权重时须主动修改网关配置中的版本，并用原始材料重新索引。端点地址与模型名相同的自动版本无法感知权重变化。

首次使用创建与项目状态文件相邻的 `.vectors-b6.sqlite3`，旧版无需改表。SQLite 存放归一化 float32 向量、脱敏后的文本、来源摘要与元数据，不存内联媒体字节。数据为本机明文，文本脱敏不能检查媒体中的敏感内容。请先确认授权。精确扫描耗时随向量条数和维度线性增长，适合中小项目。停服后将主库、知识库、媒体目录和向量库一起备份恢复。回滚时停服并移走向量库即可，原知识库与媒体可继续使用。恢复不一致的备份后，首次访问会清理没有对应分支的向量引用。

```powershell
python scripts/vector_b6_check.py --media image audio video --rerank
python scripts/vector_b6_check.py --gateway http://127.0.0.1:8721 --project strata --model embed-local
```

第一条使用模拟向量和临时库，视频样本需要本机 ffmpeg。第二条通过进程环境中的 `MIAO_GATEWAY_TOKEN` 访问已运行的回环 Go 网关，只提交合成数据。按服务能力追加 `--media image audio video` 或 `--rerank`。这些检查验证请求、缓存、查询和删除流程，不能据此评估模型召回质量。
