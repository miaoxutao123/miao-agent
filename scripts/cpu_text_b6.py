"""Optional offline text inference for the two pinned Beta 6 checkpoints."""
from hashlib import file_digest
import os
from pathlib import Path
from threading import Lock


# Only these local files are parsed. No repository code, hub lookup or pickle.
FILES = {
    "bge/tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
    "bge/model.safetensors": "354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026",
    "rerank/tokenizer.json": "62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626",
    "rerank/onnx/model_quint8_avx2.onnx": "6c2513767fb63d008a4377bef7a7a3555433d9436342bb53e35a3a72ffc52d4b",
}


def _verify(root):
    root = Path(root).resolve(strict=True)
    for relative, expected in FILES.items():
        path = (root / relative).resolve(strict=True)
        if not path.is_relative_to(root):
            raise ValueError("model path outside root")
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError("checkpoint mismatch: " + relative)
    return root


def _texts(values):
    if (not isinstance(values, list) or not 1 <= len(values) <= 128 or
            any(not isinstance(x, str) or not x.strip() or len(x) > 65536 for x in values)):
        raise ValueError("expected 1 to 128 nonempty text items")


class TextBackend:
    dim = 512

    def __init__(self, root: Path):
        root = _verify(root)
        os.environ["TOKENIZERS_PARALLELISM"] = "false"
        os.environ["OMP_NUM_THREADS"] = "4"
        os.environ["MKL_NUM_THREADS"] = "4"
        os.environ["OPENBLAS_NUM_THREADS"] = "1"
        import numpy as np
        import onnxruntime as ort
        import torch
        from safetensors.torch import load_file
        from tokenizers import Tokenizer

        torch.set_num_threads(4)
        self._lock = Lock()
        self._torch = torch
        self._np = np
        self._embed_tokenizer = Tokenizer.from_file(str(root / "bge/tokenizer.json"))
        self._rank_tokenizer = Tokenizer.from_file(str(root / "rerank/tokenizer.json"))
        for tokenizer, pad in ((self._embed_tokenizer, 0), (self._rank_tokenizer, 1)):
            tokenizer.enable_padding(pad_id=pad)
            tokenizer.enable_truncation(max_length=512, strategy="longest_first")
        self._weights = load_file(root / "bge/model.safetensors", device="cpu")
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self._ranker = ort.InferenceSession(
            str(root / "rerank/onnx/model_quint8_avx2.onnx"), options,
            providers=["CPUExecutionProvider"])

    def _encode(self, batch):
        # The pinned BGE checkpoint is a 4-layer BERT with 8 attention heads.
        # Use the final CLS state, before pooler/tanh, with no dropout.
        torch, weights = self._torch, self._weights
        f = torch.nn.functional
        ids = torch.tensor([row.ids for row in batch], dtype=torch.long)
        mask = torch.tensor([row.attention_mask for row in batch], dtype=torch.bool)[:, None, None, :]
        size, length = ids.shape

        def norm(x, prefix):
            return f.layer_norm(x, (512,), weights[prefix + ".weight"], weights[prefix + ".bias"], 1e-12)

        def linear(x, prefix):
            return f.linear(x, weights[prefix + ".weight"], weights[prefix + ".bias"])

        x = (weights["embeddings.word_embeddings.weight"][ids]
             + weights["embeddings.token_type_embeddings.weight"][0]
             + weights["embeddings.position_embeddings.weight"][:length])
        x = norm(x, "embeddings.LayerNorm")
        for layer in range(4):
            prefix = f"encoder.layer.{layer}."
            q, k, v = (linear(x, prefix + "attention.self." + name).view(
                size, length, 8, 64).transpose(1, 2) for name in ("query", "key", "value"))
            context = f.scaled_dot_product_attention(q, k, v, attn_mask=mask)
            context = context.transpose(1, 2).reshape(size, length, 512)
            x = norm(x + linear(context, prefix + "attention.output.dense"),
                     prefix + "attention.output.LayerNorm")
            hidden = f.gelu(linear(x, prefix + "intermediate.dense"))
            x = norm(x + linear(hidden, prefix + "output.dense"), prefix + "output.LayerNorm")
        return f.normalize(x[:, 0], dim=-1).tolist()

    def embed(self, inputs: list[str]) -> list[list[float]]:
        _texts(inputs)
        with self._lock, self._torch.inference_mode():
            result = []
            for offset in range(0, len(inputs), 8):
                batch = self._embed_tokenizer.encode_batch(inputs[offset:offset + 8])
                result.extend(self._encode(batch))
            return result

    def rerank(self, query: str, documents: list[str]) -> list[float]:
        _texts([query])
        _texts(documents)
        with self._lock:
            result = []
            for offset in range(0, len(documents), 8):
                pairs = [(query, doc) for doc in documents[offset:offset + 8]]
                batch = self._rank_tokenizer.encode_batch(pairs)
                logits, = self._ranker.run(["logits"], {
                    "input_ids": self._np.asarray([row.ids for row in batch], dtype="int64"),
                    "attention_mask": self._np.asarray([row.attention_mask for row in batch], dtype="int64"),
                })
                result.extend(logits[:, 0].tolist())
            return result
