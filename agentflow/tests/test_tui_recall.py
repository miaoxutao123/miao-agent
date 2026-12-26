"""Offline Textual checks. No live model, keyboard or user files."""
import json
import unittest

import httpx

from miao.tui import MiaoApp
from miao.tui_recall import Settings, Preview, Proposal, source_note
from miao.tui_views import Details, Picker
from test_tui import command, mounted_screen, response, until


class RecallTerminal(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls=[]
        self.fact=dict(key="主题",text="松绿",origin="chat",sha256="a"*64,session="first",run_id="r1")
        self.pending=dict(self.fact,id="p",text="浅黄",sha256="b"*64,previous_text="松绿",
                          previous_sha256=self.fact["sha256"],conflict=True)
        self.ref=dict(key="巡检表",sha256="d"*64,kind="knowledge",source_id="doc:demo",
                      label="R1",model="embed-local",version="v1",page=4,index=12)
        self.app=MiaoApp("fixture",session="demo",transport=httpx.MockTransport(self.handle))

    def handle(self,req):
        path=req.url.path[4:]
        if path=="workspace":
            return response({"workspace":"E:/Samples/Lab"})
        if path=="runs/r":
            return response(dict(id="r",state="completed",mode="single",recall={"sources":[self.ref]}))
        if path in ("sessions","tools","skills","runs/r/events"):
            return response([])
        self.assertEqual(path,"recall")
        body=json.loads(req.content)
        if body["action"]!="status":
            self.calls.append(body)
        if body["action"]=="preview":
            return response(dict(sources=[self.fact]))
        if body["action"]=="resolve":
            return response(dict(source=dict(self.ref,text="雨后追加巡检")))
        return response(dict(enabled=False,knowledge=False,suggest=False,items=[self.fact],pending=[self.pending],
                             total=1,pending_total=1))

    async def pick(self,pilot,heading,match=""):
        picker=await mounted_screen(self.app,Picker,heading)
        picker.query_one("#search").value=match
        await pilot.pause()
        await pilot.press("enter")

    async def begin(self,pilot):
        await until(lambda:self.app.workspace)
        await command(self.app,pilot,"项目记忆")

    async def test_pick_immediately_after_push(self):
        async with self.app.run_test(size=(99,30)) as pilot:
            await until(lambda:self.app.workspace)
            selected=[]
            # Deliberately do not yield between push_screen and pick.
            self.app.push_screen(Picker("项目记忆",[("设置","settings"),("已确认","items")]),selected.append)
            await self.pick(pilot,"项目记忆","已确认")
            await until(lambda:selected)
            self.assertEqual(selected,["items"])

    async def test_review_cancel_update_forget(self):
        app=self.app
        async with app.run_test(size=(109,32)) as pilot:
            await self.begin(pilot)
            for decision in (False,True):
                await self.pick(pilot,"项目记忆","待核对")
                await self.pick(pilot,"待核对")
                await self.pick(pilot,"管理项目记忆","采用")
                await mounted_screen(app,Details)
                self.assertIn("松绿",str(app.screen.content))
                self.assertIn("浅黄",str(app.screen.content))
                self.assertFalse(self.calls)
                if decision:
                    await pilot.click("#confirm")
                else:
                    await pilot.press("escape")
            await self.pick(pilot,"项目记忆","已确认")
            await self.pick(pilot,"已确认")
            await self.pick(pilot,"管理项目记忆","遗忘")
            await mounted_screen(app,Details)
            await pilot.click("#confirm")
            await until(lambda:len(self.calls)==2)
            self.assertEqual(self.calls,[dict(action="accept",id="p",previous_sha256="a"*64),
                                         dict(action="forget",key="主题",sha256="a"*64)])

    async def test_settings_propose_preview(self):
        app=self.app
        async with app.run_test(size=(105,32)) as pilot:
            await self.begin(pilot)
            await self.pick(pilot,"项目记忆","设置")
            await mounted_screen(app,Settings)
            await pilot.click("#recall-enabled")
            await pilot.click("#recall-knowledge")
            await pilot.click("#recall-save")
            await self.pick(pilot,"项目记忆","新增")
            await mounted_screen(app,Proposal)
            app.screen.query_one("#recall-key").value="观测位置"
            app.screen.query_one("#recall-text").load_text("东侧")
            await pilot.click("#recall-save")
            await self.pick(pilot,"项目记忆","试查")
            await mounted_screen(app,Preview)
            app.screen.query_one("#recall-query").value="主题"
            await pilot.press("enter")
            await mounted_screen(app,Details)
            self.assertIn("松绿",str(app.screen.content))
            self.assertEqual(self.calls,[dict(action="configure",enabled=True,knowledge=True,suggest=False),
                 dict(action="propose",key="观测位置",text="东侧"),dict(action="preview",query="主题")])

    async def test_verified_source(self):
        app=self.app
        async with app.run_test(size=(99,30)) as pilot:
            await until(lambda:app.workspace)
            app.run_view={"id":"r","state":"completed","recall":{"sources":[self.ref]}}
            self.assertIn("第 4 页",str(source_note(app.run_view["recall"])))
            await command(app,pilot,"项目记忆")
            await self.pick(pilot,"项目记忆","本轮")
            await self.pick(pilot,"本轮依据","巡检")
            await mounted_screen(app,Details)
            self.assertIn("雨后追加巡检",str(app.screen.content))
            self.assertEqual(self.calls,[dict(action="resolve",run_id="r",label="R1")])
