"""Offline acceptance check for the optional, fixed CPU text models."""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import tempfile
import time

from cpu_text_b6 import TextBackend


def _must_fail(operation):
    try:
        operation()
    except ValueError:
        return
    raise AssertionError("invalid input accepted")


def _reference(backend, root, texts, vectors):
    # The optional full BertModel provides an independent forward pass.
    import os
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import torch
    from transformers import BertConfig, BertModel

    raw = (root / "bge/config.json").read_bytes()
    assert sha256(raw).hexdigest() == "3853a7979202c348751b753e36f579c41d8da7d36af617d3d907e1fc9b441f2a"
    reference = BertModel(BertConfig.from_dict(json.loads(raw)))
    missing, unexpected = reference.load_state_dict(backend._weights, strict=False)
    assert not missing and set(unexpected) <= {"embeddings.position_ids"}
    reference.eval()
    batch = backend._embed_tokenizer.encode_batch(texts)
    with torch.inference_mode():
        hidden = reference(input_ids=torch.tensor([row.ids for row in batch]),
                           attention_mask=torch.tensor([row.attention_mask for row in batch])).last_hidden_state
        expected = torch.nn.functional.normalize(hidden[:, 0], dim=-1)
        actual = torch.tensor(vectors)
        torch.testing.assert_close(actual, expected, rtol=1e-5, atol=1e-6)
        return (actual - expected).abs().max().item()


def check(root, reference=False):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "bge"
        path.mkdir()
        (path / "tokenizer.json").write_bytes(b"wrong checkpoint")
        _must_fail(lambda: TextBackend(Path(tmp)))

    start = time.perf_counter()
    backend = TextBackend(root)
    loaded = time.perf_counter()
    for bad in ([], [""], [None], ["a"] * 129, ["a" * 65537], [{"type": "image"}]):
        _must_fail(lambda: backend.embed(bad))
        _must_fail(lambda: backend.rerank("q", bad))

    query = "中国的首都是哪里？"
    docs = ["木星有很多卫星", "中国的首都是北京。", "扬子鳄是爬行动物"]
    texts = [query, *docs]
    vectors = backend.embed(texts)
    assert len(vectors) == len(texts) and backend.dim == 512
    for v in vectors:
        assert len(v) == 512 and abs(math.hypot(*v) - 1) < 1e-5
    cosine = [math.fsum(x * y for x, y in zip(vectors[0], doc)) for doc in vectors[1:]]
    assert cosine.index(max(cosine)) == 1
    scores = backend.rerank(query, docs)
    assert len(scores) == len(docs) and all(map(math.isfinite, scores))
    assert scores.index(max(scores)) == 1
    cross = backend.rerank("What is the capital of China?", docs)
    assert len(cross) == len(docs) and cross.index(max(cross)) == 1

    repeated = backend.embed([docs[1]] * 9)
    assert len(repeated) == 9
    assert all(max(abs(a - b) for a, b in zip(v, vectors[2])) < 1e-5 for v in repeated)
    long = backend.embed(["北京" * 600])[0]
    assert len(long) == 512 and abs(math.hypot(*long) - 1) < 1e-5
    many = backend.rerank(query, [docs[0]] * 8 + [docs[1]])
    assert len(many) == 9 and many.index(max(many)) == 8

    report = dict(dimensions=512, cosine=cosine, rerank=scores, english_query=cross,
                  load_seconds=round(loaded - start, 3), test_seconds=round(time.perf_counter() - loaded, 3))
    if reference:
        report["reference_max_abs_error"] = _reference(backend, root, texts, vectors)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1] / ".runtime/b6-models")
    parser.add_argument("--reference", action="store_true", help="also compare with the local Transformers BertModel")
    args = parser.parse_args()
    print(json.dumps(check(args.root, args.reference), allow_nan=False, indent=2))
