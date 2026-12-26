"""Quick profiles must prove locality before any private data reaches a provider."""
import asyncio
from base64 import b64encode
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from miao import desktop_plan, library_bridge, local_model, media_review, rc_ground, scene_model
from miao.clients import GatewayFailure
from miao.media import png_rgb


ALIAS = "local-vision"
LOCAL = dict(local_endpoint=True, via_proxy=False, operation="generation", input_modalities=["text", "image"])
PLAN = dict(action="plan", goal="check labels", controls=[
    dict(id=4, name="Labels", role="checkbox", state="off", action="check")])


class QuickLocalModel(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, MIAO_QUICK_MODEL=ALIAS))
        self.gate = SimpleNamespace(project="gateway", info=AsyncMock(return_value={ALIAS: LOCAL}),
                                    generate=AsyncMock(), measure=AsyncMock(return_value=dict(
                                        model=ALIAS, input_tokens=32, max_output_tokens=128, window_tokens=1024)))

    async def test_tool_free_calls_stay_on_one_explicit_local_alias(self):
        g = self.gate

        def answer(text):
            g.generate.return_value = ({"content": text, "role": "assistant"}, ALIAS, {})

        answer("[4]")
        self.assertEqual((await desktop_plan.plan(g, PLAN))["model"], ALIAS)
        png = png_rgb(1, 1, bytes((0, 7, 13, 23)))
        answer("[23,89]")
        point = await rc_ground.locate(g, dict(action="locate", question="button", confirmed=True,
                                                protected=False, image=rc_ground.PREFIX + b64encode(png).decode()))
        self.assertEqual(point, {"model": ALIAS, "point": [23, 89]})
        answer('{"verdict":"match","note":"ok"}')
        self.assertEqual((await media_review.review_image(g, "blue", "image/png", png))["model"], ALIAS)
        answer("ok")
        self.assertEqual((await library_bridge.local_answer(g, "system", "text", str))["model"], ALIAS)
        answer(json.dumps(dict(palette="dusk", sun_x=.4, sun_y=.2, sun_radius=.1, layers=5, stars=8, trees=2)))
        engine = SimpleNamespace(gateway=g, generation_lock=asyncio.Lock())
        self.assertEqual((await scene_model.scene(engine, "landscape", 42))["seed"], 42)
        self.assertEqual((g.info.await_count, g.measure.await_count, g.generate.await_count), (5, 5, 5))
        for measured, sent in zip(g.measure.await_args_list, g.generate.await_args_list):
            self.assertEqual(measured.args[:3], sent.args[:3])
            self.assertEqual(sent.args[1], "model:" + ALIAS)
            self.assertEqual(sent.kwargs["tools"], [])
            self.assertTrue(measured.kwargs["local_only"] and sent.kwargs["local_only"])

    async def test_cloud_proxy_missing_or_wrong_kind_never_fall_back(self):
        g = self.gate
        for change in (dict(local_endpoint=False), dict(via_proxy=True), dict(via_proxy=None),
                       dict(operation="embedding"), dict(input_modalities=["text"])):
            g.info.return_value = {ALIAS: LOCAL | change, "qwen4": LOCAL | {"local_strata": True}}
            with self.assertRaises(GatewayFailure):
                await media_review.vision(g, "system", "private", [("image/png", b"image")])
        with patch.dict(os.environ, MIAO_QUICK_MODEL=""):
            with self.assertRaises(GatewayFailure):
                await local_model.select(g)
        g.measure.assert_not_awaited()
        g.generate.assert_not_awaited()

    async def test_local_quote_and_reply_are_bound_to_the_requested_alias(self):
        g = self.gate
        g.measure.return_value["model"] = "replacement"
        with self.assertRaisesRegex(GatewayFailure, "context_limit"):
            await desktop_plan.plan(g, PLAN)
        g.generate.assert_not_awaited()
        g.measure.return_value["model"] = ALIAS
        g.generate.return_value = ({"role":"assistant", "content":"hi"}, "replacement", {})
        with self.assertRaisesRegex(GatewayFailure, "invalid_reply"):
            await library_bridge.local_answer(g, "system", "private", str)
