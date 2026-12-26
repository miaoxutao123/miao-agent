"""Temporary synthetic vector index. --gateway opts in to a running loopback Go gateway."""
import argparse
import asyncio
from base64 import b64encode
import io
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentflow"))
from miao.clients import Gateway
from miao.media import png_rgb
from miao.vector_b6 import VectorService


def sample(kind, *, alternate=False, variant=False):
    if kind == "image":
        mime = "image/png"
        rgb = b"\x20\x40\xf0" if alternate else b"\xf0\x20\x20"
        data = png_rgb(160, 160, (b"\0" + rgb * 160) * 160)
    elif kind == "audio":
        mime = "audio/wav"
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setparams((1, 2, 16000, 16000, "NONE", "not compressed"))
            if alternate:
                import random
                rng=random.Random(92 if variant else 91)
                w.writeframes(b"".join(struct.pack("<h", rng.randint(-4096,4096)) for _ in range(16000)))
            else:
                w.writeframes(b"".join(struct.pack("<h", round(4096 * math.sin(i * math.pi * 880 / 16000 + (1.2 if variant else 0))))
                                       for i in range(16000)))
        data = out.getvalue()
    else:
        mime = "video/mp4"
        # Only a synthetic color source. No user files or camera devices.
        data = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                               "color=c=blue:s=160x160:d=1:r=8" if alternate else "color=c=red:s=160x160:d=1:r=8", "-an", "-c:v", "mpeg4",
                               "-movflags", "frag_keyframe+empty_moov", "-f", "mp4", "pipe:1"],
                              env={k:v for k,v in os.environ.items() if k.upper() in {"PATH","SYSTEMROOT","WINDIR","TEMP","TMP"}},
                              capture_output=True, check=True, timeout=20).stdout
    return {kind + "_url": "data:" + mime + ";base64," + b64encode(data).decode("ascii")}


class SyntheticGateway:
    def __init__(self, project):
        self.project = project

    async def info(self, name):
        local = dict(input_modalities=["text","image","audio","video"], local_endpoint=True)
        return {"embed-local": dict(operation="embedding", model_version="fixture-v1",
                                    embedding_space="fixture", dimensions=2, **local),
                "rerank-local": dict(operation="rerank", **local)}

    async def embed(self, rid, selector, inputs, dimensions):
        rows = [dict(index=i, embedding=[0, 1] if "forest" in item else [1, 0]) for i,item in enumerate(inputs)]
        return dict(request_id=rid, model="embed-local", model_version="fixture-v1",
                    embedding_space="fixture", dimensions=2, data=rows)

    async def rerank(self, rid, selector, query, documents, top_n):
        rows = [dict(index=i, relevance_score=int("red" in d)) for i,d in enumerate(documents)]
        return dict(request_id=rid, model="rerank-local", results=rows)


async def check(state, gateway, args):
    path = state / "vectors.sqlite3"
    engine = SimpleNamespace(gateway=gateway, generation_lock=asyncio.Lock())
    service = VectorService(path, args.project)

    async def call(action, **body):
        return await service.handle(dict(action=action, model=args.model, **body), engine)

    docs = [dict(id="color", text="A red square."), dict(id="plant", text="A forest of green trees.")]
    report = await call("upsert", items=docs)
    assert report["embedded"] == 2
    service = VectorService(path, args.project)
    assert (await call("upsert", items=docs))["embedded"] == 0
    hits = await call("search", query="A red square.", rerank=args.rerank,
                      **({"rerank_model": args.rerank_model} if args.rerank else {}))
    assert len(hits["hits"]) == 2 and hits["reranked"] == (2 if args.rerank else 0)
    report.update(reranked=hits["reranked"], top=hits["hits"][0]["id"], media={}, cache_after_restart=True)
    for kind in args.media:
        value = sample(kind)
        added = await call("upsert", items=[dict(id=kind, **value)])
        assert added["embedded"] == 1
        cross = await call("search", query="A red square.", modalities=[kind])
        assert len(cross["hits"]) == 1 and cross["hits"][0]["id"] == kind
        reverse = await call("search", query=value, modalities=["text"])
        assert len(reverse["hits"]) == 2
        mixed = await call("search", query=dict(text="red", **value), limit=1)
        report["media"][kind] = dict(cosine=cross["hits"][0]["cosine"],
                                      reverse_top=reverse["hits"][0]["id"], mixed_top=mixed["hits"][0]["id"])
    report["deleted"] = (await call("delete", ids=["plant"]))["deleted"]
    assert report["deleted"] == 1
    return report | dict(synthetic_inputs=True, live_gateway=bool(args.gateway), passed=True)


async def main(args):
    gateway = Gateway(args.gateway, os.environ["MIAO_GATEWAY_TOKEN"], args.project) if args.gateway else (
        SyntheticGateway(args.project))
    try:
        with tempfile.TemporaryDirectory(prefix="miao-vectors-") as folder:
            return await check(Path(folder), gateway, args)
    finally:
        if args.gateway:
            await gateway.http.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway")
    parser.add_argument("--project", default="strata")
    parser.add_argument("--model", default="embed-local")
    parser.add_argument("--rerank", action="store_true")
    parser.add_argument("--rerank-model", default="rerank-local")
    parser.add_argument("--media", nargs="+", choices=["image","audio","video"], default=[])
    parser.add_argument("--output", type=Path)
    opts = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    if opts.gateway and not re.fullmatch(r"http://(?:127\.0\.0\.1|\[::1\]):[0-9]{1,5}/?", opts.gateway):
        parser.error("only a loopback Go gateway origin is supported")
    result = json.dumps(asyncio.run(main(opts)), indent=2)
    if opts.output:
        with opts.output.open("x", encoding="utf8") as file:
            file.write(result + "\n")
    print(result)
