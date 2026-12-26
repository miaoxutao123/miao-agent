# Go 网关的向量化与重排

这两个接口返回单个 JSON 对象。请求使用项目网关的 Bearer 令牌，`Content-Type` 为 `application/json`。已有会话模型不能自动用于向量检索。先查看 `GET /v1/capabilities` 与 `GET /v1/models`，确认当前项目有相应操作、输入模态和维度。目录反映受信配置，不能证明后端已经装载了模型。

## 连接后端

按 [本机多模态示例](../gateway/config.multimodal.example.json) 配置项目、别名与独立的环境变量。在启动网关之前指定完整上游地址、真实模型名和所需的服务凭据。目录只公开别名和能力。客户端不传上游 URL、供应商令牌、代理或任意附加参数，网关不跟随重定向。

| `protocol` | `operation` | 输入与上游 |
| --- | --- | --- |
| `openai_embeddings` | `embedding` | 仅文本，使用兼容的嵌入接口。`MIAO_OPENAI_KEY` 只允许官方 `https://api.openai.com/v1/embeddings` |
| `gemini_embeddings` | `embedding` | [原有中转](GEMINI_B6.md) 与 [Google 官方直连](BETA9.md) 使用独立别名，需逐次授权 |
| `miao_embeddings` | `embedding` | 限数值回环地址，按后端能力声明 `input_modalities` |
| `rerank` | `rerank` | 纯文本可用 HTTPS 或回环 HTTP，包含图像、音频、视频能力的配置限数值回环地址 |

`input_modalities` 默认为 `["text"]`。只有后端实际支持混合输入时才声明对应组合，例如 `["text","image","audio","video"]`。对于私有资料，使用可信的本机模型并指定固定别名。设置请求头 `X-Miao-Local-Only: 1` 可在选路前限定数值回环端点，此限制也计入请求指纹。AgentFlow 项目向量库默认只允许本机直连。Gemini 例外需要同时指定模型和外发许可。网关本身不安装模型、生成替代向量或下载附件。

向量模型可设置 `dimensions`、`embedding_space` 与 `model_version`。默认空间为 `default`，未声明版本时由协议、启动时的端点和模型名生成标识。原址替换权重或预处理器时，需要显式更新版本并重新建索引。仅向量维度相同不足以证明可跨模型比较。

## 向量化

`POST /v1/embeddings` 接受单个字符串或 1 至 128 个样本。每个样本是非空文本或一个内容数组。需要多条内容共同生成一个向量时，外层数组装样本，内层数组装同一样本的各个部分。下例的两个样本会得到两个向量。

```json
{
  "request_id": "emb-demo-01",
  "project_id": "strata",
  "role_or_model": "model:embed-local",
  "input": ["春日湖面", "林间小径"]
}
```

```json
{
  "request_id": "emb-demo-01",
  "model": "embed-local",
  "embedding_space": "landscape",
  "model_version": "v1",
  "dimensions": 2,
  "data": [
    {"index": 0, "embedding": [0.6, 0.8]},
    {"index": 1, "embedding": [0.8, -0.6]}
  ],
  "usage": {"input_tokens": 8, "output_tokens": 0}
}
```

示例用二维向量说明格式。多模态配置使用 768 维，[可选 CPU 中文模型](CPU_TEXT_B6.md) 使用独立的 512 维空间。将 `project_id` 改为令牌绑定的项目。可选 `dimensions` 为 1 至 16,384，须与模型配置匹配。目录中维度 0 表示没有预设值，响应取本批实际维度。网关会检查向量数量、索引范围及唯一性、维度一致性、非零向量和有限数值，并按原输入顺序排列。

下面是一个同时含图、文、音频和视频的 `input` 字段值。省略号须替换为完整 Base64 内容。只有文字的内容数组按原顺序连接，混合数组按原顺序完整转发。

```json
[
  [
    {"type":"text","text":"这段演奏与画面中的乐器"},
    {"type":"image_url","image_url":{"url":"data:image/png;base64,..."}},
    {"type":"input_audio","input_audio":{"format":"wav","data":"..."}},
    {"type":"video_url","video_url":{"url":"data:video/mp4;base64,..."}}
  ]
]
```

