"""Transient terminal exercises. No local model, working directory or microphone."""
import unittest

import httpx
import test_tui_recall as b8
from miao.tui import MiaoApp
from miao.tui_recall import Proposal
from miao.tui_views import Picker,Details
from test_tui import response,until


class TermLearning(unittest.IsolatedAsyncioTestCase):
    begin=b8.RecallTerminal.begin
    pick=b8.RecallTerminal.pick

    def setUp(self):
        self.calls=[]
        self.head=dict(key="质检记录",text="当前方案",sha256="c"*64,origin="chat",revision=3,
                        versions=2,uses=3,last_used=None,pinned=False,wrong=0,helpful=2,confidence=.8,current=True)
        self.older=self.head|dict(text="此前方案",sha256="b"*64,revision=1,current=False)
        self.ref=self.head|dict(kind="memory",label="R1",session="prior",run_id="before")
        self.pending=dict(key="质检记录附表",text="同时核对说明",sha256="e"*64,origin="chat",conflict=False,
                          previous_sha256=None,id="p",overlap=self.head)
        self.app=MiaoApp("fixture",session="demo",transport=httpx.MockTransport(self.handle))

    def handle(self,req):
        import json
        path=req.url.path[4:]
        if path=="workspace":
            return response({"workspace":"E:/Samples/Demo"})
        if path=="runs/r":
            return response(dict(id="r",state="completed",mode="single",recall={"sources":[self.ref]}))
        if path in ("sessions","tools","skills","runs/r/events"):
            return response([])
        self.assertEqual(path,"recall")
        command=json.loads(req.content)
        action=command["action"]
        if action!="status":
            self.calls.append(command)
        if action=="history":
            return response(dict(key=self.head["key"],versions=[self.head,self.older]))
        if action=="resolve":
            return response(dict(source=self.ref))
        return response(dict(enabled=True,suggest=True,knowledge=False,items=[self.head],pending=[self.pending],
                             total=1,pending_total=1))

    async def test_restore_pin_and_merge(self):
        async with self.app.run_test(size=(110,38)) as p:
            await self.begin(p)
            for action in ("置顶","恢复"):
                await self.pick(p,"项目记忆","已确认")
                await self.pick(p,"已确认")
                await self.pick(p,"管理项目记忆",action)
                if action=="恢复":
                    await self.pick(p,"版本记录","此前方案")
                    await until(lambda:isinstance(self.app.screen,Details))
                    self.assertIn("当前方案",str(self.app.screen.content))
                    await p.click("#confirm")
            await self.pick(p,"项目记忆","待核对")
            await self.pick(p,"待核对")
            await self.pick(p,"管理项目记忆","合并")
            await until(lambda:isinstance(self.app.screen,Proposal))
            self.assertTrue(self.app.screen.query_one("#recall-key").disabled)
            self.app.screen.query_one("#recall-text").load_text("含附表的方案")
            await p.click("#recall-save")
            await until(lambda:isinstance(self.app.screen,Details))
            self.assertEqual(len(self.calls),3)
            await p.click("#confirm")
            await until(lambda:len(self.calls)==4)
            self.assertEqual(self.calls,[
                dict(action="pin",key="质检记录",revision=3,pinned=True),
                dict(action="history",key="质检记录"),
                dict(action="restore",key="质检记录",revision=1,current_revision=3),
                dict(action="merge",key="质检记录",revision=3,id="p",text="含附表的方案")])

    async def test_correct_citation_and_lesson(self):
        from test_tui import command
        async with self.app.run_test(size=(110,38)) as p:
            await until(lambda:self.app.workspace)
            self.app.run_view=dict(id="r",state="completed",mode="single",recall={"sources":[self.ref]})
            await command(self.app,p,"项目记忆")
            await self.pick(p,"项目记忆","本轮依据")
            await self.pick(p,"本轮依据")
            await until(lambda:isinstance(self.app.screen,Details))
            await p.click("#confirm")
            await self.pick(p,"评价","更正")
            await until(lambda:isinstance(self.app.screen,Proposal))
            self.app.screen.query_one("#recall-text").load_text("更正后的值")
            await p.click("#recall-save")
            await until(lambda:isinstance(self.app.screen,Details))
            self.assertEqual(len(self.calls),1)
            await p.click("#confirm")
            await self.pick(p,"项目记忆","提炼")
            await self.pick(p,"经验类型","成功")
            await until(lambda:isinstance(self.app.screen,Proposal))
            self.app.screen.query_one("#recall-key").value="装配"
            self.app.screen.query_one("#recall-text").load_text("先确认装配方向")
            await p.click("#recall-save")
            await until(lambda:len(self.calls)==3)
            self.assertEqual(self.calls,[
                dict(action="resolve",run_id="r",label="R1"),
                dict(action="feedback",run_id="r",label="R1",vote="wrong",correction="更正后的值"),
                dict(action="lesson",run_id="r",outcome="success",key="装配",text="先确认装配方向")])
