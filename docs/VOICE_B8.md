# Beta 8 · 本机语音识别与合成

## 两种识别路径

默认启动仍使用 Windows 语言包。添加 `--voice-python` 后，启动器会同时拉起独立的 SenseVoice CPU 进程。App 的「语音工作台」和 TUI 的「本机语音」可以选择两套已启用的识别后端。SenseVoice 使用模型的自动语言判断。语言选项控制 Windows 系统识别与朗读。

用户开启录音后，SenseVoice 模式的默认停顿为 420 毫秒，Windows 模式为 700 毫秒，也可手动切换短、中、长三档。录音仅在当前面板内运行，30 秒自动关闭，单个连续片段最长 8 秒。较长的前置静音仅保留最近约 200 毫秒。每一段独立解码，暂不做逐字假设、跨段拼音修正或说话人分离。

在 App 点击「打断」，会关闭输入、暂停播放、清空未处理的语音队列，并使用本次请求令牌通知 AgentFlow 取消在途请求。若模型已经进入本地推理内核，本段运算可能短暂继续。迟到结果不会追加到下一轮。听写内容需要手工核对、编辑和使用。不会据此自动执行、记入知识库或送给对话模型。

## 可选模型安装

在源码或便携版根目录操作。以下步骤需要 Windows x64 独立 CPython 3.14、pip 和 NumPy，本机用的是 Python 3.14.6 及 NumPy 2.5.1。不要选应用内置的精简解释器。请先确认[模型发布页](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17)及[识别后端说明](https://k2-fsa.github.io/sherpa/onnx/sense-voice/pretrained.html)中的使用条件。运行首次下载前需确认外网连接。

```powershell
$voice = (Get-Command python).Source
& $voice -B scripts/voice_models_b8.py --download
& $voice -B scripts/voice_models_b8.py
.\Miao.cmd --voice-python $voice --both
```

如本机有已授权的回环代理，可在下载命令后追加 `--proxy http://127.0.0.1:10808`。只有显式 `--download` 会访问模型仓库及 PyPI。后续启动不再联网。可用 `--root` 指定安装位置，再为启动器提供相同的 `--voice-root`。迁移到新目录时需要连同依赖一起迁移或重新安装。请使用受信目录，避免放到待分析的工作区内。

[准备脚本](../scripts/voice_models_b8.py)固定 Hugging Face 检查点版本、[sherpa-onnx 2.0.4](https://pypi.org/project/sherpa-onnx/2.0.4/) 和核心轮子版本，下载后核对 SHA-256，在 `.runtime/b8-voice/deps` 中独立安装。INT8 模型约 239 MB。网络中断时可再次运行下载命令，已完成的模型分段会复用。完整文件摘要不匹配时需要重新选择干净的安装目录。依赖及权重不包含在源码和便携包内。

## 宿主与网关

[启动器](../scripts/voice_runtime_b8.py)为本次运行生成独立临时令牌和数值回环地址。Go 网关读取 `sensevoice` 开关以及专用 `MIAO_SENSEVOICE_URL`、`MIAO_SENSEVOICE_TOKEN`。后端不能由客户端提供地址，不走代理，不跟随重定向。进程仅接收 JSON 中的 WAV 和语言选项，模型推理只读内存中的音频。处理失败时不切换到另一台模型，也不会重放。

- `GET /v1/model-capabilities` 可查看本项目的 `operations.asr.models`。网关层为 `GET /v1/capabilities`。
- AgentFlow `POST /v1/voice` 沿用所有者令牌。`transcribe` 可显式指定 `model` 为 `sensevoice-small` 或 `windows-dictation`。未指定时优先使用启动时已经启用的独立识别服务。提供 `wav` 或 `asset_id` 二选一。限制为 4 MiB、30 秒、8–48 kHz、16 位单声道或双声道 PCM WAV。返回 `model`、`elapsed_ms`、`duration_ms`、`text`、`segments`，独立模型没有校准置信度时返回 `confidence: null`。
- `speak` 使用本机 Windows 语音包，新增 `rate` 整数字段，范围从 -3 到 3，默认 0。App 可调整语速、试听和保存。TUI 可选标准、舒缓和较快，确认后保存为 WAV 素材，不自动播放。
- `interrupt` 携带原调用的 32 位小写十六进制令牌。只有活动令牌会命中。Go 层使用 `X-Miao-Local-Only: 1`，转写与合成分别对应 `POST /v1/audio/transcriptions` 和 `POST /v1/audio/speech`。

## 实机对照

以 Windows 中文朗读引擎合成同一组六个短句，每条音频分别提交两个识别器。测试中未使用真实麦克风、扬声器或外部语音服务。通过项目所有者 API、Go 网关和真实引擎往返计时，包含识别请求及解码，排除合成、录音、分段等待和项目服务启动。结果为一次本机测试，不能据此推断真人、噪声、口音和其他硬件下的识别质量。

| 指标 | Windows 识别 | SenseVoice CPU |
|---|---:|---:|
| 规范化后逐句完全一致 | 2/6 | 5/6 |
| 字符编辑次数 / 64 个参考字符 | 13 | 1 |
| 字错率 | 20.31% | 1.56% |
| 转写中位耗时 | 1101 ms | 180.5 ms |

计算采用不区分大小写的字母和数字字符，去除空白、标点并保留数字写法。独立模型的唯一差异是将「三点」写成「3点」。复用了上一版易错句「今天的天气很好。请打开项目知识库。」作为回归。Windows 将后半句识为「影打开项目贴息库」，本机独立引擎正确。早期单句、语速和静音测试也通过。示例句在朗读速度 -2、0、2 时分别为 3122、2509、2021 毫秒。

```powershell
.\.venv\Scripts\python.exe scripts/voice_check_b8.py --voice-python (Get-Command python).Source --output .\voice-run.json
node desktop/voice-test.mjs
```

第一条运行[合成语音实测](../scripts/voice_check_b8.py)，需要新输出路径、已编译网关、已启用的 Windows 普通话识别及中文合成语言包。便携版可将第一条解释器替换为 `.\runtime\python.exe`。第二条使用源码环境的 Edge 和模拟音频设备，覆盖模型选择、静音、切段、调速、打断、迟到结果和页面关闭后的资源释放。
