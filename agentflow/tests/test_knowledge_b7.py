"""Owner-only local index, no access to real desktop, network or model state."""
import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from miao.clients import GatewayFailure
from miao.media import MediaStore
from miao.media_service import MediaService
from miao.vector_b6 import VectorService
from test_vector_b6 import FakeGateway, PNG, pcm


class Knowledge(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "index.sqlite"
        self.media = MediaService(self.root / "assets")
        self.addAsyncCleanup(self.media.close)
        self.db = VectorService(self.path, "unit", media=self.media)
        self.gw = FakeGateway()
        self.engine = SimpleNamespace(gateway=self.gw, generation_lock=asyncio.Lock())

    async def call(self, action, **opts):
        return await self.db.handle(dict(action=action, **opts), self.engine)

    async def doc(self, **fields):
        return await self.call("index_document", id="manual", **fields)

    async def test_page_offsets_replacement_reuse_and_recovery(self):
        pages = ["甲" * 260 + "。\n" + "乙" * 260, "", "sea"]
        first = await self.doc(pages=pages, title="海洋手册", metadata={"topic":"sea"})
        key = first["source_id"]
        self.assertEqual((first["indexed"], first["embedded"]), (3, 3))
        self.db = VectorService(self.path, "unit")
        source, = (await self.call("sources"))["sources"]
        self.assertEqual((source["title"], source["source_id"], source["entries"]), ("海洋手册", key, 3))
        items = (await self.call("read_source", source_id=key))["items"]
        self.assertEqual([r["source"]["page"] for r in items], [1,1,3])
        for i, item in enumerate(items, start=1):
            ref = item["source"]
            self.assertEqual(ref["index"], i)
            self.assertEqual(item["text"], pages[ref["page"]-1][ref["start"]:ref["end"]])
        hit = (await self.call("search", query="sea", source_id=key, metadata={"topic":"sea"}))["hits"][0]
        self.assertEqual((hit["source_id"], hit["source"]["page"]), (key,3))
        replacement = await self.doc(pages=["sea","new"])
        self.assertEqual((replacement["indexed"],replacement["embedded"],replacement["reused"]), (2,1,1))
        self.assertEqual((await self.call("stats"))["vectors"], 2)
        page = await self.call("read_source", source_id=key, offset=1, limit=1)
        self.assertEqual((page["total"],page["items"][0]["text"]), (2,"new"))
        self.assertEqual((await self.doc(text="sea"))["embedded"], 0)
        self.assertEqual(await self.call("delete_source",source_id=key), {"deleted":1})
        self.assertEqual(await self.call("sources"), {"total":0,"sources":[]})

    async def test_cross_source_dedup_and_metadata_before_scoring(self):
        await self.call("upsert",items=[dict(id="old",text="sea",metadata={"flag":True})])
        result = await self.doc(pages=["sea","sea"],metadata={"flag":1,"note":"blue"})
        self.assertEqual((result["reused"], result["embedded"]),(2,0))
        k = result["source_id"]
        all_rows = await self.call("search", query="sea")
        self.assertEqual(all_rows["hits"][0]["references"],3)
        for opts, count in ((dict(source_id=k),2),(dict(metadata={"flag":1}),2),
                             (dict(metadata={"flag":True}),1),(dict(metadata={"flag":0}),0)):
            result = await self.call("search",query="sea",**opts)
            self.assertEqual(sum(v["references"] for v in result["hits"]), count)
        self.assertEqual((await self.call("delete_source",source_id=k))["deleted"],2)
        self.assertEqual((await self.call("stats"))["vectors"],1)
        old, = (await self.call("sources"))["sources"]
        self.assertEqual((old["kind"],old["source_id"]),("inline","item:old"))
        self.assertEqual((await self.call("delete_source",source_id=old["source_id"]))["deleted"],1)

    async def test_failure_during_second_batch_keeps_old_revision(self):
        await self.doc(text="initial")
        def fail(reply):
            if len(self.gw.calls) == 3:
                reply["data"].clear()
        self.gw.mutate = fail
        with self.assertRaises(GatewayFailure):
            await self.doc(pages=[f"page {i}" for i in range(35)])
        self.assertEqual([len(row[2]) for row in self.gw.calls], [1,32,3])
        row, = (await self.call("read_source",source_id="doc:manual"))["items"]
        self.assertEqual(row["text"], "initial")
        self.assertEqual((await self.call("stats"))["vectors"],1)

    async def test_asset_batch_validation_and_single_source_removal(self):
        assets = MediaStore(self.media.root)
        try:
            ids = [assets.add(blob) for blob in (PNG, pcm())]
        finally:
            assets.close()
        for bad in (ids*2, [], [ids[0],"not-an-asset"]):
            with self.assertRaises(ValueError):
                await self.call("index_assets",asset_ids=bad)
        self.assertFalse(self.gw.calls)
        result = await self.call("index_assets",asset_ids=ids,metadata={"topic":"lake"})
        self.assertEqual((result["indexed"],result["embedded"]), (2,2))
        self.assertEqual((await self.call("index_assets",asset_ids=ids))["reused"],2)
        got = await self.call("sources",offset=1,limit=1)
        self.assertEqual((got["total"],len(got["sources"])),(2,1))
        image, = (await self.call("search",query="red",modalities=["image"]))["hits"]
        self.assertEqual((image["source"]["asset_id"],image["source_id"]), (ids[0],result["source_ids"][0]))
        self.assertEqual((await self.call("delete_source",source_id=image["source_id"]))["deleted"],1)
        self.assertEqual((await self.media.embedding_asset(ids[0]))[1], PNG)
        self.assertEqual((await self.call("stats"))["entries"],1)

    async def test_project_model_and_version_isolation(self):
        await self.doc(text="sea")
        await self.doc(text="sea",model="other")
        self.gw.spec["model_version"]="v2"
        await self.doc(text="next")
        self.assertEqual((await self.call("sources"))["total"],3)
        self.assertEqual((await self.call("sources",model="other"))["total"],1)
        self.assertEqual((await self.call("delete_source",source_id="doc:manual",version="v2"))["deleted"],1)
        self.db=VectorService(self.path,"neighbor")
        self.assertEqual((await self.call("delete_source",source_id="doc:manual"))["deleted"],0)
        self.assertEqual((await self.call("sources"))["total"],0)
        self.db=VectorService(self.path,"unit")
        self.assertEqual((await self.call("delete_source",source_id="doc:manual"))["deleted"],2)

    async def test_whole_document_redaction_before_splitting(self):
        marker="synthetic-secret-for-local-index"
        doc=await self.doc(title=marker,pages=["A"*370+" password="+marker,marker],metadata={"tag":marker})
        self.assertNotIn(marker,str(self.gw.calls))
        self.assertNotIn(marker,self.path.read_bytes().decode("utf8",errors="ignore"))
        self.assertNotIn(marker,str(await self.call("read_source",source_id=doc["source_id"])))
        self.assertNotIn(marker,str(await self.call("sources")))

    async def test_sdk_host_only_indexes_selected_and_pinned_inputs(self):
        from miao.plugin_sdk import knowledge
        assets = MediaStore(self.media.root)
        try:
            key = assets.add(PNG)
        finally:
            assets.close()
        p = knowledge([dict(id="note",text="selected"),dict(id="photo",asset_id=key),
                       dict(id="other",text="not selected")])
        fields = dict(proposal=p,sha256=p["sha256"],ids=["photo","note"],assets=[key])
        for bad in (dict(assets=[]), dict(model="embed-local"), dict(allow_cloud=True),
                    dict(model="embed-gemini",allow_cloud=True),dict(sha256="0"*64)):
            with self.assertRaises(ValueError):
                await self.call("index_plugin",**(fields|bad))
        self.assertFalse(self.gw.calls)
        result = await self.call("index_plugin",**fields)
        self.assertEqual(result["indexed"],2)
        self.assertNotIn("not selected",str(self.gw.calls))
        self.assertNotIn(b"not selected",self.path.read_bytes())
        sources = (await self.call("sources"))["sources"]
        self.assertEqual({s["title"] for s in sources},{"photo","note"})
        hit, = (await self.call("search", query="photo", modalities=["image"]))["hits"]
        self.assertEqual((hit["source"]["kind"],hit["source"]["asset_id"]),("plugin",key))
        self.assertEqual(hit["source"]["proposal_sha256"],p["sha256"])

    async def test_invalid_sources_and_bounds(self):
        for opts in [dict(text=""),dict(pages=[]),dict(text="abc",pages=["xyz"]),dict(text="x"*262145),
                     dict(text="{{secret:project:TEST}}"),dict(pages=["page",None]),dict(title={},text="body"),
                     dict(text="ok",model="embed-gemini"),dict(text="ok",allow_cloud=True)]:
            with self.assertRaises(ValueError):
                await self.doc(**opts)
        for action, opts in [("sources",dict(limit=101)),("sources",dict(offset=-1)),
                             ("read_source",dict(source_id="../doc")),("delete_source",{}),
                             ("delete_source",dict(source_id="item:foo",allow_cloud=True)),
                             ("index_assets",dict(asset_ids=[],model="embed-gemini")),
                             ("upsert",dict(items=[dict(id="kb7:reserved",text="ok")]))]:
            with self.assertRaises(ValueError):
                await self.call(action,**opts)
        self.assertFalse(self.gw.calls)
