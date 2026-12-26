"""No external model. A synthetic local raster and memory-only owner fixtures."""
import asyncio
from base64 import b64encode
import json
import unittest

from miao.clients import GatewayFailure
from miao.media import png_rgb
from miao.tui_resources import ImagePrompt, MediaBoard
from miao.tui_views import Picker
from test_tui import response,until
import test_tui_image_b8 as tui
import test_plan_media_b8 as b8


DRAFTS=[{"label":"构图","prompt":"一座山峰居中。"},{"label":"光线","prompt":"一座雪山上的日光。"}]
REPLY={"note":"应当强调单独一座山峰。","variants":DRAFTS}


class VariantDraft(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await b8.Creation.asyncSetUp(self)
        raw=png_rgb(1,1,bytes((0,80,120,200)))
        asset=(await self.media.handle(dict(action="import",data_base64=b64encode(raw).decode())))["assets"][0]
        self.request=dict(action="prepare_variants",ids=[asset["id"]],goal="一座山峰")
        self.g.generate.return_value=({"content":json.dumps(REPLY)},"qwen4",{})

    async def test_single_local_call_is_not_an_order(self):
        r=await self.media.handle(self.request)
        self.assertIsNone(r["remaining"])
        self.assertEqual(r["variants"],DRAFTS)
        self.assertEqual(r["ids"],self.request["ids"])
        self.g.generate.assert_awaited_once()
        self.assertEqual(self.g.generate.await_args.args[1],"model:qwen4")
        self.assertEqual(self.g.generate.await_args.kwargs["tools"],[])
        self.assertTrue(self.g.generate.await_args.kwargs["local_only"])
        self.assertFalse((await self.media.handle({}))["jobs"])
        self.g.generate_image.assert_not_awaited()

    async def test_remaining_sampled_after_inference_even_when_now_zero(self):
        called,go=asyncio.Event(),asyncio.Event()
        async def wait(*a,**kw):
            called.set()
            await go.wait()
            return {"content":json.dumps(REPLY)},"qwen4",{}
        self.g.generate.side_effect=wait
        await self.media.handle(dict(action="image_limit",limit=3))
        task=asyncio.create_task(self.media.handle(self.request))
        await asyncio.wait_for(called.wait(),3)
        await asyncio.wait_for(self.media.handle(dict(action="image_limit",limit=0)),3)
        go.set()
        self.assertEqual((await task)["remaining"],0)
        self.assertEqual((await self.media.handle({}))["image_budget"]["used"],0)
        self.g.generate_image.assert_not_awaited()

    async def test_invalid_variants_discard_both_no_fallback(self):
        for bad in [[],DRAFTS[:1],[DRAFTS[0],DRAFTS[0]],
                    [DRAFTS[0],dict(label="危险",prompt="{{secret:TEST}}")],
                    [DRAFTS[0],dict(label="很长",prompt="a"*513)]]:
            self.g.generate.return_value=({"content":json.dumps(REPLY|{"variants":bad})},"qwen4",{})
            with self.assertRaises(GatewayFailure):
                await self.media.handle(self.request)
        self.assertEqual(self.g.generate.await_count,5)
        self.g.generate_image.assert_not_awaited()

    async def test_no_cloud_or_tool_or_unselected_media(self):
        for extra in [dict(allow_cloud=True),dict(ids=[]),dict(ids=self.request["ids"]*2),dict(goal="{{secret:TEST}}")]:
            with self.assertRaises(ValueError):
                await self.media.handle(self.request|extra)
        self.g.info.return_value={"qwen4":b8.SPEC|{"via_proxy":True}}
        with self.assertRaises(ValueError):
            await self.media.handle(self.request)
        self.g.generate.assert_not_awaited()
        self.g.info.return_value={"qwen4":b8.SPEC}
        self.g.generate.return_value=({"tool_calls":[{"name":"send"}],"content":json.dumps(REPLY)},"qwen4",{})
        with self.assertRaises(GatewayFailure):
            await self.media.handle(self.request)
        self.g.generate_image.assert_not_awaited()


class TerminalVariants(unittest.IsolatedAsyncioTestCase):
    setUp=tui.ImagePanel.setUp
    start=tui.ImagePanel.start
    confirm=tui.ImagePanel.confirm
    images=tui.ImagePanel.images

    def handle(self,req):
        if req.url.path=="/v1/media" and req.method=="POST":
            self.calls.append(json.loads(req.content))
            return response(REPLY|dict(model="qwen4",remaining=2,ids=self.ids[:1]))
        return tui.ImagePanel.handle(self,req)

    async def test_draft_selection_never_orders(self):
        app=self.app
        async with app.run_test(size=(110,33)) as p:
            await self.start(p)
            await self.images(p,"v")
            self.assertFalse(self.calls)
            await self.confirm(p,"核对本机素材")
            await until(lambda:isinstance(app.screen,Picker))
            self.assertEqual(len(app.screen.rows),2)
            app.screen.query_one("#search").value="光线"
            await p.pause()
            await p.press("enter")
            await self.confirm(p,"核对提示词")
            await until(lambda:isinstance(app.screen,MediaBoard))
            await p.press("g")
            await until(lambda:isinstance(app.screen,Picker))
            await p.press("enter")
            await until(lambda:isinstance(app.screen,ImagePrompt))
            self.assertEqual(app.screen.query_one("#image-prompt").value,DRAFTS[1]["prompt"])
            await p.press("escape")
            self.assertEqual(self.calls,[dict(action="prepare_variants",goal="山峰",ids=self.ids[:1])])
