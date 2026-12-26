# 1.0 Beta 6 · 多模态网关与项目检索

优先使用 [Gemini 联合嵌入](GEMINI_B6.md)，每次显式授权。无需外发时选本机模型。新能力通过命令行和 API 使用。桌面和 TUI 的聊天选择器仅展示生成模型，普通会话不会自动索引或启用外部服务。

| 入口 | 已实现 | 范围 |
|---|---|---|
| Go `/v1/context` 和 `/v1/inference` | [文本、图像、声音、视频的有序组合](GW_MEDIA.md)，按上游模态与项目选路 | 返回文本和工具调用。Qwen4 已验图文，音视频对话只做了协议验证 |
| Go `/v1/embeddings` 和 `/v1/rerank` | [多样本、用量、取消、幂等与维度校验](GW_RETRIEVAL.md) | 嵌入已验四模态和组合项。实际部署的重排器只收文字，协议允许接入多模态重排 |
| AgentFlow `/v1/vectors` | [分项目 SQLite 持久化、选段、去重、删除、模态过滤、双向与混合检索](VECTOR_B6.md) | 按模型、版本、空间和维度隔离。精确扫描，尚未实现近似最近邻索引。媒体不入向量库，索引和选段文本是本机明文 |
| 能力目录 | Go `/v1/capabilities`，AgentFlow `/v1/model-capabilities` | 本次只声明可配置能力。ASR 与图像、音频、视频生成标记为不可用。Beta 5 媒体插件仍可单独使用 |

## 本地 CPU 快速复测

[固定版本与文件摘要](../scripts/retrieval_models_b6.py)覆盖 [BGE 中文](https://huggingface.co/BAAI/bge-small-zh-v1.5)、[跨语言重排](https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1)与 [EmbeddingGemma 2](https://huggingface.co/google/embeddinggemma-2)。多模态后端基于[原生多模态编码](https://gemma.ai/models/embeddinggemma/multimodal/)，对非填充位置取均值并归一化。使用独立 CPU 进程，避免与本机 Qwen4 竞争显存。CPU 服务只监听回环，启动时验证权重，运行时不联网。

本机保留了 `.runtime/b6-models` 和 `.runtime/b6-deps`，不随发布包提供。以下命令适用本机源码根目录，`python` 必须是带 CPU PyTorch 的系统 Python。已启动虚拟环境时请改用该解释器的绝对路径。复测需要新的输出路径，生成合成视频需要 ffmpeg。

```powershell
$app = ".\.venv\Scripts\python.exe"
$cpu = (Get-Command python).Source
& $app scripts/retrieval_models_b6.py --models .runtime/b6-models --multimodal
& $app scripts/vector_runtime_b6.py --cpu-python $cpu --models .runtime/b6-models --check --output .\text-result.json
& $app scripts/vector_runtime_b6.py --cpu-python $cpu --models .runtime/b6-models --deps .runtime/b6-deps --multimodal --check --output .\mm-result.json
```

新机器请准备单独的 CPU Python。实测 Windows x64 Python 3.14.6，torch 2.13.0+cpu，torchvision 0.28.0，numpy 2.5.1，onnxruntime 1.28.0，safetensors 0.8.0，transformers 5.27.1，tokenizers 0.23.3，huggingface-hub 2.8.0，av 19.1.0，soundfile 0.14.0。参见[文本对照与 AVX2 要求](CPU_TEXT_B6.md)。安装进独立环境后可省略 `--deps`。核对各模型使用条款后，用该环境运行 `python scripts/retrieval_models_b6.py --models .runtime/b6-models --multimodal --download` 显式下载，已存在的不同内容不会覆盖。私有或受限文件需通过供应商授权获取。便携版可以用 `.\runtime\python.exe` 运行应用脚本，推理仍使用独立 CPU 环境。

持续使用时，把 `--check --output 文件名` 换成 `--workspace 已有工作区 --state 独立状态目录`，提供本机 Strata 和所有者令牌。追加 `--gemini` 可以同时提供云端嵌入和本机重排。重排只调整有文字的候选，纯媒体保持原位置。CPU 视频按每秒一帧取画面，音轨需要显式另交。CPU 解码限制包括短片最多 12 秒、视频每帧最多 1920 × 1088 的像素数和每个样本 4096 个分词单元。长音视频须先切片。两种本机向量不可和 Gemini 向量混排。

## 实机结果和复算

| 合成题型 | Gemini 3072 维 | 本机 EmbeddingGemma 2 768 维 |
|---|---:|---:|
| 英文查红色和蓝色图片 | 2/2 | 2/2 |
| 英文查正弦波和噪声 | 1/2 | 1/2 |
| 英文查红色和蓝色视频 | 2/2 | 2/2 |
| 原样重复四模态组合的余弦值 | 1.000 | 1.000 |

每道题只在同类两项之间比较，关闭词面加权和重排。两者都把噪声排在 440 Hz 连续正弦波之前。额外本机诊断中，精确中英文描述分别 1/2，更换相位和噪声随机种子的音频检索为 2/2。原样复查只测试一致性。六道题不足以评价真实语料、视频时序、音频泛化或模型优劣。中文问题在 512 与 768 维两组中经本机重排均首选巴黎条目。重复写入分别复用 3、3 和 8 条。所有线上验证只使用合成或公开示例。

Strata 通过新网关判断四象限 4/4。首次计数 56 低于真实 90，修复后保留原数并标注保守估值 312。纯文本计数沿用原路径。旧版合成界面定位仅 3/6，见[桌面感知研究](DESKTOP_PERCEPTION_B6.md)。本机另外完成 12 个基础场景和 16 个能力场景。

开发期间 `scripts/check.py` 通过 807 项 Python 用例、29 项 Rust 工具测试、4 项状态检查、Go 测试和演示。桌面 Rust 10 项通过。接入 Gemini 后重跑 84 项相关 Python 测试、完整 Go 测试、竞态检测和 vet。各批有交集，不能相加。解压验证包后在应用根目录运行以下命令复算 JSON，不需模型、网络或密钥。包内 `index.html` 可直接离线阅读。下方第一条为离线复算，第二条为独立实机试验。

```powershell
python scripts/assessment_b6.py --folder .\verification-1.0.0-beta.6 --output .\replayed.json
python scripts/strata_image_b6.py --output .\new-quadrants.json
```

第二条为独立实机试验，需要已编译的应用及本机 Strata。后续建议给多媒体生成和 ASR 增加独立的任务提交、进度、取消和产物回执。生成任务将输出登记为资产，转写保留语言、时间片和源摘要。不要把原始二进制或整段屏幕事件写进聊天历史。
