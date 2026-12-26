"""No system clipboard, external project, cloud or user input."""
import json
import unittest

import httpx
import test_tui_recall as b8
from miao.recall_rc import bundle
from miao.tui import MiaoApp
from miao.tui_recall import TransferText
from miao.tui_views import Details
from test_tui import response,until


class TransferTerminal(unittest.IsolatedAsyncioTestCase):
    begin=b8.RecallTerminal.begin
    pick=b8.RecallTerminal.pick

    def setUp(self):
        self.calls=[]
        self.item=dict(key="装配要求",text="使用毫米",revision=1)
        self.package=bundle("a"*32,[self.item])
        self.app=MiaoApp("fixture",session="demo",transport=httpx.MockTransport(self.handle))

    def handle(self,req):
        path=req.url.path[4:]
        if path=="workspace":
            return response({"workspace":"E:/Samples/Demo"})
        if path in ("sessions","tools","skills"):
            return response([])
        self.assertEqual(path,"recall")
        body=json.loads(req.content)
        action=body["action"]
        if action!="status":
            self.calls.append(body)
        if action=="preview_import":
            return response(self.package)
        if action=="export_selected":
            return response(dict(bundle=self.package,sha256=self.package["sha256"]))
        item=self.item|dict(origin="owner",sha256="d"*64,pinned=False)
        group=dict(source="a"*32,sha256=self.package["sha256"],active=1,pending=0,archived=0)
        return response(dict(enabled=True,suggest=True,knowledge=False,items=[item],pending=[],
                             total=1,pending_total=0,imports=[group]))

    async def test_select_pending_and_withdraw(self):
        async with self.app.run_test(size=(108,36)) as p:
            await self.begin(p)
            await self.pick(p,"项目记忆","跨项目")
            await self.pick(p,"跨项目迁移","迁入")
            await until(lambda:isinstance(self.app.screen,TransferText))
            self.app.screen.query_one("#rc-transfer-value").load_text(json.dumps(self.package))
            await p.press("ctrl+s")
            await self.pick(p,"核对","装配")
            await until(lambda:isinstance(self.app.screen,Details))
            self.assertEqual([v["action"] for v in self.calls],["preview_import"])
            await p.click("#confirm")
            await self.pick(p,"项目记忆","跨项目")
            await self.pick(p,"跨项目迁移","撤回包")
            await until(lambda:isinstance(self.app.screen,Details))
            await p.click("#confirm")
            await until(lambda:len(self.calls)==3)
            self.assertEqual(self.calls[1],dict(action="import_selected",bundle=self.package,
                            sha256=self.package["sha256"],keys=["装配要求"]))
            self.assertEqual(self.calls[2],dict(action="revoke_import",sha256=self.package["sha256"]))

    async def test_export_and_alias(self):
        async with self.app.run_test(size=(108,36)) as p:
            await self.begin(p)
            await self.pick(p,"项目记忆","跨项目")
            await self.pick(p,"跨项目迁移","导出")
            await self.pick(p,"导出","装配")
            await until(lambda:isinstance(self.app.screen,Details))
            self.assertFalse(self.calls)
            await p.click("#confirm")
            await until(lambda:isinstance(self.app.screen,TransferText))
            self.assertEqual(json.loads(self.app.screen.query_one("#rc-transfer-value").text),self.package)
            await p.press("escape")
            await self.pick(p,"项目记忆","已确认")
            await self.pick(p,"已确认","装配")
            await self.pick(p,"管理项目记忆","同义名称")
            await until(lambda:isinstance(self.app.screen,TransferText))
            self.app.screen.query_one("#rc-transfer-value").load_text("单位\n量纲")
            await p.press("ctrl+s")
            await until(lambda:isinstance(self.app.screen,Details))
            await p.click("#confirm")
            await until(lambda:len(self.calls)==2)
            self.assertEqual(self.calls[-1],dict(action="aliases",revision=1,key="装配要求",aliases=["单位","量纲"]))
