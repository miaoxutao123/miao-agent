"""Synthetic local fixtures only. No path, network, GPU, or user state inputs."""
import asyncio
from base64 import b64encode
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
import wave

import httpx

from miao.clients import GatewayFailure
from miao.library_b5 import Library
from miao.media import MediaStore, png_rgb
from miao.media_service import MediaService
from miao.vector_b6 import VectorService


def inline(mime, blob):
    return f"data:{mime};base64," + b64encode(blob).decode("ascii")


PNG = png_rgb(1, 1, b"\x00\xff\x10\x20")
MP4 = b"\x00\x00\x00\x14ftypisom" + bytes(40)


def pcm():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setparams((1, 2, 16000, 40, "NONE", "uncompressed"))
        out.writeframes(bytes(80))
    return buffer.getvalue()


class FakeGateway:
    project = "unit"

    def __init__(self):
        self.calls = []
        self.spec = dict(operation="embedding", local_endpoint=True, input_modalities=["text","audio","image","video"],
                         dimensions=0, model_version="v1", embedding_space="joint")
        self.rank = dict(operation="rerank", local_endpoint=True, input_modalities=["text"])
        self.mutate = lambda reply: None

    async def info(self, name):
        return {"embed-local": self.spec, "other": self.spec, "rerank-local": self.rank}

    async def embed(self, rid, selector, inputs, dimensions):
        self.calls.append(("embed", selector, inputs))
        d = dimensions or 2
        rows = []
        for index, item in enumerate(inputs):
            vector = [0, 3] if "sea" in item else [4, 0]
            rows.append(dict(index=index, embedding=vector + [0] * (d - 2)))
        result = dict(request_id=rid, model=selector[6:], model_version=self.spec["model_version"],
                      embedding_space=self.spec["embedding_space"], dimensions=d, data=rows[::-1])
        self.mutate(result)
        return result

    async def rerank(self, rid, selector, query, documents, top_n):
        self.calls.append(("rerank", selector, query, documents))
        return dict(request_id=rid, model=selector[6:], results=[
            dict(index=i, relevance_score=int("sea" in text)) for i,text in enumerate(documents)])


