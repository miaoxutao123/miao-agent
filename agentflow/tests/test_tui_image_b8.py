"""Textual image choices with an isolated in-memory owner endpoint."""
import json
import unittest

import httpx

from miao.tui import MiaoApp
from miao.tui_resources import ImageLimit, ImagePrompt, MediaBoard
from miao.tui_views import Details, Picker
from test_tui import command, response, until


class ImagePanel(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls=[]
        self.ids=["media_"+letter*64 for letter in "abc"]
        self.budget=dict(used=2,limit=4,window_hours=24)
        self.app=MiaoApp("fixture",session="demo",transport=httpx.MockTransport(self.handle))

    def handle(self,req):
        path=req.url.path[4:]
        if path=="workspace":
            return response({"workspace":"E:/Samples/Images"})
        if path in ("sessions","tools","skills"):
            return response([])
        if path=="variables/inspect":
            return response({"matches":[]})
        self.assertEqual(path,"media")
        if req.method=="POST":
            obj=json.loads(req.content)
            self.calls.append(obj)
            if obj["action"]=="image_limit":
                self.budget["limit"]=obj["limit"]
            elif obj["action"]=="compare_images":
                return response(dict(choice="B",model="qwen4",ids=obj["ids"],note="第二张包含目标"))
            elif obj["action"]=="refine_image":
                return response(dict(prompt="清晨山顶",model="qwen4",ids=obj["ids"],note="补充时间"))
            else:
                self.fail(obj["action"])
        assets=[dict(id=key,label=title,mime=mime,size=550) for key,title,mime in zip(
            self.ids,["山顶","海洋","提示音"],["image/png","image/jpeg","audio/wav"])]
        return response(dict(assets=assets,gpu=dict(available=False),jobs=[],image_budget=self.budget,
            adapters=[dict(id="pie-image.v1",label="出图",available=True,models=["gpt-image-2.6"])]))

    async def start(self,pilot):
        await until(lambda:self.app.workspace)
        await command(self.app,pilot,"媒体工作台")
        await until(lambda:isinstance(self.app.screen,MediaBoard))

    async def confirm(self,pilot,heading):
        await until(lambda:isinstance(self.app.screen,Details) and self.app.screen.heading==heading)
        await pilot.pause()
        await pilot.click("#confirm")

    async def images(self,pilot,key):
        app=self.app
        await pilot.press(key)
        await until(lambda:isinstance(app.screen,Picker))
        self.assertEqual([v for _,v in app.screen.rows],self.ids[:2])
        await pilot.press("enter")
        if key=="c":
            await until(lambda:isinstance(app.screen,Picker) and "图片 B" in app.screen.heading)
            self.assertEqual([v for _,v in app.screen.rows],self.ids[1:2])
            await pilot.press("enter")
        await until(lambda:isinstance(app.screen,ImagePrompt))
        app.screen.query_one("#image-prompt").value="山峰"
        await pilot.press("enter")
        await until(lambda:isinstance(app.screen,Details) and app.screen.heading=="核对本机素材")

    async def test_select_two_without_reuse_or_cloud(self):
        app=self.app
        async with app.run_test(size=(106,32)) as pilot:
            await self.start(pilot)
            await self.images(pilot,"c")
            self.assertFalse(self.calls)
            await self.confirm(pilot,"核对本机素材")
            await until(lambda:isinstance(app.screen,Details) and "双图择优" in app.screen.heading)
            self.assertIn("建议图片 B",str(app.screen.content))
            self.assertIn("海洋",str(app.screen.content))
            self.assertEqual(self.calls,[dict(action="compare_images",goal="山峰",ids=self.ids[:2])])

    async def test_local_prompt_only_becomes_a_draft(self):
        app=self.app
        async with app.run_test(size=(97,30)) as pilot:
            await self.start(pilot)
            await self.images(pilot,"r")
            self.assertFalse(self.calls)
            await self.confirm(pilot,"核对本机素材")
            await self.confirm(pilot,"本机改写  ·  提示词建议")
            await until(lambda:isinstance(app.screen,MediaBoard))
            await pilot.press("g")
            await until(lambda:isinstance(app.screen,Picker))
            await pilot.press("enter")
            await until(lambda:isinstance(app.screen,ImagePrompt))
            self.assertEqual(app.screen.query_one("#image-prompt").value,"清晨山顶")
            await pilot.press("enter")
            await until(lambda:isinstance(app.screen,Details) and app.screen.heading=="核对云端出图")
            await pilot.press("escape")
            await until(lambda:isinstance(app.screen,MediaBoard))
            self.assertEqual(self.calls,[dict(action="refine_image",goal="山峰",ids=self.ids[:1])])

    async def test_rolling_limit_explicit_confirm_and_disable(self):
        app=self.app
        async with app.run_test(size=(95,31)) as pilot:
            await self.start(pilot)
            self.assertIn("已用 2 张",str(app.screen.content))
            for entry in ("10001","0","不限"):
                await pilot.press("l")
                await until(lambda:isinstance(app.screen,ImageLimit))
                app.screen.query_one("#image-limit").value=entry
                await pilot.press("enter")
                if entry=="10001":
                    self.assertIsInstance(app.screen,ImageLimit)
                    await pilot.press("escape")
                    self.assertFalse(self.calls)
                else:
                    await self.confirm(pilot,"核对出图上限")
                await until(lambda:isinstance(app.screen,MediaBoard))
                if entry=="0":
                    self.assertFalse(app.screen.models)
            self.assertTrue(app.screen.models)
            self.assertEqual(self.calls,[dict(action="image_limit",limit=0),dict(action="image_limit",limit=None)])
