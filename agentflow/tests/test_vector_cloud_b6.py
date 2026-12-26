"""Exercise the real Gateway client with a mock transport and synthetic data only."""
import asyncio
from base64 import b64encode
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import httpx

from miao.clients import Gateway, GatewayFailure
from miao.library_b5 import Library
from miao.media import png_rgb
from miao.vector_b6 import VectorService


OPT_IN = {"model":"embed-gemini", "allow_cloud":True}


class ExplicitCloud(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library = Library(root / "library.sqlite3")
        self.service = VectorService(root / "vectors.sqlite3", "synthetic", self.library)
        self.posts = []
        self.reject = False
        self.external = dict(operation="embedding", local_endpoint=False, input_modalities=["text","image"],
                             model_version="external-v1", embedding_space="gemini-embedding-2", dimensions=2)
        self.catalog = {
            "embed-gemini":self.external,
            "other-remote":self.external,
            "embed-local":dict(self.external, local_endpoint=True, embedding_space="local"),
            "rerank-local":dict(operation="rerank", local_endpoint=True, input_modalities=["text"]),
            "rank-remote":dict(operation="rerank", local_endpoint=False, input_modalities=["text"]),
        }
        gateway = Gateway("http://127.0.0.1:8721","only-a-synthetic-placeholder","synthetic")
        await gateway.http.aclose()
        gateway.http = await self.enterAsyncContext(
            httpx.AsyncClient(transport=httpx.MockTransport(self.reply), base_url="http://mock"))
        self.engine = SimpleNamespace(gateway=gateway, generation_lock=asyncio.Lock())

    def reply(self, req):
        if req.method == "GET":
            self.assertEqual(req.url.path,"/v1/models")
            return httpx.Response(200, json=self.catalog)
        body = json.loads(req.content)
        self.posts.append(body)
        selector = body["role_or_model"]
        self.assertTrue(selector.startswith("model:"))
        self.assertNotIn("allow_cloud",body)
        name = selector[6:]
        if name == "embed-gemini":
            self.assertEqual(req.url.path,"/v1/embeddings")
            self.assertEqual(req.headers.get("X-Miao-Allow-Cloud"),"1")
            self.assertNotIn("X-Miao-Local-Only",req.headers)
        else:
            self.assertIn(name,("embed-local","rerank-local"))
            self.assertEqual(req.headers.get("X-Miao-Local-Only"),"1")
            self.assertNotIn("X-Miao-Allow-Cloud",req.headers)
        if self.reject:
            return httpx.Response(502)
        spec = self.catalog[name]
        result = dict(request_id=body["request_id"], model=name)
        if name == "rerank-local":
            result["results"] = [dict(index=i,relevance_score=1) for i in range(len(body["documents"]))]
        else:
            result.update(dimensions=2, model_version=spec["model_version"], embedding_space=spec["embedding_space"],
                          data=[dict(index=i,embedding=[1.0,0.0]) for i in range(len(body["input"]))])
        return httpx.Response(200,json=result)

    async def call(self, action, **args):
        return await self.service.handle(dict(action=action,**args), self.engine)

    async def test_document_chunks_opt_in_only_expose_body(self):
        fields=dict(id="sensitive-label",title="private-title",pages=["page A","page B"],
                    metadata={"tag":"private-tag"})
        with self.assertRaises(ValueError):
            await self.call("index_document",**fields,model="embed-gemini")
        self.assertEqual(self.posts,[])
        doc=await self.call("index_document",**fields,**OPT_IN)
        self.assertEqual(self.posts[0]["input"],["page A","page B"])
        self.assertNotIn("private-",str(self.posts))
        self.assertNotIn("sensitive-label",str(self.posts))
        await self.call("read_source",source_id=doc["source_id"],model="embed-gemini")
        await self.call("sources",model="embed-gemini")
        await self.call("delete_source",source_id=doc["source_id"],model="embed-gemini")
        self.assertEqual(len(self.posts),1)

    async def test_reject_implicit_permissions_and_routes(self):
        for opts in ({"model":"embed-gemini"},{"allow_cloud":True}, {"model":"other-remote"},
                     *[dict(OPT_IN,allow_cloud=v) for v in (False,1,"true",None)],
                     *[dict(OPT_IN,model=m) for m in ("role:embed","model:embed-gemini","other-remote","embed-local")]):
            with self.assertRaises(ValueError):
                await self.call("search",query="test",**opts)
        for action, body in [("stats",{}), ("delete",dict(ids=["a"]))]:
            with self.assertRaises(ValueError):
                await self.call(action,**body,**OPT_IN)
        for action, body in [("upsert",dict(items=[dict(id="x",text="a")])),("index_library",dict(picks=[]))]:
            with self.assertRaises(ValueError):
                await self.call(action,model="embed-gemini",**body)
        for selector, flag in [("role:embedding",True), ("model:embed-local",True),
                               ("model:embed-gemini",False), ("model:embed-gemini",1)]:
            with self.assertRaises(ValueError):
                await self.engine.gateway.embed("synthetic",selector,["test"],allow_cloud=flag)
        self.assertFalse(self.posts)

    async def test_reject_wrong_catalog_or_remote_rerank_before_any_post(self):
        for key, bad in [("operation","generation"), ("model_version",""), ("embedding_space","other"),
                         ("local_endpoint",True), ("local_endpoint",None), ("input_modalities",["audio"])]:
            self.catalog["embed-gemini"] = self.external | {key:bad}
            with self.assertRaises(ValueError):
                await self.call("search",query="sample",**OPT_IN)
        self.catalog["embed-gemini"] = self.external
        with self.assertRaises(ValueError):
            await self.call("search",query="sample",rerank=True,rerank_model="rank-remote",**OPT_IN)
        self.assertFalse(self.posts)

    async def test_external_only_selected_content_and_query_local_ranker(self):
        raw = png_rgb(1,1,b"\x00\xff\x20\x20")
        url = "data:image/png;base64," + b64encode(raw).decode("ascii")
        item = dict(id="local-id",text="chosen document",image_url=url,metadata=dict(note="private metadata"))
        await self.call("upsert",items=[item],**OPT_IN)
        self.assertEqual(self.posts[0]["input"],[[dict(type="text",text=item["text"]),
                                                 dict(type="image_url",image_url=dict(url=url))]])
        self.assertNotIn("local-id", str(self.posts))
        self.assertNotIn("private metadata", str(self.posts))
        self.assertEqual((await self.call("upsert",items=[item],**OPT_IN))["embedded"],0)
        with self.assertRaises(ValueError):
            await self.call("search",query="without permission",model="embed-gemini")
        result = await self.call("search",query="question",rerank=True,**OPT_IN)
        self.assertEqual(result["hits"][0]["id"],"local-id")
        self.assertEqual(self.posts[1]["input"],["question"])
        self.assertNotIn("chosen document",str(self.posts[1]))
        self.assertEqual(self.posts[2]["documents"],["chosen document"])
        self.assertEqual((await self.call("search",query="local"))["hits"],[])
        self.assertEqual([r["role_or_model"] for r in self.posts],
                         ["model:embed-gemini","model:embed-gemini","model:rerank-local","model:embed-local"])
        self.assertEqual((await self.call("delete",ids=["local-id"],model="embed-gemini"))["deleted"],1)
        self.assertEqual(len(self.posts),4)

    async def test_library_picks_only_and_no_implicit_retry(self):
        doc = dict(uuid="demo",name="title-private",chat_messages=[dict(sender="human",text="selected quote"),
                                                               dict(sender="assistant",text="unselected quote")])
        payload = b64encode(json.dumps([doc]).encode()).decode()
        await self.library.handle(dict(action="import",filename="demo.json",data=payload),self.engine)
        row, = (await self.library.handle(dict(action="search"),self.engine))["items"]
        picks = [dict(id=row["id"],branch=row["branch"],index=1)]
        await self.call("index_library",picks=picks,**OPT_IN)
        self.assertEqual(self.posts[0]["input"],["selected quote"])
        self.assertNotIn("title-private",str(self.posts))
        self.assertNotIn("unselected quote",str(self.posts))
        self.reject = True
        with self.assertRaises(GatewayFailure):
            await self.call("upsert",items=[dict(id="fail",text="test")],**OPT_IN)
        self.assertEqual(len(self.posts),2)
        self.assertEqual((await self.call("stats"))["entries"],1)
