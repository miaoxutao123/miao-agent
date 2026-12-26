# Beta 7 项目多模态知识库

项目所有者通过 `POST /v1/vectors` 管理资料。本版复用[项目向量库](VECTOR_B6.md)、[本机模型](BETA6.md)和[逐次允许的 Gemini 嵌入](GEMINI_B6.md)。普通对话不会自动收录，资料文字不会自动成为工具指令。索引保存脱敏后的文本、元数据、素材摘要和向量，不保存媒体字节。数据库是本机明文，媒体内部的文字、声音或附加元数据不会自动脱敏。

## 使用入口

TUI 命令面板选择「多模态知识库」。可在本地回看来源、按模型版本移除索引、添加长文、勾选媒体素材、以文字或工作台素材检索。长文编辑中使用 Ctrl+S 核对范围，媒体用空格多选。所有写入都经确认。云端检索和写入每次单独核对，取消不提交。

在拥有 `MIAO_DAEMON_TOKEN` 的终端连接已启动的项目服务。便携版可把 `python` 换为 `.\runtime\python.exe`。本机命令示意如下。

```powershell
python scripts/vector_api_b6.py document tides --title "潮汐笔记" --file .\tides.md --meta region=nearshore
python scripts/vector_api_b6.py sources
python scripts/vector_api_b6.py read doc:tides --offset 0 --limit 10
python scripts/vector_api_b6.py search --text "大潮观测" --source-id doc:tides --meta region=nearshore --rerank
python scripts/vector_api_b6.py assets media_替换为第一个摘要 media_替换为第二个摘要
python scripts/vector_api_b6.py search --file .\sample.png --modality video --vector-only
python scripts/vector_api_b6.py delete-source doc:tides --model embed-local
```

`document` 支持 UTF-8 编码的 TXT、MD、RST、CSV、JSON、JSONL。按纯文本读取，换页符 `\f` 作为分页边界。文件路径不会用作标题或提交给网关。PDF、扫描件及二进制办公文件需先提取成有序页面文本。本版没有引入 PDF 解析器或 OCR。`assets` 只引用当前项目的已存媒体，最多 8 项，合计最多 8 MiB。用上面的方法对需要外发的单次写入或查询显式追加 `--model embed-gemini --allow-cloud`。仅查看和删除时使用 `--model` 等范围条件即可，禁止外发标志。

## 所有者请求样例

每一行独立提交。将示意 ID 替换为 `sources` 或媒体工作台返回的实际值。

```json
{"action":"index_document","id":"tides","title":"潮汐笔记","pages":["第一页正文","第二页正文"],"metadata":{"region":"nearshore","year":2026}}
{"action":"index_assets","asset_ids":["media_替换为摘要"],"metadata":{"region":"nearshore"}}
{"action":"sources","limit":20,"offset":0}
{"action":"read_source","source_id":"doc:tides","model":"embed-local","limit":10}
{"action":"search","query":"大潮","metadata":{"year":2026},"source_id":"doc:tides","limit":5}
{"action":"search","query":{"asset_id":"media_替换为摘要"},"modalities":["text"],"hybrid":false}
{"action":"delete_source","source_id":"doc:tides","model":"embed-local"}
```

- `index_document` 的 `id` 是项目内稳定标识。使用英文字母或数字开头，其余可用 `_ . : -`，总长最多 128。标题可省略，否则为 1 到 200 字符。`text` 和 `pages` 二选一，合计最多 262144 个字符。每页单独分段，空页保留原页码但不建向量。先对全篇、标题、元数据统一脱敏，再切为最多 1024 段。单段最多 384 字符，在后半段优先选取换行、标点或空白边界，找不到时按字符切断。字符数不是模型 Token 数。
- 写入响应沿用 `indexed`、`embedded`、`reused`，另有文档 `source_id` 或每项媒体对应的 `source_ids`。同 ID 文档重建只替换当前项目、模型、版本、空间和维度内的旧引用。未变化的正文复用向量，标题与元数据不参与嵌入。每批最多发送 32 个缺失的文档段。所有批次通过校验后以单个 SQLite 事务替换整篇，任一批次失败保留原版。外部已成功处理的批次仍可能计费，不自动重发。改模型或权重版本后要重新建库，旧空间须单独清理。
- `sources` 返回 `total` 与 `sources`，每项含 `source_id`、`kind`、`title`、`entries`、`modalities`、`metadata` 和完整空间信息。`read_source` 返回 `total` 与 `items`。二者支持 `offset` 和 1 至 100 的 `limit`，默认分别取 100 和 10 条。若同一来源有多个版本，指定 `model`、`version`、`space`、`dimensions` 能精确定位。文档片段 `source.page` 是原页号，`source.index` 是全文段号，均从 1 开始。`source.start` 和 `source.end` 是脱敏且去除页首尾空白后的页内字符区间，起点从 0 开始，终点不包含在内。
- `search` 支持 `source_id` 与 `metadata`。元数据要求每个指定的字段都存在且类型和值相同。先过滤引用，再按内容摘要去重。命中 `references` 只计满足条件的引用数。混合检索在正文、标题和元数据内匹配词面。按模态筛选、重排及分数语义见[向量库](VECTOR_B6.md)。查询内容可以送到已选嵌入模型，范围字段、旧资料和本机重排候选不会附加到云查询。
- `delete_source` 仅删除向量索引，原始会话或文件保留。未指定空间时删除本项目内该来源的所有版本。最后一个引用移除才回收向量。查看或删除不要求模型在线。`kb7:` 为分段和资产批量写入的保留条目命名空间。`lib:` 继续用于会话片段。
- [SDK 知识候选](PLUGIN_SDK.md)可由宿主核对摘要并选择后送入 `index_plugin`，只支持本机嵌入。

## 兼容与测试

沿用 Beta 6 的 SQLite 表，来源字段在既有 JSON 内。旧条目按现有 ID 或分支派生来源键，无需迁移。回滚时先停服务、连同状态和素材目录备份，再切换旧版。旧版不会识别新增的批量来源操作，仍能按条目检索或删除。

在 `agentflow` 目录下通过环境变量将 `tests` 加入 `PYTHONPATH`，执行以下离线测试。测试使用临时 SQLite、合成素材和模拟模型。

```powershell
$env:PYTHONPATH = (Resolve-Path tests).Path
..\.venv\Scripts\python.exe -m unittest test_vector_b6 test_vector_cloud_b6 test_vector_api_b6 test_knowledge_b7 test_plugin_sdk test_tui_knowledge
```
