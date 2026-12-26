"""Headless image consent and cancellation using only a synthetic local transport."""
import json
import unittest

import httpx

from miao.tui import MiaoApp
from miao.tui_resources import ImagePrompt, MediaBoard
from miao.tui_views import Details, Picker
from test_tui import command, response, until


class TerminalImage(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.posts = []
        self.jobs = []
        self.unconfirmed = self.secret = False
        self.app = MiaoApp("fixture",session="test",transport=httpx.MockTransport(self.handle))

    def handle(self, req):
        path = req.url.path[4:]
        if path == "workspace":
            return response({"workspace":"D:/Synthetic"})
        if path in ("sessions","tools","skills"):
            return response([])
        if path == "variables/inspect":
            return response({"matches":[{"kind":"key"}] if self.secret else []})
        if path == "media":
            out = dict(gpu={"available":False}, assets=[],jobs=self.jobs,
                       adapters=[dict(id="pie-image.v1",available=True,cloud=True,label="图片",
                           models=["gpt-image-2.6","grok-imagine-image-lite","unknown"])])
            if req.method == "POST":
                body = json.loads(req.content)
                self.posts.append(body)
                if body["action"] == "submit":
                    if self.unconfirmed:
                        return response({"error":"unknown"},503)
                    out["submitted_id"] = body["request_id"]
                    self.jobs.append(dict(id=body["request_id"],model=body["model"],adapter=body["adapter"],
                                          state="running",progress=5,prompt=body["prompt"]))
                elif body["action"] == "review_image":
                    return response(dict(model="qwen4",verdict="mismatch",note="主体不同"))
                elif body["action"] == "cancel":
                    self.jobs[0]["state"] = "cancelled"
            return response(out)
        self.fail(path)

    async def prompt(self, pilot):
        await until(lambda:isinstance(self.app.screen, MediaBoard))
        await pilot.press("g")
        await until(lambda:isinstance(self.app.screen, Picker))
        self.assertEqual(len(self.app.screen.rows),2)
        self.app.screen.query_one("#search").value = "lite"
        await pilot.pause()
        await pilot.press("enter")
        await until(lambda:isinstance(self.app.screen, ImagePrompt))
        self.app.screen.query_one("#image-prompt").value = "山湖 [blue]"
        await pilot.press("enter")

    async def test_one_time_approval_and_cancel(self):
        app = self.app
        async with app.run_test(size=(92,27)) as pilot:
            await until(lambda:app.workspace)
            await command(app,pilot,"媒体工作台")
            await self.prompt(pilot)
            await until(lambda: isinstance(app.screen,Details) and app.screen.heading == "核对云端出图")
            for item in ("grok-imagine-image-lite","山湖 [blue]","api.pie-xian.com"):
                self.assertIn(item,str(app.screen.content))
            await pilot.press("escape")
            self.assertEqual(self.posts,[])
            await self.prompt(pilot)
            await pilot.pause()
            await pilot.click("#confirm")
            await until(lambda:bool(self.jobs) and isinstance(app.screen,MediaBoard))
            self.assertEqual(len(self.posts),1)
            job = self.posts[0]
            self.assertEqual(job["model"],"grok-imagine-image-lite")
            self.assertIs(job["allow_cloud"],True)
            self.assertRegex(job["request_id"],r"^[a-f0-9]{32}$")
            self.assertIn("grok-imagine-image-lite",str(app.screen.content))
            await pilot.press("j")
            await until(lambda:isinstance(app.screen,Picker))
            await pilot.press("enter")
            await until(lambda:isinstance(app.screen,Details))
            await pilot.pause()
            self.assertIn(job["request_id"],str(app.screen.content))
            await pilot.click("#confirm")
            await until(lambda:isinstance(app.screen,MediaBoard))
            self.assertEqual(self.posts[1:], [dict(action="cancel",id=job["request_id"])])
            self.assertIn("已取消",str(app.screen.content))

    async def test_size_warning_and_explicit_local_review(self):
        app = self.app
        ident = "a"*32
        self.jobs.append(dict(id=ident,model="grok-imagine-image-lite",adapter="pie-image.v1",
                              state="completed",progress=100,width=832,height=1248,warning="size_mismatch"))
        async with app.run_test(size=(96,29)) as pilot:
            await until(lambda:app.workspace)
            await command(app,pilot,"媒体工作台")
            await until(lambda:isinstance(app.screen,MediaBoard))
            self.assertIn("尺寸不符",str(app.screen.content))
            await pilot.press("j")
            await until(lambda:isinstance(app.screen,Picker))
            await pilot.press("enter")
            await until(lambda:isinstance(app.screen,Details))
            self.assertIn("832 × 1248",str(app.screen.content))
            self.assertEqual(self.posts,[])
            await pilot.pause()
            await pilot.click("#confirm")
            await until(lambda:isinstance(app.screen,Details) and app.screen.heading=="图片内容复核")
            self.assertIn("主体不同",str(app.screen.content))
            self.assertEqual(self.posts,[dict(action="review_image",id=ident)])

    async def test_sensitive_prompt_and_no_automatic_resend(self):
        app = self.app
        async with app.run_test(size=(80,24)) as pilot:
            await until(lambda:app.workspace)
            await command(app,pilot,"媒体工作台")
            self.secret=True
            await self.prompt(pilot)
            await until(lambda:isinstance(app.screen,MediaBoard))
            self.assertEqual(self.posts,[])
            self.secret=False
            self.unconfirmed=True
            await self.prompt(pilot)
            await pilot.pause()
            await pilot.click("#confirm")
            await until(lambda:isinstance(app.screen,Details) and app.screen.heading=="出图回执未确认")
            self.assertIn(self.posts[0]["request_id"],str(app.screen.content))
            await pilot.press("escape")
            await until(lambda:isinstance(app.screen,MediaBoard))
            await pilot.pause()
            await pilot.click("#confirm")
            self.assertEqual(len(self.posts),1)
