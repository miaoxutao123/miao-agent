# 网关的图文、音频与视频输入

先用网关令牌查询 `GET /v1/capabilities` 和 `GET /v1/models`。前者按操作列出项目可用的模型和输入类型，后者同时给出各别名的 `local_endpoint`、工具和计费信息。别名的 `input_modalities` 省略时只接收文本。清单来自配置，不能据此证明后端能解码某种媒体。

## 从命令行选择小文件

使用已启动的本机网关，在项目的 Python 环境运行[命令行脚本](../scripts/infer_media_b6.py)。当前进程须已有与项目对应的 `MIAO_GATEWAY_TOKEN`。脚本不从文件寻找凭据，也不会读取运行中客户端的令牌。将下例文件名换成自己选择的合成样本。

```powershell
python scripts/infer_media_b6.py --gateway http://127.0.0.1:8721 --project strata --model qwen4 --question "图中红色方块在哪个位置？" --media .\samples\quadrants.png
```

用多个 `--media` 按参数顺序提交混合输入。下例需要另行配置同时支持四种输入的本机模型，`omni` 是示例别名。

```powershell
python scripts/infer_media_b6.py --gateway http://127.0.0.1:8721 --project demo --model omni --question "声音与画面里的动作是否一致？" --media .\samples\scene.png --media .\samples\sound.wav --media .\samples\clip.mp4
```

脚本只向数值回环地址提交，要求固定别名、回环上游、无代理和完整的输入能力。预检与生成使用相同的 ID、媒体内容和本机限制，工具列表为空。脚本不自动重试，不删除附件后改发纯文本。成功时输出请求 ID 和经筛查的回答。原始附件、令牌及过长的连续 Base64 形态字符串会被遮盖，回答仍可能描述样本中的敏感信息。

## 发送图片

在支持视觉输入的 Strata 模型配置中加入 `"input_modalities": ["text", "image"]`。以下是一个完整的请求体，包含一张合成的 1 × 1 PNG。将项目和别名改成当前令牌能访问的值。依次向 `POST /v1/context` 和 `POST /v1/inference` 提交相同的 JSON，均使用网关 Bearer 令牌。

```json
{
  "request_id": "inline_image_001",
  "project_id": "strata",
  "role_or_model": "model:qwen4",
  "messages": [
    {
      "role": "user",
      "content": [
        {"type":"text","text":"图片是什么颜色？"},
        {"type":"image_url","image_url":{"url":"data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="}}
      ]
    }
  ],
  "max_output_tokens": 128
}
```

文本消息仍可直接写成 `{"role":"user","content":"你好"}`。只有用户消息可以把 `content` 写成数组。数组可按顺序混排多段文字和多种媒体，不能同时携带工具调用或工具结果 ID。生成结果仍以原有 SSE 格式返回文本和工具调用。

## 内容格式

下表的 `BASE64` 代表对应文件的标准 Base64 编码，保留必要的末尾填充，不换行。

| 模态 | 数组元素示例 | 可用格式 |
|---|---|---|
| `text` | `{"type":"text","text":"比较这两个片段"}` | 非空字符串 |
| `image` | `{"type":"image_url","image_url":{"url":"data:image/jpeg;base64,BASE64"}}` | `image/png`、`image/jpeg`、`image/webp` |
| `audio` | `{"type":"input_audio","input_audio":{"data":"BASE64","format":"wav"}}` | `wav`、`mp3`，只填编码数据 |
| `video` | `{"type":"video_url","video_url":{"url":"data:video/mp4;base64,BASE64"}}` | `video/mp4`、`video/webm` |

每个请求的 JSON 最多 12 MiB。每条消息的数组含 1 至 128 项。整个请求最多 8 个媒体文件，解码后合计最多 8 MiB。图片每边为 1 至 16,384 像素，总像素不超过 67,108,864，WebP 仅接收静态图。网关检查文件头和图片尺寸，不解压整张图片或转码。格式匹配的损坏文件和不兼容的编解码器仍可能被上游拒绝。

网关不从文件路径、`file:` 或网络地址取附件。调用端只应编码用户有权提交的文件。**内联媒体会随请求发给选中的上游，包括需要上游分词的预检。** 若资料只能在本机处理，请在预检和生成请求中都设置 `X-Miao-Local-Only: 1`，将候选限制为回环端点。还需核实该服务本身也在本机处理数据。角色路由可能在多个候选之间选择。

