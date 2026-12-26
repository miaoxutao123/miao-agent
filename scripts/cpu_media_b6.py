"""Convert one inline Go gateway item into CPU EmbeddingGemma2 inputs.

The caller owns the already-loaded local processor. Nothing from the request is
passed to a URL loader, a filename parameter, a shell, or a chat template.
"""
from base64 import b64decode
from dataclasses import dataclass
from io import BytesIO
import math
import struct
import time


PREFIX = "task: sentence similarity | query: "
MAX_BYTES = 8 * 1024 * 1024
MAX_IMAGE = 4096 * 4096
MAX_VIDEO = 1920 * 1088
MAX_SECONDS = 12
RATE = 16000
TAGS = {"image":"<|image|>", "audio":"<|audio|>", "video":"<|video|>"}
FORMATS = {
    "image/png": ("png_pipe", "png"),
    "image/jpeg": ("jpeg_pipe", "mjpeg"),
    "image/webp": ("webp_pipe", "webp"),
    "audio/wav": ("wav", "pcm_u8,pcm_s16le,pcm_s24le,pcm_s32le,pcm_f32le"),
    "audio/mp3": ("mp3", "mp3,mp3float"),
    "video/mp4": ("mov", "mpeg4,h264,hevc"),
    "video/webm": ("matroska", "vp8,vp9"),
}


def _media(part):
    kind = part["type"]
    value = part[kind]
    if isinstance(value, dict) and kind in ("image_url", "video_url") and value.keys() == {"url"}:
        url = value["url"]
        if isinstance(url, str) and url.startswith("data:" + kind[:-4] + "/"):
            mime, sep, payload = url[5:].partition(";base64,")
            if sep and mime in FORMATS:
                return mime, payload
    if isinstance(value, dict) and kind == "input_audio" and value.keys() == {"data", "format"}:
        if value["format"] in ("wav","mp3") and isinstance(value["data"], str):
            return "audio/" + value["format"], value["data"]
    raise ValueError("inline media required")


