# Beta 9 · 本机分段语音与 Gemini

[本机语音引擎](VOICE_B8.md)仍可单独使用。云端语音由项目所有者逐次选择。启用模型不代表同意外发。录音分段仅通过本机识别，Gemini 转写需要先选择一件已有 WAV。

## 启动

在应用根目录中启动本机 Strata，使用应用目录的 `.env` 或当前进程提供独立的 `MIAO_GEMINI_KEY`。请将工作区放在应用和私有状态目录之外。只向网关进程传递供应商凭据。下例任选一条执行，第二条同时启用已安装的 SenseVoice。

```powershell
.\Miao.cmd --google --both
.\Miao.cmd --google --voice-python (Get-Command python).Source --both
```

Google 采用固定官方地址直连。使用 `--cloud` 的原有四模型配置单独保留预算，OpenAI 的代理选项不适用于本页的 Google 请求。

## 桌面与终端操作

- **本机分段与唤醒**　在 App 的「语音工作台」选择本机识别模型，点「开始录音」，每次最长 30 秒。勾选「本轮唤醒词」后，首个包含该词的本机识别片段唤醒显示，丢弃此前内容，保留该词之后的文字和后续片段。默认词为「你好喵喵」，允许修改为 2 至 24 个字符。每轮重新等待。该功能依赖单段文本匹配，跨段、同音异字或噪声可能导致漏检。没有常驻监听、后台录音或自动发送。
- **打断**　开始录音时暂停已有播音。录音期间检测到新的发声也会暂停本面板的播放。点「打断」关闭采集、清除待处理队列、按令牌取消本次在途调用，并忽略迟到的结果。声量门槛可能受环境噪声影响。已提交的云请求无法保证停费。
- **云端转写**　在「媒体工作台」导入一件不超过 30 秒、4 MiB 的 PCM WAV。支持 8 至 48 kHz、16 位、单声道或双声道。返回「语音工作台」，选择 `gemini-3.5-transcribe`，核对语言和素材，再授权并点击「转写素材」。选中云端模型后录音按钮禁用。识别结果只供查看和手动编辑，不进入聊天、记忆或工具执行。
- **云端合成**　填写 1 至 320 字的朗读内容。选择 `gemini-3.8-flash-tts`，音色可选 Kore、Puck、Aoede、Orus。核对文字、确认外发、点击「合成语音」。文字按原文提交，无额外提示词。该模型未在此接口中调节语速，Windows 合成保留语速控制。返回 WAV 后可手动试听或下载。
- **撤销与确认**　云端授权绑定本次选择，变更文字、语言、音色、模型或素材都会清除。使用后再次提交需要重新确认。TUI 在「本机语音」中分列本机和云端操作。选中云服务后要核对目标、正文或素材 ID。终端合成的 WAV 显式保存到项目素材库，不自动播放。

## 接口与隐私

所有者接口仍为 `POST /v1/voice`。使用本机语音时不填 `allow_cloud`。云请求需要同时指定操作、固定的模型 ID 和布尔值 `allow_cloud=true`。客户端不传密钥、地址或自定义网络头。示例使用合成文字，第二个示例中的 ID 需替换成当前项目显式选择的音频资产。

```json
{"action":"speak","text":"今天的天气很好。","model":"gemini-3.8-flash-tts","voice":"Kore","language":"zh-CN","allow_cloud":true}
```

```json
{"action":"transcribe","asset_id":"media_替换为摘要","model":"gemini-3.5-transcribe","language":"zh-CN","allow_cloud":true}
```

转写也支持在所有者 API 直接填写 Base64 字段 `wav`，与 `asset_id` 二选一。AgentFlow 对授权音频重封装，去除附加容器元数据，仅提交对应 PCM。此操作无法去除声音本身包含的信息。每个请求可以传独立的 32 位十六进制小写 `token`，用 `{"action":"interrupt","token":"同一令牌"}` 请求中止。

Go 的 `POST /v1/audio/speech` 和 `POST /v1/audio/transcriptions` 继续共用本机入口。`gemini_speech` 开关开启且项目未启用内部货币限额时，能力目录列出两个云模型。云请求只接受单个 `X-Miao-Allow-Cloud: 1`，与本机限定头冲突时拒绝。本机路径继续只接受 `X-Miao-Local-Only: 1`。仅向 `https://generativelanguage.googleapis.com/v1beta/models/` 下对应模型的 `:generateContent` 路径发送固定格式，不经过环境代理，不跟随重定向，不做自动重试或跨模型回退。云语音目前未在应用内按秒计费或持久化订单回执，超时后请核实供应商账单。

本次根据 Google 的 [GenerateContent 协议](https://aistudio.google.com/api-reference/generate-content)、[语音合成说明](https://ai.google.dev/gemini-api/docs/speech-generation)与 [Gemini 3.5 Transcribe 模型页](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-transcribe)实现并核对。使用单次合成返回的 WAV，识别设置为 VERBATIM 并提供语言提示。本机实现返回整段文字和总时长，没有逐字时间戳或校准置信度。

## 实机与复验

本轮通过 AgentFlow → Go → Google 合成「今天的天气很好。」再转写，返回文字与标点均一致。合成 WAV 为 24 kHz、单声道、16 位 PCM，共 42,720 帧，时长 1,780 毫秒。网关计时合成 3,894 毫秒，转写 1,502 毫秒。仅一次合成样本，不能据此估计真实对话、噪声环境、其他音色或服务稳定性。麦克风与播放交互使用合成设备及离线 IPC 验证。

离线测试不需要真实云端密钥，覆盖授权、模型切换、错误路径、取消、麦克风分段、唤醒和窄屏布局。

```powershell
Push-Location gateway
go test ./internal/service -run 'TestGemSpeech|TestSenseVoice|TestLocalSpeech'
Pop-Location
$env:PYTHONPATH=(Resolve-Path agentflow/tests).Path
$python=(Resolve-Path .venv/Scripts/python.exe).Path
Push-Location agentflow
& $python -X utf8 -m unittest -v test_voice_b7 test_voice_b9 test_tui_voice_b7 test_tui_voice_b9
Pop-Location
node desktop/voice-test.mjs
```

下面的[真实测试](../scripts/voice_check_b9.py)需要已授权账户，可能收费。输出目录需存在并使用新文件名。脚本仅处理固定合成样本，不使用真实音频设备。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts/voice_check_b9.py --live --output .runtime/voice-live.json
```

合成后会在同目录保留同名 `.wav`。仅在确认要再次转写时向相同命令追加 `--resume-asr`，脚本先核对 JSON 中的固定句子、模型、文件摘要与未完成状态。该模式不会再次提交合成。