## 路由与预算

网关从所有轮次汇总需要的输入类型。只有项目允许、操作匹配且能处理全部输入和所需工具的模型才进入候选列表。新模型请按其实际能力配置 `input_modalities`。

| 协议 | 网关允许声明的输入 | 转换或约束 |
|---|---|---|
| `openai_chat` | 文本、图像、音频、视频 | 保留各项与顺序。`video_url` 只用于支持该扩展的兼容服务。OpenAI 专用凭据禁用视频，Strata 计数器、Strata 或 Kimi 专用凭据禁用音频和视频。 |
| `openai_responses` | 文本、图像 | 数组映射为 `input_text` 与 `input_image`。 |
| `mock` | 文本 | 用于离线演示。 |
| `openai_embeddings` | 文本 | 仅用于 `/v1/embeddings`。 |
| `gemini_embeddings` | 文本、图像、音频、视频 | 仅显式授权的 [Gemini 嵌入](GEMINI_B6.md) |
| `miao_embeddings` | 文本、图像、音频、视频 | 仅允许回环服务。 |
| `rerank` | 文本、图像、音频、视频 | 多模态重排仅允许回环服务。 |

嵌入与重排的外层批次格式见[检索网关](GW_RETRIEVAL.md)。

### 为什么图片预检会多留额度

Strata 预检把图像转换成 Messages 的 `image` 块，`source` 含 `type=base64`、`media_type` 和原始编码数据。本机 Qwen4 的计数接口对同一合成文本报 27 个 Token，加一张图报 30 个，加两张报 33 个。单张图片从 1 × 1 到 1920 × 1080 共测七种尺寸，原始计数均为 30。在另一组 224 × 160 的四象限实测中，上游预检报 56，生成回执实际使用 90。

因此，带图时网关返回 `count_method="strata_image_estimate"` 和 `estimated=true`。原始计数在 `strata_tokens`。每张图按宽高各除以 16 并分别向上取整，再把两者相乘，最少预留 256。所有图片的附加估值之和为 `image_token_estimate`。预检的 `input_tokens` 等于原始计数加附加估值。上例为 56 + 256 = 312。这项估算用于规划与预留，不能保证覆盖所有视觉编码器。纯文本仍返回 `count_method="strata"` 和上游原始计数。

使用 `byte_estimate` 时，生成预检按完整上游请求字节数加 64，再加上述图片尺寸估值，避免压缩率很高的图片仅按 Base64 长度预留。结果可能远高于供应商实际的媒体 Token 数。最终按有效用量回执结算。按时长、帧数或其他单独费率收费的服务需要另行核对用量。

带媒体的请求在提交时核对输入估值和最大输出之和。超过已知窗口会被拦截，恰好相等可提交。命令行也在预检得到窗口后执行这项检查。直接提交且没有匹配预检时，网关只能使用已有窗口、已配置的字节估算或已知图片尺寸与输出额度。没有窗口配置时，直接提交无法提前判断是否超窗。

预算项目的生成预检摘要覆盖媒体和排列顺序。预检有效期为 5 分钟。在登记前修改输入需要重新预检。已登记的 ID 不能再次生成。详见[计量和费用](GATEWAY.md)。

| 响应 | 含义 |
|---|---|
| 400 `bad_request` | 消息结构、内联格式、文件头或大小不符合要求 |
| 422 `no_allowed_model` | 当前项目与选择器下没有满足全部条件的模型 |
| 422 `input_too_large` | 媒体输入加最大输出超过已知窗口 |
| 422 `context_required` | 预算项目缺少相同输入的有效生成预检 |
| 409 `request_conflict` | 已登记的 ID 被用于不同请求 |

## 验证范围

在 `gateway` 目录执行 `go test ./internal/service -run TestMedia`。在项目根目录执行 `python -m unittest discover -s agentflow/tests -p test_infer_media_b6.py` 验证命令行。合成数据和回环模拟服务覆盖混排顺序、图像转换、跨消息路由、预算绑定、重复请求、无效输入和凭据限制。

本机 Strata 的四次合成图定位复测全部命中。预检均标明估算值 312，实际输入均为 90。音视频测试只验证格式与转发，不评价真实模型的识别能力。语音转写和图片、音频、视频生成在能力清单中保留为未启用项。
