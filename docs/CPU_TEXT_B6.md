# 可选的本机 CPU 文本检索

[scripts/cpu_text_b6.py](../scripts/cpu_text_b6.py) 提供两个只接受文本的模型调用。模型文件单独存放在受信的本机目录，默认的验收目录为 `.runtime/b6-models`。模块不监听端口、不查找云端模型，也不读取服务凭据。通过网关使用时，请把服务别名、模态和向量版本配置成实际后端的值，参见[检索接口](GW_RETRIEVAL.md)。

| 任务 | 检查点 | 实现 |
| --- | --- | --- |
| 中文向量化 | `BAAI/bge-small-zh-v1.5` | 由固定的 Safetensors 权重在 CPU 上执行 4 层 BERT，取末层 CLS 位置并做 L2 归一化，得到 512 维向量 |
| 跨语言重排 | `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` | 用 ONNX Runtime 的 CPU 后端运行 AVX2 量化模型，按文档原顺序返回每个查询与文档对的原始分数 |

## 离线运行

在项目根目录用具备依赖的 Python 运行。验收脚本只使用内置合成样本。附加 `--reference` 会加载本地 Transformers 的 `BertModel`，按相同配置和权重复算四条向量。它会增加启动时间。

```powershell
python -B scripts/cpu_text_b6_check.py
python -B scripts/cpu_text_b6_check.py --root .runtime/b6-models --reference
```

本机实测使用 Windows x64 系统 Python 3.14.6、PyTorch 2.13.0、Safetensors 0.8.0、tokenizers 0.22.2、NumPy 2.5.1、ONNX Runtime 1.28.0，另用 Transformers 5.14.1 复核。项目普通虚拟环境和精简发布包可能缺少这些可选组件。重排需要能运行 AVX2 量化模型的 CPU。

在 `--root` 指定的目录下预先放置以下文件。主模块先按 `FILES` 中固定的 SHA-256 校验分词器和权重，拒绝不一致的文件及越出根目录的链接。无需执行模型仓库中的代码。参考检查另校验 BGE 配置。

```text
bge/tokenizer.json
bge/model.safetensors
bge/config.json                          # 仅对照检查使用
rerank/tokenizer.json
rerank/onnx/model_quint8_avx2.onnx
```

```python
from pathlib import Path
from scripts.cpu_text_b6 import TextBackend

backend = TextBackend(Path(".runtime/b6-models"))
vectors = backend.embed(["木星有很多卫星", "中国的首都是北京。"])
scores = backend.rerank("中国的首都是哪里？", ["木星有很多卫星", "中国的首都是北京。"])
```

`embed` 与 `rerank` 每次接受 1 至 128 条非空文本，单条最多 65,536 个字符。每批最多 8 项，同一实例串行执行，推理使用最多 4 个计算线程。模块初始化会设置进程中的计算线程上限，建议放在单独的模型服务进程。最长序列为 512 个分词单元，包含特殊标记。超长文本截断，重排时查询和文档共享上限，优先从较长一侧截断。为免丢掉尾部信息，长文档宜先按段落分片。重排分数用于相对排序，可以为负。

网关应把该嵌入模型声明为 `input_modalities: ["text"]`、`dimensions: 512`，并为其单独指定 `embedding_space` 和 `model_version`。切换到多模态模型后应重建相应索引。把同一个文本重排器用于多模态候选时，只提交有文本的文档和文本查询。

## 实机复核

[验收脚本](../scripts/cpu_text_b6_check.py) 询问「中国的首都是哪里？」并核对三个固定文档。下面记录一次 CPU 实测，分数四舍五入。

| 文档 | 中文查询向量余弦 | 中文查询重排 | 英文同义查询重排 |
| --- | ---: | ---: | ---: |
| 木星有很多卫星 | 0.222 | -6.765 | -5.346 |
| 中国的首都是北京。 | 0.801 | 8.935 | 1.500 |
| 扬子鳄是爬行动物 | 0.163 | -6.913 | -3.704 |

本机两模型加载耗时约 5.7 秒，随后基本检查约 0.18 秒，不含额外的 Transformers 对照时间。对照中四条样本每个坐标的最大绝对差为 0。另检查了错误权重、非法输入、跨批次顺序、长文本和向量归一化。这是小规模接入检查，不能据此推断真实语料上的召回率、总体精度或其他硬件的耗时。
