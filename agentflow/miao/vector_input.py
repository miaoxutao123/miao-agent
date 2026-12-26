"""Canonical inputs for the gateway. No URL resolution, filesystem access or path expansion."""
from base64 import b64decode, b64encode
import binascii
from hashlib import sha256
import re
import wave

from .clients import encode
from .library_bridge import clean, scoped_scrub
from .media import describe
from .variables import detect, scrub


KINDS = ("text", "image", "audio", "video")
FIELDS = {"text", "asset_id", "image_url", "audio_url", "video_url"}
MAX_MEDIA = 8 * 1024 * 1024
MAX_PARTS = 8
MIME = {"image/png", "image/jpeg", "image/webp", "video/mp4", "video/webm", "audio/wav", "audio/mp3"}


def check_id(value):
    if (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value)
            or detect(value)):
        raise ValueError("invalid vector id")
    return value


def _text_and_metadata(text, metadata):
    if not isinstance(text, str) or len(text) > 8192:
        raise ValueError("invalid vector text")
    (body,), attrs = sanitize([text], metadata)
    return body, attrs


def sanitize(texts, metadata):
    """Redact an entire document and its metadata in one scope before splitting."""
    if not isinstance(metadata, dict) or len(metadata) > 24:
        raise ValueError("invalid vector fields")
    fields = list(texts)
    for key, value in metadata.items():
        if not isinstance(key, str) or not re.fullmatch(r"[\w.-]{1,64}", key) or detect(key):
            raise ValueError("invalid metadata key")
        if isinstance(value, str):
            if len(value) > 512:
                raise ValueError("metadata value too long")
            fields.extend([value, f"{key}={value}"])
        elif type(value) in (int, float) and -1e100 < value < 1e100:
            fields.append(f"{key}={value}")
        elif type(value) is not bool:
            raise ValueError("invalid metadata value")
    if "{{secret:" in "\n".join(fields):
        raise ValueError("invalid secret reference")
    redact = scoped_scrub(fields, scrub)
    attrs = {}
    for key, value in metadata.items():
        if isinstance(value, str):
            attrs[key] = clean(value, redact)
        elif detect(f"{key}={value}"):
            raise ValueError("sensitive metadata")
        else:
            attrs[key] = value
    return [clean(t, redact) for t in texts], attrs


def _inline(url, kind):
    if not isinstance(url, str) or len(url) > 32 + (MAX_MEDIA + 2) // 3 * 4:
        raise ValueError("invalid inline media")
    header, sep, payload = url.partition(";base64,")
    mime = header[5:]
    if not header.startswith(f"data:{kind}/") or not sep or mime not in MIME:
        raise ValueError("invalid inline media type")
    try:
        raw = b64decode(payload, validate=True)
        if not 0 < len(raw) <= MAX_MEDIA:
            raise ValueError("invalid inline media size")
        if mime == "image/webp":
            ok = raw.startswith(b"RIFF") and raw[8:12] == b"WEBP"
        elif mime == "video/webm":
            ok = raw.startswith(b"\x1aE\xdf\xa3")
        elif mime == "audio/mp3":
            ok = raw.startswith(b"ID3") or len(raw) > 2 and raw[0] == 255 and raw[1] & 0xe6 == 0xe2
        elif mime == "video/mp4":
            ok = len(raw) >= 12 and raw[4:8] == b"ftyp"
        else:
            ok = describe(raw)[0] == mime
    except (binascii.Error, wave.Error, EOFError) as exc:
        raise ValueError("invalid inline encoding") from exc
    if not ok:
        raise ValueError("media type mismatch")
    return mime, raw


def _media_part(mime, raw):
    kind, subtype = mime.split("/")
    encoded = b64encode(raw).decode("ascii")
    if kind == "audio":
        return dict(type="input_audio", input_audio=dict(format=subtype, data=encoded))
    name = kind + "_url"
    return {"type": name, name: {"url": f"data:{mime};base64,{encoded}"}}


async def prepare(value, media, *, query=False):
    if query and isinstance(value, str):
        value = {"text": value}
    allowed = FIELDS if query else FIELDS | {"id", "metadata"}
    if not isinstance(value, dict) or value.keys() - allowed:
        raise ValueError("unexpected vector fields")
    key = None if query else check_id(value.get("id"))
    if key and key.startswith(("lib:", "kb7:")):
        raise ValueError("reserved id")
    text, metadata = _text_and_metadata(value.get("text", ""), value.get("metadata", {}))
    source, assets = {"kind": "inline"}, {}
    if "asset_id" in value:
        asset = value["asset_id"]
        if not isinstance(asset, str) or not re.fullmatch("media_[0-9a-f]{64}", asset) or media is None:
            raise ValueError("invalid asset reference")
        mime, raw = await media.embedding_asset(asset)
        assets[mime.split("/")[0]] = (mime, raw)
        source = {"kind": "media", "asset_id": asset}
    for kind in KINDS[1:]:
        if kind + "_url" in value:
            if kind in assets:
                raise ValueError("duplicate media type")
            assets[kind] = _inline(value[kind + "_url"], kind)
    if not text and not assets:
        raise ValueError("missing vector input")
    parts = [dict(type="text", text=text)] if text else []
    if assets:
        source["media"] = []
        for kind in KINDS[1:]:
            if kind in assets:
                mime, raw = assets[kind]
                parts.append(_media_part(mime, raw))
                source["media"].append(dict(mime=mime, sha256=sha256(raw).hexdigest()))
    payload = parts if assets else text
    modalities = [k for k in KINDS if k in assets or k == "text" and text]
    return dict(id=key, source=source, metadata=metadata, text=text, modalities=modalities, payload=payload,
                digest=sha256(encode(payload).encode()).hexdigest(), size=sum(len(b) for _, b in assets.values()))
