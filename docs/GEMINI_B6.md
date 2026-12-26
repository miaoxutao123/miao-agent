# Gemini 多模态嵌入 · pie-xian 接入

优先使用 [Gemini 配置](../gateway/config.gemini.example.json)。Go 只向固定的 `https://api.pie-xian.com/v1beta/models/gemini-embedding-2:batchEmbedContents` 发一次 Bearer 请求，不经过 OpenAI 代理，不跟随重定向。模型名为 `gemini-embedding-2`。这里接入第三方中转，材料会离开本机。使用时需要自行确认资料的外发范围、供应商条款和费用。

## 接口实测

| 测试 | 本次观察 |
|---|---|
| `/v1/embeddings` 单个英文字符串 | 200，3072 维，范数约 1，报告 10 个输入 Token |
| 同路径，两个字符串，要求 768 维 | 200，返回两条 3072 维向量。不能按请求值建库 |
| 同路径，按工作台的嵌套数组传 `image_url` | 500。这里只说明这次请求格式没有成功 |
| 原生 `:embedContent` 单图 | 200，3072 维 |
| 原生 `:batchEmbedContents` 图像、音频、视频、文本各一项 | 200，四条 3072 维向量，报告 357 个输入 Token |

网关把每个样本转换成一项 `requests`，图文等组合在同一项的 `content.parts` 中保序，二进制用 `inlineData`。不发送用户 ID、项目、文件路径、索引元数据、密钥变量名或内部请求号作为内容。原文件内部的元数据仍可能存在。按顺序校验 `embeddings[].values`，任何一行缺失或维度错误，本批不写入。用量来自 `usageMetadata.promptTokenCount`。请求失败不拆分重试。配置没有供应商价格，不会报告推算美元数。协议背景见 [Gemini 嵌入说明](https://ai.google.dev/gemini-api/docs/embeddings)，中转兼容性以实测为准。

## 运行

在应用根目录，PowerShell 7 的当前终端中设置临时环境变量。已有受信环境变量时跳过输入。示例适用源码环境，便携版把首行换成 `$app = ".\runtime\python.exe"`。切勿把令牌放进命令、工作区或发给模型。

```powershell
$app = ".\.venv\Scripts\python.exe"
$env:MIAO_PIEXIAN_KEY = Read-Host "pie-xian API key" -MaskInput
& $app scripts/piexian_models_b6.py --live
& $app scripts/gemini_check_b6.py --live --output .\gemini-result.json
```

第一条脚本只读 `GET /v1/models`。第二条会产生真实嵌入请求，使用 ffmpeg 生成合成视频，输出文件必须不存在。它会启动临时服务，验证不同模态、一次混合嵌入、重复写入、双向检索和删除。程序退出成功只表示链路和约束符合条件。语义命中需比较 `paired_queries` 中的 `expected` 与 `top`。不需要 CPU 权重或 Strata。

要持续使用，先启动本机 Strata，选择已有的可信工作区和独立的私有状态目录。进程环境的 `MIAO_DAEMON_TOKEN` 是所有者令牌，至少 24 字符，与 API Key 分开。在两个 PowerShell 7 终端分别设置相同的临时所有者令牌。只有运行服务的终端需要 pie-xian 凭据。

```powershell
$env:MIAO_DAEMON_TOKEN = Read-Host "Private owner token" -MaskInput
& $app scripts/vector_runtime_b6.py --gemini --workspace E:\Projects\demo --state E:\MiaoState\demo
```

启动器为 Go 进程配置 `MIAO_GEMINI_URL` 和 `MIAO_GEMINI_MODEL`。如需本机重排，在相同的启动命令追加 [CPU 选项](BETA6.md)即可同时启用本机与 Gemini 空间。服务由 Ctrl+C 停止。使用结束后从当前终端移除 `MIAO_PIEXIAN_KEY` 和 `MIAO_DAEMON_TOKEN` 环境变量。若凭据已经粘贴进聊天，建议在服务商处轮换。

在客户端终端运行以下命令，图片必须是手动选择且允许外发的文件。

```powershell
$app = ".\.venv\Scripts\python.exe"
$env:MIAO_DAEMON_TOKEN = Read-Host "Private owner token" -MaskInput
& $app scripts/vector_api_b6.py add cover --file .\red.png --model embed-gemini --allow-cloud
& $app scripts/vector_api_b6.py search --text "红色方块" --modality image --model embed-gemini --allow-cloud
& $app scripts/vector_api_b6.py delete cover --model embed-gemini
```

[所有者接口](VECTOR_B6.md)每次写入、查询和索引已选片段都要显式指定 `model=embed-gemini` 与 `allow_cloud=true`。查询只发送查询本身。直接调用网关时使用[示例](../protocols/multimodal.v1.json)中的 `cloud_embedding` 和 `cloud_headers`，另加网关的项目 Bearer 令牌。只允许 `model:embed-gemini` 和 `X-Miao-Allow-Cloud: 1`，不接受角色回落或本机限定请求。仅 Gemini 配置下省略模型也不会隐式外发。统计和删除留在本机。

## 目录探索

这次使用授权令牌查询中转目录，按名称筛选到 `agnes-image-2.5-flash`、`gpt-image-2.5`、`gpt-image-2.6`、`grok-imagine-image-2.0`、`grok-imagine-image-lite`、`minimax-h3-image`。重排名称包括 `bge-reranker-v2-m3`、`rerank-v4.0-pro`、`rerank-v5.0-pro`。目录随账号和日期变化。没有通过这些名称发起出图或云重排，也未验证对应的协议、权限或费用。后续应把各项操作放入独立适配器，分配单独授权。