class TestVectorService(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / "vectors.sqlite3"
        self.library = Library(self.folder / "library.sqlite3")
        self.gw = FakeGateway()
        self.media = MediaService(self.folder / "media")
        self.addAsyncCleanup(self.media.close)
        self.engine = SimpleNamespace(gateway=self.gw, generation_lock=asyncio.Lock())
        self.service = VectorService(self.path, "unit", self.library, self.media)

    async def call(self, action, **kwargs):
        return await self.service.handle(dict(action=action, **kwargs), self.engine)

    async def test_joint_input_and_cross_modal_retrieval(self):
        parts = dict(image_url=inline("image/png", PNG), audio_url=inline("audio/wav", pcm()),
                     video_url=inline("video/mp4", MP4))
        values = [dict(id=k.split("_")[0], **{k:v}) for k,v in parts.items()]
        result = await self.call("upsert", items=[*values, dict(id="all", text="red", **parts),
                                                 dict(id="water", text="sea")])
        self.assertEqual(result["embedded"], 5)
        mixed = self.gw.calls[-1][2][3]
        self.assertEqual([p["type"] for p in mixed], ["text", "image_url", "input_audio", "video_url"])
        self.assertEqual(mixed[2]["input_audio"]["format"], "wav")
        for item in values:
            hits = (await self.call("search", query="red", modalities=[item["id"]]))["hits"]
            self.assertEqual({h["id"] for h in hits}, {"all", item["id"]})
            self.assertTrue(all(h["cosine"] == 1 for h in hits))
        reverse = await self.call("search", query=parts, modalities=["text"], hybrid=False)
        self.assertEqual([h["id"] for h in reverse["hits"]], ["all", "water"])
        self.assertEqual(reverse["hits"][1]["cosine"], 0)
        self.assertNotIn(b"base64,", self.path.read_bytes())

    async def test_media_id_and_digest_deduplication(self):
        store = MediaStore(self.media.root)
        try:
            asset = store.add(PNG)
        finally:
            store.close()
        items = [dict(id="photo", asset_id=asset), dict(id="inline", image_url=inline("image/png",PNG))]
        result = await self.call("upsert", items=items)
        self.assertEqual((result["embedded"], result["reused"]), (1,1))
        hit, = (await self.call("search", query="red"))["hits"]
        self.assertEqual(hit["references"], 2)
        await self.call("delete", ids=["inline"])
        hit, = (await self.call("search", query={"asset_id":asset}))["hits"]
        self.assertEqual(hit["source"]["asset_id"], asset)

    async def test_metadata_update_restart_delete_and_gc(self):
        item = dict(id="a", text="red")
        await self.call("upsert", items=[item])
        self.service = VectorService(self.path, "unit", self.library)
        result = await self.call("upsert", items=[item | {"metadata":{"tag":"山地"}}])
        self.assertEqual((result["embedded"], len(self.gw.calls)), (0,1))
        hit, = (await self.call("search", query="山地"))["hits"]
        self.assertEqual((hit["metadata"], hit["lexical"]), ({"tag":"山地"},1))
        await self.call("upsert", items=[dict(id="a", text="sea")])
        with self.service.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM vectors").fetchone()[0], 1)
        self.assertEqual(await self.call("delete", ids=["a"]), {"deleted": 1})
        self.assertEqual((await self.call("stats"))["entries"], 0)
        with self.service.store.connect() as db:
            self.assertFalse(db.execute("SELECT * FROM vectors").fetchall())

    async def test_space_model_project_dimension_and_version_boundaries(self):
        item = dict(id="a", text="sea")
        await self.call("upsert", items=[item])
        for opts in ({"model":"other"}, {"dimensions":3}):
            self.assertEqual((await self.call("search", query="sea", **opts))["hits"], [])
            await self.call("upsert", items=[item], **opts)
        for field in ("model_version","embedding_space"):
            self.gw.spec[field] += "2"
            self.assertEqual((await self.call("search", query="sea"))["hits"], [])
            await self.call("upsert", items=[item])
        self.assertEqual((await self.call("stats"))["vectors"], 5)
        isolated = VectorService(self.path, "other")
        self.assertEqual((await isolated.handle({"action":"stats"}, self.engine))["entries"], 0)
        with self.assertRaises(ValueError):
            await isolated.handle({"action":"search","query":"sea"}, self.engine)
        self.assertEqual(await self.call("delete", ids=["a"], dimensions=3), {"deleted":1})
        self.assertEqual(await self.call("delete", ids=["a"]), {"deleted":4})

    async def test_local_rerank_and_lexical_fusion(self):
        await self.call("upsert", items=[dict(id="shore", text="red"),dict(id="sea", text="sea")])
        result = await self.call("search", query="red", rerank=True, limit=1)
        self.assertEqual(result["reranked"], 2)
        self.assertEqual(result["hits"][0]["id"], "sea")
        self.assertEqual(result["hits"][0]["rerank_score"], 1)
        self.assertEqual(self.gw.calls[-1][1], "model:rerank-local")
        self.gw.rank["local_endpoint"] = False
        with self.assertRaises(ValueError):
            await self.call("search", query="red", rerank=True)
        self.assertEqual(len(self.gw.calls), 3)

    async def test_invalid_reply_never_commits_partial_batch(self):
        def invalid_key(reply):
            reply["data"][0]["index"] = 0

        for mutation in (invalid_key, lambda r: r.update(model="unknown"), lambda r: r.update(dimensions=3),
                         lambda r: r.update(model_version="stale"), lambda r: r.update(embedding_space="changed"),
                         *(lambda r, v=v: r["data"][1].update(embedding=v)
                           for v in ([0,0],[float("nan"),1],[True,0],[1]))):
            self.gw.mutate = mutation
            with self.assertRaises(GatewayFailure):
                await self.call("upsert", items=[dict(id="a", text="red"),dict(id="b", text="sea")])
            self.assertEqual((await self.call("stats"))["entries"], 0)

    async def test_no_file_access_or_remote_fallback(self):
        for value in [dict(path="private"),dict(image_url="file:///C:/x"),dict(video_url="https://example.org"),
                      dict(image_url=inline("image/jpeg", PNG)),dict(asset_id="../file"),dict(audio_url="oops"),
                      dict(text="{{secret:project:FAKE}}")]:
            with self.assertRaises(ValueError):
                await self.call("search", query=value)
        for opts in (dict(model="role:embed"),dict(version="v0"),dict(space="x"),dict(dimensions=False),
                     dict(project="other")):
            with self.assertRaises(ValueError):
                await self.call("search", query="red", **opts)
        for key, value in (("via_proxy",True), ("local_endpoint",False), ("operation","generation"),
                           ("input_modalities", ["audio"])):
            original = dict(self.gw.spec)
            self.gw.spec[key] = value
            with self.assertRaises(ValueError):
                await self.call("search", query="red")
            self.gw.spec = original
        self.assertEqual(self.gw.calls, [])

    async def test_synthetic_credentials_scrubbed_before_storage_and_embedding(self):
        await self.call("upsert", items=[dict(id="x", text="password=FICTIONAL-SECRET", metadata={
            "note":"FICTIONAL-SECRET", "token":"FICTIONAL-VALUE"})])
        for marker in ("FICTIONAL-SECRET", "FICTIONAL-VALUE"):
            self.assertNotIn(marker, str(self.gw.calls))
            self.assertNotIn(marker.encode(), self.path.read_bytes())

    async def seed(self, message):
        doc = dict(uuid="chat", name="demo", chat_messages=[dict(sender="human", text=message),
                                                          dict(sender="assistant", text="other-unselected")])
        payload = b64encode(json.dumps([doc]).encode()).decode()
        await self.library.handle(dict(action="import", filename="sample.json", data=payload), self.engine)
        row, = (await self.library.handle(dict(action="search"), self.engine))["items"]
        return dict(id=row["id"], branch=row["branch"], index=1)

    async def test_library_explicit_selection_replacement_and_forget(self):
        pick = await self.seed("original")
        await self.call("index_library", picks=[pick])
        self.assertNotIn("other-unselected", str(self.gw.calls))
        await self.seed("original")
        hit, = (await self.call("search", query="original"))["hits"]
        self.assertEqual(hit["source"]["branch"], pick["branch"])
        changed = await self.seed("changed")
        self.assertEqual((await self.call("stats"))["entries"], 0)
        with self.assertRaises(ValueError):
            await self.call("index_library", picks=[pick])
        await self.call("index_library", picks=[changed])
        await self.library.handle(dict(action="forget", id=pick["id"]), self.engine)
        self.assertEqual((await self.call("stats"))["entries"], 0)
        self.assertNotIn(b"original", self.path.read_bytes())

    async def test_stale_vector_backup_does_not_resurrect_forgotten_branch(self):
        pick = await self.seed("private-branch")
        await self.call("index_library", picks=[pick])
        backup = self.path.read_bytes()
        await self.library.handle(dict(action="forget", id=pick["id"]), self.engine)
        self.path.write_bytes(backup)
        self.service = VectorService(self.path, "unit", self.library)
        self.assertEqual((await self.call("search", query="private-branch"))["hits"], [])
        self.assertNotIn(b"private-branch", self.path.read_bytes())

    async def test_owner_api_and_gateway_wire(self):
        from miao.server import build_app
        root = self.folder / "workspace"
        root.mkdir()
        owner, token = "fixture-owner-" * 3, "fixture-token-" * 3
        app = build_app(root, self.folder / "daemon.db", self.folder / "runner", "http://127.0.0.1:8721",
                        "unit", token, owner)

        async def gateway_api(request):
            if request.method == "GET":
                self.assertEqual(request.url.path, "/v1/models")
                return httpx.Response(200, json=await self.gw.info("models"))
            req = json.loads(request.content)
            self.assertEqual(req["project_id"], "unit")
            self.assertEqual(req["role_or_model"], "model:embed-local")
            self.assertEqual(request.url.path, "/v1/embeddings")
            reply = await self.gw.embed(req["request_id"], req["role_or_model"], req["input"], req.get("dimensions"))
            return httpx.Response(200, json=reply)

        async with app.router.lifespan_context(app):
            gw = app.state.engine.gateway
            await gw.http.aclose()
            gw.http = httpx.AsyncClient(transport=httpx.MockTransport(gateway_api), base_url="http://test")
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
                url = "/v1/vectors"
                body = dict(action="upsert", items=[dict(id="x", text="sea")])
                self.assertEqual((await api.post(url, json=body)).status_code, 401)
                api.headers["Authorization"] = "Bearer " + owner
                self.assertEqual((await api.post(url, json=body, headers={"Origin":"null"})).status_code, 401)
                self.assertEqual((await api.post(url, json=body | {"project":"foreign"})).status_code, 400)
                self.assertEqual((await api.post(url, json=body)).json()["indexed"], 1)
                self.gw.mutate = lambda r: r.update(model_version="wrong")
                self.assertEqual((await api.post(url, json=dict(action="search", query="test"))).status_code, 502)
                self.assertFalse(list(root.iterdir()))