- 图像接受 PNG、JPEG、WebP，音频接受 WAV、MP3，视频接受 MP4、WebM。图像和视频使用内联 data URL，音频使用格式名和裸 Base64。禁止外部地址和文件路径作为媒体引用。
- 每个样本最多 128 个内容部分。每个请求最多 8 个媒体，解码合计最多 8 MiB，JSON 合计最多 12 MiB。网关检查编码和文件头，具体解码与编解码器支持由后端负责。
- 显式 `model:别名` 只使用该模型。`role:角色` 仅在登记前选择满足项目、操作、维度和全部所需模态的候选。缺少可用能力返回 `422 no_allowed_model`，不会丢弃媒体改发文本。

## 重排

`POST /v1/rerank` 的 `query` 是一个样本，`documents` 是 1 至 128 个样本。查询或文档可使用前述内层内容数组。`top_n` 默认为全部文档，范围从 1 到文档数。

```json
{
  "request_id": "rank-demo-01",
  "project_id": "strata",
  "role_or_model": "model:rerank-local",
  "query": "哪里有水？",
  "documents": ["林间小径", "春日湖面"],
  "top_n": 1
}
```

```json
{
  "request_id": "rank-demo-01",
  "model": "rerank-local",
  "results": [{"index": 1, "relevance_score": 0.92}],
  "usage": {"input_tokens": 12, "output_tokens": 0}
}
```

结果须恰好包含 `top_n` 项，按分数从高到低排列。`index` 从 0 起，指向原文档列表，不能重复。分数可以为负。坐标和分数须为绝对值小于 `1e100` 的 JSON 数字。网关不回传供应商附加的文档、解释或内部元数据。

## 上游契约与回执

向量化发往上游的字段为 `model`、数组形式的 `input` 与客户端指定的可选 `dimensions`。重排发送 `model`、`query`、`documents`、`top_n`。`model` 使用网关启动时确定的真实模型名。上游应以 HTTP 200 返回一个完整的 JSON 对象，包含示例形状的 `data` 或 `results`，响应最多 32 MiB。建议提供 `usage.prompt_tokens` 或 `usage.input_tokens`。网关自行填写公开模型别名、请求 ID 与向量空间标识。

两条接口共用[网关的限额、排队和账本](GATEWAY.md)。无需先调用 `/v1/context`。检索按去掉上游模型名的规范化请求 UTF-8 字节数加 64 估算输入，并根据图像尺寸追加预估量。重排为每份额外文档再计一次查询费用预估。设置正数 `window_tokens` 时，超出该估算上限会返回 `422 input_too_large`。Base64 也占字节，较大的媒体可能需要拆批。此估算无法反映所有媒体计费方式。

有项目预算时需配置 `token_counter: byte_estimate`、正数窗口与价格。检索仅计输入，可将输出单价设为 0。有效输入用量统一记为 `input_tokens`，向量与分数的 `output_tokens` 为 0。只有总数、输入数无效或两个输入字段互相矛盾时返回 `usage: null`，保留预留额。实际费用、预留与未计量请求可查 `GET /v1/usage`。显式拒绝释放预留，断流、取消、未知状态和异常回执保留预留。

| 情况 | 处理 |
| --- | --- |
| `400`、`401`、`403` | 分别检查请求结构、网关令牌和项目归属 |
| `409` | 同一客户端及项目共享会话、向量、重排请求 ID。重复请求返回已有状态，内容或操作变化返回 `request_conflict`。不会重放结果 |
| `429` | 查询容量、排队、上游冷却及预算。排队期间可用 `POST /v1/requests/{id}/cancel` 取消，排队取消不登记 |
| `502`、`504` | 请求已登记。先查 `GET /v1/requests/{id}`。上游拒绝、错误响应、在途取消或超时均不触发自动重试。账本不保存向量、原文或媒体 |

## 离线验证

在 `gateway` 目录执行 `go test -count=1 -run '^TestRetrieval' ./internal/service`。测试使用临时回环 HTTP 服务、合成凭据和内存账本，覆盖路由、跨项目目录隔离、同一 ID 跨操作冲突、混合输入转发、异常数据、重定向、限流、取消和费用。文件头样本仅验证传输与校验逻辑，实际语义效果和媒体解码能力由所接模型另行验证。
