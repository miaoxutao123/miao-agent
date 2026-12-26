"""Cloud image wire contract. No provider credentials or network calls."""
import asyncio
import base64
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from miao.clients import Gateway
from miao.media import png_rgb
from miao.media_service import MediaService, PIE_IMAGE

RID = "6" * 32
MODEL = "gpt-image-2.6"
PNG = png_rgb(1,1,b"\x00\x88\x22\x11")
REPLY = dict(request_id=RID, model=MODEL, mime="image/png", sha256=sha256(PNG).hexdigest(),
             b64_json=base64.b64encode(PNG).decode())
SUBMIT = dict(action="submit", request_id=RID, adapter=PIE_IMAGE, model=MODEL,
              allow_cloud=True, prompt="Synthetic mountain")
IMAGES = "/v1/images/generations"


class MediaB7(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("miao.media_service.blender_path",return_value=None))
        self.enterContext(patch("miao.media_service.gpu_status",return_value={"available": False}))
        self.gateway = Gateway("http://127.0.0.1:1234", "fixture", "demo")
        await self.gateway.http.aclose()
        self.gateway.http = httpx.AsyncClient(base_url="http://127.0.0.1:1234",
                                              transport=httpx.MockTransport(self.serve))
        self.addAsyncCleanup(self.gateway.http.aclose)
        self.calls = []
        self.answer = httpx.Response(200,json=REPLY)
        self.wait_for_cancel = False
        self.started = asyncio.Event()
        self.restart()

    def restart(self):
        self.media = MediaService(self.directory, gateway=self.gateway)
        self.addAsyncCleanup(self.media.close)

    async def serve(self, req):
        self.assertEqual(req.url.host,"127.0.0.1")
        if req.url.path == "/v1/capabilities":
            return httpx.Response(200,json={"operations":{"image_generation":{
                "available":True,"models":{MODEL:["text"],"untrusted-image":["text"]}}}})
        self.calls.append(req.url.path)
        if req.url.path == IMAGES:
            self.assertEqual(req.headers["X-Miao-Allow-Cloud"],"1")
            self.assertEqual(json.loads(req.content),{"request_id":RID,"project_id":"demo",
                             "role_or_model":"model:"+MODEL,"prompt":SUBMIT["prompt"]})
            self.started.set()
            if self.wait_for_cancel:
                await asyncio.sleep(10)
            return self.answer
        if req.url.path == "/v1/requests/"+RID+"/cancel":
            self.assertNotIn("X-Miao-Allow-Cloud",req.headers)
            return httpx.Response(202,json={"cancel_requested":True})
        raise AssertionError(req.url.path)

    async def test_asset_preview_embedding_and_restart_dedup(self):
        state = await self.media.handle({})
        self.assertEqual(next(a for a in state["adapters"] if a["id"] == PIE_IMAGE)["models"], [MODEL])
        for _ in range(2):
            self.assertEqual((await self.media.handle(SUBMIT))["submitted_id"],RID)
        await self.media.worker
        await self.media.close()
        self.restart()
        state = await self.media.handle(SUBMIT)
        self.assertEqual(self.calls,[IMAGES])
        self.assertEqual(len(state["jobs"]),1)
        job = state["jobs"][0]
        self.assertEqual((job["state"],job["model"],job["request_id"]),("completed",MODEL,RID))
        self.assertEqual(job["output"],"media_"+REPLY["sha256"])
        self.assertEqual(await self.media.embedding_asset(job["output"]), ("image/png",PNG))
        for action in ("preview","download"):
            read = await self.media.handle(dict(action=action,id=job["output"]))
            self.assertEqual(read["data_url"],"data:image/png;base64,"+REPLY["b64_json"])
        with self.assertRaises(ValueError):
            await self.media.handle(SUBMIT|{"prompt":"different"})
        self.assertEqual(self.calls,[IMAGES])

    async def test_owner_must_explicitly_approve_each_model_and_request(self):
        for change in ({"model":"untrusted-image"},{"allow_cloud":1},{"allow_cloud":False},{"request_id":"oops"},
                       {"prompt":"password=demo-secret"},{"n":2},{"seed":1},{"input":"media_other"}):
            with self.assertRaises(ValueError):
                await self.media.handle(SUBMIT|change)
        with self.assertRaises(ValueError):
            await self.gateway.generate_image(RID,MODEL,"no consent")
        self.assertEqual(self.calls,[])
        self.assertEqual((await self.media.handle({}))["jobs"],[])

    async def test_cancel_signals_gateway_and_never_replays(self):
        self.wait_for_cancel = True
        await self.media.handle(SUBMIT)
        await asyncio.wait_for(self.started.wait(),2)
        await self.media.handle(dict(action="cancel",id=RID))
        await asyncio.wait_for(self.media.worker,2)
        self.assertEqual((await self.media.handle(SUBMIT))["jobs"][0]["state"],"cancelled")
        self.assertEqual(self.calls,[IMAGES,"/v1/requests/"+RID+"/cancel"])

    async def test_unknown_output_does_not_publish(self):
        self.answer = httpx.Response(200,json=REPLY|{"sha256":"e"*64})
        await self.media.handle(SUBMIT)
        await self.media.worker
        state = await self.media.handle(SUBMIT)
        self.assertEqual(state["assets"],[])
        self.assertEqual(state["jobs"][0]["state"],"unknown")
        self.assertEqual(self.calls,[IMAGES])

    async def test_rejection_visible_without_body_or_replay(self):
        self.answer = httpx.Response(502,json={"error":"rejected","message":"fixture provider message"})
        await self.media.handle(SUBMIT)
        await self.media.worker
        state = await self.media.handle(SUBMIT)
        self.assertEqual(state["jobs"][0]["error"],"provider_rejected")
        self.assertNotIn("fixture provider message",str(state))
        self.assertEqual(self.calls,[IMAGES])

    async def test_owner_api_draw_download_then_local_index(self):
        from miao.server import build_app
        work = self.directory / "synthetic-workspace"
        work.mkdir()
        owner = "synthetic-owner-"*2
        app = build_app(work, self.directory/"app.db", self.directory/"runner",
                        "http://127.0.0.1:8721", "demo", "synthetic-gateway-"*2, owner)

        async def mock(req):
            if req.url.path == "/v1/models":
                return httpx.Response(200,json={"embed-local":dict(
                    operation="embedding",local_endpoint=True,dimensions=2,
                    model_version="demo-v1",embedding_space="demo",input_modalities=["text","image"])})
            if req.url.path == "/v1/embeddings":
                self.assertEqual(req.headers["X-Miao-Local-Only"],"1")
                self.assertNotIn("X-Miao-Allow-Cloud",req.headers)
                job = json.loads(req.content)
                value = job["input"][0]
                if not isinstance(value,str):
                    self.assertEqual(value[0]["image_url"]["url"],"data:image/png;base64,"+REPLY["b64_json"])
                return httpx.Response(200,json=dict(request_id=job["request_id"],model="embed-local",
                    dimensions=2,model_version="demo-v1",embedding_space="demo",
                    data=[dict(index=0,embedding=[1,0])]))
            return await self.serve(req)

        async with app.router.lifespan_context(app):
            gw = app.state.engine.gateway
            await gw.http.aclose()
            gw.http = httpx.AsyncClient(transport=httpx.MockTransport(mock),base_url="http://127.0.0.1:8721")
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test") as api:
                path = "/v1/media"
                self.assertEqual((await api.post(path,json=SUBMIT)).status_code,401)
                api.headers["Authorization"] = "Bearer " + owner
                self.assertEqual((await api.post(path,json=SUBMIT,headers={"Origin":"https://test"})).status_code,401)
                self.assertEqual((await api.post(path,json=SUBMIT|{"allow_cloud":False})).status_code,400)
                self.assertEqual((await api.post(path,json=SUBMIT)).json()["submitted_id"], RID)
                await app.state.media.worker
                output = (await api.get(path)).json()["jobs"][0]["output"]
                self.assertEqual(output,"media_"+REPLY["sha256"])
                self.assertEqual((await api.post(path,json=dict(action="download",id=output))).json()["mime"],"image/png")
                upsert = dict(action="upsert",items=[dict(id="mountain",asset_id=output)])
                self.assertEqual((await api.post("/v1/vectors",json=upsert)).json()["indexed"],1)
                search = dict(action="search",query="山",modalities=["image"])
                self.assertEqual((await api.post("/v1/vectors",json=search)).json()["hits"][0]["id"],"mountain")
        self.assertEqual(self.calls,[IMAGES])
        self.assertFalse(list(work.iterdir()))

    async def test_local_visual_review_no_tool_or_cloud_and_no_job_lock(self):
        await self.media.handle(SUBMIT)
        await self.media.worker
        job = (await self.media.handle({}))["jobs"][0]
        self.assertEqual((job["width"],job["height"],job["warning"]),(1,1,"size_mismatch"))
        self.assertEqual(self.calls,[IMAGES])
        reviews=[]
        live = asyncio.Event()
        release = asyncio.Event()
        async def wire(req):
            self.assertNotIn("X-Miao-Allow-Cloud",req.headers)
            if req.url.path == "/v1/models":
                return httpx.Response(200,json=dict(qwen4=dict(local_strata=True,local_endpoint=True,
                                       input_modalities=["image","text"])))
            self.assertEqual(req.url.path,"/v1/inference")
            self.assertEqual(req.headers["X-Miao-Local-Only"],"1")
            data = json.loads(req.content)
            reviews.append(data["request_id"])
            self.assertEqual(data["role_or_model"],"model:qwen4")
            self.assertEqual(data["tools"],[])
            photo,question = data["messages"][1]["content"]
            self.assertEqual(photo["image_url"]["url"],"data:image/png;base64,"+REPLY["b64_json"])
            self.assertIn(SUBMIT["prompt"],question["text"])
            live.set()
            await release.wait()
            def event(kind, seq, payload):
                entry = json.dumps(dict(seq=seq, request_id=data["request_id"], data=payload))
                return f"event: {kind}\ndata: {entry}\n\n"
            answer = json.dumps(dict(verdict="mismatch",note="Only a pixel"))
            stream = event("started",1,dict(model="qwen4")) + event("completed",2,dict(role="assistant",content=answer))
            return httpx.Response(200,text=stream)

        await self.gateway.http.aclose()
        self.gateway.http = httpx.AsyncClient(transport=httpx.MockTransport(wire),base_url="http://127.0.0.1")
        self.addAsyncCleanup(self.gateway.http.aclose)
        request = dict(action="review_image",id=RID)
        with self.assertRaises(ValueError):
            await self.media.handle(request|{"prompt":"another prompt"})
        review = asyncio.create_task(self.media.handle(request))
        await asyncio.wait_for(live.wait(),2)
        before = await asyncio.wait_for(self.media.handle({}),1)
        release.set()
        self.assertEqual(await review,dict(model="qwen4",verdict="mismatch",note="Only a pixel"))
        self.assertEqual(before["jobs"],(await self.media.handle({}))["jobs"])
        self.assertEqual(len(reviews),1)
        self.assertEqual(self.calls,[IMAGES])

    async def test_old_jpeg_preview_and_safe_review_fallback(self):
        # Synthetic APP0 and SOF2 headers only. Full image decoding occurs in Go.
        raw = bytes.fromhex("ffd8 ffe0 0006 12345678 ffc2 000b 08 04e0 0340 01011100 ffd9")
        self.answer = httpx.Response(200,json=REPLY|dict(mime="image/jpeg",
             sha256=sha256(raw).hexdigest(),b64_json=base64.b64encode(raw).decode()))
        await self.media.handle(SUBMIT)
        await self.media.worker
        with self.media.store.db as db:
            db.execute("UPDATE assets SET preview=? WHERE mime='image/jpeg'",(json.dumps({"kind":"image"}),))
        await self.media.close()
        self.restart()
        job = (await self.media.handle({}))["jobs"][0]
        self.assertEqual((job["width"],job["height"],job["warning"]),(832,1248,"size_mismatch"))
        request = dict(action="review_image",id=RID)
        model = dict(local_strata=True,local_endpoint=True,input_modalities=["text","image"])
        with patch.object(self.gateway,"info",return_value={"qwen4":model}), patch.object(
                self.gateway,"generate",return_value=({"content":"invalid"},"qwen4",{})) as generate:
            self.assertEqual((await self.media.handle(request))["verdict"],"uncertain")
            model["via_proxy"]=True
            with self.assertRaises(ValueError):
                await self.media.handle(request)
            self.assertEqual(generate.await_count,1)
        self.assertEqual(self.calls,[IMAGES])

    async def test_mp4_asset_roundtrip(self):
        # Synthetic ISO base media header, no codec needed for transport.
        raw = b"\x00\x00\x00\x14ftypisom\x00\x00\x02\x00isom"
        b64 = base64.b64encode(raw).decode()
        state = await self.media.handle(dict(action="import",data_base64=b64))
        asset = state["assets"][0]["id"]
        self.assertEqual(await self.media.embedding_asset(asset),("video/mp4",raw))
        for action in ("preview","download"):
            res = await self.media.handle(dict(action=action,id=asset))
            self.assertEqual(res["data_url"],"data:video/mp4;base64,"+b64)
        self.assertEqual(self.calls,[])
