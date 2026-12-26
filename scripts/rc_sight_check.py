"""Authenticated ASGI visual grounding check. Only synthetic pixels, never the user's desktop."""
import argparse
import asyncio
import base64
import json
import os
from pathlib import Path
import secrets
import struct
import sys
import tempfile
import time
import zlib

import httpx
from demo import ROOT, EXE

sys.path.insert(0, str(ROOT/"agentflow"))
from miao.server import build_app


def sample():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(14))) + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(png).decode()


class Offline:
    calls = 0
    answer = "[500,500]"
    proxy = False

    async def info(self, key):
        return {"qwen4": dict(local_strata=True, local_endpoint=True, via_proxy=self.proxy, input_modalities=["image"])}

    async def measure(self, rid, selector, messages, tools, local_only=False):
        assert selector == "model:qwen4" and local_only and tools == []
        self.request = (rid, selector, messages)
        return dict(model="qwen4", input_tokens=12, max_output_tokens=96, window_tokens=4096)

    async def generate(self, rid, selector, messages, tools, local_only=False):
        assert (rid, selector, messages) == self.request and local_only and tools == []
        self.calls += 1
        return {"content": self.answer}, "qwen4", {}


async def check(base, endpoint, project, token, data=None):
    owner = secrets.token_urlsafe(32)
    work = base/"workspace"
    work.mkdir()
    app = build_app(work, base/"db.sqlite3", ROOT/"bin"/("miao-tools"+EXE), endpoint, project, token, owner)
    image = data["png"] if data else sample()
    payload = dict(action="locate", image=image, question="the button labeled 'Copy'", confirmed=True, protected=False)
    path = "/v1/desktop/ground"
    async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
        if not data:
            offline = Offline()
            app.state.engine.gateway = offline
        assert (await c.post(path, json=payload)).status_code == 401
        c.headers["Authorization"] = "Bearer " + owner
        for wrong in ({"action":"execute"}, {"confirmed":False}, {"protected":True}, {"ticket":"extra"},
                      {"image":"https://invalid.invalid/x"}, {"image":"data:image/png;base64,YQ=="}):
            assert (await c.post(path, json=payload | wrong)).status_code == 400
        if not data:
            offline.proxy = True
            assert (await c.post(path, json=payload)).status_code == 502
            assert not offline.calls
            offline.proxy = False
            assert (await c.post(path, json=payload)).json() == {"model":"qwen4", "point":[500,500]}
            for wrong in ("[1001,2]", "[1,-4]", "[1,2] click", '{"action":"execute"}'):
                offline.answer = wrong
                assert (await c.post(path, json=payload)).json()["point"] is None
            return {"mode":"mock", "completed":True, "calls":offline.calls}
        from perception_strata_b7 import TARGETS
        truth = {item["name"]:item["rect"] for item in data["truth"]}
        rows = []
        for name in TARGETS:
            start = time.monotonic()
            payload["question"] = f"the button labeled '{name}'"
            response = await c.post(path, json=payload)
            p = response.json().get("point")
            pixel = [round(n*(data[key]-1)/1000) for n,key in zip(p, ("width","height"))] if p else None
            x,y,w,h = truth[name]
            hit = bool(pixel and x<=pixel[0]<x+w and y<=pixel[1]<y+h)
            rows.append(dict(label=name, expected_rect=truth[name], status=response.status_code, point=p, pixel=pixel,
                             hit=hit, ms=round(1000*(time.monotonic()-start))))
            print(name, response.status_code, pixel, hit, flush=True)
        return dict(mode="strata", completed=all(row["status"]==200 for row in rows),
                    points=rows, hits=sum(row["hit"] for row in rows))


async def main(args):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        os.environ["MIAO_VARIABLE_DB"] = str(base/"synthetic.sqlite3")
        if args.strata:
            from perception_strata_b7 import fixture, strata_endpoint
            data = fixture()
            async with strata_endpoint() as api:
                return await check(base, *api, data)
        return await check(base, "http://127.0.0.1:1", "fixture", secrets.token_urlsafe(32))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strata", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output and args.output.exists():
        raise SystemExit("Choose a new output name")
    report = asyncio.run(main(args))
    print(json.dumps(report, ensure_ascii=False))
    if args.output:
        with args.output.open("x", encoding="utf8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
    if not report["completed"]:
        raise SystemExit(1)
