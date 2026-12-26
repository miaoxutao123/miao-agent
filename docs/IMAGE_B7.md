# Beta 7 · pie-xian 图片工作流

用户选择图片模型、确认外发并提交后，AgentFlow 将一张图片记为一个持久任务。Go 网关把提示词送往指定服务。成功后，用户在媒体工作台可预览、导出，或单独授权将图片加入[项目向量库](VECTOR_B6.md)。普通聊天和 Qwen4 的参数绘图工具不会触发云端图片调用。

## 安装和连接

[示例配置](../gateway/config.image.example.json)包括本机 Qwen4、`gpt-image-2.6`、`gpt-image-2.5` 和 `grok-imagine-image-lite`。图片使用 `pie_images` 协议。可用性通过本机配置确定，实际权限和价格以中转服务为准。本轮实机验证中 `grok-imagine-image-lite` 返回两张 JPEG，尺寸和内容均不符合要求。`gpt-image-2.5` 返回 524，`gpt-image-2.6` 未获确认。两笔均未重发，详见 [Beta 7 实测](BETA7.md)。服务商收到提示词，可能产生费用。请先确认外发范围，不要在提示词中包含机密。

下例在源码根目录启动独立服务，需要本机 Strata、已构建的二进制、已有工作目录和独立的私有状态目录。若通过其他启动器启用同一配置，不要占用相同端口和状态库。需要使用 PowerShell 7 的隐藏输入。

```powershell
$env:MIAO_DAEMON_TOKEN = Read-Host "Private owner token" -MaskInput
$env:MIAO_PIEXIAN_KEY = Read-Host "pie-xian API key" -MaskInput
$env:MIAO_IMAGE_URL = "https://api.pie-xian.com/v1/images/generations"
$env:MIAO_IMAGE_MODEL_26 = "gpt-image-2.6"
$env:MIAO_IMAGE_MODEL_25 = "gpt-image-2.5"
$env:MIAO_IMAGE_MODEL_LITE = "grok-imagine-image-lite"
.\.venv\Scripts\python.exe scripts/local.py --workspace E:\Projects\demo --state E:\MiaoState\demo --config gateway/config.image.example.json
```

所有者令牌使用独立随机值，至少 24 字符。另一个终端中的客户端仅需该令牌。私有令牌、供应商密钥和上游地址不属于模型上下文。此配置只启用图片和本机对话。若要检索，请将所需编码器也配置到同一项目。停止后清理当前终端的临时凭据。

## 终端操作

在终端按 Ctrl+P 打开「媒体工作台」，仍可刷新原有状态页。已配置云端出图时按 G 选择图片模型，填写提示词后按 Enter。确认界面会展示目标、模型、规格和完整提示词。按 Esc 返回不会出图。点击「允许本次出图」才会提交。没有收到明确回执时记下屏幕上的请求 ID，再核对任务与账单。

按 J 打开任务列表，按编号、状态或模型名筛选。选择任务可查看完整 ID、提示词、错误和成功时的资产 ID。排队和运行中的任务可以在详情里确认取消。工作台关闭不影响已提交任务。

## 所有者接口

`GET /v1/media` 的 `adapters` 中，检查 `id=pie-image.v1`、`available=true` 以及该项的 `models`。该适配器在首次打开工作台时读取网关能力。未配置对应模型时不会出现。调整模型配置后需重启服务。

下例向 AgentFlow 的 `POST /v1/media` 提交。每次单独授权时由客户端生成新的 32 位小写十六进制 UUID。请保留原 ID 以便断线后核对。提示词最多 512 个字符。接口拒绝凭据形态的输入、密钥占位符、来源图片、非零种子或任意供应商选项。

```json
{
  "action": "submit",
  "adapter": "pie-image.v1",
  "request_id": "df331861e5e34dd69f7e1b2b41fa529c",
  "model": "gpt-image-2.6",
  "prompt": "清晨，青色远山和金色湖面，横向分层的纸雕风景，无字",
  "allow_cloud": true
}
```

提交回包的 `submitted_id` 等于请求 ID。按 ID 查找快照中的 `jobs`。同一 ID 和相同输入提交多次会返回已有任务，内容变化则拒绝。只发送一次上游请求，失败后不会偷偷换用其他模型。

