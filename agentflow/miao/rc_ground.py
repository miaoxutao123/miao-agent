"""Transient, local-only point hint for a single visible native RGB PNG."""
import base64
import re
import struct
import zlib
from uuid import uuid4

from .clients import GatewayFailure
from .variables import detect

PREFIX = "data:image/png;base64,"


def check_frame(image):
    if not isinstance(image, str) or not image.startswith(PREFIX) or len(image) > 9 * 1024**2:
        raise ValueError("native PNG required")
    raw = base64.b64decode(image[len(PREFIX):], validate=True)
    if len(raw) < 57 or not raw.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"):
        raise ValueError("invalid PNG")
    width, height = struct.unpack(">II", raw[16:24])
    if not 1 <= min(width, height) <= max(width, height) <= 1440 or raw[24:29] != bytes([8, 2, 0, 0, 0]):
        raise ValueError("invalid RGB frame")
    pos = 8
    chunks = []
    while pos + 12 <= len(raw):
        end = pos + 8 + int.from_bytes(raw[pos:pos+4], "big")
        kind = raw[pos+4:pos+8]
        if end + 4 > len(raw) or zlib.crc32(raw[pos+4:end]) != int.from_bytes(raw[end:end+4], "big"):
            raise ValueError("invalid PNG checksum")
        if kind == b"IDAT":
            chunks.append(raw[pos+8:end])
        elif kind == b"IEND" and pos + 12 == len(raw) and chunks:
            size = height * (width * 3 + 1)
            decoder = zlib.decompressobj()
            try:
                pixels = decoder.decompress(b"".join(chunks), size + 1)
            except zlib.error as exc:
                raise ValueError("invalid pixels") from exc
            if len(pixels) == size and decoder.eof and not decoder.unused_data:
                return
        elif pos != 8:
            raise ValueError("unexpected PNG chunk")
        pos = end + 4
    raise ValueError("incomplete PNG")


async def locate(gateway, data):
    if (set(data) != {"action", "question", "image", "confirmed", "protected"}
            or data["action"] != "locate" or data["confirmed"] is not True or data["protected"] is not False):
        raise ValueError("single frame consent required")
    question = data["question"]
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 240 or detect(question) or "{{secret:" in question:
        raise ValueError("invalid question")
    check_frame(data["image"])
    spec = (await gateway.info("models")).get("qwen4", {})
    if (spec.get("local_strata") is not True or spec.get("local_endpoint") is not True
            or spec.get("via_proxy") is not False or "image" not in spec.get("input_modalities", [])):
        raise GatewayFailure("local_model_required")
    prompt = (f"Find the center of {question.strip()} in this image. "
              "Use [x,y] with both coordinates normalized to 0..1000, measured from the top left. "
              "Output only the integer pair [x,y]. If uncertain output [].")
    messages = [dict(role="user", content=[dict(type="image_url", image_url=dict(url=data["image"])),
                                           dict(type="text", text=prompt)])]
    rid = uuid4().hex
    quote = await gateway.measure(rid, "model:qwen4", messages, [], local_only=True)
    if quote["model"] != "qwen4" or quote["input_tokens"] + quote["max_output_tokens"] > quote["window_tokens"]:
        raise GatewayFailure("context_limit")
    answer, model, _ = await gateway.generate(rid, "model:qwen4", messages, tools=[], local_only=True)
    if model != "qwen4" or answer.get("tool_calls") or not isinstance(answer.get("content"), str):
        raise GatewayFailure("invalid_reply")
    match = re.fullmatch(r"\[\s*([0-9]{1,4})\s*,\s*([0-9]{1,4})\s*\]", answer["content"].strip())
    point = list(map(int, match.groups())) if match else []
    return {"model": model, "point": point if point and max(point) <= 1000 else None}