def _parse(item):
    if isinstance(item, str):
        item = [{"type":"text", "text":item}]
    if not isinstance(item, list) or not 1 <= len(item) <= 128:
        raise ValueError("invalid item")
    text, media, remaining, chars = [], [], MAX_BYTES, 0
    for part in item:
        kind = part.get("type") if isinstance(part, dict) else None
        if kind not in ("text","image_url","input_audio","video_url") or part.keys() != {"type",kind}:
            raise ValueError("invalid content part")
        if kind == "text":
            chunk = part["text"]
            if not isinstance(chunk, str) or not chunk.strip():
                raise ValueError("invalid text")
            chars += len(chunk)
            if chars > 8192:
                raise ValueError("text limit")
            text.append(chunk)
            continue
        if len(media) >= 8:
            raise ValueError("media limit")
        mime, encoded = _media(part)
        if len(encoded) > 4 * ((remaining + 2) // 3):
            raise ValueError("media byte limit")
        raw = b64decode(encoded, validate=True)
        remaining -= len(raw)
        if remaining < 0 or not raw:
            raise ValueError("media byte limit")
        text.append(TAGS[mime.split("/")[0]])
        media.append((mime, raw))
    prompt = "".join(text)
    for kind, token in TAGS.items():
        if prompt.count(token) != sum(mime.startswith(kind + "/") for mime, _ in media):
            raise ValueError("reserved media token")
    return (prompt if media else PREFIX + prompt), media


def _pixels(w, h, limit):
    if not 1 <= w <= 8192 or not 1 <= h <= 8192 or w*h > limit or max(w,h) > 64*min(w,h):
        raise ValueError("image dimensions exceed limits")
    return w*h


def _check_header(mime, raw):
    if mime == "image/png" and raw.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR") and len(raw) >= 33:
        _pixels(*struct.unpack_from(">II", raw, 16), MAX_IMAGE)
        # Skip compressed metadata entirely; this adapter accepts static PNG only.
        at, chunks = 8, []
        while at + 12 <= len(raw) and len(chunks) < 4096:
            end = at + 12 + int.from_bytes(raw[at:at+4], "big")
            tag = raw[at+4:at+8]
            if end > len(raw) or tag == b"acTL":
                raise ValueError("invalid or animated PNG")
            if tag in (b"IHDR", b"IDAT", b"PLTE", b"tRNS", b"IEND"):
                chunks.append(raw[at:end])
            if tag == b"IEND":
                return raw[:8] + b"".join(chunks)
            at = end
        raise ValueError("incomplete PNG")
    signatures = {
        "image/jpeg": raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9"),
        "image/webp": raw.startswith(b"RIFF") and raw[8:12] == b"WEBP",
        "audio/wav": raw.startswith(b"RIFF") and raw[8:12] == b"WAVE",
        "audio/mp3": raw.startswith(b"ID3") or len(raw) >= 3 and raw[0] == 255 and raw[1] & 0xe6 == 0xe2,
        "video/mp4": len(raw) >= 12 and raw[4:8] == b"ftyp",
        "video/webm": raw.startswith(b"\x1aE\xdf\xa3"),
    }
    if not signatures.get(mime):
        raise ValueError("media type mismatch")
    return raw


@dataclass
class _Budget:
    deadline: float
    frames: int = 512
    samples: int = RATE * 30
    work_pixels: int = 512 * 1024 * 1024
    kept_pixels: int = 24 * 1024 * 1024
    kept_frames: int = 16

    def check(self):
        if time.monotonic() > self.deadline or min(self.frames, self.samples, self.work_pixels,
                                                    self.kept_pixels, self.kept_frames) < 0:
            raise ValueError("media decoding limit")


def _audio(container, stream, budget):
    import av
    import numpy as np
    codec = stream.codec_context
    if not 8000 <= codec.sample_rate <= 96000 or not 1 <= codec.channels <= 2:
        raise ValueError("unsupported audio format")
    resampler = av.AudioResampler(format="fltp", layout="mono", rate=RATE)
    parts = []

    def collect(frame):
        for chunk in resampler.resample(frame):
            budget.samples -= chunk.samples
            budget.check()
            parts.append(chunk.to_ndarray()[0])

    for index, frame in enumerate(container.decode(stream)):
        budget.check()
        if (index >= 4096 or not 1 <= frame.samples <= 65536 or not 8000 <= frame.sample_rate <= 96000
                or len(frame.layout.channels) > 2):
            raise ValueError("audio frame limit")
        collect(frame)
    collect(None)
    if not parts:
        raise ValueError("no audio")
    audio = np.concatenate(parts)
    if audio.size < 320 or not np.isfinite(audio).all():
        raise ValueError("empty or invalid audio")
    return np.clip(audio, -1.0, 1.0)


def _visual(container, stream, budget, video):
    codec = stream.codec_context
    w, h = codec.width, codec.height
    pixels = _pixels(w, h, MAX_VIDEO if video else MAX_IMAGE)
    if stream.frames > budget.frames:
        raise ValueError("frame limit")
    frames, start, previous = [], None, -1
    for frame in container.decode(stream):
        budget.frames -= 1
        budget.work_pixels -= pixels
        budget.check()
        if (frame.width, frame.height) != (w,h):
            raise ValueError("resolution change")
        if video:
            when = frame.time
            if when is None or not math.isfinite(when):
                raise ValueError("missing video timestamps")
            if start is None:
                start = when
            second = math.floor(when - start)
            if not previous <= second < MAX_SECONDS:
                raise ValueError("unsupported video timeline")
            if second == previous:
                continue
            previous = second
        budget.kept_frames -= 1
        budget.kept_pixels -= pixels
        budget.check()
        # Explicit channel-first layout avoids ambiguity with 1- or 3-pixel images.
        rgb = frame.to_ndarray(format="rgb24").transpose(2,0,1)
        if not video:
            return rgb
        frames.append(rgb)
    if not frames:
        raise ValueError("no frames")
    import numpy as np
    return np.stack(frames)


def _deny_external(*args):
    raise ValueError("external streams are disabled")


def _decode(mime, raw, budget):
    import av
    raw = _check_header(mime, raw)
    demuxer, codecs = FORMATS[mime]
    kind = mime.split("/")[0]
    # Force a known demuxer and deny even secondary stream opens (e.g. MOV drefs).
    options = {"protocol_whitelist":"none", "enable_drefs":"0", "use_absolute_path":"0",
               "max_streams":"4", "probesize":"1048576", "analyzeduration":"1000000",
               "threads":"1", "max_pixels":str(MAX_IMAGE if kind == "image" else MAX_VIDEO),
               "codec_whitelist":codecs + (",aac,opus,vorbis,mp3,mp3float" if kind == "video" else "")}
    budget.check()
    try:
        with av.open(BytesIO(raw), mode="r", format=demuxer, options=options, timeout=5,
                     io_open=_deny_external) as container:
            streams = container.streams.audio if kind == "audio" else container.streams.video
            if len(streams) != 1 or streams[0].codec_context.name not in codecs.split(","):
                raise ValueError("unexpected stream")
            # PyAV opens a separate codec context after container probing. Apply
            # the native allocation limit there too, before decoding any packet.
            codec = streams[0].codec_context
            codec.options = {"threads":"1", "max_pixels":options["max_pixels"]}
            if kind == "audio":
                return _audio(container, streams[0], budget)
            return _visual(container, streams[0], budget, kind == "video")
    except (av.FFmpegError, OverflowError, ValueError) as exc:
        raise ValueError("unsupported, corrupt or oversized media") from exc


def preprocess(processor, item):
    """Return a single BatchFeature. Preserve media ordering and never truncate."""
    prompt, media = _parse(item)
    budget = _Budget(time.monotonic() + 15)
    fields = {}
    for mime, raw in media:
        key = {"image":"images", "video":"videos", "audio":"audio"}[mime.split("/")[0]]
        fields.setdefault(key, []).append(_decode(mime, raw, budget))
    if "videos" in fields:
        fields["videos_kwargs"] = {"do_sample_frames":False}
    if "audio" in fields:
        fields["audio_kwargs"] = {"sampling_rate":RATE}
    result = processor(text=prompt, return_tensors="pt", **fields)
    if result["input_ids"].shape[0] != 1 or result["input_ids"].shape[1] > 8192:
        raise ValueError("model context limit")
    return result