| 状态 | 如何处理 |
|---|---|
| `queued`、`running` | 等待或提交 `{"action":"cancel","id":"任务ID"}`。进度表示本机阶段，无法估算供应商剩余时间 |
| `completed` | `job.output` 是媒体资产 ID。提交 `{"action":"preview","id":"资产ID"}` 或 `{"action":"download","id":"资产ID"}` 获取内联图像 |
| `failed` | `provider_rejected` 表示请求被拒或未连接，其他错误可能发生在本机处理阶段 |
| `cancelled` | 本机停止接收结果。已发送的请求可能产生费用。`not_dispatched` 表示重启后取消了尚在排队的旧任务 |
| `unknown` | 供应商结果未确认或进程中断。先核对账单与网关状态，再决定是否新建请求 |

资产使用 `media_` 加 SHA-256 寻址。同一张图重复写入只保留一份字节，生成来源保留所有对应任务。提示词和原图保存在私有状态库中。发送给向量接口的示例为 `{"action":"upsert","items":[{"id":"mountain","asset_id":"媒体资产ID"}]}`。默认使用本机编码器。外部编码需要[重新授权](GEMINI_B6.md)，出图许可不会自动延续到检索。

媒体工作台也允许导入不超过 8 MiB 的 MP4，用于预览、导出和向量索引。MP4 导入检查容器签名，播放和解码仍取决于运行环境与编码格式。

## 核对图片

`completed` 只代表图片已保存。请确认主体、风格和尺寸。Lite 可能忽略请求尺寸。一次真实请求指定 1024 × 1024，实际拿到 832 × 1248 的 JPEG。服务按实际图像头填充 `job.width`、`job.height`，与目标不一致时附 `job.warning = "size_mismatch"`。保留原图，不拉伸、不自动重试。

对已完成的 pie-xian 任务，终端可在任务详情中点击「本机复核」。也可以向 AgentFlow 的 `POST /v1/media` 发送 `{"action":"review_image","id":"任务ID"}`。它读取该任务的原始要求和已保存图片，释放媒体锁，再调用指定的本机 Strata `model:qwen4`。不传工具，不经代理，不允许云端回落。只有明确请求才会执行。回包提供 `model`、`verdict` 和简短的 `note`，其中 `match` 表示模型认为相符，`mismatch` 表示模型认为有差异，`uncertain` 表示不确定。模型可能误判，这些意见不会触发授权、重发或覆盖原图。

## 网关协议和费用

Go `GET /v1/capabilities` 的 `operations.image_generation` 发布端点及项目别名。直接调用 `POST /v1/images/generations` 需要项目网关 Bearer 令牌及 `X-Miao-Allow-Cloud: 1`，内容为 `request_id`、`project_id`、`role_or_model` 和 `prompt`。选择器必须为显式模型，例如 `model:gpt-image-2.6`。禁止角色路由、跨项目、本机限定冲突和重定向。图片请求通过 pie-xian 独立凭据直连固定地址，不使用 OpenAI 凭据或其代理。

固定请求每次一张，目标尺寸 1024 × 1024，要求内联 Base64。网关只解析单个 `data[].b64_json`，不会读取供应商返回的网络链接。校验 PNG 或 JPEG 的尺寸和完整解码，每边不超过 4096 像素，解码 Base64 后的文件最多 8 MiB。返回 `request_id`、`model`、`mime`、`sha256`、`b64_json` 和经过筛选的 `usage`。AgentFlow 再次核对摘要和 MIME 后才发布资产。

账本与其他网关操作共用请求 ID。可用 `GET /v1/requests/{id}` 查看状态，用 `POST /v1/requests/{id}/cancel` 请求取消。账本不保存原图或提示词，重复请求不会重新下载图片。可以在模型配置中给出正整数 `image_price_micros`，以每张图片的百万分之一美元为计价单位。示例没有预设单价。启动项目预算时必须先提供价格，成功按配置结算，明确拒绝释放预留，状态不明时继续保留。服务商实际收费以账单为准。

## 合成回归

```powershell
Push-Location gateway
go test -count=1 -run '^TestImage' ./internal/service
Pop-Location
$env:PYTHONPATH = (Resolve-Path agentflow).Path
.\.venv\Scripts\python.exe -m unittest discover -s agentflow/tests -p test_media_b7.py
.\.venv\Scripts\python.exe -m unittest discover -s agentflow/tests -p test_tui_image_b7.py
```

测试使用模拟上游和临时库，包含本机 API 授权、出图、持久化、取消、重启、导出和回到本机索引检索。测试不需要供应商凭据。
