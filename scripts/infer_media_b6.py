"""Ask a local gateway model one question about explicitly selected small media files."""
import argparse
import asyncio
import base64
import ipaddress
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentflow"))
from miao.clients import Gateway, GatewayFailure


FORMATS = {".png": "image/png", ".jpeg": "image/jpeg", ".jpg": "image/jpeg",
           ".webp": "image/webp", ".wav": "audio/wav", ".mp3": "audio/mp3",
           ".mp4": "video/mp4", ".webm": "video/webm"}


def local_url(value):
    url = urlsplit(value)
    ip = ipaddress.ip_address(url.hostname or "")
    if (url.scheme not in ("http", "https") or not ip.is_loopback or not url.port
            or "%" in str(ip) or url.username is not None or url.query or url.fragment
            or url.path not in ("", "/")):
        raise ValueError("invalid gateway")
    host = f"[{ip}]" if ip.version == 6 else str(ip)
    return f"{url.scheme}://{host}:{url.port}"


def content(question, paths):
    if not question.strip() or not 1 <= len(paths) <= 8:
        raise ValueError("invalid question or media count")
    parts = [dict(type="text", text=question)]
    remaining = 8 << 20
    for path in paths:
        mime = FORMATS.get(path.suffix.lower())
        if (not mime or path.drive.startswith("\\\\") or path.resolve().drive.startswith("\\\\")
                or not path.is_file()):
            raise ValueError("unsupported local media")
        with path.open("rb") as stream:
            raw = stream.read(remaining + 1)
        if not raw or len(raw) > remaining:
            raise ValueError("empty or oversized media")
        remaining -= len(raw)
        data = base64.b64encode(raw).decode("ascii")
        kind, fmt = mime.split("/")
        if kind == "audio":
            parts.append(dict(type="input_audio", input_audio=dict(data=data, format=fmt)))
        else:
            key = kind + "_url"
            parts.append({"type": key, key: {"url": f"data:{mime};base64,{data}"}})
    return parts


async def infer(gateway, request_id, model, question, paths, token):
    parts = content(question, paths)
    required = {"text"} | {FORMATS[path.suffix.lower()].split("/")[0] for path in paths}
    spec = (await gateway.catalog()).get(model, {})
    if (spec.get("operation") != "generation" or spec.get("local_endpoint") is not True
            or spec.get("via_proxy") is not False or not required.issubset(spec.get("input_modalities", []))):
        raise GatewayFailure("local_model_incompatible")
    selector = "model:" + model
    messages = [dict(role="user", content=parts)]
    count = await gateway.measure(request_id, selector, messages, [], local_only=True)
    if count.get("model") != model:
        raise GatewayFailure("invalid_reply")
    if "window_tokens" in count:
        window, used, output = (count.get(k) for k in ("window_tokens", "input_tokens", "max_output_tokens"))
        if not all(type(v) is int and v > 0 for v in (window, used, output)):
            raise GatewayFailure("invalid_reply")
        if used + output > window:
            raise GatewayFailure("input_too_large")
    answer, alias, _ = await gateway.generate(request_id, selector, messages, tools=[], local_only=True)
    if alias != model or answer.get("tool_calls"):
        raise GatewayFailure("invalid_reply")
    # Never print raw requests, receipts, tokens or an echoed attachment.
    text = answer["content"].replace(token, "[redacted]")
    for part in parts[1:]:
        item = part[part["type"]]
        data = item["data"] if "data" in item else item["url"].split(",", 1)[1]
        text = text.replace(data, "[media]")
    return re.sub(r"[A-Za-z0-9+/]{64,}={0,2}", "[media]", text)


async def run(args, request_id):
    token = os.environ.get("MIAO_GATEWAY_TOKEN")
    if not token:
        raise SystemExit("MIAO_GATEWAY_TOKEN is required")
    gateway = Gateway(local_url(args.gateway), token, args.project, tools=[])
    try:
        return await infer(gateway, request_id, args.model, args.question, args.media, token)
    finally:
        await gateway.http.aclose()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--gateway", default="http://127.0.0.1:8721")
    cli.add_argument("--project", required=True)
    cli.add_argument("--model", required=True, help="Exact model alias without model: prefix")
    cli.add_argument("--question", required=True)
    cli.add_argument("--media", type=Path, action="append", required=True, help="Local file, repeat in order")
    args = cli.parse_args()
    request_id = uuid4().hex
    try:
        answer = asyncio.run(run(args, request_id))
    except GatewayFailure as exc:
        raise SystemExit(f"{request_id} {exc.info['reason']}") from None
    except (OSError, ValueError, httpx.HTTPError, KeyError, AttributeError, TypeError):
        raise SystemExit(f"{request_id} invalid local input, gateway or reply") from None
    print(json.dumps(dict(request_id=request_id, answer=answer), ensure_ascii=False))


if __name__ == "__main__":
    main()
