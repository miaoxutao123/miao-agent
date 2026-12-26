"""Offline boundaries. Run this file with --processor for the optional local CPU smoke test."""
import json
import os
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
import struct
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[2]
with patch.object(sys, "path", [str(ROOT / "scripts"), *sys.path]):
    import cpu_media_b6 as adapter


def part(kind, url):
    if kind == "audio":
        return dict(type="input_audio", input_audio=dict(data=url.split(",")[1], format="wav"))
    key = kind + "_url"
    return {"type":key, key:{"url":url}}


class CpuMedia(unittest.TestCase):
    def test_text_prefix_and_payload_order(self):
        p = Mock(return_value={"input_ids":SimpleNamespace(shape=(1,3))})
        adapter.preprocess(p, "red")
        self.assertEqual(p.call_args.kwargs["text"], "task: sentence similarity | query: red")
        samples = [part("image","data:image/png;base64,QQ=="), dict(type="text",text="left"),
                   part("audio","data:audio/wav;base64,Qg=="), part("video","data:video/mp4;base64,Qw==")]
        with patch.object(adapter, "_decode", side_effect=["pixels", "samples", "frames"]):
            adapter.preprocess(p, samples)
        kw = p.call_args.kwargs
        self.assertEqual(kw["text"], "<|image|>left<|audio|><|video|>")
        self.assertEqual((kw["images"],kw["audio"],kw["videos"]), (["pixels"],["samples"],["frames"]))
        self.assertEqual(kw["audio_kwargs"], {"sampling_rate":16000})
        self.assertFalse(kw["videos_kwargs"]["do_sample_frames"])

    def test_no_remote_loader_or_manual_placeholders(self):
        bad = [None, [], "", "x"*8193, "<|video|>", [{"type":"text","text":"ok","extra":True}],
               [{"type":"text","text":"<|aud"},{"type":"text","text":"io|>"}],
               [{"type":"input_audio","input_audio":{"format":"mp3","data":"file:///x"}}],
               [{"type":"input_audio","input_audio":{"format":"file","data":"QQ=="}}],
               [part("video","data:image/png;base64,QQ==")],
               [part("image","data:image/png;base64,???")],
               [part("image","data:image/png;base64,QQ==")]*9]
        for path in ("https://invalid.example/x","file:///private","../media","concat:abc","data:text/plain,abc"):
            bad.append([part("image",path)])
        with patch.object(adapter, "_decode") as decoder:
            for value in bad:
                with self.assertRaises(ValueError):
                    adapter.preprocess(None, value)
            decoder.assert_not_called()
        with self.assertRaises(ValueError):
            adapter._deny_external("file:///x", 0, {})

    def test_aggregate_byte_cap_and_geometry(self):
        with patch.object(adapter, "MAX_BYTES", 5):
            with self.assertRaises(ValueError):
                adapter._parse([part("image","data:image/png;base64,QUJD")]*2)
        header = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + struct.pack(">II", 8192,8192) + bytes(9)
        with self.assertRaises(ValueError):
            adapter._check_header("image/png", header)
        for dims in ((0,2), (8000,1), (9000,2), (3000,2000)):
            with self.assertRaises(ValueError):
                adapter._pixels(*dims, adapter.MAX_VIDEO)
        for field in ("frames", "samples", "kept_pixels", "work_pixels", "kept_frames"):
            with self.assertRaises(ValueError):
                adapter._Budget(time.monotonic()+1, **{field:-1}).check()
        with self.assertRaises(ValueError):
            adapter._Budget(time.monotonic()-1).check()

    def test_declared_frame_limit_is_enforced_before_decode(self):
        stream = SimpleNamespace(codec_context=SimpleNamespace(width=160,height=160),frames=9000000)
        container = Mock()
        with self.assertRaises(ValueError):
            adapter._visual(container, stream, adapter._Budget(time.monotonic()+1), True)
        container.decode.assert_not_called()

    def test_decoder_has_its_own_limits_and_external_io_is_disabled(self):
        codec = SimpleNamespace(name="mpeg4")
        streams = SimpleNamespace(video=[SimpleNamespace(codec_context=codec)])
        fake = SimpleNamespace(open=Mock(return_value=nullcontext(SimpleNamespace(streams=streams))))
        with patch.dict(sys.modules, {"av":fake}), patch.object(adapter, "_visual"):
            adapter._decode("video/mp4", b"\0\0\0\x14ftypisom", adapter._Budget(time.monotonic()+1))
        self.assertIsInstance(fake.open.call_args.args[0], BytesIO)
        opts = fake.open.call_args.kwargs
        self.assertEqual(opts["format"], "mov")
        self.assertEqual(opts["options"]["protocol_whitelist"], "none")
        self.assertEqual(opts["options"]["enable_drefs"], "0")
        self.assertIs(opts["io_open"], adapter._deny_external)
        self.assertEqual(codec.options["max_pixels"], str(adapter.MAX_VIDEO))
        self.assertEqual(codec.options["threads"], "1")

    def test_malformed_model_dimensions_fail_closed(self):
        for shape in ((2,1), (1,8193)):
            with self.assertRaises(ValueError):
                adapter.preprocess(Mock(return_value={"input_ids":SimpleNamespace(shape=shape)}), "query")


def processor_smoke():
    """Use only processor configs, a tokenizer and in-memory synthetic inputs, never model weights."""
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    sys.path[:0] = [str(ROOT / ".runtime/b6-deps"), str(ROOT / "scripts")]
    import torch
    from transformers import AutoProcessor
    from vector_b6_check import sample

    torch.set_num_threads(2)
    processor = AutoProcessor.from_pretrained(ROOT / ".runtime/b6-models/gemma", local_files_only=True,
                                             trust_remote_code=False)
    parts = {k:part(k, sample(k)[k+"_url"]) for k in ("image","video","audio")}
    items = {"text":"A red square.", **{k:[v] for k,v in parts.items()},
             "mixed":[dict(type="text",text="红色方块"), *parts.values()]}
    keys = {"image":"pixel_values", "audio":"input_features", "video":"pixel_values_videos"}
    report = {}
    for kind, item in items.items():
        features = adapter.preprocess(processor, item)
        tokens = features["input_ids"]
        active = list(keys) if kind == "mixed" else [] if kind == "text" else [kind]
        counts = {}
        for name, field in keys.items():
            counts[name] = int((tokens == getattr(processor, name + "_token_id")).sum())
            if (field in features) != (name in active) or (counts[name] > 0) != (name in active):
                raise RuntimeError("missing or unexpected modality")
        if any(t.device.type != "cpu" or not torch.isfinite(t).all() for t in features.values()):
            raise RuntimeError("invalid CPU features")
        report[kind] = dict(length=tokens.shape[1], placeholders=counts)
    print(json.dumps(report))


if __name__ == "__main__":
    if sys.argv[1:] == ["--processor"]:
        processor_smoke()
    else:
        unittest.main()
