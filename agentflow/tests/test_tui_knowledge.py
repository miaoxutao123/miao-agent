"""Headless terminal owner workflow with synthetic local responses."""
import json
import unittest

import httpx

from miao.tui import MiaoApp
from miao.tui_knowledge import Assets, Document, Query
from miao.tui_views import Details, Picker
from test_tui import command, response, until


class KnowledgeTerminal(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls=[]
        self.asset = "media_"+"a"*64
        self.scope = dict(model="embed-local",version="test",space="demo",dimensions=2)
        self.row = dict(id="part",source_id="doc:d",source=dict(kind="document",title="气象笔记",
                        index=1,page=4,start=0,end=4),text="海上大风",metadata={"topic":"沿岸"},modalities=["text"])
        self.app=MiaoApp("fixture",session="demo",transport=httpx.MockTransport(self.handle))

    def handle(self, req):
        path=req.url.path[4:]
        if path=="workspace":
            return response({"workspace":"E:/Samples/Office"})
        if path in ("sessions","tools","skills"):
            return response([])
        if path=="media":
            return response(dict(assets=[dict(id=self.asset,mime="image/png",size=410)]))
        if path=="model-capabilities":
            return response(dict(operations=dict(
                embedding=dict(models={"embed-local":["text","image"],"embed-gemini":["text","image"]}),
                rerank=dict(models={"rerank-local":["text"]}))))
        self.assertEqual(path,"vectors")
        body=json.loads(req.content)
        self.calls.append(body)
        match body["action"]:
            case "sources":
                return response(dict(total=1,sources=[dict(source_id="doc:d",title="气象笔记",entries=1,**self.scope)]))
            case "read_source":
                return response(dict(total=1,items=[self.row]))
            case "delete_source":
                return response(dict(deleted=1))
            case "search":
                return response(dict(hits=[dict(self.row,score=.8,cosine=.77)],**self.scope))
            case "index_document" | "index_assets":
                return response(dict(indexed=2,embedded=1,reused=1))
        self.fail(body["action"])

    async def select(self,pilot,heading,match=""):
        await until(lambda:isinstance(self.app.screen,Picker) and heading in self.app.screen.heading)
        self.app.screen.query_one("#search").value=match
        await pilot.pause()
        await pilot.press("enter")

    async def start(self, pilot):
        await until(lambda:self.app.workspace)
        await command(self.app,pilot,"多模态知识库")

    async def test_local_read_and_confirm_scoped_delete(self):
        app=self.app
        async with app.run_test(size=(106,32)) as pilot:
            await self.start(pilot)
            await self.select(pilot,"多模态知识库")
            await self.select(pilot,"本地来源")
            await self.select(pilot,"管理来源")
            await until(lambda:isinstance(app.screen,Details))
            self.assertIn("第 4 页",str(app.screen.content))
            await pilot.press("escape")
            await self.select(pilot,"本地来源")
            await self.select(pilot,"管理来源","移除")
            await until(lambda:isinstance(app.screen,Details))
            self.assertFalse(any(c["action"]=="delete_source" for c in self.calls))
            await pilot.click("#confirm")
            await until(lambda:any(c["action"]=="delete_source" for c in self.calls))
            self.assertIn(dict(action="delete_source",source_id="doc:d",**self.scope),self.calls)

    async def test_cloud_confirmation_and_private_local_search(self):
        app=self.app
        async with app.run_test(size=(106,32)) as pilot:
            await self.start(pilot)
            for accept in (False,True):
                await self.select(pilot,"多模态知识库","文本检索")
                await until(lambda:isinstance(app.screen, Query))
                app.screen.query_one("#kb-query").value="风"
                await pilot.press("enter")
                await self.select(pilot,"本次嵌入","云端")
                await self.select(pilot,"筛选结果","重排")
                await until(lambda:isinstance(app.screen,Details))
                self.assertIn("api.pie-xian.com",str(app.screen.content))
                self.assertFalse(self.calls)
                if accept:
                    await pilot.click("#confirm")
                else:
                    await pilot.press("escape")
            await self.select(pilot,"检索结果")
            self.assertEqual(self.calls,[dict(action="search",query="风",model="embed-gemini",allow_cloud=True,rerank=True)])
            await until(lambda:isinstance(app.screen,Details))
            self.assertIn("海上大风",str(app.screen.content))
            await pilot.press("escape","escape")
            await self.select(pilot,"多模态知识库","以图片")
            await self.select(pilot,"查询素材")
            await self.select(pilot,"本次嵌入","本机")
            await self.select(pilot,"筛选结果","图片结果")
            await until(lambda:len(self.calls)==2)
            self.assertEqual(self.calls[-1],dict(action="search",query={"asset_id":self.asset},
                                                model="embed-local",modalities=["image"]))

    async def test_long_text_and_selected_assets(self):
        app=self.app
        async with app.run_test(size=(100,28)) as pilot:
            await self.start(pilot)
            await self.select(pilot,"多模态知识库","添加长文")
            await until(lambda:isinstance(app.screen,Document))
            app.screen.query_one("#kb-title").value="气象笔记"
            app.screen.query_one("#kb-body").load_text("云"*600)
            await pilot.click("#kb-next")
            await self.select(pilot,"本次嵌入","本机")
            await until(lambda:isinstance(app.screen,Details))
            self.assertIn("拆为 2 段",str(app.screen.content))
            self.assertFalse(self.calls)
            await pilot.click("#confirm")
            await self.select(pilot,"多模态知识库","索引媒体")
            await until(lambda:isinstance(app.screen,Assets))
            await pilot.press("space")
            await pilot.click("#kb-next")
            await self.select(pilot,"本次嵌入","云端")
            await until(lambda:isinstance(app.screen,Details))
            self.assertIn(self.asset,str(app.screen.content))
            self.assertEqual(self.calls[0]["action"],"index_document")
            self.assertNotIn("allow_cloud",self.calls[0])
            await pilot.click("#confirm")
            await until(lambda:len(self.calls)==2)
            self.assertEqual(self.calls[1],dict(action="index_assets",asset_ids=[self.asset],
                                              model="embed-gemini",allow_cloud=True))
